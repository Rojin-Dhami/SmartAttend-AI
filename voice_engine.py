"""Recording checks, voice embeddings, and voice matching. Runs locally."""

import io
import wave
from dataclasses import dataclass
from threading import Lock

import numpy as np
import sherpa_onnx

from face_engine import rank_students
from model_files import ModelError, ensure_file


RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
SPEAKER_MODEL = (
    RELEASES
    + "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
    "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b",
)
SPEECH_MODEL = (
    RELEASES + "asr-models/silero_vad.onnx",
    "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
)
VOICE_MODEL_NAME = "campplus_zh_en_advanced"
VOICE_EMBEDDING_SIZE = 192

SAMPLE_RATE = 16000
RECORDINGS_PER_STUDENT = 3
MIN_ENROLL_SECONDS = 2.0
MIN_ANSWER_SECONDS = 1.0
MAX_SECONDS = 20
MIN_LEVEL = 0.005
WINDOW = 512

# Chosen by measuring this code on the public LibriSpeech dataset (see README.md).
# Noise filtering before matching was also measured: it made matching worse, even with
# fan noise, so noisy recordings are rejected instead of filtered.
MIN_SPEECH_TO_NOISE_DB = 3.0
VOICE_THRESHOLD = 0.42


class RecordingError(ValueError):
    """Raised when a recording is not suitable. The message is shown to the user."""


@dataclass(frozen=True)
class Speech:
    samples: np.ndarray  # Only the parts with speech, joined together.
    noise_db: float | None  # How far speech is above the background, if known.


def read_recording(data: bytes) -> np.ndarray:
    """Turn 16-bit WAV bytes from the browser into samples between -1 and 1."""
    try:
        with wave.open(io.BytesIO(data)) as file:
            channels, width, rate = file.getnchannels(), file.getsampwidth(), file.getframerate()
            frames = file.readframes(file.getnframes())
    except (wave.Error, EOFError) as error:
        raise RecordingError("The recording could not be read. Record it again.") from error
    if width != 2 or rate != SAMPLE_RATE:
        raise RecordingError("The recording format is not supported. Record it again.")
    samples = np.frombuffer(frames, np.int16).astype(np.float32) / 32768
    if channels > 1:
        samples = samples[: len(samples) // channels * channels].reshape(-1, channels).mean(axis=1)
    if len(samples) > MAX_SECONDS * SAMPLE_RATE:
        raise RecordingError(f"The recording is too long. Keep it under {MAX_SECONDS} seconds.")
    return samples


def _level(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(samples)))) if len(samples) else 0.0


class VoiceEngine:
    """Loads the models once. The lock keeps recordings from mixing."""

    def __init__(self) -> None:
        speaker_path = ensure_file(*SPEAKER_MODEL)
        speech_path = ensure_file(*SPEECH_MODEL)
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(speech_path)
        config.silero_vad.min_silence_duration = 0.2
        config.silero_vad.min_speech_duration = 0.1
        config.sample_rate = SAMPLE_RATE
        try:
            self._speech = sherpa_onnx.VoiceActivityDetector(
                config, buffer_size_in_seconds=MAX_SECONDS + 5
            )
            self._speaker = sherpa_onnx.SpeakerEmbeddingExtractor(
                sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(speaker_path), num_threads=2)
            )
        except (RuntimeError, ValueError) as error:
            raise ModelError("The voice models could not be loaded.") from error
        self._lock = Lock()

    def _find_speech(self, samples: np.ndarray) -> Speech:
        self._speech.reset()
        for start in range(0, len(samples) - WINDOW + 1, WINDOW):
            self._speech.accept_waveform(samples[start:start + WINDOW])
        self._speech.flush()
        parts, is_speech = [], np.zeros(len(samples), dtype=bool)
        while not self._speech.empty():
            segment = self._speech.front
            part = np.array(segment.samples, dtype=np.float32)
            parts.append(part)
            is_speech[segment.start:segment.start + len(part)] = True
            self._speech.pop()
        speech = np.concatenate(parts) if parts else np.empty(0, np.float32)
        background = samples[~is_speech]
        noise_db = None
        if len(background) >= 0.2 * SAMPLE_RATE and len(speech):
            noise_db = 20 * float(np.log10((_level(speech) + 1e-6) / (_level(background) + 1e-6)))
        return Speech(speech, noise_db)

    def embed_recording(self, data: bytes, min_seconds: float = MIN_ANSWER_SECONDS) -> np.ndarray:
        """Return the voice embedding of one recording, or raise RecordingError."""
        samples = read_recording(data)
        with self._lock:
            speech = self._find_speech(samples)
            if len(speech.samples) == 0 or _level(speech.samples) < MIN_LEVEL:
                raise RecordingError("No clear voice was heard. Speak closer to the microphone.")
            if len(speech.samples) < min_seconds * SAMPLE_RATE:
                raise RecordingError("The answer was too short. Say a full sentence.")
            if speech.noise_db is not None and speech.noise_db < MIN_SPEECH_TO_NOISE_DB:
                raise RecordingError("There is too much background noise. Ask for quiet and try again.")
            stream = self._speaker.create_stream()
            stream.accept_waveform(SAMPLE_RATE, speech.samples)
            stream.input_finished()
            embedding = np.array(self._speaker.compute(stream), dtype=np.float32)
        return embedding / np.linalg.norm(embedding)


@dataclass(frozen=True)
class VoiceCheck:
    matched: bool
    score: float
    sounds_like: str | None  # Another student whose voice is closer, if any.


def check_voice(
    embedding: np.ndarray, student_id: str, templates: dict[str, list[np.ndarray]]
) -> VoiceCheck:
    """Check one answer against the student who was called.

    It must pass the threshold and be closer to them than to any classmate.
    """
    ranked = rank_students(embedding, templates)
    score = dict(ranked)[student_id]
    best_id, best_score = ranked[0]
    if best_id != student_id and best_score >= VOICE_THRESHOLD:
        return VoiceCheck(False, score, best_id)
    return VoiceCheck(best_id == student_id and score >= VOICE_THRESHOLD, score, None)

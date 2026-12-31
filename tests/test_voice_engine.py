import io
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import voice_engine
from voice_engine import SAMPLE_RATE, RecordingError, VoiceEngine, check_voice, read_recording


def recording(samples, rate=SAMPLE_RATE, channels=1, width=2):
    output = io.BytesIO()
    with wave.open(output, "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(width)
        file.setframerate(rate)
        file.writeframes((np.asarray(samples) * 32767).astype(np.int16).tobytes())
    return output.getvalue()


def tone(seconds, level=0.2):
    return level * np.sin(np.arange(int(seconds * SAMPLE_RATE)) / 5)


def unit(*values):
    vector = np.zeros(voice_engine.VOICE_EMBEDDING_SIZE, dtype=np.float32)
    vector[:len(values)] = values
    return vector / np.linalg.norm(vector)


class FakeSpeechDetector:
    """Treats one fixed part of the recording as speech."""

    def __init__(self, start, end):
        self.start, self.end = start, end
        self.heard = []

    def reset(self):
        self.heard = []

    def accept_waveform(self, samples):
        self.heard.extend(samples)

    def flush(self):
        samples = self.heard[self.start:self.end]
        self.queue = [SimpleNamespace(start=self.start, samples=samples)] if samples else []

    def empty(self):
        return not self.queue

    @property
    def front(self):
        return self.queue[0]

    def pop(self):
        self.queue.pop(0)


class FakeExtractor:
    def create_stream(self):
        return SimpleNamespace(accept_waveform=self.accept, input_finished=lambda: None)

    def accept(self, _rate, samples):
        self.samples = samples

    def compute(self, _stream):
        return [2.0] * voice_engine.VOICE_EMBEDDING_SIZE


class RecordingTests(unittest.TestCase):
    def embed(self, samples, speech, **options):
        extractor = FakeExtractor()
        start, end = (int(value * SAMPLE_RATE) for value in speech)
        with patch.object(voice_engine, "ensure_file", return_value=Path("unused")), patch.object(
            voice_engine.sherpa_onnx, "VoiceActivityDetector",
            return_value=FakeSpeechDetector(start, end),
        ), patch.object(
            voice_engine.sherpa_onnx, "SpeakerEmbeddingExtractor", return_value=extractor
        ), patch.object(voice_engine.sherpa_onnx, "SpeakerEmbeddingExtractorConfig"):
            embedding = VoiceEngine().embed_recording(recording(samples), **options)
        return embedding, extractor.samples

    def test_only_the_speech_is_used(self):
        silence = np.zeros(SAMPLE_RATE)
        embedding, used = self.embed(np.concatenate([silence, tone(2), silence]), (1, 3))
        self.assertAlmostEqual(float(np.linalg.norm(embedding)), 1.0, places=5)
        self.assertEqual(len(used), 2 * SAMPLE_RATE)
        self.assertGreater(float(np.abs(used[:100]).max()), 0.1)

    def test_unsuitable_recordings_are_rejected_with_a_reason(self):
        silence = np.zeros(SAMPLE_RATE)
        cases = [
            ("No clear voice", silence, (0, 0), {}),
            ("No clear voice", np.concatenate([silence, tone(2, 0.001)]), (1, 3), {}),
            ("too short", np.concatenate([silence, tone(0.5)]), (1, 1.5), {}),
            ("too short", np.concatenate([silence, tone(1.5)]), (1, 2.5), {"min_seconds": 2.0}),
            ("background noise", np.concatenate([tone(1, 0.18), tone(2)]), (1, 3), {}),
        ]
        for reason, samples, speech, options in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(RecordingError, reason):
                self.embed(samples, speech, **options)

    def test_wav_files_are_checked(self):
        stereo = np.repeat(tone(1), 2)
        self.assertEqual(len(read_recording(recording(stereo, channels=2))), SAMPLE_RATE)
        for data in (b"", b"not audio", recording(tone(1), rate=8000), recording(tone(21))):
            with self.subTest(size=len(data)), self.assertRaises(RecordingError):
                read_recording(data)


class VoiceMatchTests(unittest.TestCase):
    templates = {"a": [unit(1)] * 3, "b": [unit(0, 1)] * 3}

    def test_the_called_student_must_be_the_best_match(self):
        self.assertTrue(check_voice(unit(1, 0.2), "a", self.templates).matched)
        friend = check_voice(unit(0.8, 1), "a", self.templates)
        self.assertEqual((friend.matched, friend.sounds_like), (False, "b"))
        stranger = check_voice(unit(0.1, 0, 1), "a", self.templates)
        self.assertEqual((stranger.matched, stranger.sounds_like), (False, None))


if __name__ == "__main__":
    unittest.main()

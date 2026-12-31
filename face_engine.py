"""Face detection, photo checks, embeddings, and matching. Runs locally with OpenCV."""

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

import cv2
import httpx
import numpy as np


MODELS_DIR = Path(__file__).resolve().parent / "models"
MODEL_NAME = "sface_2021dec"
MODEL_BASE_URL = (
    "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
    "48b10fa505aeb51fbd127fc60a5c660040e823b7/models/"
)
DETECTOR_MODEL = "face_detection_yunet/face_detection_yunet_2026may.onnx"
RECOGNIZER_MODEL = "face_recognition_sface/face_recognition_sface_2021dec.onnx"
MODEL_SHA256 = {
    DETECTOR_MODEL: "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0",
    RECOGNIZER_MODEL: "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
}

PHOTOS_PER_STUDENT = 3
EMBEDDING_SIZE = 128

# The detector works best on faces up to about 300 pixels, so photos are shrunk first.
MAX_PHOTO_SIDE = 640
DETECTION_SCORE = 0.8

# Group photos keep more detail because the faces are small. Measured on LFW:
# about 98% recognised at 35 pixels wide, 93% at 28, and 80% at 22.
MAX_GROUP_SIDE = 3000
MIN_GROUP_FACE_WIDTH = 30

MIN_FACE_WIDTH = 80
MIN_BRIGHTNESS = 40
MAX_BRIGHTNESS = 220
MIN_SHARPNESS = 40
# Nose position between the eyes: 0.5 is straight, 0 or 1 is level with an eye.
# Measured on LFW: matching stays reliable up to about this much head turn.
MIN_NOSE_POSITION = 0.05

# Chosen by measuring this code on the public LFW dataset (see README.md).
# A higher match threshold means fewer wrong matches but more missed ones.
MATCH_THRESHOLD = 0.40
MATCH_MARGIN = 0.05
SAME_PERSON_THRESHOLD = 0.363


class ModelError(RuntimeError):
    """Raised when the face models cannot be downloaded or verified."""


class PhotoError(ValueError):
    """Raised when a photo is not suitable. The message is shown to the user."""


@dataclass(frozen=True)
class GroupFace:
    box: tuple[int, int, int, int]  # x, y, width, height
    embedding: np.ndarray | None  # None when the face is too small to match


def _is_valid_model(path: Path, sha256: str) -> bool:
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sha256


def ensure_model(model: str) -> Path:
    """Return the local model file, downloading and verifying it when needed."""
    path = MODELS_DIR / Path(model).name
    sha256 = MODEL_SHA256[model]
    if _is_valid_model(path, sha256):
        return path

    MODELS_DIR.mkdir(exist_ok=True)
    partial = path.with_name(f"{path.name}.{os.getpid()}.part")
    try:
        with httpx.stream(
            "GET", MODEL_BASE_URL + model, follow_redirects=True, timeout=60
        ) as response:
            response.raise_for_status()
            with partial.open("wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
        if not _is_valid_model(partial, sha256):
            raise ModelError("A downloaded face model failed its safety check. Try again.")
        partial.replace(path)
    except (httpx.HTTPError, OSError) as error:
        raise ModelError(
            "Could not download the face models. Check the internet connection and try again."
        ) from error
    finally:
        partial.unlink(missing_ok=True)
    return path


def _shrink(image: np.ndarray, max_side: int) -> tuple[np.ndarray, float]:
    """Return the image no larger than max_side, and the scale that was used."""
    scale = min(1.0, max_side / max(image.shape[:2]))
    if scale < 1:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return image, scale


def decode_photo(data: bytes, max_side: int = MAX_PHOTO_SIDE) -> np.ndarray:
    """Turn image bytes into a BGR image no larger than max_side."""
    image = None
    if data:
        try:
            image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        except cv2.error:
            pass
    if image is None:
        raise PhotoError("The photo could not be read. Take it again.")
    return _shrink(image, max_side)[0]


def _check_face(face: np.ndarray, aligned: np.ndarray) -> None:
    if face[2] < MIN_FACE_WIDTH:
        raise PhotoError("The face is too small. Move closer to the camera.")

    right_eye, left_eye, nose = face[4:6], face[6:8], face[8:10]
    eye_line = left_eye - right_eye
    nose_position = float(np.dot(nose - right_eye, eye_line) / max(np.dot(eye_line, eye_line), 1.0))
    if not MIN_NOSE_POSITION <= nose_position <= 1 - MIN_NOSE_POSITION:
        raise PhotoError("The face is turned too far. Turn back a little until both eyes are clearly visible.")

    gray = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY)
    if gray.mean() < MIN_BRIGHTNESS:
        raise PhotoError("The photo is too dark. Face a light and try again.")
    if gray.mean() > MAX_BRIGHTNESS:
        raise PhotoError("The photo is too bright. Move away from strong light.")
    if cv2.Laplacian(gray, cv2.CV_64F).var() < MIN_SHARPNESS:
        raise PhotoError("The photo is blurry. Hold still and try again.")


class FaceEngine:
    """Loads the models once. The lock is needed because the detector keeps state."""

    def __init__(self) -> None:
        detector_path = ensure_model(DETECTOR_MODEL)
        recognizer_path = ensure_model(RECOGNIZER_MODEL)
        try:
            self._detector = cv2.FaceDetectorYN.create(
                str(detector_path), "", (320, 320), DETECTION_SCORE
            )
            self._recognizer = cv2.FaceRecognizerSF.create(str(recognizer_path), "")
        except cv2.error as error:
            raise ModelError("The face models could not be loaded.") from error
        self._lock = Lock()

    def _detect(self, image: np.ndarray) -> np.ndarray:
        height, width = image.shape[:2]
        self._detector.setInputSize((width, height))
        _, faces = self._detector.detect(image)
        return np.empty((0, 15), np.float32) if faces is None else faces

    def _embed(self, aligned: np.ndarray) -> np.ndarray:
        embedding = self._recognizer.feature(aligned).flatten().copy()
        return embedding / np.linalg.norm(embedding)

    def embed_single_face(self, data: bytes) -> np.ndarray:
        """Return the embedding of the only face in a photo, or raise PhotoError."""
        image = decode_photo(data)
        with self._lock:
            faces = self._detect(image)
            if len(faces) == 0:
                raise PhotoError("No face was found. Look at the camera in good light.")
            if len(faces) > 1:
                raise PhotoError("More than one face was found. Only one person can be in the photo.")
            aligned = self._recognizer.alignCrop(image, faces[0])
            _check_face(faces[0], aligned)
            return self._embed(aligned)

    def read_group_photo(self, data: bytes) -> tuple[np.ndarray, list[GroupFace]]:
        """Return the photo and every face in it, from left to right."""
        image = decode_photo(data, MAX_GROUP_SIDE)
        small, scale = _shrink(image, MAX_PHOTO_SIDE)
        with self._lock:
            faces = self._detect(image)
            if scale < 1:
                # The detector misses very large faces, so a small copy is checked too.
                large = self._detect(small).copy()
                large[:, :14] /= scale
                faces = np.vstack([faces, large])
                keep = cv2.dnn.NMSBoxes(
                    faces[:, :4].tolist(), faces[:, 14].tolist(), DETECTION_SCORE, 0.3
                )
                faces = faces[np.array(keep, dtype=int).flatten()]
            found = [
                GroupFace(
                    box=tuple(int(value) for value in face[:4]),
                    embedding=(
                        self._embed(self._recognizer.alignCrop(image, face))
                        if face[2] >= MIN_GROUP_FACE_WIDTH else None
                    ),
                )
                for face in sorted(faces, key=lambda item: item[0])
            ]
        return image, found


def similarity(first: np.ndarray, second: np.ndarray) -> float:
    """Cosine similarity of two normalised embeddings: 1 is identical."""
    return float(np.dot(first, second))


def template_score(embedding: np.ndarray, template: list[np.ndarray]) -> float:
    """Average similarity between one face and a student's registered photos."""
    return float(np.mean([similarity(embedding, item) for item in template]))


def rank_students(
    embedding: np.ndarray,
    templates: dict[str, list[np.ndarray]],
) -> list[tuple[str, float]]:
    """Return (student ID, score) pairs, most similar first."""
    scores = [
        (student_id, template_score(embedding, template))
        for student_id, template in templates.items()
    ]
    return sorted(scores, key=lambda item: item[1], reverse=True)


def find_match(
    embedding: np.ndarray,
    templates: dict[str, list[np.ndarray]],
) -> tuple[str | None, float]:
    """Return the matching student ID (or None) and the best score.

    The best student must pass the threshold and clearly beat the runner-up.
    """
    ranked = rank_students(embedding, templates)
    if not ranked:
        return None, 0.0
    best_id, best_score = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else -1.0
    if best_score < MATCH_THRESHOLD or best_score - runner_up < MATCH_MARGIN:
        return None, best_score
    return best_id, best_score


def match_group(
    faces: list[GroupFace],
    templates: dict[str, list[np.ndarray]],
) -> list[tuple[str | None, float]]:
    """Match every face. A student can be matched to only one face in a photo."""
    results = [
        (None, 0.0) if face.embedding is None else find_match(face.embedding, templates)
        for face in faces
    ]
    best: dict[str, float] = {}
    for student_id, score in results:
        if student_id is not None:
            best[student_id] = max(score, best.get(student_id, score))
    used: set[str] = set()
    unique: list[tuple[str | None, float]] = []
    for student_id, score in results:
        if student_id is not None and (score < best[student_id] or student_id in used):
            student_id = None
        if student_id is not None:
            used.add(student_id)
        unique.append((student_id, score))
    return unique

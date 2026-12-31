import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import httpx
import numpy as np

import face_engine
from face_engine import FaceEngine, GroupFace, ModelError, PhotoError, find_match, match_group


def unit(*values):
    vector = np.zeros(face_engine.EMBEDDING_SIZE, dtype=np.float32)
    vector[:len(values)] = values
    return vector / np.linalg.norm(vector)


def photo_bytes(height=480, width=640):
    return cv2.imencode(".png", np.full((height, width, 3), 128, np.uint8))[1].tobytes()


def face_row(width=200, nose_x=150):
    # Box, then right eye, left eye, nose, two mouth corners, and score.
    return np.array(
        [50, 50, width, 240, 100, 120, 200, 120, nose_x, 170, 110, 220, 190, 220, 0.95],
        dtype=np.float32,
    )


class FakeDetector:
    def __init__(self, faces):
        self.faces = faces

    def setInputSize(self, size):
        self.size = size

    def detect(self, _image):
        return 1, self.faces


class FakeRecognizer:
    def __init__(self, aligned):
        self.aligned = aligned

    def alignCrop(self, _image, _face):
        return self.aligned

    def feature(self, _aligned):
        return np.full((1, face_engine.EMBEDDING_SIZE), 2, np.float32)


def textured(low=60, high=180):
    return np.random.default_rng(1).integers(low, high, (112, 112, 3), dtype=np.uint8)


class PhotoCheckTests(unittest.TestCase):
    def embed(self, faces, aligned=None, data=None):
        with patch.object(face_engine, "ensure_model", return_value=Path("unused")), patch.object(
            cv2.FaceDetectorYN, "create", return_value=FakeDetector(faces)
        ), patch.object(
            cv2.FaceRecognizerSF, "create",
            return_value=FakeRecognizer(textured() if aligned is None else aligned),
        ):
            return FaceEngine().embed_single_face(photo_bytes() if data is None else data)

    def test_good_photo_gives_a_normalised_embedding(self):
        embedding = self.embed(np.array([face_row()]))
        self.assertEqual(embedding.shape, (face_engine.EMBEDDING_SIZE,))
        self.assertAlmostEqual(float(np.linalg.norm(embedding)), 1.0, places=5)

    def test_slightly_turned_faces_are_accepted(self):
        for nose_x in (112, 188):
            with self.subTest(nose_x=nose_x):
                self.embed(np.array([face_row(nose_x=nose_x)]))

    def test_unsuitable_photos_are_rejected_with_a_reason(self):
        one = np.array([face_row()])
        smooth = np.full((112, 112, 3), 128, np.uint8)
        cases = [
            ("could not be read", one, None, b"not an image"),
            ("could not be read", one, None, b""),
            ("No face", None, None, None),
            ("More than one face", np.array([face_row(), face_row()]), None, None),
            ("too small", np.array([face_row(width=40)]), None, None),
            ("turned too far", np.array([face_row(nose_x=98)]), None, None),
            ("turned too far", np.array([face_row(nose_x=202)]), None, None),
            ("too dark", one, textured(0, 30), None),
            ("too bright", one, textured(230, 255), None),
            ("blurry", one, smooth, None),
        ]
        for reason, faces, aligned, data in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(PhotoError, reason):
                self.embed(faces, aligned, data)

    def test_large_photos_are_shrunk(self):
        image = face_engine.decode_photo(photo_bytes(1500, 2000))
        self.assertEqual(max(image.shape[:2]), face_engine.MAX_PHOTO_SIDE)


class GroupPhotoTests(unittest.TestCase):
    def read(self, results, size):
        """results holds the detector output for each detection pass."""
        detector = FakeDetector(None)
        passes = iter(results)
        detector.detect = lambda _image: (1, next(passes))
        with patch.object(face_engine, "ensure_model", return_value=Path("unused")), patch.object(
            cv2.FaceDetectorYN, "create", return_value=detector
        ), patch.object(cv2.FaceRecognizerSF, "create", return_value=FakeRecognizer(textured())):
            return FaceEngine().read_group_photo(photo_bytes(*size))[1]

    def test_faces_are_sorted_and_small_ones_are_not_embedded(self):
        left, right = face_row(width=100), face_row(width=20)
        right[0] = 400
        faces = self.read([np.array([right, left])], (480, 640))
        self.assertEqual([face.box[0] for face in faces], [50, 400])
        self.assertEqual([face.embedding is None for face in faces], [False, True])

    def test_large_photo_uses_a_small_copy_without_counting_faces_twice(self):
        small_copy = face_row(width=200)
        same_face = small_copy.copy()
        same_face[:14] *= 2
        size = (960, 1280)
        self.assertEqual(self.read([None, np.array([small_copy])], size)[0].box, (100, 100, 400, 480))
        self.assertEqual(len(self.read([np.array([same_face]), np.array([small_copy])], size)), 1)

    def test_photo_without_faces_is_empty(self):
        self.assertEqual(self.read([None, None], (960, 1280)), [])


class MatchTests(unittest.TestCase):
    def test_a_student_is_matched_to_only_their_best_face(self):
        templates = {"a": [unit(1)] * 3, "b": [unit(0, 1)] * 3}
        vectors = [unit(1, 0.3), unit(1), unit(1), unit(0, 1), None]
        faces = [GroupFace((0, 0, 1, 1), vector) for vector in vectors]
        self.assertEqual(
            [student_id for student_id, _ in match_group(faces, templates)],
            [None, "a", None, "b", None],
        )

    def test_matches_the_right_student(self):
        templates = {"a": [unit(1, 0)] * 3, "b": [unit(0, 1)] * 3}
        self.assertEqual(find_match(unit(1, 0.1), templates)[0], "a")

    def test_stranger_and_empty_register_do_not_match(self):
        self.assertIsNone(find_match(unit(0, 0, 1), {"a": [unit(1, 0)] * 3})[0])
        self.assertEqual(find_match(unit(1), {}), (None, 0.0))

    def test_two_equally_likely_students_do_not_match(self):
        templates = {"a": [unit(1, 0.01)] * 3, "b": [unit(1, -0.01)] * 3}
        student_id, score = find_match(unit(1), templates)
        self.assertIsNone(student_id)
        self.assertGreater(score, 0.99)

    def test_one_lucky_photo_is_not_enough(self):
        template = [unit(1), unit(0, 1), unit(0, 0, 1)]
        self.assertIsNone(find_match(unit(1), {"a": template})[0])


class ModelDownloadTests(unittest.TestCase):
    def download(self, content, status=200):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def raise_for_status(self):
                if status != 200:
                    raise httpx.HTTPError("unavailable")

            def iter_bytes(self):
                yield content

        return patch.object(face_engine.httpx, "stream", return_value=Response())

    def test_download_is_verified_and_reused(self):
        good = b"model"
        sha256 = face_engine.hashlib.sha256(good).hexdigest()
        with tempfile.TemporaryDirectory() as folder, patch.object(
            face_engine, "MODELS_DIR", Path(folder)
        ), patch.dict(face_engine.MODEL_SHA256, {face_engine.DETECTOR_MODEL: sha256}):
            for content, status in ((b"tampered", 200), (good, 503)):
                with self.download(content, status), self.assertRaises(ModelError):
                    face_engine.ensure_model(face_engine.DETECTOR_MODEL)
                self.assertEqual(list(Path(folder).iterdir()), [])
            with self.download(good) as stream:
                face_engine.ensure_model(face_engine.DETECTOR_MODEL)
                path = face_engine.ensure_model(face_engine.DETECTOR_MODEL)
                self.assertEqual(path.read_bytes(), good)
                stream.assert_called_once()


if __name__ == "__main__":
    unittest.main()
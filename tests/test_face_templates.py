import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from cryptography.fernet import Fernet

from database import face_templates
from database.face_templates import (
    FaceKeyError,
    decrypt_template,
    encrypt_template,
    get_cipher,
    load_templates,
    save_template,
)
from database.voice_templates import load_voices, save_voice
from face_engine import EMBEDDING_SIZE
from scripts.create_face_key import add_key
from tests.test_database_queries import QueryClient
from voice_engine import VOICE_EMBEDDING_SIZE


def embeddings(count=3):
    return list(np.random.default_rng(1).random((count, EMBEDDING_SIZE), dtype=np.float32))


class FaceTemplateTests(unittest.TestCase):
    def setUp(self):
        self.cipher = Fernet(Fernet.generate_key())
        self.client = QueryClient()
        self.client.rows["face_templates"] = []

    def test_saved_template_is_encrypted_and_loads_back(self):
        original = embeddings()
        save_template(self.client, self.cipher, "s1", original, "Student", "admin")
        row = self.client.rows["face_templates"][0]
        self.assertNotIn("embeddings", row["encrypted_template"])
        loaded = load_templates(self.client, self.cipher)
        self.assertEqual(list(loaded), ["s1"])
        np.testing.assert_allclose(loaded["s1"], original, atol=1e-5)

    def test_registering_again_replaces_the_old_template(self):
        save_template(self.client, self.cipher, "s1", embeddings(3), "Student", "admin")
        save_template(self.client, self.cipher, "s1", embeddings(2), "Parent or guardian", "admin")
        rows = self.client.rows["face_templates"]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["photo_count"], rows[0]["consent_given_by"]), (2, "Parent or guardian"))

    def test_templates_from_another_model_are_ignored(self):
        save_template(self.client, self.cipher, "s1", embeddings(), "Student", "admin")
        self.client.rows["face_templates"][0]["model_name"] = "old-model"
        self.assertEqual(load_templates(self.client, self.cipher), {})

    def test_wrong_key_altered_data_and_swapped_students_are_rejected(self):
        encrypted = encrypt_template(self.cipher, "s1", embeddings())
        with self.assertRaises(FaceKeyError):
            decrypt_template(Fernet(Fernet.generate_key()), "s1", encrypted)
        with self.assertRaises(FaceKeyError):
            decrypt_template(self.cipher, "s1", encrypted[:-8] + "AAAAAAA=")
        with self.assertRaises(FaceKeyError):
            decrypt_template(self.cipher, "s2", encrypted)

    def test_voices_are_encrypted_and_cannot_be_swapped_with_faces(self):
        self.client.rows["voice_templates"] = []
        voice = [np.ones(VOICE_EMBEDDING_SIZE, dtype=np.float32)] * 3
        save_voice(self.client, self.cipher, "s1", voice, "Student", "admin")
        save_voice(self.client, self.cipher, "s1", voice[:2], "Student", "admin")
        row, = self.client.rows["voice_templates"]
        self.assertEqual(row["recording_count"], 2)
        np.testing.assert_allclose(load_voices(self.client, self.cipher)["s1"], voice[:2])
        row["encrypted_template"] = encrypt_template(self.cipher, "s1", embeddings())
        with self.assertRaises(FaceKeyError):
            load_voices(self.client, self.cipher)

    def test_missing_or_invalid_key_is_reported(self):
        with patch.object(face_templates, "read_secret", return_value=""):
            for value, message in (("", "missing"), ("not-a-key", "not valid")):
                with self.subTest(value=value), patch.dict(
                    os.environ, {"FACE_ENCRYPTION_KEY": value}
                ), self.assertRaisesRegex(FaceKeyError, message):
                    get_cipher()


class CreateKeyTests(unittest.TestCase):
    def test_key_is_added_once_and_other_secrets_are_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "secrets.toml"
            path.write_text('[supabase]\nurl = "x"', encoding="utf-8")
            add_key(path)
            first = tomllib.loads(path.read_text(encoding="utf-8"))
            Fernet(first["face"]["encryption_key"])
            self.assertEqual(first["supabase"], {"url": "x"})
            self.assertIn("already exists", add_key(path))
            self.assertEqual(tomllib.loads(path.read_text(encoding="utf-8")), first)


if __name__ == "__main__":
    unittest.main()

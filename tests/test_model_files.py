import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import model_files
from model_files import ModelError, ensure_file


URL = "https://example.com/models/voice.onnx"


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

        return patch.object(model_files.httpx, "stream", return_value=Response())

    def test_download_is_verified_and_reused(self):
        good = b"model"
        sha256 = model_files.hashlib.sha256(good).hexdigest()
        with tempfile.TemporaryDirectory() as folder, patch.object(
            model_files, "MODELS_DIR", Path(folder)
        ):
            for content, status in ((b"tampered", 200), (good, 503)):
                with self.download(content, status), self.assertRaises(ModelError):
                    ensure_file(URL, sha256)
                self.assertEqual(list(Path(folder).iterdir()), [])
            with self.download(good) as stream:
                ensure_file(URL, sha256)
                path = ensure_file(URL, sha256)
                self.assertEqual(path.read_bytes(), good)
                stream.assert_called_once()


if __name__ == "__main__":
    unittest.main()

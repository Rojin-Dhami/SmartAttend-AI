"""Download AI model files once, and verify them before use."""

import hashlib
import os
from pathlib import Path

import httpx


MODELS_DIR = Path(__file__).resolve().parent / "models"


class ModelError(RuntimeError):
    """Raised when an AI model cannot be downloaded, verified, or loaded."""


def _is_valid(path: Path, sha256: str) -> bool:
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sha256


def ensure_file(url: str, sha256: str) -> Path:
    """Return the local model file, downloading and verifying it when needed."""
    path = MODELS_DIR / url.rsplit("/", 1)[-1]
    if _is_valid(path, sha256):
        return path

    MODELS_DIR.mkdir(exist_ok=True)
    partial = path.with_name(f"{path.name}.{os.getpid()}.part")
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=60) as response:
            response.raise_for_status()
            with partial.open("wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
        if not _is_valid(partial, sha256):
            raise ModelError("A downloaded AI model failed its safety check. Try again.")
        partial.replace(path)
    except (httpx.HTTPError, OSError) as error:
        raise ModelError(
            "Could not download the AI models. Check the internet connection and try again."
        ) from error
    finally:
        partial.unlink(missing_ok=True)
    return path

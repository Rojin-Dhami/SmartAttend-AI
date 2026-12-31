"""Encrypt, save, and load face templates."""

import json
import os
from datetime import datetime, timezone
from typing import Any

import numpy as np
from cryptography.fernet import Fernet, InvalidToken
from supabase import Client

from database.queries import create_record, list_records, update_record
from database.supabase_client import read_secret
from face_engine import EMBEDDING_SIZE, MODEL_NAME


CONSENT_OPTIONS = ["Student", "Parent or guardian"]


class FaceKeyError(RuntimeError):
    """Raised when the encryption key is missing, invalid, or the wrong one."""


def get_cipher() -> Fernet:
    key = os.getenv("FACE_ENCRYPTION_KEY", "").strip() or read_secret("face", "encryption_key")
    if not key:
        raise FaceKeyError(
            "The face encryption key is missing. Run scripts/create_face_key.py, "
            "then restart the app."
        )
    try:
        return Fernet(key)
    except ValueError as error:
        raise FaceKeyError("The face encryption key is not valid.") from error


def encrypt_template(cipher: Fernet, student_id: str, embeddings: list[np.ndarray]) -> str:
    """Encrypt embeddings with the student ID, so a copied row cannot pass as another."""
    content = {
        "student_id": student_id,
        "embeddings": [[round(float(value), 6) for value in item] for item in embeddings],
    }
    return cipher.encrypt(json.dumps(content).encode()).decode()


def decrypt_template(
    cipher: Fernet, student_id: str, encrypted: str, size: int = EMBEDDING_SIZE
) -> list[np.ndarray]:
    try:
        content = json.loads(cipher.decrypt(encrypted.encode()))
    except InvalidToken as error:
        raise FaceKeyError(
            "Saved face or voice data could not be decrypted. The encryption key has changed "
            "or the data was altered."
        ) from error
    embeddings = [np.array(item, dtype=np.float32) for item in content["embeddings"]]
    if content["student_id"] != student_id or any(
        item.shape != (size,) for item in embeddings
    ):
        raise FaceKeyError("Saved face or voice data does not belong to this student.")
    return embeddings


def store_template(client: Client, table: str, values: dict[str, Any]) -> None:
    """Create the student's template, or replace the one they already have."""
    existing = list_records(client, table, {"student_id": values["student_id"]})
    if existing:
        update_record(client, table, existing[0]["id"], values)
    else:
        create_record(client, table, values)


def save_template(
    client: Client,
    cipher: Fernet,
    student_id: str,
    embeddings: list[np.ndarray],
    consent_given_by: str,
    admin_id: str,
) -> None:
    store_template(client, "face_templates", {
        "student_id": student_id,
        "encrypted_template": encrypt_template(cipher, student_id, embeddings),
        "model_name": MODEL_NAME,
        "photo_count": len(embeddings),
        "consent_given_by": consent_given_by,
        "consent_at": datetime.now(timezone.utc).isoformat(),
        "registered_by": admin_id,
    })


def decrypt_rows(
    cipher: Fernet, rows: list[dict[str, Any]] | None, size: int = EMBEDDING_SIZE
) -> dict[str, list[np.ndarray]]:
    return {
        row["student_id"]: decrypt_template(
            cipher, row["student_id"], row["encrypted_template"], size
        )
        for row in rows or []
    }


def load_subject_templates(
    client: Client, cipher: Fernet, subject_id: str
) -> dict[str, list[np.ndarray]]:
    """Faces of one subject's class. The database checks who is asking."""
    result = client.rpc(
        "attendance_face_templates",
        {"target_subject_id": subject_id, "target_model": MODEL_NAME},
    ).execute()
    return decrypt_rows(cipher, result.data)


def load_templates(client: Client, cipher: Fernet) -> dict[str, list[np.ndarray]]:
    """Return every student's embeddings, for the current model only. Admins only."""
    result = (
        client.table("face_templates")
        .select("student_id, encrypted_template")
        .eq("model_name", MODEL_NAME)
        .execute()
    )
    return decrypt_rows(cipher, result.data)

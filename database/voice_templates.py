"""Encrypt, save, and load voice templates. Shares the encryption key with faces."""

from datetime import datetime, timezone

import numpy as np
from cryptography.fernet import Fernet
from supabase import Client

from database.face_templates import decrypt_rows, encrypt_template, store_template
from voice_engine import VOICE_EMBEDDING_SIZE, VOICE_MODEL_NAME


def save_voice(
    client: Client,
    cipher: Fernet,
    student_id: str,
    embeddings: list[np.ndarray],
    consent_given_by: str,
    admin_id: str,
) -> None:
    store_template(client, "voice_templates", {
        "student_id": student_id,
        "encrypted_template": encrypt_template(cipher, student_id, embeddings),
        "model_name": VOICE_MODEL_NAME,
        "recording_count": len(embeddings),
        "consent_given_by": consent_given_by,
        "consent_at": datetime.now(timezone.utc).isoformat(),
        "registered_by": admin_id,
    })


def load_voices(client: Client, cipher: Fernet) -> dict[str, list[np.ndarray]]:
    """Return every student's voice, for the current model only. Admins only."""
    result = (
        client.table("voice_templates")
        .select("student_id, encrypted_template")
        .eq("model_name", VOICE_MODEL_NAME)
        .execute()
    )
    return decrypt_rows(cipher, result.data, VOICE_EMBEDDING_SIZE)


def load_subject_voices(
    client: Client, cipher: Fernet, subject_id: str
) -> dict[str, list[np.ndarray]]:
    """Voices of one subject's class. The database checks who is asking."""
    result = client.rpc(
        "attendance_voice_templates",
        {"target_subject_id": subject_id, "target_model": VOICE_MODEL_NAME},
    ).execute()
    return decrypt_rows(cipher, result.data, VOICE_EMBEDDING_SIZE)

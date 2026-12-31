"""Admin page for registering student voices and testing matches."""

from typing import Any

import numpy as np
import streamlit as st
from cryptography.fernet import Fernet
from supabase import Client

from auth import AuthenticatedUser
from database.face_templates import CONSENT_OPTIONS, FaceKeyError, get_cipher
from database.voice_templates import load_voices, save_voice
from face_engine import rank_students, template_score
from face_ui import _load_saved, _new_capture, _render_saved
from management_ui import _class_labels, _load_records, _run_write, _show_notice
from model_files import ModelError
from ui import heading
from voice_engine import (
    MIN_ENROLL_SECONDS,
    RECORDINGS_PER_STUDENT,
    VOICE_MODEL_NAME,
    VOICE_THRESHOLD,
    RecordingError,
    VoiceEngine,
)


SENTENCES = [
    "Present, my name is ... and I am in class ...",
    "Good morning teacher, I am ready for today's lesson.",
    "I come to school every day to learn with my friends.",
]


# The engine holds only the AI models, never user data, so sharing it is safe.
@st.cache_resource(show_spinner="Preparing the voice models. The first time downloads about 29 MB.")
def load_voice_engine() -> VoiceEngine:
    return VoiceEngine()


def _render_recording_step(engine: VoiceEngine, capture: dict[str, Any]) -> None:
    embeddings = capture["embeddings"]
    number = len(embeddings)
    st.markdown(f'Say: **"{SENTENCES[number]}"**')
    st.caption("Any sentence of about 4 seconds works, in any language.")
    audio = st.audio_input(
        f"Recording {number + 1} of {RECORDINGS_PER_STUDENT}",
        key=f"voice_audio_{capture['round']}_{number}",
    )
    if audio is None:
        return
    try:
        embedding = engine.embed_recording(audio.getvalue(), MIN_ENROLL_SECONDS)
    except RecordingError as error:
        st.error(str(error))
        return
    if embeddings and template_score(embedding, embeddings) < VOICE_THRESHOLD:
        st.error(
            "This does not sound like the same person as the earlier recordings. "
            "Record it again, or start again."
        )
        return
    embeddings.append(embedding)
    st.rerun()


def _render_save_step(
    client: Client,
    cipher: Fernet,
    current_user: AuthenticatedUser,
    student: dict[str, Any],
    names: dict[str, str],
    capture: dict[str, Any],
    consent_given_by: str,
) -> None:
    saved = _load_saved(client, cipher, load_voices)
    if saved is None:
        return
    others = {key: value for key, value in saved.items() if key != student["id"]}
    ranked = rank_students(np.mean(capture["embeddings"], axis=0), others)
    confirmed = True
    if ranked and ranked[0][1] >= VOICE_THRESHOLD:
        other = names.get(ranked[0][0], "another student")
        st.warning(f"This voice sounds like {other}, who is already registered.")
        confirmed = st.checkbox(
            "I checked: these are two different people.",
            key=f"voice_different_{capture['round']}",
        )

    st.success(f"{RECORDINGS_PER_STUDENT} good recordings made.")
    if not st.button("Save voice", type="primary", key="voice_save", disabled=not confirmed):
        return

    def save() -> None:
        save_voice(
            client, cipher, student["id"], capture["embeddings"],
            consent_given_by, current_user.user_id,
        )
        _new_capture(student["id"], "voice")

    _run_write("save the voice", f"Registered {student['full_name']}'s voice.", save)


def _render_registration(
    client: Client,
    cipher: Fernet,
    engine: VoiceEngine,
    current_user: AuthenticatedUser,
    students: list[dict[str, Any]],
    names: dict[str, str],
    registered: dict[str, dict[str, Any]],
) -> None:
    student_id = st.selectbox(
        "Student", list(names), format_func=lambda value: names[value], key="voice_student"
    )
    student = next(row for row in students if row["id"] == student_id)
    capture = st.session_state.get("voice_capture")
    if not capture or capture["student_id"] != student_id:
        capture = _new_capture(student_id, "voice")
    if student_id in registered:
        st.info("This student already has a registered voice. Saving again replaces it.")

    consent_given_by = st.selectbox(
        "Consent given by", CONSENT_OPTIONS, key=f"voice_consent_by_{capture['round']}"
    )
    consented = st.checkbox(
        "They agreed to voice registration for attendance. For anyone under 18, "
        "a parent or guardian agreed.",
        key=f"voice_consent_{capture['round']}",
    )
    st.caption("Audio is never saved. Only encrypted numbers describing the voice are stored.")
    if not consented:
        st.info("Record consent to turn on the microphone. Face consent does not cover voice.")
        return

    if len(capture["embeddings"]) < RECORDINGS_PER_STUDENT:
        _render_recording_step(engine, capture)
    else:
        _render_save_step(
            client, cipher, current_user, student, names, capture, consent_given_by
        )
    if capture["embeddings"] and st.button("Start again", key="voice_restart"):
        _new_capture(student_id, "voice")
        st.rerun()


def _render_test_match(
    client: Client, cipher: Fernet, engine: VoiceEngine, names: dict[str, str]
) -> None:
    st.caption("Checks one voice against every registered student. Nothing is saved.")
    audio = st.audio_input("Say a full sentence", key="voice_test_audio")
    if audio is None:
        return
    try:
        embedding = engine.embed_recording(audio.getvalue())
    except RecordingError as error:
        st.error(str(error))
        return
    saved = _load_saved(client, cipher, load_voices)
    if saved is None:
        return
    if not saved:
        st.info("No voices are registered yet.")
        return
    student_id, score = rank_students(embedding, saved)[0]
    if score >= VOICE_THRESHOLD:
        st.success(f"Matched {names.get(student_id, 'an unknown student')}. Similarity: {score:.2f}.")
    else:
        st.warning(f"No confident match. Best similarity: {score:.2f}.")
    st.caption(f"A match needs at least {VOICE_THRESHOLD:.2f}.")


def voice_registration_page(client: Client, current_user: AuthenticatedUser) -> None:
    heading("Voice Registration", "Register student voices so they can answer a roll call.")
    if current_user.role != "Admin":
        st.error("Only an Admin can register voices.")
        return
    _show_notice()
    students = _load_records(client, "students")
    classes = _load_records(client, "classes")
    voices = _load_records(client, "voice_templates")
    if students is None or classes is None or voices is None:
        return
    if not students:
        st.info("Add a student on the Students page first.")
        return

    names = {row["id"]: f'{row["full_name"]} · {row["student_number"]}' for row in students}
    registered = {row["student_id"]: row for row in voices}
    view = st.radio(
        "View", ["Register", "Test match", "Registered voices"],
        horizontal=True, key="voice_view", label_visibility="collapsed",
    )
    if view == "Registered voices":
        _render_saved(
            client, students, names, _class_labels(classes), registered,
            "voice", VOICE_MODEL_NAME,
        )
        return
    try:
        cipher = get_cipher()
        engine = load_voice_engine()
    except (FaceKeyError, ModelError) as error:
        st.error(str(error))
        return
    if view == "Register":
        _render_registration(client, cipher, engine, current_user, students, names, registered)
    else:
        _render_test_match(client, cipher, engine, names)

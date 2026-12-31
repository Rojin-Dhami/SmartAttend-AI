"""Admin page for registering student faces and testing matches."""

from typing import Any, Callable

import cv2
import httpx
import numpy as np
import streamlit as st
from cryptography.fernet import Fernet
from postgrest.exceptions import APIError
from supabase import Client

from auth import AuthenticatedUser
from database.face_templates import (
    CONSENT_OPTIONS,
    FaceKeyError,
    get_cipher,
    load_templates,
    save_template,
)
from database.queries import delete_record
from face_engine import (
    MATCH_THRESHOLD,
    MODEL_NAME,
    PHOTOS_PER_STUDENT,
    SAME_PERSON_THRESHOLD,
    FaceEngine,
    GroupFace,
    ModelError,
    PhotoError,
    match_group,
    rank_students,
    template_score,
)
from management_ui import (
    _class_labels,
    _display_table,
    _error_text,
    _load_records,
    _run_write,
    _show_notice,
)
from ui import heading


PHOTO_PROMPTS = [
    "Look straight at the camera",
    "Turn your head a little to the left, with both eyes still visible",
    "Turn your head a little to the right, with both eyes still visible",
]


# The engine holds only the AI models, never user data, so sharing it is safe.
@st.cache_resource(show_spinner="Preparing the face models. The first time downloads about 37 MB.")
def load_engine() -> FaceEngine:
    return FaceEngine()


def _new_capture(student_id: str, kind: str = "face") -> dict[str, Any]:
    """Start again with nothing captured. A new round gives the widgets fresh keys."""
    previous = st.session_state.get(f"{kind}_capture", {})
    capture = {
        "student_id": student_id,
        "round": previous.get("round", 0) + 1,
        "embeddings": [],
    }
    st.session_state[f"{kind}_capture"] = capture
    return capture


def _load_saved(
    client: Client,
    cipher: Fernet,
    load: Callable[[Client, Fernet], dict[str, list[np.ndarray]]] = load_templates,
) -> dict[str, list[np.ndarray]] | None:
    try:
        return load(client, cipher)
    except FaceKeyError as error:
        st.error(str(error))
    except (APIError, httpx.HTTPError) as error:
        st.error(_error_text(error, "load registered data"))
    return None


def _render_photo_step(engine: FaceEngine, capture: dict[str, Any]) -> None:
    embeddings = capture["embeddings"]
    number = len(embeddings)
    photo = st.camera_input(
        f"Photo {number + 1} of {PHOTOS_PER_STUDENT}: {PHOTO_PROMPTS[number]}",
        key=f"face_photo_{capture['round']}_{number}",
    )
    if photo is None:
        return
    try:
        embedding = engine.embed_single_face(photo.getvalue())
    except PhotoError as error:
        st.error(f"{error} Clear the photo to try again.")
        return
    if embeddings and template_score(embedding, embeddings) < SAME_PERSON_THRESHOLD:
        st.error(
            "This does not look like the same person as the earlier photos. "
            "Clear the photo to try again, or start again."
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
    saved = _load_saved(client, cipher)
    if saved is None:
        return
    others = {key: value for key, value in saved.items() if key != student["id"]}
    ranked = rank_students(np.mean(capture["embeddings"], axis=0), others)
    looks_like_other = bool(ranked) and ranked[0][1] >= MATCH_THRESHOLD
    confirmed = True
    if looks_like_other:
        other = names.get(ranked[0][0], "another student")
        st.warning(f"This face looks like {other}, who is already registered.")
        confirmed = st.checkbox(
            "I checked: these are two different people.",
            key=f"face_different_{capture['round']}",
        )

    st.success(f"{PHOTOS_PER_STUDENT} good photos taken.")
    if not st.button("Save face", type="primary", key="face_save", disabled=not confirmed):
        return

    def save() -> None:
        save_template(
            client, cipher, student["id"], capture["embeddings"],
            consent_given_by, current_user.user_id,
        )
        _new_capture(student["id"])

    _run_write("save the face", f"Registered {student['full_name']}'s face.", save)


def _render_registration(
    client: Client,
    cipher: Fernet,
    engine: FaceEngine,
    current_user: AuthenticatedUser,
    students: list[dict[str, Any]],
    names: dict[str, str],
    registered: dict[str, dict[str, Any]],
) -> None:
    student_id = st.selectbox(
        "Student", list(names), format_func=lambda value: names[value], key="face_student"
    )
    student = next(row for row in students if row["id"] == student_id)
    capture = st.session_state.get("face_capture")
    if not capture or capture["student_id"] != student_id:
        capture = _new_capture(student_id)
    if student_id in registered:
        st.info("This student already has a registered face. Saving again replaces it.")

    consent_given_by = st.selectbox(
        "Consent given by", CONSENT_OPTIONS, key=f"face_consent_by_{capture['round']}"
    )
    consented = st.checkbox(
        "They agreed to face registration for attendance. For anyone under 18, "
        "a parent or guardian agreed.",
        key=f"face_consent_{capture['round']}",
    )
    st.caption("Photos are never saved. Only encrypted numbers describing the face are stored.")
    if not consented:
        st.info("Record consent to turn on the camera.")
        return

    if len(capture["embeddings"]) < PHOTOS_PER_STUDENT:
        _render_photo_step(engine, capture)
    else:
        _render_save_step(
            client, cipher, current_user, student, names, capture, consent_given_by
        )
    if capture["embeddings"] and st.button("Start again", key="face_restart"):
        _new_capture(student_id)
        st.rerun()


def _draw_faces(
    image: np.ndarray,
    faces: list[GroupFace],
    matches: list[tuple[str | None, float]],
) -> np.ndarray:
    """Number each face: green when recognised, orange when not (colours are BGR)."""
    drawn = image.copy()
    line = max(2, round(max(image.shape[:2]) / 500))
    for number, (face, (student_id, _)) in enumerate(zip(faces, matches), start=1):
        x, y, width, height = face.box
        colour = (0, 140, 255) if student_id is None else (80, 160, 0)
        cv2.rectangle(drawn, (x, y), (x + width, y + height), colour, line)
        cv2.putText(
            drawn, str(number), (x, max(y - 2 * line, 12 * line)),
            cv2.FONT_HERSHEY_SIMPLEX, line * 0.45, colour, line,
        )
    return drawn


def _test_photo() -> bytes | None:
    source = st.radio(
        "Photo source", ["Camera", "Upload a photo"], horizontal=True, key="face_test_source"
    )
    if source == "Camera":
        photo = st.camera_input(
            "Take a photo of one person or a group", key="face_test_photo", resolution="1080p"
        )
    else:
        photo = st.file_uploader(
            "Choose a photo of one person or a group",
            type=["jpg", "jpeg", "png"], key="face_test_upload",
        )
    return None if photo is None else photo.getvalue()


def _render_test_match(
    client: Client,
    cipher: Fernet,
    engine: FaceEngine,
    names: dict[str, str],
) -> None:
    st.caption("Checks every face in a photo against the registered students. Nothing is saved.")
    data = _test_photo()
    if data is None:
        return
    try:
        image, faces = engine.read_group_photo(data)
    except PhotoError as error:
        st.error(str(error))
        return
    if not faces:
        st.warning("No faces were found. Try better light or move closer.")
        return
    saved = _load_saved(client, cipher)
    if saved is None:
        return
    if not saved:
        st.info("No faces are registered yet.")
        return

    matches = match_group(faces, saved)
    recognised = sum(student_id is not None for student_id, _ in matches)
    show = st.success if recognised else st.warning
    show(f"Recognised {recognised} of {len(faces)} faces.")
    st.image(_draw_faces(image, faces, matches), channels="BGR", width="stretch")
    rows = []
    for number, (face, (student_id, score)) in enumerate(zip(faces, matches), start=1):
        if face.embedding is None:
            result = "Too small to check"
        elif student_id is None:
            result = "Not recognised"
        else:
            result = names.get(student_id, "Unknown student")
        rows.append({
            "face": number,
            "result": result,
            "score": "" if face.embedding is None else f"{score:.2f}",
        })
    _display_table(rows, {"face": "Face", "result": "Result", "score": "Similarity"})
    st.caption(
        f"A match needs at least {MATCH_THRESHOLD:.2f} and a clear lead over other students. "
        "Faces that are not registered, blurry, or turned away are not recognised."
    )


def _status(record: dict[str, Any] | None, model_name: str) -> str:
    if record is None:
        return "Not registered"
    return "Registered" if record["model_name"] == model_name else "Register again"


def _render_saved(
    client: Client,
    students: list[dict[str, Any]],
    names: dict[str, str],
    class_labels: dict[str, str],
    registered: dict[str, dict[str, Any]],
    kind: str,
    model_name: str,
) -> None:
    """List who is registered and allow deletion. kind is "face" or "voice"."""
    rows = [registered.get(row["id"]) for row in students]
    _display_table(
        students,
        {
            "student_number": "Student number",
            "full_name": "Full name",
            "class_id": "Class",
            "registered": kind.capitalize(),
            "consent": "Consent given by",
            "date": "Date",
        },
        {
            "class_id": [class_labels.get(row.get("class_id"), "Unassigned") for row in students],
            "registered": [_status(row, model_name) for row in rows],
            "consent": [row["consent_given_by"] if row else "" for row in rows],
            "date": [str(row["consent_at"])[:10] if row else "" for row in rows],
        },
    )
    if not registered:
        return
    with st.expander(f"Delete a registered {kind}"):
        student_id = st.selectbox(
            f"{kind.capitalize()} to delete",
            list(registered),
            format_func=lambda value: names.get(value, value),
            key=f"{kind}_delete_student",
        )
        name = names.get(student_id, "this student")
        with st.form(f"delete_{kind}"):
            confirm = st.checkbox(
                f"Delete the {kind} data for {name} permanently.",
                key=f"{kind}_delete_{student_id}",
            )
            submitted = st.form_submit_button(f"Delete {kind}")
        if submitted:
            if not confirm:
                st.error("Confirm the deletion before continuing.")
            else:
                _run_write(
                    f"delete the {kind} data",
                    f"Deleted the {kind} data for {name}.",
                    lambda: delete_record(
                        client, f"{kind}_templates", registered[student_id]["id"]
                    ),
                )


def face_registration_page(client: Client, current_user: AuthenticatedUser) -> None:
    heading("Face Registration", "Register student faces so they can be recognised for attendance.")
    if current_user.role != "Admin":
        st.error("Only an Admin can register faces.")
        return
    _show_notice()
    students = _load_records(client, "students")
    classes = _load_records(client, "classes")
    faces = _load_records(client, "face_templates")
    if students is None or classes is None or faces is None:
        return
    if not students:
        st.info("Add a student on the Students page first.")
        return

    names = {row["id"]: f'{row["full_name"]} · {row["student_number"]}' for row in students}
    registered = {row["student_id"]: row for row in faces}
    # A radio is used because tabs would turn on both cameras at once.
    view = st.radio(
        "View", ["Register", "Test match", "Registered faces"],
        horizontal=True, key="face_view", label_visibility="collapsed",
    )
    if view == "Registered faces":
        _render_saved(
            client, students, names, _class_labels(classes), registered, "face", MODEL_NAME
        )
        return
    try:
        cipher = get_cipher()
        engine = load_engine()
    except (FaceKeyError, ModelError) as error:
        st.error(str(error))
        return
    if view == "Register":
        _render_registration(client, cipher, engine, current_user, students, names, registered)
    else:
        _render_test_match(client, cipher, engine, names)

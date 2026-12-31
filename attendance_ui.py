"""Face and Voice Attendance: suggest who is present, let the teacher check, then save.

Both pages share one unsaved list, so a teacher can start with photos and finish by voice.
"""

from datetime import date
from typing import Any

import httpx
import numpy as np
import streamlit as st
from postgrest.exceptions import APIError
from supabase import Client

from auth import AuthenticatedUser
from database.attendance import (
    STATUSES,
    find_session,
    get_school_today,
    list_session_records,
    save_attendance,
)
from database.face_templates import FaceKeyError, get_cipher, load_subject_templates
from database.voice_templates import load_subject_voices
from face_engine import FaceEngine, ModelError, PhotoError, match_group
from face_ui import _draw_faces, load_engine
from management_ui import _error_text, _load_records, _show_notice
from ui import heading, metrics
from voice_engine import RecordingError, check_voice
from voice_ui import load_voice_engine


PHOTOS, VOICE, BY_HAND = "Class photos", "Voice roll call", "By hand"

SAVE_ERRORS = {
    "42501": "You can only save today's attendance, for subjects or classes you teach.",
    "SA409": "Someone else just saved this attendance. Reload the page to see their version.",
    "SA422": "The class list has changed. Check the updated list and save again.",
}


def _student_name(student: dict[str, Any] | None) -> str:
    if student is None:
        return "Student no longer in this class"
    roll = f' · Roll {student["roll_number"]}' if student.get("roll_number") else ""
    return f'{student["full_name"]} · {student["student_number"]}{roll}'


def _roll_order(student: dict[str, Any]) -> tuple[int, str, str]:
    roll = student.get("roll_number") or ""
    return (int(roll) if roll.isdecimal() else 10**6, roll, student["full_name"])


def _subjects_to_take(
    client: Client,
    current_user: AuthenticatedUser,
    classes: list[dict[str, Any]],
    subjects: list[dict[str, Any]],
) -> list[dict[str, Any]] | None:
    """Admins take any subject; teachers their own subjects and the classes they lead."""
    if current_user.role == "Admin":
        return subjects
    own = _load_records(client, "teachers", {"profile_id": current_user.user_id})
    if own is None:
        return None
    teacher_ids = {row["id"] for row in own}
    led_classes = {row["id"] for row in classes if row.get("class_teacher_id") in teacher_ids}
    return [
        row for row in subjects
        if row.get("teacher_id") in teacher_ids or row["class_id"] in led_classes
    ]


def _new_draft(
    key: tuple[str, date], version: int, saved: dict[str, str]
) -> dict[str, Any]:
    """Unsaved choices for one session. A new round gives every widget a fresh key."""
    previous = st.session_state.get("attendance_draft", {})
    draft = {
        "key": key,
        "version": version,
        "round": previous.get("round", 0) + 1,
        "statuses": dict(saved),
        "suggested": {},  # Student ID to "Face" or "Voice".
        "photos": {},
        "voice_ids": None,  # Students with a registered voice, once loaded.
        "skipped": set(),
        "answer": None,  # The last recording checked, and its result.
        "message": None,
    }
    st.session_state["attendance_draft"] = draft
    return draft


def _status_key(draft: dict[str, Any], student_id: str) -> str:
    return f"attendance_{draft['round']}_{student_id}"


def _set_status(draft: dict[str, Any], student_id: str, status: str | None) -> None:
    """Only call this before the student's status buttons are drawn."""
    draft["statuses"][student_id] = status
    st.session_state[_status_key(draft, student_id)] = status


def _check_photo(
    engine: FaceEngine,
    data: bytes,
    templates: dict[str, list[np.ndarray]],
    names: dict[str, str],
) -> dict[str, Any]:
    image, faces = engine.read_group_photo(data)
    matches = match_group(faces, templates)
    return {
        "image": _draw_faces(image, faces, matches),
        "total": len(faces),
        "found": {
            number: student_id
            for number, (student_id, _) in enumerate(matches, start=1)
            if student_id in names
        },
    }


def _render_photos(
    client: Client, draft: dict[str, Any], subject_id: str, names: dict[str, str]
) -> None:
    source = st.radio(
        "Photo source", ["Camera", "Upload photos"], horizontal=True, key="attendance_source"
    )
    if source == "Camera":
        photo = st.camera_input(
            "Photograph the class", key=f"attendance_camera_{draft['round']}", resolution="1080p"
        )
        photos = [photo] if photo is not None else []
        st.caption("For a large class, clear the photo and take another part of the room.")
    else:
        photos = st.file_uploader(
            "Choose one or more class photos", type=["jpg", "jpeg", "png"],
            accept_multiple_files=True, key=f"attendance_upload_{draft['round']}",
        )
    st.caption("Photos are never saved.")

    current = {photo.file_id for photo in photos}
    for photo_id, result in draft["photos"].items():
        if photo_id not in current:
            result["image"] = None

    unchecked = [photo for photo in photos if photo.file_id not in draft["photos"]]
    if unchecked:
        try:
            engine = load_engine()
            templates = load_subject_templates(client, get_cipher(), subject_id)
        except (FaceKeyError, ModelError) as error:
            st.error(f"{error} You can still mark attendance by hand.")
            return
        except (APIError, httpx.HTTPError) as error:
            st.error(f'{_error_text(error, "load face data")} You can still mark attendance by hand.')
            return
        if not templates:
            st.warning("No faces are registered for this class. Mark attendance by hand.")
            return
        for photo in unchecked:
            try:
                result = _check_photo(engine, photo.getvalue(), templates, names)
            except PhotoError as error:
                st.error(str(error))
                continue
            draft["photos"][photo.file_id] = result
            for student_id in result["found"].values():
                draft["suggested"].setdefault(student_id, "Face")
                # A choice the teacher already made always wins.
                if draft["statuses"].get(student_id) is None:
                    _set_status(draft, student_id, "Present")

    for photo in photos:
        result = draft["photos"].get(photo.file_id)
        if result is None or result["image"] is None:
            continue
        st.success(f"Recognised {len(result['found'])} of {result['total']} faces.")
        st.image(result["image"], channels="BGR", width="stretch")
        if result["found"]:
            st.caption(
                "Check these names: "
                + ", ".join(f"**{number}** {names[item]}" for number, item in result["found"].items())
            )


def _check_answer(
    client: Client,
    draft: dict[str, Any],
    subject_id: str,
    student_id: str,
    names: dict[str, str],
    data: bytes,
) -> str | None:
    """Return None when the voice matches, or a message explaining the problem."""
    try:
        embedding = load_voice_engine().embed_recording(data)
        voices = load_subject_voices(client, get_cipher(), subject_id)
    except RecordingError as error:
        return str(error)
    except (FaceKeyError, ModelError) as error:
        return str(error)
    except (APIError, httpx.HTTPError) as error:
        return _error_text(error, "load voice data")
    if student_id not in voices:
        return "This student's voice is no longer registered."
    result = check_voice(embedding, student_id, voices)
    if result.matched:
        return None
    if result.sounds_like in names:
        return f"This sounds more like {names[result.sounds_like]}."
    return "The voice did not match."


def _finish_call(draft: dict[str, Any], student_id: str, status: str, message: str) -> None:
    _set_status(draft, student_id, status)
    draft["message"] = message
    draft["answer"] = None
    st.rerun()


def _render_roll_call(
    client: Client, draft: dict[str, Any], subject_id: str, names: dict[str, str]
) -> None:
    if draft["message"]:
        st.success(draft["message"])
    waiting = [item for item in names if draft["statuses"][item] is None]
    if not waiting:
        st.info("Everyone has a status. Check the list below, then save.")
        return
    queue = [item for item in waiting if item not in draft["skipped"]]
    if not queue:
        if not st.button(f"Call the {len(waiting)} skipped again", key="roll_again"):
            return
        draft["skipped"].clear()
        queue = waiting

    if draft["voice_ids"] is None:
        try:
            draft["voice_ids"] = set(load_subject_voices(client, get_cipher(), subject_id))
        except FaceKeyError as error:
            st.error(f"{error} You can still call the roll by hand.")
        except (APIError, httpx.HTTPError) as error:
            st.error(
                f'{_error_text(error, "load voice data")} You can still call the roll by hand.'
            )

    student_id = queue[0]
    st.markdown(f"### Call: {names[student_id]}")
    st.caption(f"Students left: {len(waiting)}")
    # The buttons come first, so a click is handled before an old recording is checked again.
    buttons = st.columns(4)
    for column, status in zip(buttons, ("Present", "Late", "Absent")):
        if column.button(status, key=f"roll_{status}", width="stretch"):
            _finish_call(draft, student_id, status, f"{names[student_id]}: {status}, set by hand.")
    if buttons[3].button("Skip for now", key="roll_skip", width="stretch"):
        draft["skipped"].add(student_id)
        draft["message"] = draft["answer"] = None
        st.rerun()

    if student_id not in (draft["voice_ids"] or ()):
        st.info("No voice is registered for this student. Use the buttons above.")
        return
    audio = st.audio_input(
        'Record the answer, for example "Present, my name is ..."',
        key=f"roll_audio_{draft['round']}_{student_id}",
    )
    st.caption("Audio is never saved.")
    if audio is None:
        return
    if not draft["answer"] or draft["answer"][0] != audio.file_id:
        problem = _check_answer(
            client, draft, subject_id, student_id, names, audio.getvalue()
        )
        if problem is None:
            draft["suggested"][student_id] = "Voice"
            _finish_call(draft, student_id, "Present", f"{names[student_id]}: voice matched.")
        draft["answer"] = (audio.file_id, problem)
    st.warning(f"{draft['answer'][1]} Record again, or decide with the buttons above.")


def _render_statuses(draft: dict[str, Any], names: dict[str, str]) -> None:
    for student_id, name in names.items():
        key = _status_key(draft, student_id)
        if key not in st.session_state:
            st.session_state[key] = draft["statuses"][student_id]
        left, right = st.columns([2, 3], vertical_alignment="center")
        source = {"Face": "photo", "Voice": "voice"}.get(draft["suggested"].get(student_id, ""))
        left.markdown(name + (f" · :green[from {source}]" if source else ""))
        draft["statuses"][student_id] = right.radio(
            name, STATUSES, index=None, horizontal=True, key=key, label_visibility="collapsed"
        )


def _save(
    client: Client, draft: dict[str, Any], names: dict[str, str], label: str
) -> None:
    subject_id, session_date = draft["key"]
    entries = [
        {
            "student_id": student_id,
            "status": draft["statuses"][student_id],
            "method": (
                draft["suggested"].get(student_id, "Manual")
                if draft["statuses"][student_id] == "Present" else "Manual"
            ),
        }
        for student_id in names
    ]
    try:
        save_attendance(client, subject_id, session_date, draft["version"], entries)
    except APIError as error:
        st.error(SAVE_ERRORS.get(error.code or "") or _error_text(error, "save the attendance"))
    except httpx.HTTPError:
        st.error("The connection failed while saving. Reload the page to see if it was saved.")
    else:
        # Keep only the round number, so the next draft still gets fresh widget keys.
        st.session_state["attendance_draft"] = {"round": draft["round"], "key": None}
        st.session_state["database_notice"] = f"Saved attendance for {label} on {session_date}."
        st.rerun()


def face_attendance_page(client: Client, current_user: AuthenticatedUser) -> None:
    heading("Face Attendance", "Photograph the class, check the suggestions, then save.")
    _attendance_page(client, current_user, PHOTOS)


def voice_attendance_page(client: Client, current_user: AuthenticatedUser) -> None:
    heading("Voice Attendance", "Call each name, let the student answer, check, then save.")
    _attendance_page(client, current_user, VOICE)


def _attendance_page(client: Client, current_user: AuthenticatedUser, tool: str) -> None:
    if current_user.role not in ("Admin", "Teacher"):
        st.error("Only teachers and Admins can take attendance.")
        return
    _show_notice()
    classes = _load_records(client, "classes")
    subjects = _load_records(client, "subjects")
    students = _load_records(client, "students")
    if classes is None or subjects is None or students is None:
        return
    available = _subjects_to_take(client, current_user, classes, subjects)
    if available is None:
        return
    if not available:
        st.info("There are no subjects to take attendance for. An Admin can assign them.")
        return

    class_names = {row["id"]: row["class_name"] for row in classes}
    labels = {
        row["id"]: f'{class_names.get(row["class_id"], "Class")} · {row["subject_name"]}'
        for row in sorted(
            available,
            key=lambda row: (class_names.get(row["class_id"], ""), row["subject_name"]),
        )
    }
    # Continue with the unsaved list when switching between the two attendance pages.
    draft = st.session_state.get("attendance_draft") or {}
    draft_subject, draft_date = draft.get("key") or (None, None)
    subject_id = st.selectbox(
        "Class and subject", list(labels), format_func=lambda value: labels[value],
        index=list(labels).index(draft_subject) if draft_subject in labels else 0,
        key="attendance_subject",
    )
    class_id = next(row["class_id"] for row in available if row["id"] == subject_id)

    try:
        today = get_school_today(client)
        session_date = today
        if current_user.role == "Admin":
            session_date = st.date_input(
                "Date", value=min(draft_date or today, today), max_value=today,
                key="attendance_date",
            )
        else:
            st.caption(f"Date: {today:%d %b %Y}. Only an Admin can change earlier days.")
        session = find_session(client, subject_id, session_date)
        records = list_session_records(client, session["id"]) if session else []
    except (APIError, httpx.HTTPError) as error:
        st.error(_error_text(error, "load attendance"))
        st.caption("Check that the latest supabase/schema.sql has been run.")
        return

    saved = {row["student_id"]: row["status"] for row in records}
    by_id = {row["id"]: row for row in students}
    roster = sorted(
        (
            row for row in students
            if row["id"] in saved
            # Students who joined later are not added to an older session.
            or (row.get("class_id") == class_id and (session is None or session_date == today))
        ),
        key=_roll_order,
    )
    names = {row["id"]: _student_name(row) for row in roster}
    names.update({item: _student_name(None) for item in saved if item not in by_id})
    if not names:
        st.info("This class has no students yet.")
        return

    key = (subject_id, session_date)
    version = session["version"] if session else 0
    draft = st.session_state.get("attendance_draft")
    if not draft or draft["key"] != key:
        draft = _new_draft(key, version, saved)
    if draft["version"] != version:
        st.warning("This attendance was saved by someone else while you were working.")
        if st.button("Discard my changes and load it", key="attendance_reload"):
            _new_draft(key, version, saved)
            st.rerun()
        return
    for student_id in names:
        widget_key = _status_key(draft, student_id)
        if widget_key in st.session_state:
            draft["statuses"][student_id] = st.session_state[widget_key]
        draft["statuses"].setdefault(student_id, None)

    if session:
        st.info("This attendance is already saved. You can correct it below.")
    # The camera is only drawn when chosen, so it is not left on for saved attendance.
    tools = [PHOTOS, VOICE, BY_HAND]
    chosen_tool = st.radio(
        "Mark students with", tools, horizontal=True,
        index=tools.index(BY_HAND if session else tool),
        key=f"attendance_tool_{tool}_{draft['round']}",
    )
    if chosen_tool == PHOTOS:
        _render_photos(client, draft, subject_id, names)
    elif chosen_tool == VOICE:
        _render_roll_call(client, draft, subject_id, names)

    st.subheader("Check attendance")
    waiting = [item for item in names if draft["statuses"][item] is None]
    if waiting and st.button(
        f"Mark the {len(waiting)} not confirmed as Absent", key="attendance_mark_absent"
    ):
        for student_id in waiting:
            _set_status(draft, student_id, "Absent")
        waiting = []
    chosen = [draft["statuses"][item] for item in names]
    metrics(
        [(status, str(chosen.count(status))) for status in STATUSES]
        + [("Not confirmed", str(len(waiting)))]
    )
    _render_statuses(draft, names)

    changed = any(draft["statuses"][item] != saved.get(item) for item in names)
    if waiting:
        st.caption(f"Choose a status for {len(waiting)} more before saving.")
    if st.button(
        "Save corrections" if session else "Save attendance",
        type="primary", key="attendance_save", disabled=bool(waiting) or not changed,
    ):
        _save(client, draft, names, labels[subject_id])

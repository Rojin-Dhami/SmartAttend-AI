"""Attendance Records page: history by session or by student."""

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import streamlit as st
from postgrest.exceptions import APIError
from supabase import Client

from attendance_stats import format_percentage, percentage
from attendance_ui import _roll_order, _student_name
from auth import AuthenticatedUser, list_profiles
from database.attendance import (
    STATUSES,
    delete_session,
    get_school_today,
    list_session_changes,
    list_session_records,
    list_sessions,
    list_student_records,
)
from management_ui import (
    _display_table,
    _error_text,
    _load_records,
    _run_write,
    _show_notice,
)
from ui import heading, metrics


# Keep this the same as school_today() in supabase/schema.sql.
SCHOOL_TIME_ZONE = ZoneInfo("Asia/Kathmandu")
METHOD_NAMES = {"Face": "Photo", "Voice": "Voice", "Manual": "Hand"}


def _school_time(value: str) -> str:
    return datetime.fromisoformat(value).astimezone(SCHOOL_TIME_ZONE).strftime("%d %b %Y, %H:%M")


def _date_range(client: Client, page: str = "records") -> tuple[date, date] | None:
    today = get_school_today(client)
    first, second = st.columns(2)
    start = first.date_input(
        "From date", value=today - timedelta(days=30), max_value=today, key=f"{page}_from"
    )
    end = second.date_input("To date", value=today, max_value=today, key=f"{page}_to")
    if start > end:
        st.error("From date must be on or before To date.")
        return None
    return start, end


def _render_student_history(
    client: Client,
    student_id: str,
    dates: tuple[date, date],
    subject_names: dict[str, str],
) -> None:
    records = list_student_records(client, student_id, *dates)
    if not records:
        st.info("No attendance was recorded for these dates.")
        return
    statuses = [row["status"] for row in records]
    value = percentage(*(statuses.count(status) for status in ("Present", "Late", "Absent")))
    metrics(
        [("Attendance", format_percentage(value))]
        + [(status, str(statuses.count(status))) for status in STATUSES]
    )
    st.caption("Attendance counts Present and Late. Excused sessions are left out.")
    _display_table(
        records,
        {"session_date": "Date", "subject_id": "Subject", "status": "Status"},
        {"subject_id": [subject_names.get(row["subject_id"], "Other subject") for row in records]},
    )


def _render_changes(client: Client, session_id: str, names: dict[str, str]) -> None:
    changes = list_session_changes(client, session_id)
    if not changes:
        st.caption("No corrections have been made since it was first saved.")
        return
    people = {row["id"]: row["full_name"] for row in list_profiles(client)}
    st.markdown("**Corrections**")
    _display_table(
        changes,
        {
            "changed_at": "When",
            "student_id": "Student",
            "old_status": "From",
            "new_status": "To",
            "changed_by": "Changed by",
        },
        {
            "changed_at": [_school_time(row["changed_at"]) for row in changes],
            "student_id": [names.get(row["student_id"], _student_name(None)) for row in changes],
            "old_status": [row["old_status"] or "Not recorded" for row in changes],
            "changed_by": [people.get(row["changed_by"], "Deleted account") for row in changes],
        },
    )


def _render_delete(client: Client, session_id: str, label: str) -> None:
    with st.expander("Delete this attendance"):
        with st.form("delete_attendance"):
            confirm = st.checkbox(
                f"Delete the attendance for {label} and its corrections permanently.",
                key=f"records_delete_{session_id}",
            )
            submitted = st.form_submit_button("Delete attendance")
        if submitted:
            if not confirm:
                st.error("Confirm the deletion before continuing.")
            else:
                _run_write(
                    "delete the attendance",
                    f"Deleted the attendance for {label}.",
                    lambda: delete_session(client, session_id),
                )


def _render_sessions(
    client: Client,
    current_user: AuthenticatedUser,
    dates: tuple[date, date],
    students: list[dict[str, Any]],
    class_names: dict[str, str],
    subject_names: dict[str, str],
) -> None:
    class_id = st.selectbox(
        "Class", [None, *class_names],
        format_func=lambda value: "All classes" if value is None else class_names[value],
        key="records_class",
    )
    sessions = [
        row for row in list_sessions(client, *dates)
        if class_id is None or row["class_id"] == class_id
    ]
    if not sessions:
        st.info("No attendance was recorded for this selection.")
        return
    labels = {
        row["id"]: (
            f'{row["session_date"]} · {class_names.get(row["class_id"], "Class")} · '
            f'{subject_names.get(row["subject_id"], "Subject")}'
        )
        for row in sessions
    }
    _display_table(
        sessions,
        {
            "session_date": "Date",
            "class_id": "Class",
            "subject_id": "Subject",
            "present": "Present",
            "late": "Late",
            "absent": "Absent",
            "excused": "Excused",
        },
        {
            "class_id": [class_names.get(row["class_id"], "Class") for row in sessions],
            "subject_id": [subject_names.get(row["subject_id"], "Subject") for row in sessions],
        },
    )

    session_id = st.selectbox(
        "Show details", list(labels), format_func=lambda value: labels[value],
        key="records_session",
    )
    by_id = {row["id"]: row for row in students}
    names = {key: _student_name(row) for key, row in by_id.items()}
    records = sorted(
        list_session_records(client, session_id),
        key=lambda row: (
            _roll_order(by_id[row["student_id"]]) if row["student_id"] in by_id else (10**7, "", "")
        ),
    )
    _display_table(
        records,
        {"student_id": "Student", "status": "Status", "method": "Marked by"},
        {
            "student_id": [names.get(row["student_id"], _student_name(None)) for row in records],
            "method": [METHOD_NAMES[row["method"]] for row in records],
        },
    )
    if current_user.role == "Admin":
        _render_changes(client, session_id, names)
        _render_delete(client, session_id, labels[session_id])
        st.caption("To correct it, open Face Attendance and choose the same subject and date.")


def records_page(client: Client, current_user: AuthenticatedUser) -> None:
    is_student = current_user.role == "Student"
    heading(
        "Attendance Records",
        "Your attendance history." if is_student else "Attendance history by session or student.",
    )
    _show_notice()
    filters = {"profile_id": current_user.user_id} if is_student else None
    students = _load_records(client, "students", filters)
    classes = _load_records(client, "classes")
    subjects = _load_records(client, "subjects")
    if students is None or classes is None or subjects is None:
        return
    if not students:
        st.info(
            "Your account is not linked to a student record yet. Ask an Admin to link it."
            if is_student else "There are no students to show yet."
        )
        return
    class_names = {row["id"]: row["class_name"] for row in classes}
    subject_names = {row["id"]: row["subject_name"] for row in subjects}

    try:
        dates = _date_range(client)
        if dates is None:
            return
        if is_student:
            _render_student_history(client, students[0]["id"], dates, subject_names)
            return
        view = st.radio(
            "View", ["By session", "By student"], horizontal=True, key="records_view",
            label_visibility="collapsed",
        )
        if view == "By session":
            _render_sessions(client, current_user, dates, students, class_names, subject_names)
            return
        names = {row["id"]: _student_name(row) for row in sorted(students, key=_roll_order)}
        student_id = st.selectbox(
            "Student", list(names), format_func=lambda value: names[value], key="records_student"
        )
        _render_student_history(client, student_id, dates, subject_names)
    except (APIError, httpx.HTTPError) as error:
        st.error(_error_text(error, "load attendance"))
        st.caption("Check that the latest supabase/schema.sql has been run.")

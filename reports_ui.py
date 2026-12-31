"""Reports & Analytics page, and the attendance section of the dashboard."""

from datetime import date, timedelta
from typing import Any

import altair as alt
import httpx
import streamlit as st
from postgrest.exceptions import APIError
from supabase import Client

from attendance_stats import (
    DEFAULT_LOW_LIMIT,
    MIN_COUNTED_SESSIONS,
    add_up,
    attendance_trend,
    format_percentage,
    group_counts,
    low_attendance,
    row_percentage,
    to_csv,
)
from attendance_ui import _student_name
from auth import AuthenticatedUser
from database.attendance import (
    get_school_today,
    list_sessions,
    list_student_records,
    list_student_totals,
)
from management_ui import _display_table, _error_text, _load_records
from records_ui import _date_range
from ui import heading, metrics


CHART_COLOUR = "#0f766e"
WEEKLY_AFTER_DAYS = 45


def _summary(sessions: list[dict[str, Any]]) -> list[tuple[str, str]]:
    counts = add_up(sessions)
    return [
        ("Attendance", format_percentage(row_percentage(counts))),
        ("Sessions", str(len(sessions))),
        ("Late", str(counts["late"])),
        ("Absent", str(counts["absent"])),
        ("Excused", str(counts["excused"])),
    ]


def _render_trend(sessions: list[dict[str, Any]], dates: tuple[date, date]) -> None:
    weekly = (dates[1] - dates[0]).days > WEEKLY_AFTER_DAYS
    st.subheader("Attendance over time")
    trend = attendance_trend(sessions, weekly)
    if trend.empty:
        st.info("Every session in this selection was excused.")
        return
    chart = (
        alt.Chart(trend)
        .mark_line(color=CHART_COLOUR, point=True, strokeWidth=2.5)
        .encode(
            x=alt.X("Date:T", title=None),
            y=alt.Y("Attendance:Q", title="Attendance (%)", scale=alt.Scale(domain=[0, 100])),
            tooltip=[alt.Tooltip("Date:T"), alt.Tooltip("Attendance:Q", format=".1f")],
        )
        .properties(height=260)
    )
    st.altair_chart(chart, width="stretch")
    st.caption("Each point is one week, starting on Sunday." if weekly else "Each point is one day.")


def _render_comparison(
    sessions: list[dict[str, Any]], class_names: dict[str, str], subject_names: dict[str, str]
) -> None:
    groups = group_counts(sessions, lambda row: (row["class_id"], row["subject_id"]))
    rows = sorted(
        (
            {
                "class": class_names.get(class_id, "Other class"),
                "subject": subject_names.get(subject_id, "Other subject"),
                "sessions": count,
                "value": row_percentage(counts),
            }
            for (class_id, subject_id), (count, counts) in groups.items()
        ),
        key=lambda row: (row["value"] is None, row["value"] or 0, row["class"], row["subject"]),
    )
    st.subheader("By class and subject")
    _display_table(
        rows,
        {"class": "Class", "subject": "Subject", "sessions": "Sessions", "text": "Attendance"},
        {"text": [format_percentage(row["value"]) for row in rows]},
    )
    st.caption("Lowest attendance first.")


def _student_rows(
    totals: list[dict[str, Any]],
    students: dict[str, dict[str, Any]],
    class_names: dict[str, str],
) -> list[dict[str, Any]]:
    rows = []
    for row in totals:
        student = students.get(row["student_id"])
        value = row_percentage(row)
        rows.append({
            "Student number": student["student_number"] if student else "",
            "Student": student["full_name"] if student else _student_name(None),
            "Class": class_names.get((student or {}).get("class_id"), "Unassigned"),
            "Present": row["present"],
            "Late": row["late"],
            "Absent": row["absent"],
            "Excused": row["excused"],
            "Attendance %": None if value is None else round(value, 1),
        })
    return rows


def _render_staff_report(
    client: Client,
    dates: tuple[date, date],
    classes: list[dict[str, Any]],
    subjects: list[dict[str, Any]],
) -> None:
    class_names = {row["id"]: row["class_name"] for row in classes}
    subject_names = {row["id"]: row["subject_name"] for row in subjects}
    first, second = st.columns(2)
    class_id = first.selectbox(
        "Class", [None, *class_names],
        format_func=lambda value: "All classes" if value is None else class_names[value],
        key="reports_class",
    )
    subject_labels = {
        row["id"]: f'{row["subject_name"]} · {class_names.get(row["class_id"], "Class")}'
        for row in subjects
        if class_id is None or row["class_id"] == class_id
    }
    subject_id = second.selectbox(
        "Subject", [None, *subject_labels],
        format_func=lambda value: "All subjects" if value is None else subject_labels[value],
        key=f"reports_subject_{class_id}",
    )
    sessions = [
        row for row in list_sessions(client, *dates)
        if class_id in (None, row["class_id"]) and subject_id in (None, row["subject_id"])
    ]
    if not sessions:
        st.info("No attendance was recorded for this selection.")
        return
    metrics(_summary(sessions))
    st.caption("Attendance counts Present and Late. Excused sessions are left out.")
    _render_trend(sessions, dates)
    _render_comparison(sessions, class_names, subject_names)

    students = _load_records(client, "students")
    if students is None:
        return
    by_id = {row["id"]: row for row in students}
    totals = list_student_totals(client, *dates, class_id, subject_id)
    st.subheader("Low attendance")
    limit = st.number_input(
        "Show students below (%)", min_value=1, max_value=100, value=DEFAULT_LOW_LIMIT,
        step=5, key="reports_limit",
    )
    low = _student_rows(low_attendance(totals, limit), by_id, class_names)
    if low:
        _display_table(low, {
            name: name
            for name in ("Student", "Student number", "Class", "Absent", "Late", "Attendance %")
        })
    else:
        st.success(f"No student is below {limit}%.")
    st.caption(f"Students are included after {MIN_COUNTED_SESSIONS} sessions, not counting Excused.")

    everyone = sorted(
        _student_rows(totals, by_id, class_names), key=lambda row: (row["Class"], row["Student"])
    )
    st.download_button(
        "Download all students (CSV)", to_csv(everyone),
        file_name=f"attendance-{dates[0]}-to-{dates[1]}.csv", mime="text/csv",
        key="reports_download",
    )
    st.caption("The file contains student names. Keep it private.")


def _render_student_report(
    client: Client, current_user: AuthenticatedUser, dates: tuple[date, date],
    subjects: list[dict[str, Any]],
) -> None:
    own = _load_records(client, "students", {"profile_id": current_user.user_id})
    if own is None:
        return
    if not own:
        st.info("Your account is not linked to a student record yet. Ask an Admin to link it.")
        return
    # Row-level security limits these counts to the student's own records.
    sessions = list_sessions(client, *dates)
    if not sessions:
        st.info("No attendance was recorded for these dates.")
        return
    metrics(_summary(sessions))
    st.caption("Attendance counts Present and Late. Excused sessions are left out.")
    if low_attendance([add_up(sessions)], DEFAULT_LOW_LIMIT):
        st.warning(f"Your attendance is below {DEFAULT_LOW_LIMIT}%. Talk to your teacher if you need help.")
    _render_trend(sessions, dates)

    subject_names = {row["id"]: row["subject_name"] for row in subjects}
    groups = group_counts(sessions, lambda row: row["subject_id"])
    st.subheader("By subject")
    _display_table(
        [
            {
                "subject": subject_names.get(subject_id, "Other subject"),
                "sessions": count,
                "absent": counts["absent"],
                "value": format_percentage(row_percentage(counts)),
            }
            for subject_id, (count, counts) in groups.items()
        ],
        {"subject": "Subject", "sessions": "Sessions", "absent": "Absent", "value": "Attendance"},
    )
    records = list_student_records(client, own[0]["id"], *dates)
    st.download_button(
        "Download my attendance (CSV)",
        to_csv([
            {
                "Date": row["session_date"],
                "Subject": subject_names.get(row["subject_id"], "Other subject"),
                "Status": row["status"],
            }
            for row in records
        ]),
        file_name=f"my-attendance-{dates[0]}-to-{dates[1]}.csv", mime="text/csv",
        key="reports_download",
    )


def reports_page(client: Client, current_user: AuthenticatedUser) -> None:
    is_student = current_user.role == "Student"
    heading(
        "Reports & Analytics",
        "Your attendance over time." if is_student else "Attendance trends, comparisons, and low attendance.",
    )
    classes = _load_records(client, "classes")
    subjects = _load_records(client, "subjects")
    if classes is None or subjects is None:
        return
    try:
        dates = _date_range(client, "reports")
        if dates is None:
            return
        if is_student:
            _render_student_report(client, current_user, dates, subjects)
        else:
            _render_staff_report(client, dates, classes, subjects)
    except (APIError, httpx.HTTPError) as error:
        st.error(_error_text(error, "load the report"))
        st.caption("Check that the latest supabase/schema.sql has been run.")


def attendance_overview(client: Client, current_user: AuthenticatedUser) -> None:
    """The dashboard's attendance section: today for staff, the last 30 days for students."""
    is_student = current_user.role == "Student"
    st.subheader("My attendance" if is_student else "Attendance")
    try:
        today = get_school_today(client)
        sessions = list_sessions(client, today - timedelta(days=30 if is_student else 7), today)
        if is_student:
            if not sessions:
                st.info("No attendance was recorded in the last 30 days.")
                return
            metrics(_summary(sessions))
            st.caption("Last 30 days. Open Reports & Analytics for more.")
            return
        todays = [row for row in sessions if row["session_date"] == today.isoformat()]
        counts = add_up(todays)
        metrics([
            ("Sessions today", str(len(todays))),
            ("Attendance today", format_percentage(row_percentage(counts))),
            ("Absent today", str(counts["absent"])),
        ])
        if not sessions:
            st.info("No attendance was recorded in the last 7 days.")
            return
        classes = _load_records(client, "classes")
        subjects = _load_records(client, "subjects")
        if classes is None or subjects is None:
            return
        class_names = {row["id"]: row["class_name"] for row in classes}
        subject_names = {row["id"]: row["subject_name"] for row in subjects}
        recent = sessions[:5]
        st.markdown("**Recent sessions**")
        _display_table(
            recent,
            {
                "session_date": "Date", "class_id": "Class", "subject_id": "Subject",
                "value": "Attendance", "absent": "Absent",
            },
            {
                "class_id": [class_names.get(row["class_id"], "Class") for row in recent],
                "subject_id": [subject_names.get(row["subject_id"], "Subject") for row in recent],
                "value": [format_percentage(row_percentage(row)) for row in recent],
            },
        )
    except (APIError, httpx.HTTPError) as error:
        st.error(_error_text(error, "load attendance"))

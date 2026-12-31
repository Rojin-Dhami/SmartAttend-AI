"""Read and save attendance. The database decides who may do what."""

from datetime import date
from typing import Any, Callable

from supabase import Client


STATUSES = ["Present", "Late", "Absent", "Excused"]
PAGE_SIZE = 1000

SUMMARY_COLUMNS = (
    "id, class_id, subject_id, session_date, version, taken_by, updated_by, updated_at, "
    "present, late, absent, excused"
)
DETAIL_COLUMNS = (
    "id, session_id, student_id, status, method, class_id, subject_id, session_date"
)


def _fetch_all(new_query: Callable[[], Any]) -> list[dict[str, Any]]:
    """Read every page, because Supabase returns a limited number of rows at a time.

    Each page needs a new query: calling range() twice on one query does not replace it.
    """
    rows: list[dict[str, Any]] = []
    while True:
        page = new_query().range(len(rows), len(rows) + PAGE_SIZE - 1).execute().data or []
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            return rows


def get_school_today(client: Client) -> date:
    """The database's date for the school, so the app and its rules always agree."""
    return date.fromisoformat(client.rpc("school_today", {}).execute().data)


def find_session(client: Client, subject_id: str, session_date: date) -> dict[str, Any] | None:
    result = (
        client.table("attendance_summary")
        .select(SUMMARY_COLUMNS)
        .eq("subject_id", subject_id)
        .eq("session_date", session_date.isoformat())
        .execute()
    )
    return result.data[0] if result.data else None


def list_sessions(client: Client, start: date, end: date) -> list[dict[str, Any]]:
    return _fetch_all(
        lambda: client.table("attendance_summary")
        .select(SUMMARY_COLUMNS)
        .gte("session_date", start.isoformat())
        .lte("session_date", end.isoformat())
        .order("session_date", desc=True)
        .order("id")
    )


def list_session_records(client: Client, session_id: str) -> list[dict[str, Any]]:
    return _fetch_all(
        lambda: client.table("attendance_details")
        .select(DETAIL_COLUMNS)
        .eq("session_id", session_id)
        .order("id")
    )


def list_student_records(
    client: Client, student_id: str, start: date, end: date
) -> list[dict[str, Any]]:
    return _fetch_all(
        lambda: client.table("attendance_details")
        .select(DETAIL_COLUMNS)
        .eq("student_id", student_id)
        .gte("session_date", start.isoformat())
        .lte("session_date", end.isoformat())
        .order("session_date", desc=True)
        .order("id")
    )


def list_session_changes(client: Client, session_id: str) -> list[dict[str, Any]]:
    """Corrections made after the first save; visible only to an Admin."""
    return _fetch_all(
        lambda: client.table("attendance_changes")
        .select("id, student_id, old_status, new_status, changed_by, changed_at")
        .eq("session_id", session_id)
        .order("changed_at", desc=True)
        .order("id")
    )


def save_attendance(
    client: Client,
    subject_id: str,
    session_date: date,
    version: int,
    entries: list[dict[str, str]],
) -> None:
    """Save the whole session at once. Use version 0 for a new session."""
    client.rpc(
        "save_attendance",
        {
            "target_subject_id": subject_id,
            "target_date": session_date.isoformat(),
            "expected_version": version,
            "entries": entries,
        },
    ).execute()


def delete_session(client: Client, session_id: str) -> None:
    result = client.table("attendance_sessions").delete().eq("id", session_id).execute()
    if not result.data:
        raise LookupError("Attendance not found or delete was denied by row-level security.")


def list_student_totals(
    client: Client,
    start: date,
    end: date,
    class_id: str | None = None,
    subject_id: str | None = None,
) -> list[dict[str, Any]]:
    """Each student's totals, added up by the database for the sessions the user may see."""
    params = {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "target_class_id": class_id,
        "target_subject_id": subject_id,
    }
    return _fetch_all(
        lambda: client.rpc("attendance_student_totals", params).order("student_id")
    )

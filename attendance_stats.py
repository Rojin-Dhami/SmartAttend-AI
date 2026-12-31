"""Attendance calculations for records, reports, and the dashboard."""

from datetime import date, timedelta
from typing import Any, Callable, Hashable

import pandas as pd


MIN_COUNTED_SESSIONS = 5
DEFAULT_LOW_LIMIT = 75

Counts = dict[str, Any]


def percentage(present: int, late: int, absent: int) -> float | None:
    """Present and Late count as attended. Excused is left out completely."""
    counted = present + late + absent
    return 100 * (present + late) / counted if counted else None


def row_percentage(row: Counts) -> float | None:
    return percentage(row["present"], row["late"], row["absent"])


def format_percentage(value: float | None) -> str:
    return "No data" if value is None else f"{value:.1f}%"


def add_up(rows: list[Counts]) -> Counts:
    return {
        field: sum(row[field] for row in rows)
        for field in ("present", "late", "absent", "excused")
    }


def group_counts(
    rows: list[Counts], key: Callable[[Counts], Hashable]
) -> dict[Hashable, tuple[int, Counts]]:
    """Return the number of rows and their added counts for each key."""
    groups: dict[Hashable, list[Counts]] = {}
    for row in rows:
        groups.setdefault(key(row), []).append(row)
    return {name: (len(items), add_up(items)) for name, items in groups.items()}


def attendance_trend(sessions: list[Counts], weekly: bool) -> pd.DataFrame:
    """Attendance percentage by day, or by week starting on Sunday."""

    def period(row: Counts) -> date:
        day = date.fromisoformat(row["session_date"])
        return day - timedelta(days=(day.weekday() + 1) % 7) if weekly else day

    points = [
        {"Date": pd.Timestamp(day), "Attendance": row_percentage(counts)}
        for day, (_, counts) in sorted(group_counts(sessions, period).items())
    ]
    frame = pd.DataFrame(points, columns=["Date", "Attendance"])
    return frame.dropna(subset=["Attendance"])


def low_attendance(totals: list[Counts], limit: float) -> list[Counts]:
    """Students below the limit, lowest first, once they have enough sessions."""
    low = [
        row for row in totals
        if row["present"] + row["late"] + row["absent"] >= MIN_COUNTED_SESSIONS
        and row_percentage(row) < limit
    ]
    return sorted(low, key=row_percentage)


def to_csv(rows: list[dict[str, Any]]) -> bytes:
    """Build a CSV that opens correctly in Excel, including Nepali names.

    Text starting with = + - @ would run as a formula in Excel, so it is quoted.
    """
    def safe(value: Any) -> Any:
        return f"'{value}" if isinstance(value, str) and value[:1] in ("=", "+", "-", "@") else value

    cleaned = [{key: safe(value) for key, value in row.items()} for row in rows]
    return pd.DataFrame(cleaned).to_csv(index=False).encode("utf-8-sig")

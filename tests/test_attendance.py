import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from database import attendance
from attendance_stats import (
    attendance_trend,
    format_percentage,
    low_attendance,
    percentage,
    to_csv,
)
from database.attendance import delete_session, list_sessions


class PagedQuery:
    """Returns rows in limited pages, like Supabase does."""

    def __init__(self, rows):
        self.rows = rows
        self.start = None
        self.end = None

    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: self

    def range(self, start, end):
        # The real library adds a second range instead of replacing the first.
        if self.start is not None:
            raise AssertionError("Each page needs a new query.")
        self.start, self.end = start, end
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows[self.start:self.end + 1])


class AttendanceDataTests(unittest.TestCase):
    def test_every_page_is_read_once(self):
        for count in (0, 2, 3, 7):
            rows = [{"id": number} for number in range(count)]
            client = SimpleNamespace(table=lambda _name: PagedQuery(rows))
            with self.subTest(count=count), patch.object(attendance, "PAGE_SIZE", 3):
                self.assertEqual(list_sessions(client, date(2026, 1, 1), date(2026, 1, 2)), rows)

    def test_blocked_delete_is_not_reported_as_success(self):
        query = PagedQuery([])
        query.start = query.end = 0
        with self.assertRaises(LookupError):
            delete_session(SimpleNamespace(table=lambda _name: query), "missing")


def counts(present=0, late=0, absent=0, excused=0, **extra):
    return {"present": present, "late": late, "absent": absent, "excused": excused, **extra}


class AttendanceStatsTests(unittest.TestCase):
    def test_percentage_counts_late_and_leaves_out_excused(self):
        self.assertEqual(percentage(2, 1, 1), 75)
        self.assertIsNone(percentage(0, 0, 0))
        self.assertEqual(format_percentage(None), "No data")

    def test_trend_by_day_and_by_week_from_sunday(self):
        sessions = [
            counts(present=1, session_date="2026-01-03"),  # Saturday
            counts(absent=1, session_date="2026-01-04"),  # Sunday
            counts(present=3, session_date="2026-01-06"),
            counts(excused=5, session_date="2026-01-20"),
        ]
        daily = attendance_trend(sessions, weekly=False)
        self.assertEqual(list(daily["Attendance"]), [100, 0, 100])
        weekly = attendance_trend(sessions, weekly=True)
        self.assertEqual([str(day.date()) for day in weekly["Date"]], ["2025-12-28", "2026-01-04"])
        self.assertEqual(list(weekly["Attendance"]), [100, 75])

    def test_low_attendance_needs_enough_sessions_and_sorts_lowest_first(self):
        totals = [
            counts(present=3, absent=2, student_id="60%"),
            counts(present=1, absent=4, student_id="20%"),
            counts(present=3, absent=1, excused=9, student_id="too few"),
            counts(present=3, late=0, absent=1, student_id="also too few"),
            counts(present=6, absent=2, student_id="75% exactly"),
        ]
        self.assertEqual([row["student_id"] for row in low_attendance(totals, 75)], ["20%", "60%"])

    def test_csv_keeps_nepali_names_and_disables_formulas(self):
        data = to_csv([{"Student": "सीता", "Absent": -1}, {"Student": "=1+1", "Absent": 2}])
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        text = data.decode("utf-8-sig")
        self.assertIn("सीता,-1", text)
        self.assertIn("'=1+1,2", text)


if __name__ == "__main__":
    unittest.main()

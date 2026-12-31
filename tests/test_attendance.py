import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from database import attendance
from database.attendance import attendance_percentage, delete_session, list_sessions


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

    def test_percentage_counts_late_as_attended(self):
        records = [{"status": status} for status in ("Present", "Late", "Absent", "Excused")]
        self.assertEqual(attendance_percentage(records), 50)
        self.assertIsNone(attendance_percentage([]))


if __name__ == "__main__":
    unittest.main()

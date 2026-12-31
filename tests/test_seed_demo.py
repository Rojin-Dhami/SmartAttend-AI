import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import seed_demo
from scripts.seed_demo import DemoError, check_settings
from tests.test_app import FakeClient


def settings(url, key="public", service="service"):
    return {"supabase": {"url": url, "key": key}, "supabase_admin": {"service_role_key": service}}


class DemoProject(FakeClient):
    """An empty project where the Admin API can create accounts."""

    def __init__(self):
        super().__init__()
        for rows in self.tables.values():
            rows.clear()
        self.users.clear()
        self.auth.admin = self
        self.auth.sign_in_with_password = lambda _login: None
        self.passwords = {}

    def list_users(self, page, per_page):
        return list(self.users)

    def create_user(self, values):
        user = SimpleNamespace(id=f"user-{len(self.users)}", email=values["email"])
        self.users.append(user)
        self.profiles.append({"id": user.id, "role": "Student", "full_name": "", "is_active": True})
        self.passwords[user.email] = values["password"]
        return SimpleNamespace(user=user)

    def update_user_by_id(self, user_id, values):
        email = next(user.email for user in self.users if user.id == user_id)
        self.passwords[email] = values["password"]


class SeedDemoTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.project = DemoProject()
        for target in (
            patch.object(seed_demo, "FOLDER", self.folder),
            patch.object(seed_demo, "create_client", return_value=self.project),
            patch.object(seed_demo, "DAYS", 14),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.write("secrets.toml", "https://real.supabase.co")
        self.write("secrets-demo.toml", "https://demo.supabase.co")

    def write(self, name, url):
        (self.folder / name).write_text(
            f'[supabase]\nurl = "{url}"\nkey = "public"\n'
            '[supabase_admin]\nservice_role_key = "service-secret"\n', encoding="utf-8",
        )

    def run_script(self, *options):
        with patch("sys.argv", ["seed_demo", *options]), redirect_stdout(StringIO()):
            seed_demo.main()

    def test_the_real_project_and_missing_keys_are_refused(self):
        real = settings("https://real.supabase.co")
        for demo in (
            settings("https://REAL.supabase.co/"), settings(""), {},
            settings("https://demo.supabase.co", service="PASTE-SECRET-KEY"),
        ):
            with self.subTest(demo=demo), self.assertRaises(DemoError):
                check_settings(demo, real)
        check_settings(settings("https://demo.supabase.co"), real)

        self.write("secrets-demo.toml", "https://real.supabase.co")
        with self.assertRaisesRegex(SystemExit, "real project"):
            self.run_script("--reset")
        self.assertEqual(self.project.users, [])

    def test_a_project_with_other_data_is_never_changed(self):
        self.project.tables["students"].append({"id": "s", "student_number": "ST001"})
        with self.assertRaisesRegex(SystemExit, "not demo data"):
            self.run_script("--reset")
        self.assertEqual(len(self.project.tables["students"]), 1)
        self.project.tables["students"].clear()
        self.project.users.append(SimpleNamespace(id="u", email="someone@example.org"))
        with self.assertRaisesRegex(SystemExit, "not demo data"):
            self.run_script("--reset")

    def test_demo_is_created_topped_up_and_reset(self):
        self.run_script()
        tables = self.project.tables
        self.assertEqual([len(tables[name]) for name in ("teachers", "classes", "subjects", "students")], [3, 2, 6, 24])
        self.assertEqual(sorted(row["role"] for row in self.project.profiles), ["Admin", "Student", "Teacher"])
        days = {row["session_date"] for row in tables["attendance_sessions"]}
        self.assertEqual(len(days), 12)
        self.assertNotIn(self.project.TODAY, days)
        self.assertFalse([day for day in days if date.fromisoformat(day).weekday() == 5])

        hosted = (self.folder / "secrets-demo-hosted.toml").read_text(encoding="utf-8")
        self.assertNotIn("service-secret", hosted)
        self.assertNotIn(self.project.passwords["demo.admin@example.com"], hosted)
        self.assertIn(self.project.passwords["demo.teacher@example.com"], hosted)

        self.project.table("attendance_sessions").delete().eq("id", "session-72").execute()
        self.assertEqual(len(tables["attendance_sessions"]), 71)
        before = [dict(row) for row in tables["students"]]
        self.run_script()
        self.assertEqual(len(tables["attendance_sessions"]), 72)
        self.assertEqual(tables["students"], before)
        self.assertEqual((self.folder / "secrets-demo-hosted.toml").read_text(encoding="utf-8"), hosted)
        self.run_script("--reset")
        self.assertEqual((len(tables["students"]), len(tables["attendance_sessions"])), (24, 72))


if __name__ == "__main__":
    unittest.main()

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from demo_data import attendance_rate, create_demo_data, scoped_data


APP = Path(__file__).resolve().parents[1] / "app.py"


class FakeAuth:
    def __init__(self, client):
        self.client = client
        self.session = self._new_session()
        self.user = SimpleNamespace(
            id="user-001",
            email="admin@example.edu",
            user_metadata={"full_name": "Alex Morgan"},
        )
        self.confirm_email = False
        self.signup_payload = None
        self.signout_options = None

    @staticmethod
    def _new_session():
        return SimpleNamespace(access_token="test-access", refresh_token="test-refresh")

    def set_session(self, _access_token, _refresh_token):
        if not _access_token or not _refresh_token:
            raise AssertionError("A Supabase session requires both tokens.")
        self.session = self._new_session()
        return SimpleNamespace(session=self.session, user=self.user)

    def get_session(self):
        return self.session

    def get_user(self):
        return SimpleNamespace(user=self.user)

    def sign_in_with_password(self, credentials):
        self.user.email = credentials["email"]
        self.session = self._new_session()
        return SimpleNamespace(session=self.session, user=self.user)

    def sign_up(self, credentials):
        self.signup_payload = credentials
        self.user.email = credentials["email"]
        self.user.user_metadata = credentials["options"]["data"]
        self.client.role = "Student"
        self.session = None if self.confirm_email else self._new_session()
        return SimpleNamespace(session=self.session, user=self.user)

    def verify_otp(self, credentials):
        self.client.verified_code = credentials
        self.session = self._new_session()
        return SimpleNamespace(session=self.session, user=self.user)

    def resend(self, credentials):
        self.client.resent_to = credentials["email"]

    def sign_out(self, options):
        self.signout_options = options
        self.session = None


class FakeQuery:
    def __init__(self, client):
        self.client = client
        self.user_id = None
        self.selected_fields = None
        self.filter_field = None

    def select(self, fields):
        self.selected_fields = fields
        return self

    def eq(self, field, value):
        self.filter_field = field
        self.user_id = value
        return self

    def maybe_single(self):
        return self

    def execute(self):
        if self.selected_fields != "id, full_name, role" or self.filter_field != "id":
            raise AssertionError("The app must query only the signed-in user's profile.")
        return SimpleNamespace(
            data={
                "id": self.user_id,
                "full_name": self.client.auth.user.user_metadata.get("full_name", "Alex Morgan"),
                "role": self.client.role,
            }
        )


class FakeClient:
    def __init__(self):
        self.role = "Admin"
        self.auth = FakeAuth(self)
        self.verified_code = None
        self.resent_to = None

    def table(self, name):
        if name != "profiles":
            raise AssertionError(f"Unexpected table: {name}")
        return FakeQuery(self)


class PrototypeTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeClient()
        self.client_patch = patch("auth.get_supabase_client", return_value=(self.fake, None))
        self.client_patch.start()
        self.addCleanup(self.client_patch.stop)
        self.app = AppTest.from_file(str(APP), default_timeout=20)
        self.app.session_state["supabase_tokens"] = {
            "access_token": "test-access",
            "refresh_token": "test-refresh",
        }
        self.app.run()
        self.assertEqual(len(self.app.exception), 0)

    def navigate(self, page):
        self.app.sidebar.radio(key=f"navigation_{self.fake.role}").set_value(page).run()
        self.assertEqual(len(self.app.exception), 0)

    def select_role(self, role):
        self.fake.role = role
        self.app.run()
        self.assertEqual(len(self.app.exception), 0)

    def test_every_page_and_role_renders(self):
        expected_student_pages = [
            "Dashboard", "Attendance Records", "Reports & Analytics", "Settings"
        ]
        for role in ("Admin", "Teacher", "Student"):
            self.select_role(role)
            options = list(self.app.sidebar.radio[0].options)
            if role == "Student":
                self.assertEqual(options, expected_student_pages)
            if role == "Teacher":
                self.assertNotIn("Teachers", options)
            for page in options:
                with self.subTest(role=role, page=page):
                    self.navigate(page)
                    if page in ("Face Attendance", "Voice Attendance"):
                        self.assertTrue(self.app.button[0].disabled)
                    if page == "Attendance Records":
                        frame = self.app.dataframe[0].value
                        if role == "Teacher":
                            self.assertEqual(set(frame["Class"]), {"10-A", "11-A"})
                        elif role == "Student":
                            self.assertEqual(set(frame["Student ID"]), {"ST001"})

    def test_record_filters_and_invalid_date_range(self):
        self.navigate("Attendance Records")
        self.app.selectbox(key="records_class").set_value("10-A").run()
        self.app.selectbox(key="records_subject").set_value("English").run()
        self.app.selectbox(key="records_status").set_value("Absent").run()
        frame = self.app.dataframe[0].value
        self.assertFalse(frame.empty)
        self.assertEqual(set(frame["Class"]), {"10-A"})
        self.assertEqual(set(frame["Subject"]), {"English"})
        self.assertEqual(set(frame["Status"]), {"Absent"})
        self.app.selectbox(key="records_student").set_value("ST001").run()
        frame = self.app.dataframe[0].value
        self.assertTrue(frame.empty or set(frame["Student ID"]) == {"ST001"})
        start, end = self.app.date_input[0].value, self.app.date_input[1].value
        self.app.date_input[0].set_value(end).run()
        self.app.date_input[1].set_value(start).run()
        self.assertIn("From date", self.app.error[0].value)
        self.assertTrue(self.app.dataframe[0].value.empty)
        self.assertEqual(len(self.app.exception), 0)

    def test_student_form_validation_and_session_persistence(self):
        self.navigate("Students")
        self.app.button[0].click().run()
        self.assertTrue(self.app.error)
        self.app.text_input[1].set_value("Demo New Student")
        self.app.text_input[2].set_value("invalid@@example.edu")
        self.app.number_input[0].set_value(16)
        self.app.button[0].click().run()
        self.assertIn("valid email", self.app.error[0].value)
        self.app.text_input[1].set_value("Demo New Student")
        self.app.text_input[2].set_value("new@example.edu")
        self.app.number_input[0].set_value(1)
        self.app.button[0].click().run()
        self.assertIn("roll number", self.app.error[0].value)
        self.app.text_input[1].set_value("Demo New Student")
        self.app.text_input[2].set_value("new@example.edu")
        self.app.number_input[0].set_value(16)
        self.app.button[0].click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(len(self.app.dataframe[0].value), 61)
        self.navigate("Dashboard")
        self.assertEqual(self.app.metric[0].value, "61")
        self.navigate("Attendance Records")
        self.assertEqual(len(self.app.dataframe[0].value), 900)

    def test_class_subject_and_teacher_forms(self):
        self.navigate("Teachers")
        self.app.text_input[0].set_value("Demo Teacher")
        self.app.text_input[1].set_value("newteacher@example.edu")
        self.app.multiselect[0].set_value(["10-A"])
        self.app.button[0].click().run()
        self.assertEqual(len(self.app.dataframe[0].value), 4)
        self.navigate("Classes & Subjects")
        self.app.text_input[0].set_value("BSc Year 1")
        self.app.text_input[1].set_value("A")
        self.app.text_input[2].set_value("401")
        self.app.button[0].click().run()
        self.assertEqual(len(self.app.dataframe[0].value), 5)
        self.navigate("Face Attendance")
        self.app.selectbox(key="Face_class").set_value("BSc Year 1-A").run()
        self.assertTrue(self.app.selectbox(key="Face_subject").disabled)
        self.assertTrue(self.app.button[0].disabled)
        self.assertEqual(len(self.app.exception), 0)
        self.navigate("Classes & Subjects")
        next(widget for widget in self.app.selectbox if widget.label == "Subject class").set_value("BSc Year 1-A")
        self.app.text_input[3].set_value("Computing")
        self.app.button[1].click().run()
        self.assertEqual(len(self.app.dataframe[1].value), 13)
        self.navigate("Face Attendance")
        self.app.selectbox(key="Face_class").set_value("BSc Year 1-A").run()
        self.assertEqual(self.app.selectbox(key="Face_subject").options, ["Computing"])
        self.assertTrue(self.app.dataframe[0].value.empty)
        self.assertEqual(len(self.app.exception), 0)

    def test_settings_persist_when_navigating(self):
        self.navigate("Settings")
        self.app.text_input[0].set_value("Demo College")
        next(widget for widget in self.app.selectbox if widget.label == "Institution type").set_value("College")
        self.app.checkbox[0].check()
        self.app.button[0].click().run()
        self.assertTrue(self.app.success)
        self.navigate("Dashboard")
        self.navigate("Settings")
        self.assertEqual(self.app.text_input[0].value, "Demo College")
        self.assertEqual(next(widget for widget in self.app.selectbox if widget.label == "Institution type").value, "College")
        self.assertTrue(self.app.checkbox[0].value)

    def test_demo_data_rates_and_scope(self):
        data = create_demo_data()
        self.assertEqual(len(data["records"]), 900)
        self.assertTrue(all(day.weekday() < 5 for day in data["records"]["Date"]))
        personal = scoped_data(data, "Student")["records"]
        expected = personal["Status"].isin(["Present", "Late"]).sum() / len(personal) * 100
        self.assertAlmostEqual(attendance_rate(personal), expected)
        self.assertEqual(attendance_rate(personal.iloc[:0]), 0)
        self.assertEqual(set(scoped_data(data, "Teacher")["students"]["Class"]), {"10-A", "11-A"})

    def test_student_registration_creates_only_student_role(self):
        del self.app.session_state["supabase_tokens"]
        self.app.run()
        self.app.text_input(key="register_full_name").set_value("New Student")
        self.app.text_input(key="register_email").set_value("new@example.edu")
        self.app.text_input(key="register_password").set_value("a-strong-password")
        self.app.text_input(key="register_confirm").set_value("a-strong-password")
        self.app.button(key="register_submit").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(self.fake.role, "Student")
        self.assertEqual(set(self.fake.auth.signup_payload["options"]["data"]), {"full_name"})
        self.assertEqual(
            self.app.sidebar.radio[0].options,
            ["Dashboard", "Attendance Records", "Reports & Analytics", "Settings"],
        )

    def test_registration_rejects_short_password_before_request(self):
        del self.app.session_state["supabase_tokens"]
        self.app.run()
        self.app.text_input(key="register_full_name").set_value("New Student")
        self.app.text_input(key="register_email").set_value("new@example.edu")
        self.app.text_input(key="register_password").set_value("short")
        self.app.text_input(key="register_confirm").set_value("short")
        self.app.button(key="register_submit").click().run()
        self.assertIn("at least 10 characters", self.app.error[0].value)
        self.assertIsNone(self.fake.auth.signup_payload)

    def test_email_confirmation_code_completes_signup(self):
        del self.app.session_state["supabase_tokens"]
        self.fake.auth.confirm_email = True
        self.app.run()
        self.app.text_input(key="register_full_name").set_value("New Student")
        self.app.text_input(key="register_email").set_value("new@example.edu")
        self.app.text_input(key="register_password").set_value("a-strong-password")
        self.app.text_input(key="register_confirm").set_value("a-strong-password")
        self.app.button(key="register_submit").click().run()
        self.assertEqual(self.app.session_state["pending_signup_email"], "new@example.edu")
        self.app.text_input(key="signup_verification_code").set_value("123456")
        self.app.button(key="verify_signup_submit").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(self.fake.verified_code["type"], "email")
        self.assertNotIn("pending_signup_email", self.app.session_state)
        self.assertEqual(self.app.sidebar.radio[0].options[0], "Dashboard")

    def test_login_and_local_sign_out(self):
        del self.app.session_state["supabase_tokens"]
        self.app.run()
        self.app.text_input(key="login_email").set_value("teacher@example.edu")
        self.app.text_input(key="login_password").set_value("valid-password")
        self.app.button(key="login_submit").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertIn("Teachers", self.app.sidebar.radio[0].options)
        self.app.button(key="sign_out").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(self.fake.auth.signout_options, {"scope": "local"})
        self.assertNotIn("supabase_tokens", self.app.session_state)
        self.assertTrue(self.app.text_input(key="login_email"))

    def test_unconfigured_auth_blocks_access_and_disables_forms(self):
        with patch(
            "auth.get_supabase_client",
            return_value=(None, "Supabase is not configured for this test."),
        ):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
        self.assertEqual(len(app.exception), 0)
        self.assertFalse(app.sidebar.radio)
        self.assertTrue(app.button(key="login_submit").disabled)
        self.assertTrue(app.button(key="register_submit").disabled)


if __name__ == "__main__":
    unittest.main()

import unittest
from pathlib import Path
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from cryptography.fernet import Fernet
from postgrest.exceptions import APIError
from streamlit.testing.v1 import AppTest
from supabase_auth.errors import AuthRetryableError, AuthWeakPasswordError

from face_engine import EMBEDDING_SIZE, GroupFace, PhotoError
from voice_engine import VOICE_EMBEDDING_SIZE, RecordingError


APP = Path(__file__).resolve().parents[1] / "app.py"


class FakeAuth:
    USER_BY_ROLE = {
        "Admin": ("user-001", "admin@example.edu", "Alex Morgan"),
        "Student": ("user-002", "aanya@example.edu", "Aanya Shah"),
        "Teacher": ("user-003", "priya@example.edu", "Priya Sharma"),
    }

    def __init__(self, client):
        self.client = client
        self.session = self._new_session()
        self.user = SimpleNamespace(
            id="user-001",
            email="admin@example.edu",
            user_metadata={"full_name": "Alex Morgan"},
            created_at="2026-01-01T00:00:00Z",
            banned_until=None,
        )
        self.confirm_email = False
        self.signup_payload = None
        self.signout_options = None
        self.verified_code = None
        self.reset_email = None
        self.new_password = None

    @staticmethod
    def _new_session():
        return SimpleNamespace(access_token="test-access", refresh_token="test-refresh")

    def set_role(self, role):
        user_id, email, name = self.USER_BY_ROLE[role]
        self.user.id = user_id
        self.user.email = email
        self.user.user_metadata = {"full_name": name}
        self.client.role = role
        self.client.current_user_id = user_id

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
        email = credentials["email"].casefold()
        role = (
            "Teacher" if email.startswith("teacher")
            else "Student" if email.startswith("student") or email.startswith("aanya")
            else "Admin"
        )
        self.set_role(role)
        self.session = self._new_session()
        return SimpleNamespace(session=self.session, user=self.user)

    def sign_up(self, credentials):
        self.signup_payload = credentials
        self.user.email = credentials["email"]
        self.user.user_metadata = credentials["options"]["data"]
        self.user.id = "user-004"
        self.client.role = "Student"
        self.client.current_user_id = self.user.id
        self.client.profiles.append({
            "id": self.user.id,
            "full_name": self.user.user_metadata["full_name"],
            "role": "Student",
            "is_active": True,
            "created_at": "2026-12-01T00:00:00Z",
        })
        self.session = None if self.confirm_email else self._new_session()
        return SimpleNamespace(session=self.session, user=self.user)

    def verify_otp(self, credentials):
        self.client.verified_code = credentials
        self.verified_code = credentials
        self.session = self._new_session()
        return SimpleNamespace(session=self.session, user=self.user)

    def reset_password_for_email(self, email):
        self.reset_email = email

    def update_user(self, attributes):
        self.new_password = attributes["password"]
        return SimpleNamespace(user=self.user)

    def resend(self, credentials):
        self.client.resent_to = credentials["email"]

    def sign_out(self, options):
        self.signout_options = options
        self.session = None


class FakeQuery:
    def __init__(self, client, table):
        self.client = client
        self.table_name = table
        self.selected_fields = None
        self.filters = []
        self.orders = []
        self.window = slice(None)
        self.action = "select"
        self.payload = None
        self.single = False

    def select(self, fields):
        self.selected_fields = fields
        return self

    def eq(self, field, value):
        self.filters.append((field, value))
        return self

    def in_(self, field, values):
        self.filters.append((field, set(values)))
        return self

    def order(self, field, desc=False):
        self.orders.append((field, desc))
        return self

    def gte(self, field, value):
        self.filters.append((field, lambda actual: actual >= value))
        return self

    def lte(self, field, value):
        self.filters.append((field, lambda actual: actual <= value))
        return self

    def range(self, start, end):
        self.window = slice(start, end + 1)
        return self

    def limit(self, count):
        self.window = slice(count)
        return self

    def maybe_single(self):
        self.single = True
        return self

    def insert(self, payload):
        self.action = "insert"
        self.payload = payload
        return self

    def update(self, payload):
        self.action = "update"
        self.payload = payload
        return self

    def delete(self):
        self.action = "delete"
        return self

    def _matches(self, row):
        for field, value in self.filters:
            if callable(value):
                if not value(row.get(field)):
                    return False
            elif isinstance(value, set):
                if row.get(field) not in value:
                    return False
            elif row.get(field) != value:
                return False
        return True

    def _visible_rows(self):
        if self.table_name.startswith("attendance_"):
            rows = self.client.visible_attendance(self.table_name)
            return [row for row in rows if self._matches(row)]
        rows = self.client.tables[self.table_name]
        if self.client.role == "Admin":
            visible = list(rows)
        elif self.table_name == "profiles":
            visible = [
                row for row in rows
                if row["id"] == self.client.current_user_id
            ]
        elif self.table_name == "teachers":
            visible = [
                row for row in rows
                if row.get("profile_id") == self.client.current_user_id
            ]
        elif self.table_name == "students":
            if self.client.role == "Student":
                visible = [
                    row for row in rows
                    if row.get("profile_id") == self.client.current_user_id
                ]
            else:
                assigned = self.client.assigned_class_ids()
                visible = [row for row in rows if row.get("class_id") in assigned]
        elif self.table_name == "classes":
            if self.client.role == "Student":
                student = next(
                    (row for row in self.client.tables["students"]
                     if row.get("profile_id") == self.client.current_user_id),
                    None,
                )
                visible = [
                    row for row in rows
                    if student and row["id"] == student.get("class_id")
                ]
            else:
                assigned = self.client.assigned_class_ids()
                visible = [row for row in rows if row["id"] in assigned]
        elif self.table_name == "subjects":
            if self.client.role == "Student":
                student = next(
                    (row for row in self.client.tables["students"]
                     if row.get("profile_id") == self.client.current_user_id),
                    None,
                )
                visible = [
                    row for row in rows
                    if student and row.get("class_id") == student.get("class_id")
                ]
            else:
                assigned = self.client.assigned_class_ids()
                visible = [row for row in rows if row.get("class_id") in assigned]
        else:
            visible = []
        return [row for row in visible if self._matches(row)]

    def execute(self):
        rows = self.client.tables.get(self.table_name)
        if self.action == "select":
            visible = self._visible_rows()
            if self.table_name == "profiles" and not self.client.active:
                visible = [
                    {**row, "is_active": False}
                    if row["id"] == self.client.current_user_id else row
                    for row in visible
                ]
            for field, descending in reversed(self.orders):
                visible.sort(key=lambda row: row.get(field) or "", reverse=descending)
            result = [dict(row) for row in visible[self.window]]
            if self.single:
                return SimpleNamespace(data=result[0] if result else None)
            return SimpleNamespace(data=result)

        if self.client.role != "Admin":
            raise AssertionError("Only Admins may mutate academic records in the test client.")
        if self.action == "insert":
            values = dict(self.payload)
            values["id"] = f"new-{len(rows) + 1:03d}"
            values.setdefault("created_at", "2026-02-01T00:00:00Z")
            rows.append(values)
            return SimpleNamespace(data=[dict(values)])

        targets = [row for row in rows if self._matches(row)]
        if self.action == "update":
            for row in targets:
                row.update(self.payload)
            return SimpleNamespace(data=[dict(row) for row in targets])

        self.client.tables[self.table_name] = [
            row for row in rows if row not in targets
        ]
        if self.table_name == "attendance_sessions":
            deleted = {row["id"] for row in targets}
            for table in ("attendance_records", "attendance_changes"):
                self.client.tables[table] = [
                    row for row in self.client.tables[table] if row["session_id"] not in deleted
                ]
        return SimpleNamespace(data=[dict(row) for row in targets])


class FakeRPC:
    def __init__(self, client, name, params):
        self.window = slice(None)
        self.client = client
        self.name = name
        self.params = params

    def order(self, _field):
        return self

    def range(self, start, end):
        self.window = slice(start, end + 1)
        return self

    def execute(self):
        self.client.rpc_calls.append((self.name, self.params))
        if hasattr(self.client, self.name):
            data = getattr(self.client, self.name)(**self.params)
            return SimpleNamespace(data=data[self.window] if isinstance(data, list) else data)
        target = next(
            profile for profile in self.client.profiles
            if profile["id"] == self.params["target_user_id"]
        )
        if self.name == "admin_set_profile_role":
            target["role"] = self.params["new_role"]
        elif self.name == "admin_set_profile_active":
            target["is_active"] = self.params["new_is_active"]
        return SimpleNamespace(data=None)


class FakeClient:
    def __init__(self):
        self.role = "Admin"
        self.active = True
        self.current_user_id = "user-001"
        self.auth = FakeAuth(self)
        self.verified_code = None
        self.resent_to = None
        self.rpc_calls = []
        self.profiles = [
            {"id": "user-001", "full_name": "Alex Morgan", "role": "Admin", "is_active": True, "created_at": "2026-01-01T00:00:00Z"},
            {"id": "user-002", "full_name": "Aanya Shah", "role": "Student", "is_active": True, "created_at": "2026-01-02T00:00:00Z"},
            {"id": "user-003", "full_name": "Priya Sharma", "role": "Teacher", "is_active": True, "created_at": "2026-01-03T00:00:00Z"},
        ]
        self.tables = {
            "profiles": self.profiles,
            "teachers": [
                {"id": "teacher-001", "profile_id": "user-003", "employee_number": "T001", "full_name": "Priya Sharma", "email": "priya@example.edu", "phone": None, "created_at": "2026-01-03T00:00:00Z"},
            ],
            "classes": [
                {"id": "class-10a", "class_name": "10-A", "grade_level": "10", "section": "A", "room": "101", "description": None, "class_teacher_id": "teacher-001", "created_at": "2026-01-01T00:00:00Z"},
                {"id": "class-11a", "class_name": "11-A", "grade_level": "11", "section": "A", "room": "201", "description": None, "class_teacher_id": None, "created_at": "2026-01-02T00:00:00Z"},
            ],
            "students": [
                {"id": "student-001", "student_number": "ST001", "profile_id": "user-002", "full_name": "Aanya Shah", "email": "aanya@example.edu", "phone": None, "class_id": "class-10a", "roll_number": "1", "enrollment_date": "2026-01-01", "created_at": "2026-01-01T00:00:00Z"},
                {"id": "student-002", "student_number": "ST002", "profile_id": None, "full_name": "Demo Student", "email": "demo@example.edu", "phone": None, "class_id": "class-11a", "roll_number": "2", "enrollment_date": "2026-01-02", "created_at": "2026-01-02T00:00:00Z"},
            ],
            "subjects": [
                {"id": "subject-001", "subject_name": "English", "subject_code": "ENG", "class_id": "class-10a", "teacher_id": "teacher-001", "description": None, "created_at": "2026-01-01T00:00:00Z"},
                {"id": "subject-002", "subject_name": "Mathematics", "subject_code": "MATH", "class_id": "class-11a", "teacher_id": "teacher-001", "description": None, "created_at": "2026-01-02T00:00:00Z"},
            ],
            "face_templates": [],
            "voice_templates": [],
            "attendance_sessions": [],
            "attendance_records": [],
            "attendance_changes": [],
        }
        self.users = [
            self.auth.user,
            SimpleNamespace(id="user-002", email="aanya@example.edu", created_at="2026-01-02T00:00:00Z", banned_until=None),
            SimpleNamespace(id="user-003", email="priya@example.edu", created_at="2026-01-03T00:00:00Z", banned_until=None),
        ]

    def assigned_class_ids(self):
        teacher = next(
            (row for row in self.tables["teachers"]
             if row.get("profile_id") == self.current_user_id),
            None,
        )
        if teacher is None:
            return set()
        assigned = {
            row["id"] for row in self.tables["classes"]
            if row.get("class_teacher_id") == teacher["id"]
        }
        assigned.update(
            row["class_id"] for row in self.tables["subjects"]
            if row.get("teacher_id") == teacher["id"]
        )
        return assigned

    TODAY = "2026-02-02"

    def can_take(self, subject_id):
        subject = next(row for row in self.tables["subjects"] if row["id"] == subject_id)
        led = next(row for row in self.tables["classes"] if row["id"] == subject["class_id"])
        own = {
            row["id"] for row in self.tables["teachers"]
            if row.get("profile_id") == self.current_user_id
        }
        return self.role == "Admin" or bool(own & {subject["teacher_id"], led["class_teacher_id"]})

    def school_today(self):
        return self.TODAY

    def attendance_voice_templates(self, target_subject_id, target_model):
        return self.attendance_face_templates(target_subject_id, target_model, "voice_templates")

    def attendance_face_templates(self, target_subject_id, target_model, table="face_templates"):
        if not self.can_take(target_subject_id):
            return []
        subject = next(row for row in self.tables["subjects"] if row["id"] == target_subject_id)
        members = {row["id"] for row in self.tables["students"] if row["class_id"] == subject["class_id"]}
        return [
            row for row in self.tables[table]
            if row["student_id"] in members and row["model_name"] == target_model
        ]

    def save_attendance(self, target_subject_id, target_date, expected_version, entries):
        """A simple stand-in. The real rules are in schema.sql."""
        sessions, records = self.tables["attendance_sessions"], self.tables["attendance_records"]
        session = next(
            (row for row in sessions
             if (row["subject_id"], row["session_date"]) == (target_subject_id, target_date)),
            None,
        )
        if not self.can_take(target_subject_id):
            raise APIError({"code": "42501", "message": "denied"})
        if (session["version"] if session else 0) != expected_version:
            raise APIError({"code": "SA409", "message": "conflict"})
        if session is None:
            subject = next(row for row in self.tables["subjects"] if row["id"] == target_subject_id)
            session = {
                "id": f"session-{len(sessions) + 1}", "subject_id": target_subject_id,
                "class_id": subject["class_id"], "session_date": target_date, "version": 0,
                "taken_by": self.current_user_id,
            }
            sessions.append(session)
        session.update(version=session["version"] + 1, updated_by=self.current_user_id,
                       updated_at="2026-02-02T04:00:00+00:00")
        for entry in entries:
            old = next((row for row in records if row["session_id"] == session["id"]
                        and row["student_id"] == entry["student_id"]), None)
            if session["version"] > 1 and (old or {}).get("status") != entry["status"]:
                self.tables["attendance_changes"].append({
                    "id": f"change-{len(self.tables['attendance_changes']) + 1}",
                    "session_id": session["id"], "student_id": entry["student_id"],
                    "old_status": old and old["status"], "new_status": entry["status"],
                    "changed_by": self.current_user_id, "changed_at": session["updated_at"],
                })
            if old is None:
                records.append({"id": f"record-{len(records) + 1}", "session_id": session["id"], **entry})
            elif old["status"] != entry["status"]:
                old.update(entry)
        return session["version"]

    def attendance_student_totals(self, start_date, end_date, target_class_id, target_subject_id):
        totals = {}
        for row in self.visible_attendance("attendance_details"):
            if (
                start_date <= row["session_date"] <= end_date
                and target_class_id in (None, row["class_id"])
                and target_subject_id in (None, row["subject_id"])
            ):
                total = totals.setdefault(row["student_id"], {
                    "student_id": row["student_id"], "present": 0, "late": 0, "absent": 0, "excused": 0,
                })
                total[row["status"].lower()] += 1
        return [totals[key] for key in sorted(totals)]

    def visible_attendance(self, name):
        sessions = {row["id"]: row for row in self.tables["attendance_sessions"]}
        own = {
            row["id"] for row in self.tables["students"]
            if self.role == "Student" and row.get("profile_id") == self.current_user_id
        }
        records = [
            row for row in self.tables["attendance_records"]
            if row["student_id"] in own
            or self.role != "Student" and self.can_take(sessions[row["session_id"]]["subject_id"])
        ]
        if name == "attendance_changes":
            return list(self.tables[name]) if self.role == "Admin" else []
        if name == "attendance_details":
            fields = ("class_id", "subject_id", "session_date")
            return [
                {**row, **{field: sessions[row["session_id"]][field] for field in fields}}
                for row in records
            ]
        rows = []
        for session in sessions.values():
            statuses = [row["status"] for row in records if row["session_id"] == session["id"]]
            if statuses:
                rows.append({**session, **{
                    status.lower(): statuses.count(status)
                    for status in ("Present", "Late", "Absent", "Excused")
                }})
        return rows

    def table(self, name):
        if name not in (*self.tables, "attendance_summary", "attendance_details"):
            raise AssertionError(f"Unexpected table: {name}")
        return FakeQuery(self, name)

    def rpc(self, name, params):
        return FakeRPC(self, name, params)


class FakeAdminAuth:
    def __init__(self, users):
        self.users = users
        self.updated_users = []

    def list_users(self, page, per_page):
        start = (page - 1) * per_page
        return self.users[start:start + per_page]

    def update_user_by_id(self, user_id, attributes):
        self.updated_users.append((user_id, attributes))
        account = next(user for user in self.users if user.id == user_id)
        account.banned_until = (
            "2126-01-01T00:00:00Z"
            if attributes["ban_duration"] != "none"
            else None
        )
        return SimpleNamespace(user=account)


class FakeAdminClient:
    def __init__(self, users):
        self.auth = SimpleNamespace(admin=FakeAdminAuth(users))


class FakeFaceEngine:
    """Photo bytes name the person, so tests need no real faces or models."""

    def embed_single_face(self, data):
        if data == b"blurry":
            raise PhotoError("The photo is blurry.")
        vector = np.zeros(EMBEDDING_SIZE, dtype=np.float32)
        vector[data[0]] = 1
        return vector

    def read_group_photo(self, data):
        """Each byte is one person; a space is a face too small to use."""
        faces = [
            GroupFace((10 * index, 10, 8, 8), None if person == 32 else self.embed_single_face([person]))
            for index, person in enumerate(data)
        ]
        return np.zeros((40, 200, 3), np.uint8), faces


class FakeVoiceEngine:
    """Audio bytes name the speaker, so tests need no real voices or models."""

    def embed_recording(self, data, _min_seconds=1.0):
        if data == b"noise":
            raise RecordingError("There is too much background noise.")
        vector = np.zeros(VOICE_EMBEDDING_SIZE, dtype=np.float32)
        vector[data[0]] = 1
        return vector


class PrototypeTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeClient()
        self.admin_fake = FakeAdminClient(self.fake.users)
        self.client_patch = patch(
            "database.supabase_client.get_supabase_client",
            return_value=(self.fake, None),
        )
        self.admin_patch = patch(
            "admin_ui.get_supabase_admin_client", return_value=(self.admin_fake, None)
        )
        self.client_patch.start()
        self.admin_patch.start()
        self.photo = None
        self.photo_count = 0
        for target in (
            patch("face_ui.load_engine", return_value=FakeFaceEngine()),
            patch("voice_ui.load_voice_engine", return_value=FakeVoiceEngine()),
            patch("voice_ui.st.audio_input", side_effect=self.take_photo),
            patch("face_ui.st.camera_input", side_effect=self.take_photo),
            patch.dict("os.environ", {"FACE_ENCRYPTION_KEY": Fernet.generate_key().decode()}),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.addCleanup(self.client_patch.stop)
        self.addCleanup(self.admin_patch.stop)
        self.app = AppTest.from_file(str(APP), default_timeout=20)
        self.app.session_state["supabase_tokens"] = {
            "access_token": "test-access",
            "refresh_token": "test-refresh",
        }
        self.app.run()
        self.assertEqual(len(self.app.exception), 0)

    def take_photo(self, *_args, **_kwargs):
        photo, self.photo = self.photo, None
        if photo is None:
            return None
        self.photo_count += 1
        return SimpleNamespace(getvalue=lambda: photo, file_id=f"photo-{self.photo_count}")

    def photograph(self, *photos):
        for photo in photos:
            self.photo = photo
            self.app.run()
            self.assertEqual(len(self.app.exception), 0)

    def give_consent(self):
        next(c for c in self.app.checkbox if c.label.startswith("They agreed")).check().run()

    def register_voice(self, student_id, person):
        self.navigate("Voice Registration")
        self.app.selectbox(key="voice_student").set_value(student_id).run()
        self.give_consent()
        self.photograph(person, person, person)
        self.app.button(key="voice_save").click().run()
        self.assertEqual(len(self.app.exception), 0)

    def register_face(self, student_id, person):
        self.app.selectbox(key="face_student").set_value(student_id).run()
        self.give_consent()
        self.photograph(person, person, person)

    def navigate(self, page):
        self.app.sidebar.radio(key=f"navigation_{self.fake.role}").set_value(page).run()
        self.assertEqual(len(self.app.exception), 0)

    def select_role(self, role):
        self.fake.auth.set_role(role)
        self.app.run()
        self.assertEqual(len(self.app.exception), 0)

    def test_every_page_and_role_renders(self):
        for role in ("Admin", "Teacher", "Student"):
            self.select_role(role)
            options = list(self.app.sidebar.radio[0].options)
            if role == "Student":
                self.assertNotIn("Students", options)
                self.assertNotIn("Teachers", options)
                self.assertIn("My Profile", options)
            if role == "Teacher":
                self.assertIn("Students", options)
                self.assertNotIn("Teachers", options)
                self.assertNotIn("User Management", options)
                self.assertNotIn("Face Registration", options)
                self.assertNotIn("Voice Registration", options)
            if role == "Admin":
                self.assertIn("User Management", options)
            for page in options:
                with self.subTest(role=role, page=page):
                    self.navigate(page)
                    if page in ("Attendance Records", "Reports & Analytics", "Dashboard"):
                        self.assertTrue(any("No attendance" in item.value for item in self.app.info))

    def test_teacher_data_is_limited_to_assigned_classes(self):
        self.select_role("Teacher")
        self.navigate("Students")
        frame = self.app.dataframe[0].value
        self.assertEqual(set(frame["Full name"]), {"Aanya Shah", "Demo Student"})
        self.navigate("Classes & Subjects")
        classes = self.app.dataframe[0].value
        self.assertEqual(set(classes["Class"]), {"10-A", "11-A"})

    def test_student_profile_is_limited_to_own_academic_record(self):
        self.select_role("Student")
        self.navigate("My Profile")
        self.assertTrue(any("10-A" in item.value for item in self.app.markdown))
        self.assertTrue(any("English" in item.value for item in self.app.markdown))
        self.navigate("Classes & Subjects")
        class_frame = self.app.dataframe[0].value
        self.assertEqual(set(class_frame["Class"]), {"10-A"})
        subject_frame = self.app.dataframe[1].value
        self.assertEqual(set(subject_frame["Subject"]), {"English"})

    def test_admin_student_form_validates_and_persists_record(self):
        self.navigate("Students")
        next(button for button in self.app.button if button.label == "Add student").click().run()
        self.assertIn("full name and student number", self.app.error[0].value)

        self.app.text_input(key="student_name_new").set_value("New Student")
        self.app.text_input(key="student_number_new").set_value("ST003")
        self.app.text_input(key="student_email_new").set_value("not-an-email")
        next(button for button in self.app.button if button.label == "Add student").click().run()
        self.assertIn("valid email", self.app.error[0].value)

        self.app.text_input(key="student_email_new").set_value("new@example.edu")
        next(button for button in self.app.button if button.label == "Add student").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(len(self.fake.tables["students"]), 3)
        self.assertIn("New Student", set(self.app.dataframe[0].value["Full name"]))

    def test_edit_forms_load_and_save_the_selected_record(self):
        self.fake.tables["teachers"].append({
            "id": "teacher-002", "profile_id": None, "employee_number": "T002",
            "full_name": "Ravi Rai", "email": "ravi@example.edu", "phone": None,
            "created_at": "2026-01-04T00:00:00Z",
        })
        cases = [
            ("Students", "students", "edit_student_record", "student-001", "student-002",
             "Full name", "full_name", "Save student changes"),
            ("Teachers", "teachers", "edit_teacher_record", "teacher-001", "teacher-002",
             "Full name", "full_name", "Save teacher changes"),
            ("Classes & Subjects", "classes", "edit_class_record", "class-10a", "class-11a",
             "Class name", "class_name", "Save class changes"),
            ("Classes & Subjects", "subjects", "edit_subject_record", "subject-001", "subject-002",
             "Subject name", "subject_name", "Save subject changes"),
        ]
        for page, table, selector, first_id, second_id, label, field, save in cases:
            with self.subTest(table=table):
                self.navigate(page)
                self.app.selectbox(key=selector).set_value(first_id).run()
                self.app.selectbox(key=selector).set_value(second_id).run()
                rows = {row["id"]: row for row in self.fake.tables[table]}
                first_before = dict(rows[first_id])
                second_before = dict(rows[second_id])

                # The Add form renders first, so the Edit form's field is the last match.
                name_input = [w for w in self.app.text_input if w.label == label][-1]
                self.assertEqual(name_input.value, second_before[field])

                name_input.set_value("Renamed")
                next(b for b in self.app.button if b.label == save).click().run()
                self.assertEqual(len(self.app.exception), 0)
                rows = {row["id"]: row for row in self.fake.tables[table]}
                self.assertEqual(rows[first_id], first_before)
                changed = {
                    key for key, value in second_before.items()
                    if (rows[second_id].get(key) or None) != (value or None)
                }
                self.assertEqual(changed, {field})

    def test_face_registration_needs_consent_and_three_good_photos(self):
        faces = self.fake.tables["face_templates"]
        self.navigate("Face Registration")
        self.photograph(b"A")
        self.assertEqual(self.app.session_state["face_capture"]["embeddings"], [])

        self.photo = None
        self.give_consent()
        self.photograph(b"blurry")
        self.assertIn("blurry", self.app.error[0].value)
        self.photograph(b"A", b"B")
        self.assertIn("same person", self.app.error[0].value)
        self.photograph(b"A", b"A")
        self.assertEqual(faces, [])
        self.app.button(key="face_save").click().run()

        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(
            (faces[0]["student_id"], faces[0]["registered_by"], faces[0]["photo_count"]),
            ("student-001", "user-001", 3),
        )
        self.assertEqual(self.app.session_state["face_capture"]["embeddings"], [])
        self.assertFalse(next(c for c in self.app.checkbox if c.label.startswith("They agreed")).value)

    def test_switching_student_discards_earlier_photos(self):
        self.navigate("Face Registration")
        self.give_consent()
        self.photograph(b"A", b"A")
        self.app.selectbox(key="face_student").set_value("student-002").run()
        capture = self.app.session_state["face_capture"]
        self.assertEqual((capture["student_id"], capture["embeddings"]), ("student-002", []))

    def test_same_face_for_two_students_needs_confirmation(self):
        self.navigate("Face Registration")
        self.register_face("student-001", b"A")
        self.app.button(key="face_save").click().run()
        self.register_face("student-002", b"A")
        self.assertIn("Aanya Shah", self.app.warning[0].value)
        self.assertTrue(self.app.button(key="face_save").disabled)
        next(c for c in self.app.checkbox if c.label.startswith("I checked")).check().run()
        self.assertFalse(self.app.button(key="face_save").disabled)

    def test_match_and_delete_a_registered_face(self):
        self.navigate("Face Registration")
        self.register_face("student-001", b"A")
        self.app.button(key="face_save").click().run()
        self.app.radio(key="face_view").set_value("Test match").run()
        self.photograph(b"A")
        self.assertIn("1 of 1", self.app.success[0].value)
        self.photograph(b"B")
        self.assertIn("0 of 1", self.app.warning[0].value)
        self.photograph(b"B AA")
        self.assertIn("1 of 4", self.app.success[0].value)
        self.assertEqual(
            list(self.app.dataframe[0].value["Result"]),
            ["Not recognised", "Too small to check", "Aanya Shah · ST001", "Not recognised"],
        )

        self.app.radio(key="face_view").set_value("Registered faces").run()
        self.assertEqual(list(self.app.dataframe[0].value["Face"]), ["Registered", "Not registered"])
        delete = next(b for b in self.app.button if b.label == "Delete face")
        delete.click().run()
        self.assertEqual(len(self.fake.tables["face_templates"]), 1)
        self.app.checkbox(key="face_delete_student-001").check()
        next(b for b in self.app.button if b.label == "Delete face").click().run()
        self.assertEqual(self.fake.tables["face_templates"], [])

    def test_voice_registration_needs_consent_and_one_speaker(self):
        self.navigate("Voice Registration")
        self.photograph(b"A")
        self.assertEqual(self.app.session_state["voice_capture"]["embeddings"], [])
        self.photo = None
        self.give_consent()
        self.photograph(b"noise")
        self.assertIn("background noise", self.app.error[0].value)
        self.photograph(b"A", b"B")
        self.assertIn("same person", self.app.error[0].value)
        self.photograph(b"A", b"A")
        self.app.button(key="voice_save").click().run()
        voice, = self.fake.tables["voice_templates"]
        self.assertEqual(
            (voice["student_id"], voice["registered_by"], voice["recording_count"]),
            ("student-001", "user-001", 3),
        )
        self.assertEqual(self.fake.tables["face_templates"], [])

    def test_voice_match_duplicate_warning_and_delete(self):
        self.register_voice("student-001", b"A")
        self.app.selectbox(key="voice_student").set_value("student-002").run()
        self.give_consent()
        self.photograph(b"A", b"A", b"A")
        self.assertIn("Aanya Shah", self.app.warning[0].value)
        self.assertTrue(self.app.button(key="voice_save").disabled)

        self.app.radio(key="voice_view").set_value("Test match").run()
        self.photograph(b"A")
        self.assertIn("Aanya Shah", self.app.success[0].value)
        self.photograph(b"B")
        self.assertIn("No confident match", self.app.warning[0].value)

        self.app.radio(key="voice_view").set_value("Registered voices").run()
        self.assertEqual(list(self.app.dataframe[0].value["Voice"]), ["Registered", "Not registered"])
        self.app.checkbox(key="voice_delete_student-001").check()
        next(b for b in self.app.button if b.label == "Delete voice").click().run()
        self.assertEqual(self.fake.tables["voice_templates"], [])

    def test_missing_face_key_is_explained(self):
        with patch.dict("os.environ", {"FACE_ENCRYPTION_KEY": "bad"}):
            self.navigate("Face Registration")
        self.assertIn("encryption key", self.app.error[0].value)

    def add_classmates(self):
        """Class 10-A gets three students; Aanya and Bina have registered faces."""
        for number, name in ((3, "Bina Rai"), (4, "Chetan Lama")):
            self.fake.tables["students"].append({
                "id": f"student-00{number}", "student_number": f"ST00{number}", "profile_id": None,
                "full_name": name, "email": None, "phone": None, "class_id": "class-10a",
                "roll_number": str(number), "enrollment_date": "2026-01-01", "created_at": "2026-01-01",
            })
        self.navigate("Face Registration")
        for student_id, person in (("student-001", b"A"), ("student-003", b"B")):
            self.register_face(student_id, person)
            self.app.button(key="face_save").click().run()

    def open_attendance(self, role="Teacher", subject="subject-001"):
        self.select_role(role)
        self.navigate("Face Attendance")
        self.app.selectbox(key="attendance_subject").set_value(subject).run()
        self.assertEqual(len(self.app.exception), 0)

    def status(self, student_id):
        number = self.app.session_state["attendance_draft"]["round"]
        return self.app.radio(key=f"attendance_{number}_{student_id}")

    def saved_statuses(self):
        return {
            row["student_id"]: (row["status"], row["method"])
            for row in self.fake.tables["attendance_records"]
        }

    def test_teacher_takes_attendance_from_photos(self):
        self.add_classmates()
        self.open_attendance()
        self.assertTrue(self.app.button(key="attendance_save").disabled)

        self.photograph(b"AZ")
        self.assertIn("1 of 2", self.app.success[0].value)
        self.assertEqual(self.status("student-001").value, "Present")
        self.assertIsNone(self.status("student-003").value)
        self.photograph(b"AB")
        self.assertEqual(self.status("student-003").value, "Present")

        # The teacher's own choice is not undone by another photo.
        self.status("student-001").set_value("Late").run()
        self.photograph(b"A")
        self.assertEqual(self.status("student-001").value, "Late")
        self.assertTrue(self.app.button(key="attendance_save").disabled)
        self.app.button(key="attendance_mark_absent").click().run()
        self.assertEqual(self.app.metric[4].value, "0")
        self.app.button(key="attendance_save").click().run()

        self.assertEqual(len(self.app.exception), 0)
        self.assertIn("Saved attendance", self.app.success[0].value)
        self.assertIn("By hand", [radio.value for radio in self.app.radio])
        self.assertEqual(self.saved_statuses(), {
            "student-001": ("Late", "Manual"),
            "student-003": ("Present", "Face"),
            "student-004": ("Absent", "Manual"),
        })

    def test_saved_attendance_can_be_corrected_and_is_logged(self):
        self.add_classmates()
        self.open_attendance()
        self.photograph(b"AB")
        self.app.button(key="attendance_mark_absent").click().run()
        self.app.button(key="attendance_save").click().run()
        self.assertTrue(self.app.button(key="attendance_save").disabled)
        self.status("student-004").set_value("Excused").run()
        self.app.button(key="attendance_save").click().run()
        self.assertEqual(self.saved_statuses()["student-004"], ("Excused", "Manual"))
        self.assertEqual(self.saved_statuses()["student-001"], ("Present", "Face"))
        change = self.fake.tables["attendance_changes"]
        self.assertEqual(
            [(row["student_id"], row["old_status"], row["new_status"], row["changed_by"]) for row in change],
            [("student-004", "Absent", "Excused", "user-003")],
        )

    def tool(self, page, value):
        number = self.app.session_state["attendance_draft"]["round"]
        self.app.radio(key=f"attendance_tool_{page}_{number}").set_value(value).run()

    def test_voice_roll_call_calls_each_waiting_student(self):
        self.add_classmates()
        self.register_voice("student-001", b"A")
        self.register_voice("student-003", b"B")
        self.select_role("Teacher")
        self.navigate("Voice Attendance")
        self.assertTrue(any("Call: Aanya" in item.value for item in self.app.markdown))

        # A friend answers for Aanya, then there is noise, then she answers herself.
        self.photograph(b"B")
        self.assertIn("more like Bina", self.app.warning[0].value)
        self.photograph(b"noise")
        self.assertIn("background noise", self.app.warning[0].value)
        self.photograph(b"Z")
        self.assertIn("did not match", self.app.warning[0].value)
        self.assertIsNone(self.status("student-001").value)
        self.photograph(b"A")
        self.assertEqual(self.status("student-001").value, "Present")

        self.assertTrue(any("Call: Bina" in item.value for item in self.app.markdown))
        self.app.button(key="roll_skip").click().run()
        self.assertTrue(any("Call: Chetan" in item.value for item in self.app.markdown))
        self.assertIn("No voice is registered", self.app.info[0].value)
        self.app.button(key="roll_Absent").click().run()
        self.app.button(key="roll_again").click().run()
        self.photograph(b"B")
        self.app.button(key="attendance_save").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(self.saved_statuses(), {
            "student-001": ("Present", "Voice"),
            "student-003": ("Present", "Voice"),
            "student-004": ("Absent", "Manual"),
        })

    def test_photos_and_voice_share_one_unsaved_list(self):
        self.add_classmates()
        self.register_voice("student-003", b"B")
        self.fake.tables["subjects"].append({
            "id": "subject-009", "subject_name": "Art", "subject_code": None, "class_id": "class-10a",
            "teacher_id": "teacher-001", "description": None, "created_at": "2026-01-01",
        })
        self.open_attendance()
        self.photograph(b"A")
        # English is not the first subject in the list, so it must be remembered.
        self.navigate("Voice Attendance")
        self.assertEqual(self.app.selectbox(key="attendance_subject").value, "subject-001")
        self.assertEqual(self.status("student-001").value, "Present")
        self.assertTrue(any("Call: Bina" in item.value for item in self.app.markdown))
        self.photograph(b"B")
        self.navigate("Face Attendance")
        self.app.button(key="attendance_mark_absent").click().run()
        self.app.button(key="attendance_save").click().run()
        self.assertEqual(self.saved_statuses(), {
            "student-001": ("Present", "Face"),
            "student-003": ("Present", "Voice"),
            "student-004": ("Absent", "Manual"),
        })

    def test_roll_call_works_by_hand_without_a_key(self):
        self.select_role("Teacher")
        with patch.dict("os.environ", {"FACE_ENCRYPTION_KEY": "bad"}):
            self.navigate("Voice Attendance")
            self.assertIn("by hand", self.app.error[0].value)
            self.app.button(key="roll_Late").click().run()
        self.assertEqual(self.status("student-001").value, "Late")

    def test_choices_survive_leaving_the_page_but_not_another_subject(self):
        self.add_classmates()
        self.open_attendance()
        self.status("student-004").set_value("Excused").run()
        self.navigate("Dashboard")
        self.navigate("Face Attendance")
        self.app.selectbox(key="attendance_subject").set_value("subject-001").run()
        self.assertEqual(self.status("student-004").value, "Excused")
        self.app.selectbox(key="attendance_subject").set_value("subject-002").run()
        self.app.selectbox(key="attendance_subject").set_value("subject-001").run()
        self.assertIsNone(self.status("student-004").value)

    def test_attendance_saved_by_someone_else_is_not_overwritten(self):
        self.open_attendance()
        self.status("student-001").set_value("Present").run()
        self.fake.save_attendance("subject-001", self.fake.TODAY, 0, [
            {"student_id": "student-001", "status": "Absent", "method": "Manual"},
        ])
        self.app.button(key="attendance_save").click().run()
        self.assertIn("someone else", self.app.warning[0].value)
        self.assertEqual(self.saved_statuses()["student-001"][0], "Absent")
        self.app.button(key="attendance_reload").click().run()
        self.assertEqual(self.status("student-001").value, "Absent")

    def test_only_an_admin_can_choose_another_day(self):
        self.open_attendance()
        self.assertFalse(self.app.date_input)
        self.open_attendance(role="Admin")
        self.app.date_input(key="attendance_date").set_value(date(2026, 1, 20)).run()
        self.status("student-001").set_value("Present").run()
        self.app.button(key="attendance_save").click().run()
        self.assertEqual(self.fake.tables["attendance_sessions"][0]["session_date"], "2026-01-20")

    def test_attendance_works_by_hand_when_faces_cannot_be_used(self):
        self.open_attendance()
        self.photograph(b"A")
        self.assertIn("No faces are registered", self.app.warning[0].value)
        with patch.dict("os.environ", {"FACE_ENCRYPTION_KEY": "bad"}):
            self.photograph(b"A")
        self.assertIn("by hand", self.app.error[0].value)
        self.status("student-001").set_value("Present").run()
        self.app.button(key="attendance_save").click().run()
        self.assertEqual(self.saved_statuses(), {"student-001": ("Present", "Manual")})

    def record(self, day, version=0, subject="subject-001", **statuses):
        """Save attendance directly, for example record("2026-01-20", s001="Late")."""
        self.fake.auth.set_role("Admin")
        self.fake.save_attendance(subject, day, version, [
            {"student_id": f"student-{key[1:]}", "status": status, "method": "Manual"}
            for key, status in statuses.items()
        ])

    def test_student_sees_only_their_own_attendance(self):
        self.add_classmates()
        self.record("2026-01-20", s001="Present", s003="Absent", s004="Absent")
        self.record("2026-01-21", s001="Absent", s003="Present", s004="Present")
        self.record("2025-11-01", s001="Present", s003="Present", s004="Present")
        self.select_role("Student")
        self.navigate("Attendance Records")
        self.assertEqual(self.app.metric[0].value, "50.0%")
        frame = self.app.dataframe[0].value
        self.assertEqual(list(frame["Date"]), ["2026-01-21", "2026-01-20"])
        self.assertEqual(list(frame["Status"]), ["Absent", "Present"])
        self.app.date_input(key="records_from").set_value(date(2025, 10, 1)).run()
        self.assertEqual(len(self.app.dataframe[0].value), 3)

    def test_teacher_sees_sessions_and_students_but_not_corrections(self):
        self.add_classmates()
        self.record("2026-01-20", s001="Present", s003="Absent", s004="Late")
        self.record("2026-01-20", version=1, s001="Present", s003="Late", s004="Late")
        self.select_role("Teacher")
        self.navigate("Attendance Records")
        row = self.app.dataframe[0].value.iloc[0]
        self.assertEqual((row["Class"], row["Present"], row["Late"], row["Absent"]), ("10-A", 1, 2, 0))
        self.assertEqual(len(self.app.dataframe[1].value), 3)
        self.assertEqual(len(self.app.dataframe), 2)
        self.assertFalse([b for b in self.app.button if b.label == "Delete attendance"])
        self.app.radio(key="records_view").set_value("By student").run()
        self.app.selectbox(key="records_student").set_value("student-003").run()
        self.assertEqual(self.app.metric[0].value, "100.0%")

    def test_admin_sees_corrections_and_can_delete_a_session(self):
        self.record("2026-01-20", s001="Absent")
        self.record("2026-01-20", version=1, s001="Present")
        self.select_role("Admin")
        self.navigate("Attendance Records")
        change = self.app.dataframe[2].value.iloc[0]
        self.assertEqual(
            (change["When"], change["From"], change["To"], change["Changed by"]),
            ("02 Feb 2026, 09:45", "Absent", "Present", "Alex Morgan"),
        )
        next(b for b in self.app.button if b.label == "Delete attendance").click().run()
        self.assertEqual(len(self.fake.tables["attendance_sessions"]), 1)
        self.app.checkbox(key="records_delete_session-1").check()
        next(b for b in self.app.button if b.label == "Delete attendance").click().run()
        self.assertEqual(self.fake.tables["attendance_sessions"], [])
        self.assertIn("Deleted", self.app.success[0].value)

    def record_two_weeks(self):
        """Six sessions: Aanya attends 5 of 6, Bina 2 of 6, and Chetan is excused once."""
        self.add_classmates()
        for number in range(6):
            self.record(
                f"2026-01-2{number}", s001="Absent" if number == 0 else "Present",
                s003="Late" if number < 2 else "Absent", s004="Excused" if number == 0 else "Present",
            )
        self.record("2026-01-20", subject="subject-002", s002="Absent")

    def test_report_shows_low_attendance_and_filters(self):
        self.record_two_weeks()
        self.select_role("Admin")
        self.navigate("Reports & Analytics")
        values = {item.label: item.value for item in self.app.metric}
        # 12 attended of 18 counted; the Excused record is left out.
        self.assertEqual((values["Attendance"], values["Sessions"], values["Excused"]), ("66.7%", "7", "1"))
        comparison = self.app.dataframe[0].value
        self.assertEqual(list(comparison["Class"]), ["11-A", "10-A"])
        low = self.app.dataframe[1].value
        self.assertEqual((list(low["Student"]), list(low["Attendance %"])), (["Bina Rai"], [33.3]))
        self.app.number_input(key="reports_limit").set_value(90).run()
        self.assertEqual(list(self.app.dataframe[1].value["Student"]), ["Bina Rai", "Aanya Shah"])

        self.app.selectbox(key="reports_class").set_value("class-11a").run()
        self.assertEqual({item.label: item.value for item in self.app.metric}["Attendance"], "0.0%")
        # One absence is not enough to be listed.
        self.assertIn("No student is below", self.app.success[0].value)
        self.app.date_input(key="reports_from").set_value(date(2026, 1, 25)).run()
        self.assertIn("No attendance", self.app.info[0].value)

    def test_teacher_and_student_reports_are_limited_to_their_own(self):
        self.record_two_weeks()
        self.fake.tables["subjects"][1]["teacher_id"] = None
        self.select_role("Teacher")
        self.navigate("Reports & Analytics")
        self.assertEqual(set(self.app.dataframe[0].value["Class"]), {"10-A"})

        self.select_role("Student")
        self.navigate("Reports & Analytics")
        values = {item.label: item.value for item in self.app.metric}
        self.assertEqual((values["Attendance"], values["Sessions"], values["Absent"]), ("83.3%", "6", "1"))
        self.assertEqual(len(self.app.dataframe), 1)
        self.assertFalse(self.app.warning)
        for row in self.fake.tables["attendance_records"][:12]:
            if row["student_id"] == "student-001":
                row["status"] = "Absent"
        self.app.run()
        self.assertIn("below 75%", self.app.warning[0].value)

    def test_dashboard_shows_todays_attendance(self):
        self.add_classmates()
        self.record(self.fake.TODAY, s001="Present", s003="Absent", s004="Excused")
        self.record("2026-01-31", s001="Present", s003="Present", s004="Present")
        self.select_role("Teacher")
        self.navigate("Dashboard")
        values = {item.label: item.value for item in self.app.metric}
        self.assertEqual(
            (values["Sessions today"], values["Attendance today"], values["Absent today"]),
            ("1", "50.0%", "1"),
        )
        self.assertEqual(list(self.app.dataframe[-1].value["Date"]), [self.fake.TODAY, "2026-01-31"])
        self.select_role("Student")
        self.navigate("Dashboard")
        self.assertEqual({item.label: item.value for item in self.app.metric}["Attendance"], "100.0%")

    def test_records_with_only_excused_sessions_show_no_percentage(self):
        self.record("2026-01-20", s001="Excused")
        self.select_role("Student")
        self.navigate("Attendance Records")
        self.assertEqual(self.app.metric[0].value, "No data")
        self.navigate("Reports & Analytics")
        self.assertTrue(any("excused" in item.value for item in self.app.info))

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
        self.assertNotIn("Students", self.app.sidebar.radio[0].options)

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
        self.app.text_input(key="signup_verification_code").set_value("12345678")
        self.app.button(key="verify_signup_submit").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(self.fake.verified_code["token"], "12345678")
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
        self.assertNotIn("Teachers", self.app.sidebar.radio[0].options)
        self.app.button(key="sign_out").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(self.fake.auth.signout_options, {"scope": "local"})
        self.assertNotIn("supabase_tokens", self.app.session_state)
        self.assertTrue(self.app.text_input(key="login_email"))

    def test_network_failure_keeps_session_and_recovers(self):
        with patch.object(self.fake.auth, "get_user", side_effect=AuthRetryableError("timed out", 0)):
            self.app.run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertIn("Could not reach Supabase", self.app.error[0].value)
        self.assertIn("supabase_tokens", self.app.session_state)
        self.app.run()
        self.assertTrue(self.app.sidebar.radio)

    def test_sign_in_network_failure_is_not_reported_as_bad_credentials(self):
        del self.app.session_state["supabase_tokens"]
        self.app.run()
        self.app.text_input(key="login_email").set_value("teacher@example.edu")
        self.app.text_input(key="login_password").set_value("valid-password")
        with patch.object(
            self.fake.auth, "sign_in_with_password", side_effect=AuthRetryableError("timed out", 0)
        ):
            self.app.button(key="login_submit").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertIn("Could not reach Supabase", self.app.error[0].value)

    def test_weak_password_is_reported_on_registration_and_reset(self):
        weak = AuthWeakPasswordError("weak", 422, ["pwned"])
        del self.app.session_state["supabase_tokens"]
        self.app.run()
        self.app.text_input(key="register_full_name").set_value("New Student")
        self.app.text_input(key="register_email").set_value("new@example.edu")
        self.app.text_input(key="register_password").set_value("password1234")
        self.app.text_input(key="register_confirm").set_value("password1234")
        with patch.object(self.fake.auth, "sign_up", side_effect=weak):
            self.app.button(key="register_submit").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertIn("password requirements", self.app.error[0].value)

        self.app.session_state["pending_reset_email"] = "aanya@example.edu"
        self.app.run()
        self.app.text_input(key="recovery_code").set_value("123456")
        self.app.text_input(key="recovery_password").set_value("password1234")
        self.app.text_input(key="recovery_password_confirm").set_value("password1234")
        with patch.object(self.fake.auth, "update_user", side_effect=weak):
            self.app.button(key="password_reset_complete_submit").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertIn("too weak", self.app.error[0].value)

    def test_user_management_handles_network_failure(self):
        with patch.object(
            self.admin_fake.auth.admin, "list_users", side_effect=AuthRetryableError("timed out", 0)
        ):
            self.navigate("User Management")
        self.assertIn("Could not load accounts", self.app.error[0].value)

    def test_demo_logins_appear_only_on_the_demo_site(self):
        del self.app.session_state["supabase_tokens"]
        self.app.run()
        self.assertFalse([b for b in self.app.button if b.label.startswith("Try as")])
        demo = {
            "teacher_email": "teacher@example.edu", "teacher_password": "shown-to-visitors",
            "student_email": "student@example.edu", "student_password": "shown-to-visitors",
        }
        with patch("auth_ui.read_secret", side_effect=lambda _section, key: demo.get(key, "")):
            self.app.run()
            self.assertFalse([b for b in self.app.button if b.key == "register_submit"])
            self.app.button(key="demo_teacher").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(self.fake.role, "Teacher")
        self.assertIn("Face Attendance", self.app.sidebar.radio[0].options)

    def test_unconfigured_auth_blocks_access_and_disables_forms(self):
        with patch(
            "database.supabase_client.get_supabase_client",
            return_value=(None, "Supabase is not configured for this test."),
        ):
            app = AppTest.from_file(str(APP), default_timeout=20).run()
        self.assertEqual(len(app.exception), 0)
        self.assertFalse(app.sidebar.radio)
        self.assertTrue(app.button(key="login_submit").disabled)
        self.assertTrue(app.button(key="register_submit").disabled)

    def test_password_reset_uses_email_recovery_code(self):
        del self.app.session_state["supabase_tokens"]
        self.app.run()
        self.app.text_input(key="password_reset_email").set_value("aanya@example.edu")
        self.app.button(key="password_reset_request_submit").click().run()
        self.assertEqual(self.fake.auth.reset_email, "aanya@example.edu")
        self.app.text_input(key="recovery_code").set_value("123456")
        self.app.text_input(key="recovery_password").set_value("new-strong-password")
        self.app.text_input(key="recovery_password_confirm").set_value("new-strong-password")
        self.app.button(key="password_reset_complete_submit").click().run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(self.fake.auth.verified_code["type"], "recovery")
        self.assertEqual(self.fake.auth.new_password, "new-strong-password")
        self.assertNotIn("pending_reset_email", self.app.session_state)
        self.assertTrue(self.app.success)

    def test_admin_can_promote_and_disable_another_account(self):
        self.navigate("User Management")
        self.app.selectbox(key="admin_role_target").set_value("user-002")
        self.app.selectbox(key="admin_new_role").set_value("Teacher")
        next(button for button in self.app.button if button.label == "Save role").click().run()
        self.assertEqual(self.fake.profiles[1]["role"], "Teacher")
        self.assertEqual(
            self.fake.rpc_calls[-1],
            ("admin_set_profile_role", {"target_user_id": "user-002", "new_role": "Teacher"}),
        )

        self.app.selectbox(key="admin_access_target").set_value("user-002")
        next(button for button in self.app.button if button.label == "Disable account").click().run()
        self.assertFalse(self.fake.profiles[1]["is_active"])
        self.assertEqual(
            self.admin_fake.auth.admin.updated_users[-1],
            ("user-002", {"ban_duration": "876000h"}),
        )

        next(button for button in self.app.button if button.label == "Re-enable account").click().run()
        self.assertTrue(self.fake.profiles[1]["is_active"])
        self.assertEqual(
            self.admin_fake.auth.admin.updated_users[-1],
            ("user-002", {"ban_duration": "none"}),
        )
        self.assertEqual(len(self.app.exception), 0)

    def test_disabled_profile_cannot_open_workspace(self):
        self.fake.active = False
        self.app.run()
        self.assertIn("This account has been disabled", self.app.error[0].value)
        self.assertNotIn("supabase_tokens", self.app.session_state)
        self.assertFalse(self.app.sidebar.radio)


if __name__ == "__main__":
    unittest.main()

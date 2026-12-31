import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from cryptography.fernet import Fernet
from streamlit.testing.v1 import AppTest
from supabase_auth.errors import AuthRetryableError, AuthWeakPasswordError

from face_engine import EMBEDDING_SIZE, GroupFace, PhotoError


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
        self.order_field = None
        self.descending = False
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
        self.order_field = field
        self.descending = desc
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
            if isinstance(value, set):
                if row.get(field) not in value:
                    return False
            elif row.get(field) != value:
                return False
        return True

    def _visible_rows(self):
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
        rows = self.client.tables[self.table_name]
        if self.action == "select":
            visible = self._visible_rows()
            if self.table_name == "profiles" and not self.client.active:
                visible = [
                    {**row, "is_active": False}
                    if row["id"] == self.client.current_user_id else row
                    for row in visible
                ]
            if self.order_field:
                visible.sort(
                    key=lambda row: row.get(self.order_field) or "",
                    reverse=self.descending,
                )
            result = [dict(row) for row in visible]
            return SimpleNamespace(data=(result[0] if result and self.single else result or None))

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
        return SimpleNamespace(data=[dict(row) for row in targets])


class FakeRPC:
    def __init__(self, client, name, params):
        self.client = client
        self.name = name
        self.params = params

    def execute(self):
        self.client.rpc_calls.append((self.name, self.params))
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

    def table(self, name):
        if name not in self.tables:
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
        for target in (
            patch("face_ui.load_engine", return_value=FakeFaceEngine()),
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
        return None if photo is None else SimpleNamespace(getvalue=lambda: photo)

    def photograph(self, *photos):
        for photo in photos:
            self.photo = photo
            self.app.run()
            self.assertEqual(len(self.app.exception), 0)

    def give_consent(self):
        next(c for c in self.app.checkbox if c.label.startswith("They agreed")).check().run()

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
            if role == "Admin":
                self.assertIn("User Management", options)
            for page in options:
                with self.subTest(role=role, page=page):
                    self.navigate(page)
                    if page in ("Face Attendance", "Voice Attendance"):
                        self.assertTrue(self.app.button[0].disabled)
                    if page in ("Attendance Records", "Reports & Analytics"):
                        self.assertTrue(self.app.info)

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

    def test_missing_face_key_is_explained(self):
        with patch.dict("os.environ", {"FACE_ENCRYPTION_KEY": "bad"}):
            self.navigate("Face Registration")
        self.assertIn("encryption key", self.app.error[0].value)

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

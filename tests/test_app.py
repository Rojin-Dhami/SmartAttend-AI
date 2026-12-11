import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

from demo_data import attendance_rate, create_demo_data, scoped_data


APP = Path(__file__).resolve().parents[1] / "app.py"


class PrototypeTests(unittest.TestCase):
    def setUp(self):
        self.app = AppTest.from_file(str(APP), default_timeout=20).run()

    def navigate(self, page):
        self.app.sidebar.radio[0].set_value(page).run()
        self.assertEqual(len(self.app.exception), 0)

    def test_every_page_and_role_renders(self):
        for role in ("Admin", "Teacher", "Student"):
            self.app.sidebar.selectbox[0].set_value(role).run()
            options = list(self.app.sidebar.radio[0].options)
            if role == "Student":
                self.assertEqual(options, ["Dashboard", "Attendance Records", "Reports & Analytics", "Settings"])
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


if __name__ == "__main__":
    unittest.main()

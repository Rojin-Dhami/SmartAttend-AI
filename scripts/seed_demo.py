"""Fill a separate demo Supabase project with invented data. Never use a real project.

Put the demo project's keys in .streamlit/secrets-demo.toml, then run from the project root:
    .venv/Scripts/python.exe -m scripts.seed_demo            Create, or add missing recent days
    .venv/Scripts/python.exe -m scripts.seed_demo --reset    Delete the demo data and start again

It writes two more files, which Git ignores:
    secrets-demo-hosted.toml   Paste this into the hosting site's Secrets box
    secrets-demo-admin.toml    The private demo Admin login
"""

import argparse
import random
import secrets
import tomllib
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet
from supabase import Client, create_client

from database.attendance import get_school_today, list_sessions, save_attendance


FOLDER = Path(__file__).resolve().parents[1] / ".streamlit"
REAL_FILE = "secrets.toml"
DEMO_FILE = "secrets-demo.toml"
HOSTED_FILE = "secrets-demo-hosted.toml"
ADMIN_FILE = "secrets-demo-admin.toml"

DAYS = 60
SATURDAY = 5
PREFIX = "DEMO-"
ACCOUNTS = {
    "Admin": ("demo.admin@example.com", "Demo Admin"),
    "Teacher": ("demo.teacher@example.com", "Anita Sharma"),
    "Student": ("demo.student@example.com", "Sita Gurung"),
}
TEACHERS = ["Anita Sharma", "Bikash Thapa", "Deepa Karki"]
# Class name, grade, class teacher, and subjects with their teachers (as list positions).
CLASSES = [
    ("Demo 10-A", "Grade 10", 0, {"English": 0, "Mathematics": 1, "Science": 2}),
    ("Demo 11-B", "Grade 11", 1, {"Physics": 0, "Computer Science": 1, "Nepali": 2}),
]
STUDENTS = [
    ["Sita Gurung", "Aarav Lama", "Bina Rai", "Chetan Shrestha", "Dipa Tamang", "Eshan Magar",
     "Gita Adhikari", "Hari Bhandari", "Isha Maharjan", "Jeevan Poudel", "Kabita Limbu",
     "Laxman Basnet"],
    ["Manisha KC", "Nabin Khadka", "Ojaswi Joshi", "Prakash Ghale", "Rachana Subedi",
     "Sagar Thakuri", "Tara Neupane", "Umesh Chaudhary", "Vidya Pandey", "Yogesh Bista",
     "Anju Dahal", "Roshan Karki"],
]
LOW_ATTENDANCE = {"Hari Bhandari", "Prakash Ghale"}


class DemoError(RuntimeError):
    """Raised when it is not safe or not possible to continue."""


def read_file(name: str) -> dict[str, Any]:
    path = FOLDER / name
    return tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def project_url(settings: dict[str, Any]) -> str:
    return str(settings.get("supabase", {}).get("url", "")).strip().rstrip("/").lower()


def check_settings(demo: dict[str, Any], real: dict[str, Any]) -> None:
    """Refuse to continue unless this is clearly a different project from the real one."""
    values = [
        project_url(demo),
        demo.get("supabase", {}).get("key", ""),
        demo.get("supabase_admin", {}).get("service_role_key", ""),
    ]
    if not all(values) or any("PASTE" in str(value).upper() for value in values):
        raise DemoError(f"Fill in the demo project's url and keys in .streamlit/{DEMO_FILE} first.")
    if project_url(demo) == project_url(real):
        raise DemoError("STOPPED: this is your real project. Use a separate demo project.")


def check_only_demo_data(admin: Client) -> None:
    """Refuse to continue if the project holds anything this script did not create."""
    emails = {email for email, _ in ACCOUNTS.values()}
    others = [user for user in admin.auth.admin.list_users(page=1, per_page=200) if user.email not in emails]
    numbers = [
        str(row[field])
        for table, field in (
            ("students", "student_number"), ("teachers", "employee_number"), ("classes", "class_name"),
        )
        for row in admin.table(table).select(field).execute().data
    ]
    if others or any(not number.upper().startswith("DEMO") for number in numbers):
        raise DemoError(
            "STOPPED: this project has accounts or records that are not demo data. Nothing was changed."
        )


def load_logins(hosted: dict[str, Any], private: dict[str, Any]) -> dict[str, str]:
    """Reuse the earlier passwords, so running the script again does not break the hosted app."""
    saved = {
        "Admin": private.get("demo_admin", {}).get("password"),
        "Teacher": hosted.get("demo", {}).get("teacher_password"),
        "Student": hosted.get("demo", {}).get("student_password"),
    }
    return {role: value or secrets.token_urlsafe(15) for role, value in saved.items()}


def write_files(demo: dict[str, Any], hosted: dict[str, Any], logins: dict[str, str]) -> None:
    key = hosted.get("face", {}).get("encryption_key") or Fernet.generate_key().decode()
    # The service-role key is left out on purpose: the hosted demo does not need it.
    (FOLDER / HOSTED_FILE).write_text(
        "[supabase]\n"
        f'url = "{demo["supabase"]["url"].strip()}"\n'
        f'key = "{demo["supabase"]["key"].strip()}"\n\n'
        f'[face]\nencryption_key = "{key}"\n\n'
        "# These two logins are shown to visitors.\n[demo]\n"
        f'teacher_email = "{ACCOUNTS["Teacher"][0]}"\nteacher_password = "{logins["Teacher"]}"\n'
        f'student_email = "{ACCOUNTS["Student"][0]}"\nstudent_password = "{logins["Student"]}"\n',
        encoding="utf-8",
    )
    (FOLDER / ADMIN_FILE).write_text(
        "# Private. Do not paste this into the hosting site or share it.\n[demo_admin]\n"
        f'email = "{ACCOUNTS["Admin"][0]}"\npassword = "{logins["Admin"]}"\n',
        encoding="utf-8",
    )


def create_accounts(admin: Client, logins: dict[str, str]) -> dict[str, str]:
    existing = {user.email: user.id for user in admin.auth.admin.list_users(page=1, per_page=200)}
    ids = {}
    for role, (email, name) in ACCOUNTS.items():
        if email in existing:
            user_id = existing[email]
            admin.auth.admin.update_user_by_id(user_id, {"password": logins[role]})
        else:
            user_id = admin.auth.admin.create_user({
                "email": email, "password": logins[role], "email_confirm": True,
                "user_metadata": {"full_name": name},
            }).user.id
        admin.table("profiles").update(
            {"role": role, "full_name": name, "is_active": True}
        ).eq("id", user_id).execute()
        ids[role] = str(user_id)
    return ids


def delete_demo_data(admin: Client) -> None:
    for table in ("attendance_sessions", "students", "subjects", "classes", "teachers"):
        for row in admin.table(table).select("id").execute().data:
            admin.table(table).delete().eq("id", row["id"]).execute()


def create_directory(admin: Client, accounts: dict[str, str]) -> None:
    def insert(table: str, **values: Any) -> str:
        return admin.table(table).insert(values).execute().data[0]["id"]

    teacher_ids = [
        insert(
            "teachers", employee_number=f"{PREFIX}T{number}", full_name=name,
            profile_id=accounts["Teacher"] if number == 1 else None,
        )
        for number, name in enumerate(TEACHERS, start=1)
    ]
    number = 0
    for (name, grade, leader, subjects), students in zip(CLASSES, STUDENTS):
        class_id = insert(
            "classes", class_name=name, grade_level=grade, class_teacher_id=teacher_ids[leader]
        )
        for subject, teacher in subjects.items():
            insert("subjects", subject_name=subject, class_id=class_id, teacher_id=teacher_ids[teacher])
        for roll, student in enumerate(students, start=1):
            number += 1
            insert(
                "students", student_number=f"{PREFIX}{number:03}", full_name=student,
                class_id=class_id, roll_number=str(roll),
                profile_id=accounts["Student"] if number == 1 else None,
            )


def choose_status(name: str, subject: str, day: date) -> str:
    """Invent a status. The same student, subject, and day always give the same result."""
    chance = random.Random(f"{name}|{subject}|{day}").random()
    present = 0.58 if name in LOW_ATTENDANCE else 0.88
    if chance < present:
        return "Present"
    if chance < present + 0.05:
        return "Late"
    return "Excused" if chance > 0.98 else "Absent"


def add_attendance(boss: Client) -> int:
    """Save every missing school day before today, so visitors can take today's themselves."""
    today = get_school_today(boss)
    start = today - timedelta(days=DAYS)
    done = {(row["subject_id"], row["session_date"]) for row in list_sessions(boss, start, today)}
    students = boss.table("students").select("id, full_name, class_id").execute().data
    subjects = boss.table("subjects").select("id, subject_name, class_id").execute().data
    added = 0
    for offset in range(DAYS):
        day = start + timedelta(days=offset)
        if day.weekday() == SATURDAY:
            continue
        for subject in subjects:
            if (subject["id"], day.isoformat()) in done:
                continue
            save_attendance(boss, subject["id"], day, 0, [
                {
                    "student_id": student["id"],
                    "status": choose_status(student["full_name"], subject["subject_name"], day),
                    "method": "Manual",
                }
                for student in students if student["class_id"] == subject["class_id"]
            ])
            added += 1
        print(f"\rAttendance: {offset + 1} of {DAYS} days", end="", flush=True)
    print()
    return added


def main() -> None:
    parser = argparse.ArgumentParser(description="Fill a separate demo project with invented data.")
    parser.add_argument("--reset", action="store_true", help="delete the demo data and start again")
    reset = parser.parse_args().reset
    try:
        demo, hosted = read_file(DEMO_FILE), read_file(HOSTED_FILE)
        check_settings(demo, read_file(REAL_FILE))
        url = demo["supabase"]["url"].strip()
        if hosted and project_url(hosted) != project_url(demo):
            hosted = {}
        admin = create_client(url, demo["supabase_admin"]["service_role_key"].strip())
        check_only_demo_data(admin)
        logins = load_logins(hosted, read_file(ADMIN_FILE))
        write_files(demo, hosted, logins)
        accounts = create_accounts(admin, logins)
        if reset:
            delete_demo_data(admin)
        if not admin.table("students").select("id").limit(1).execute().data:
            create_directory(admin, accounts)
        boss = create_client(url, demo["supabase"]["key"].strip())
        boss.auth.sign_in_with_password({"email": ACCOUNTS["Admin"][0], "password": logins["Admin"]})
        added = add_attendance(boss)
    except DemoError as error:
        raise SystemExit(str(error)) from error
    print(f"Demo ready. Added {added} attendance sessions.")
    print(f"Next: paste .streamlit/{HOSTED_FILE} into the hosting site's Secrets box.")


if __name__ == "__main__":
    main()

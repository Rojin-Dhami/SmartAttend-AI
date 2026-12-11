"""Deterministic synthetic school data, regenerated for each demo session."""

from datetime import date, timedelta

import pandas as pd


TEACHER_CLASSES = ["10-A", "11-A"]
STUDENT_ID = "ST001"


def create_demo_data():
    classes = pd.DataFrame(
        [
            {"Class": "10-A", "Level": "Grade 10", "Section": "A", "Room": "201", "Class teacher": "Priya Sharma"},
            {"Class": "10-B", "Level": "Grade 10", "Section": "B", "Room": "202", "Class teacher": "Daniel Lee"},
            {"Class": "11-A", "Level": "Grade 11", "Section": "A", "Room": "301", "Class teacher": "Priya Sharma"},
            {"Class": "11-B", "Level": "Grade 11", "Section": "B", "Room": "302", "Class teacher": "Maya Patel"},
        ]
    )
    teachers = pd.DataFrame(
        [
            {"Teacher ID": "TC001", "Name": "Priya Sharma", "Email": "priya@example.edu", "Subject": "Mathematics", "Assigned classes": "10-A, 11-A"},
            {"Teacher ID": "TC002", "Name": "Daniel Lee", "Email": "daniel@example.edu", "Subject": "English", "Assigned classes": "10-B"},
            {"Teacher ID": "TC003", "Name": "Maya Patel", "Email": "maya@example.edu", "Subject": "Science", "Assigned classes": "11-B"},
        ]
    )
    names = [
        "Aanya Shah", "Liam Wilson", "Sofia Chen", "Noah Taylor", "Aarav Joshi",
        "Emma Clark", "Oliver Kim", "Isabella Reed", "Ethan Park", "Mia Evans",
        "Lucas Brown", "Amelia Singh", "Arjun Mehta", "Charlotte Davis", "Leo Martin",
    ]
    students = pd.DataFrame(
        [
            {
                "Student ID": f"ST{group * 15 + index + 1:03d}",
                "Name": name if group == 0 else f"{name.split()[0]} {['Brooks', 'Rai', 'Lewis'][group - 1]}",
                "Class": class_name,
                "Roll no.": index + 1,
                "Email": f"student{group * 15 + index + 1}@example.edu",
            }
            for group, class_name in enumerate(classes["Class"])
            for index, name in enumerate(names)
        ]
    )
    subjects = pd.DataFrame(
        [
            {"Class": class_name, "Subject": subject, "Teacher": teacher}
            for class_name in classes["Class"]
            for subject, teacher in [
                ("Mathematics", "Priya Sharma"),
                ("English", "Daniel Lee"),
                ("Science", "Maya Patel"),
            ]
        ]
    )
    school_days = []
    current = date.today()
    while len(school_days) < 15:
        if current.weekday() < 5:
            school_days.append(current)
        current -= timedelta(days=1)
    records = []
    for day_index, day in enumerate(reversed(school_days)):
        for index, student in students.iterrows():
            score = (index * 7 + day_index * 11) % 100
            status = "Absent" if score < 9 else "Late" if score < 15 else "Excused" if score < 18 else "Present"
            records.append(
                {
                    "Date": day,
                    "Student ID": student["Student ID"],
                    "Name": student["Name"],
                    "Class": student["Class"],
                    "Subject": ["Mathematics", "English", "Science"][day_index % 3],
                    "Status": status,
                    "Method": "Demo",
                }
            )
    return {
        "students": students,
        "teachers": teachers,
        "classes": classes,
        "subjects": subjects,
        "records": pd.DataFrame(records),
    }


def scoped_data(data, role):
    """Limit displayed demo data; this is not an authorization boundary."""
    if role == "Admin":
        return data
    result = dict(data)
    if role == "Teacher":
        allowed_classes = TEACHER_CLASSES
        result["students"] = data["students"][data["students"]["Class"].isin(allowed_classes)]
        result["records"] = data["records"][data["records"]["Class"].isin(allowed_classes)]
    else:
        result["students"] = data["students"][data["students"]["Student ID"] == STUDENT_ID]
        result["records"] = data["records"][data["records"]["Student ID"] == STUDENT_ID]
        allowed_classes = result["students"]["Class"].tolist()
    for key in ("classes", "subjects"):
        result[key] = data[key][data[key]["Class"].isin(allowed_classes)]
    return result


def attendance_rate(records):
    """Present and late count as attended; all listed records are in the denominator."""
    if records.empty:
        return 0.0
    return records["Status"].isin(["Present", "Late"]).mean() * 100

"""Supabase-backed academic directory and profile pages."""

from datetime import date
from typing import Any, Callable

import httpx
import pandas as pd
import streamlit as st
from postgrest.exceptions import APIError
from supabase import Client

from auth import AuthenticatedUser, list_profiles
from database.queries import create_record, delete_record, list_records, update_record
from ui import heading, metrics, table, valid_email


def _show_notice() -> None:
    notice = st.session_state.pop("database_notice", None)
    if notice:
        st.success(notice)


def _error_text(error: APIError, action: str) -> str:
    code = getattr(error, "code", None)
    if code == "23505":
        return "That identifier, email, class name, or class/subject combination is already in use."
    if code == "23503":
        return "This record is still in use, for example by saved attendance. Remove what uses it first."
    if code == "42501":
        return "Supabase denied this action. Confirm that your account has the right role and RLS policies are installed."
    return f"Supabase could not {action}. Check the database schema and input values (error code: {code or 'unknown'})."


def _load_records(
    client: Client,
    table_name: str,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]] | None:
    try:
        return list_records(client, table_name, filters)
    except (APIError, httpx.HTTPError) as error:
        st.error(_error_text(error, f"load {table_name}"))
        st.caption("Apply supabase/schema.sql and verify that the Supabase project is reachable.")
        return None


def _run_write(action: str, success_message: str, operation: Callable[[], Any]) -> None:
    try:
        operation()
    except APIError as error:
        st.error(_error_text(error, action))
    except LookupError as error:
        st.error(str(error))
    except (httpx.HTTPError, RuntimeError) as error:
        st.error(f"Could not {action}: {error}")
    else:
        st.session_state["database_notice"] = success_message
        st.rerun()


def _display_table(
    records: list[dict[str, Any]],
    column_names: dict[str, str],
    extra: dict[str, list[Any]] | None = None,
) -> None:
    frame = pd.DataFrame(records)
    if frame.empty:
        frame = pd.DataFrame(columns=list(column_names))
    if extra:
        for field, values in extra.items():
            frame[field] = values
    columns = [field for field in column_names if field in frame.columns]
    table(frame[columns].rename(columns=column_names))


def _class_labels(classes: list[dict[str, Any]]) -> dict[str, str]:
    return {
        row["id"]: f'{row["class_name"]} · {row["grade_level"]}'
        for row in classes
    }


def _teacher_labels(teachers: list[dict[str, Any]]) -> dict[str, str]:
    return {
        row["id"]: f'{row["full_name"]} · {row["employee_number"]}'
        for row in teachers
    }


def _profile_options(
    client: Client,
    role: str,
    linked_ids: set[str],
    current_id: str | None = None,
) -> list[dict[str, Any]] | None:
    try:
        profiles = list_profiles(client)
    except (APIError, httpx.HTTPError) as error:
        st.error(_error_text(error, "load account profiles"))
        return None
    available = [
        row for row in profiles
        if (row.get("is_active") and row.get("role") == role and (
            row["id"] not in linked_ids or row["id"] == current_id
        )) or row["id"] == current_id
    ]
    return available


def _profile_labeler(profiles: list[dict[str, Any]]) -> Callable[[str | None], str]:
    labels = {
        row["id"]: f'{row["full_name"]} · {row["role"]} · {row["id"][:8]}'
        for row in profiles
    }
    return lambda value: "No linked account" if value is None else labels.get(value, value)


def _class_select(
    label: str,
    classes: list[dict[str, Any]],
    value: str | None,
    key: str,
) -> str | None:
    labels = _class_labels(classes)
    options = [None, *labels]
    selected_index = options.index(value) if value in options else 0
    return st.selectbox(
        label,
        options,
        index=selected_index,
        format_func=lambda item: "Unassigned" if item is None else labels[item],
        key=key,
    )


def _teacher_select(
    label: str,
    teachers: list[dict[str, Any]],
    value: str | None,
    key: str,
) -> str | None:
    labels = _teacher_labels(teachers)
    options = [None, *labels]
    selected_index = options.index(value) if value in options else 0
    return st.selectbox(
        label,
        options,
        index=selected_index,
        format_func=lambda item: "Unassigned" if item is None else labels[item],
        key=key,
    )


def _profile_select(
    label: str,
    profiles: list[dict[str, Any]],
    value: str | None,
    key: str,
) -> str | None:
    labels = _profile_labeler(profiles)
    options = [None, *[row["id"] for row in profiles]]
    selected_index = options.index(value) if value in options else 0
    return st.selectbox(
        label,
        options,
        index=selected_index,
        format_func=labels,
        key=key,
    )


def _student_values(
    full_name: str,
    student_number: str,
    email: str,
    phone: str,
    class_id: str | None,
    roll_number: str,
    enrollment_date: date,
    profile_id: str | None,
) -> dict[str, Any] | None:
    if not full_name.strip() or not student_number.strip():
        st.error("Enter the student's full name and student number.")
        return None
    if email.strip() and not valid_email(email):
        st.error("Enter a valid email address or leave the email blank.")
        return None
    return {
        "full_name": full_name.strip(),
        "student_number": student_number.strip(),
        "email": email.strip() or None,
        "phone": phone.strip() or None,
        "class_id": class_id,
        "roll_number": roll_number.strip() or None,
        "enrollment_date": enrollment_date.isoformat(),
        "profile_id": profile_id,
    }


def _student_form_fields(
    classes: list[dict[str, Any]],
    profiles: list[dict[str, Any]],
    row: dict[str, Any] | None,
    suffix: str,
) -> dict[str, Any]:
    first, second = st.columns(2)
    name = first.text_input(
        "Full name", value=(row or {}).get("full_name", ""), key=f"student_name_{suffix}"
    )
    student_number = second.text_input(
        "Student number",
        value=(row or {}).get("student_number", ""),
        key=f"student_number_{suffix}",
    )
    email = first.text_input(
        "Email", value=(row or {}).get("email") or "", key=f"student_email_{suffix}"
    )
    phone = second.text_input(
        "Phone", value=(row or {}).get("phone") or "", key=f"student_phone_{suffix}"
    )
    class_id = _class_select(
        "Class",
        classes,
        (row or {}).get("class_id"),
        f"student_class_{suffix}",
    )
    roll_number = st.text_input(
        "Roll number",
        value=(row or {}).get("roll_number") or "",
        key=f"student_roll_{suffix}",
    )
    raw_date = (row or {}).get("enrollment_date")
    enrollment_date = date.fromisoformat(raw_date) if isinstance(raw_date, str) else raw_date
    enrollment_date = st.date_input(
        "Enrollment date",
        value=enrollment_date or date.today(),
        key=f"student_enrollment_{suffix}",
    )
    profile_id = _profile_select(
        "Link student account (optional)",
        profiles,
        (row or {}).get("profile_id"),
        f"student_profile_{suffix}",
    )
    return {
        "full_name": name,
        "student_number": student_number,
        "email": email,
        "phone": phone,
        "class_id": class_id,
        "roll_number": roll_number,
        "enrollment_date": enrollment_date,
        "profile_id": profile_id,
    }


def students_page(client: Client, current_user: AuthenticatedUser) -> None:
    heading("Students", "Student records are scoped by your role and stored in Supabase.")
    _show_notice()
    records = _load_records(client, "students")
    classes = _load_records(client, "classes")
    if records is None or classes is None:
        return

    labels = _class_labels(classes)
    if current_user.role == "Admin":
        first, second = st.columns([2, 1])
        search = first.text_input("Search students", placeholder="Name, student number, or email")
        selected_class = second.selectbox(
            "Class",
            ["All classes", *labels],
            format_func=lambda value: "All classes" if value == "All classes" else labels[value],
            key="student_filter_class",
        )
    else:
        search = st.text_input("Search assigned students", placeholder="Name or student number")
        selected_class = st.selectbox(
            "Assigned class",
            ["All classes", *labels],
            format_func=lambda value: "All classes" if value == "All classes" else labels[value],
            key="student_filter_class",
        )

    filtered = [
        row for row in records
        if (
            not search.strip()
            or search.casefold() in row["full_name"].casefold()
            or search.casefold() in row["student_number"].casefold()
            or search.casefold() in (row.get("email") or "").casefold()
        )
        and (selected_class == "All classes" or row.get("class_id") == selected_class)
    ]
    st.caption(f"{len(filtered)} student records")
    _display_table(
        filtered,
        {
            "student_number": "Student number",
            "full_name": "Full name",
            "class_id": "Class ID",
            "roll_number": "Roll number",
            "email": "Email",
            "phone": "Phone",
            "enrollment_date": "Enrollment date",
        },
        {"class_id": [labels.get(row.get("class_id"), "Unassigned") for row in filtered]},
    )
    if current_user.role != "Admin":
        return

    linked = {row["profile_id"] for row in records if row.get("profile_id")}
    profiles = _profile_options(client, "Student", linked)
    if profiles is None:
        return
    with st.expander("Add student record"):
        with st.form("add_student_record"):
            fields = _student_form_fields(classes, profiles, None, "new")
            submitted = st.form_submit_button("Add student", type="primary")
        if submitted:
            values = _student_values(**fields)
            if values is not None:
                _run_write(
                    "create the student record",
                    f"Added {values['full_name']} to the student directory.",
                    lambda: create_record(client, "students", values),
                )

    if not records:
        return
    with st.expander("Edit student record"):
        selected_id = st.selectbox(
            "Student to edit",
            [row["id"] for row in records],
            format_func=lambda value: next(
                f'{row["full_name"]} · {row["student_number"]}'
                for row in records if row["id"] == value
            ),
            key="edit_student_record",
        )
        selected = next(row for row in records if row["id"] == selected_id)
        edit_linked = linked - {selected.get("profile_id")}
        edit_profiles = _profile_options(
            client, "Student", edit_linked, selected.get("profile_id")
        )
        if edit_profiles is None:
            return
        with st.form("save_student_record"):
            fields = _student_form_fields(classes, edit_profiles, selected, f"edit_{selected_id}")
            submitted = st.form_submit_button("Save student changes", type="primary")
        if submitted:
            values = _student_values(**fields)
            if values is not None:
                _run_write(
                    "update the student record",
                    f"Updated {values['full_name']}'s student record.",
                    lambda: update_record(client, "students", selected_id, values),
                )

    with st.expander("Delete student record"):
        with st.form("delete_student_record"):
            confirm = st.checkbox(
                f"Delete {selected['full_name']}'s student record permanently, "
                "including their attendance, face, and voice data."
            )
            submitted = st.form_submit_button("Delete student")
        if submitted:
            if not confirm:
                st.error("Confirm the deletion before continuing.")
            else:
                _run_write(
                    "delete the student record",
                    f"Deleted {selected['full_name']}'s student record.",
                    lambda: delete_record(client, "students", selected_id),
                )


def _teacher_values(
    full_name: str,
    employee_number: str,
    email: str,
    phone: str,
    profile_id: str | None,
) -> dict[str, Any] | None:
    if not full_name.strip() or not employee_number.strip():
        st.error("Enter the teacher's full name and employee number.")
        return None
    if email.strip() and not valid_email(email):
        st.error("Enter a valid email address or leave the email blank.")
        return None
    return {
        "full_name": full_name.strip(),
        "employee_number": employee_number.strip(),
        "email": email.strip() or None,
        "phone": phone.strip() or None,
        "profile_id": profile_id,
    }


def _teacher_form_fields(
    profiles: list[dict[str, Any]],
    row: dict[str, Any] | None,
    suffix: str,
) -> dict[str, Any]:
    first, second = st.columns(2)
    name = first.text_input(
        "Full name", value=(row or {}).get("full_name", ""), key=f"teacher_name_{suffix}"
    )
    employee_number = second.text_input(
        "Employee number",
        value=(row or {}).get("employee_number", ""),
        key=f"teacher_number_{suffix}",
    )
    email = first.text_input(
        "Email", value=(row or {}).get("email") or "", key=f"teacher_email_{suffix}"
    )
    phone = second.text_input(
        "Phone", value=(row or {}).get("phone") or "", key=f"teacher_phone_{suffix}"
    )
    profile_id = _profile_select(
        "Link teacher account (optional)",
        profiles,
        (row or {}).get("profile_id"),
        f"teacher_profile_{suffix}",
    )
    return {
        "full_name": name,
        "employee_number": employee_number,
        "email": email,
        "phone": phone,
        "profile_id": profile_id,
    }


def teachers_page(client: Client, current_user: AuthenticatedUser) -> None:
    heading("Teachers", "Manage teacher records and link them to provisioned accounts.")
    _show_notice()
    records = _load_records(client, "teachers")
    if records is None:
        return
    _display_table(
        records,
        {
            "employee_number": "Employee number",
            "full_name": "Full name",
            "email": "Email",
            "phone": "Phone",
        },
    )
    if current_user.role != "Admin":
        st.info("Teacher directory management is limited to Admins.")
        return

    linked = {row["profile_id"] for row in records if row.get("profile_id")}
    profiles = _profile_options(client, "Teacher", linked)
    if profiles is None:
        return
    with st.expander("Add teacher record"):
        with st.form("add_teacher_record"):
            fields = _teacher_form_fields(profiles, None, "new")
            submitted = st.form_submit_button("Add teacher", type="primary")
        if submitted:
            values = _teacher_values(**fields)
            if values is not None:
                _run_write(
                    "create the teacher record",
                    f"Added {values['full_name']} to the teacher directory.",
                    lambda: create_record(client, "teachers", values),
                )

    if not records:
        return
    with st.expander("Edit teacher record"):
        selected_id = st.selectbox(
            "Teacher to edit",
            [row["id"] for row in records],
            format_func=lambda value: next(
                f'{row["full_name"]} · {row["employee_number"]}'
                for row in records if row["id"] == value
            ),
            key="edit_teacher_record",
        )
        selected = next(row for row in records if row["id"] == selected_id)
        edit_profiles = _profile_options(
            client, "Teacher", linked - {selected.get("profile_id")}, selected.get("profile_id")
        )
        if edit_profiles is None:
            return
        with st.form("save_teacher_record"):
            fields = _teacher_form_fields(edit_profiles, selected, f"edit_{selected_id}")
            submitted = st.form_submit_button("Save teacher changes", type="primary")
        if submitted:
            values = _teacher_values(**fields)
            if values is not None:
                _run_write(
                    "update the teacher record",
                    f"Updated {values['full_name']}'s teacher record.",
                    lambda: update_record(client, "teachers", selected_id, values),
                )

    with st.expander("Delete teacher record"):
        with st.form("delete_teacher_record"):
            confirm = st.checkbox(
                f"Delete {selected['full_name']}'s teacher record. Class and subject assignments will be cleared."
            )
            submitted = st.form_submit_button("Delete teacher")
        if submitted:
            if not confirm:
                st.error("Confirm the deletion before continuing.")
            else:
                _run_write(
                    "delete the teacher record",
                    f"Deleted {selected['full_name']}'s teacher record.",
                    lambda: delete_record(client, "teachers", selected_id),
                )


def _class_values(
    class_name: str,
    grade_level: str,
    section: str,
    room: str,
    description: str,
    class_teacher_id: str | None,
) -> dict[str, Any] | None:
    if not class_name.strip() or not grade_level.strip():
        st.error("Enter a class name and grade or program.")
        return None
    return {
        "class_name": class_name.strip(),
        "grade_level": grade_level.strip(),
        "section": section.strip(),
        "room": room.strip() or None,
        "description": description.strip() or None,
        "class_teacher_id": class_teacher_id,
    }


def _class_form_fields(
    teachers: list[dict[str, Any]],
    row: dict[str, Any] | None,
    suffix: str,
) -> dict[str, Any]:
    first, second = st.columns(2)
    class_name = first.text_input(
        "Class name", value=(row or {}).get("class_name", ""), key=f"class_name_{suffix}"
    )
    grade_level = second.text_input(
        "Grade or program",
        value=(row or {}).get("grade_level", ""),
        key=f"class_grade_{suffix}",
    )
    section = first.text_input(
        "Section (optional)", value=(row or {}).get("section", ""), key=f"class_section_{suffix}"
    )
    room = second.text_input(
        "Room (optional)", value=(row or {}).get("room") or "", key=f"class_room_{suffix}"
    )
    description = st.text_input(
        "Description (optional)",
        value=(row or {}).get("description") or "",
        key=f"class_description_{suffix}",
    )
    teacher_id = _teacher_select(
        "Class teacher",
        teachers,
        (row or {}).get("class_teacher_id"),
        f"class_teacher_{suffix}",
    )
    return {
        "class_name": class_name,
        "grade_level": grade_level,
        "section": section,
        "room": room,
        "description": description,
        "class_teacher_id": teacher_id,
    }


def _subject_values(
    subject_name: str,
    subject_code: str,
    description: str,
    class_id: str | None,
    teacher_id: str | None,
) -> dict[str, Any] | None:
    if not subject_name.strip() or not class_id:
        st.error("Choose a class and enter the subject name.")
        return None
    return {
        "subject_name": subject_name.strip(),
        "subject_code": subject_code.strip() or None,
        "description": description.strip() or None,
        "class_id": class_id,
        "teacher_id": teacher_id,
    }


def _subject_form_fields(
    classes: list[dict[str, Any]],
    teachers: list[dict[str, Any]],
    row: dict[str, Any] | None,
    suffix: str,
) -> dict[str, Any]:
    first, second = st.columns(2)
    subject_name = first.text_input(
        "Subject name",
        value=(row or {}).get("subject_name", ""),
        key=f"subject_name_{suffix}",
    )
    subject_code = second.text_input(
        "Subject code (optional)",
        value=(row or {}).get("subject_code") or "",
        key=f"subject_code_{suffix}",
    )
    description = st.text_input(
        "Description (optional)",
        value=(row or {}).get("description") or "",
        key=f"subject_description_{suffix}",
    )
    class_id = _class_select(
        "Class",
        classes,
        (row or {}).get("class_id"),
        f"subject_class_{suffix}",
    )
    teacher_id = _teacher_select(
        "Assigned teacher",
        teachers,
        (row or {}).get("teacher_id"),
        f"subject_teacher_{suffix}",
    )
    return {
        "subject_name": subject_name,
        "subject_code": subject_code,
        "description": description,
        "class_id": class_id,
        "teacher_id": teacher_id,
    }


def _render_classes(
    client: Client,
    current_user: AuthenticatedUser,
    classes: list[dict[str, Any]],
    teachers: list[dict[str, Any]],
) -> None:
    headings = {
        "class_name": "Class",
        "grade_level": "Grade or program",
        "section": "Section",
        "room": "Room",
        "class_teacher_id": "Class teacher",
    }
    _display_table(
        classes,
        headings,
        {
            "class_teacher_id": [
                _teacher_labels(teachers).get(
                    row.get("class_teacher_id"),
                    "Assigned" if row.get("class_teacher_id") else "Unassigned",
                )
                for row in classes
            ]
        },
    )
    if current_user.role != "Admin":
        return
    with st.expander("Add class"):
        with st.form("add_class_record"):
            fields = _class_form_fields(teachers, None, "new")
            submitted = st.form_submit_button("Add class", type="primary")
        if submitted:
            values = _class_values(**fields)
            if values is not None:
                _run_write(
                    "create the class",
                    f'Added class {values["class_name"]}.',
                    lambda: create_record(client, "classes", values),
                )

    if not classes:
        return
    with st.expander("Edit class"):
        selected_id = st.selectbox(
            "Class to edit",
            [row["id"] for row in classes],
            format_func=lambda value: next(
                row["class_name"] for row in classes if row["id"] == value
            ),
            key="edit_class_record",
        )
        selected = next(row for row in classes if row["id"] == selected_id)
        with st.form("save_class_record"):
            fields = _class_form_fields(teachers, selected, f"edit_{selected_id}")
            submitted = st.form_submit_button("Save class changes", type="primary")
        if submitted:
            values = _class_values(**fields)
            if values is not None:
                _run_write(
                    "update the class",
                    f'Updated class {values["class_name"]}.',
                    lambda: update_record(client, "classes", selected_id, values),
                )

    with st.expander("Delete class"):
        with st.form("delete_class_record"):
            confirm = st.checkbox(
                f"Delete {selected['class_name']}. Its subjects will be removed and students unassigned. "
                "A class with saved attendance cannot be deleted."
            )
            submitted = st.form_submit_button("Delete class")
        if submitted:
            if not confirm:
                st.error("Confirm the deletion before continuing.")
            else:
                _run_write(
                    "delete the class",
                    f'Deleted class {selected["class_name"]}.',
                    lambda: delete_record(client, "classes", selected_id),
                )


def _render_subjects(
    client: Client,
    current_user: AuthenticatedUser,
    subjects: list[dict[str, Any]],
    classes: list[dict[str, Any]],
    teachers: list[dict[str, Any]],
) -> None:
    class_labels = _class_labels(classes)
    teacher_labels = _teacher_labels(teachers)
    _display_table(
        subjects,
        {
            "subject_name": "Subject",
            "subject_code": "Code",
            "class_id": "Class",
            "teacher_id": "Assigned teacher",
            "description": "Description",
        },
        {
            "class_id": [
                class_labels.get(row.get("class_id"), "Class unavailable")
                for row in subjects
            ],
            "teacher_id": [
                teacher_labels.get(
                    row.get("teacher_id"),
                    "Assigned" if row.get("teacher_id") else "Unassigned",
                )
                for row in subjects
            ],
        },
    )
    if current_user.role != "Admin":
        return
    if not classes:
        st.info("Create a class before assigning subjects.")
        return
    with st.expander("Add subject"):
        with st.form("add_subject_record"):
            fields = _subject_form_fields(classes, teachers, None, "new")
            submitted = st.form_submit_button("Add subject", type="primary")
        if submitted:
            values = _subject_values(**fields)
            if values is not None:
                _run_write(
                    "create the subject",
                    f'Added {values["subject_name"]}.',
                    lambda: create_record(client, "subjects", values),
                )

    if not subjects:
        return
    with st.expander("Edit subject"):
        selected_id = st.selectbox(
            "Subject to edit",
            [row["id"] for row in subjects],
            format_func=lambda value: next(
                f'{row["subject_name"]} · {class_labels.get(row["class_id"], "Class")}'
                for row in subjects if row["id"] == value
            ),
            key="edit_subject_record",
        )
        selected = next(row for row in subjects if row["id"] == selected_id)
        with st.form("save_subject_record"):
            fields = _subject_form_fields(classes, teachers, selected, f"edit_{selected_id}")
            submitted = st.form_submit_button("Save subject changes", type="primary")
        if submitted:
            values = _subject_values(**fields)
            if values is not None:
                _run_write(
                    "update the subject",
                    f'Updated {values["subject_name"]}.',
                    lambda: update_record(client, "subjects", selected_id, values),
                )

    with st.expander("Delete subject"):
        with st.form("delete_subject_record"):
            confirm = st.checkbox(f"Delete {selected['subject_name']} from this class.")
            submitted = st.form_submit_button("Delete subject")
        if submitted:
            if not confirm:
                st.error("Confirm the deletion before continuing.")
            else:
                _run_write(
                    "delete the subject",
                    f'Deleted {selected["subject_name"]}.',
                    lambda: delete_record(client, "subjects", selected_id),
                )


def classes_page(client: Client, current_user: AuthenticatedUser) -> None:
    heading("Classes & Subjects", "Classes, sections, and subject assignments from Supabase.")
    _show_notice()
    classes = _load_records(client, "classes")
    subjects = _load_records(client, "subjects")
    teachers = _load_records(client, "teachers")
    if classes is None or subjects is None or teachers is None:
        return

    classes_tab, subjects_tab = st.tabs(["Classes", "Subjects"])
    with classes_tab:
        _render_classes(client, current_user, classes, teachers)
    with subjects_tab:
        _render_subjects(client, current_user, subjects, classes, teachers)


def dashboard(client: Client, current_user: AuthenticatedUser) -> None:
    heading(
        "Your academic overview" if current_user.role == "Student" else "Dashboard",
        f"Welcome back, {current_user.full_name}. Directory counts reflect live Supabase records.",
    )
    _show_notice()
    students = _load_records(client, "students")
    classes = _load_records(client, "classes")
    subjects = _load_records(client, "subjects")
    if students is None or classes is None or subjects is None:
        return

    if current_user.role == "Admin":
        teachers = _load_records(client, "teachers")
        if teachers is None:
            return
        try:
            profiles = list_profiles(client)
        except (APIError, httpx.HTTPError) as error:
            st.error(_error_text(error, "load registered accounts"))
            return
        metrics([
            ("Students", str(len(students))),
            ("Teachers", str(len(teachers))),
            ("Classes", str(len(classes))),
            ("Subjects", str(len(subjects))),
            ("Registered users", str(len(profiles))),
        ])
        st.space("medium")
        recent = sorted(
            students,
            key=lambda row: row.get("created_at") or "",
            reverse=True,
        )[:8]
        st.subheader("Recently added students")
        _display_table(
            recent,
            {
                "student_number": "Student number",
                "full_name": "Full name",
                "class_id": "Class ID",
                "enrollment_date": "Enrollment date",
            },
            {
                "class_id": [
                    _class_labels(classes).get(row.get("class_id"), "Unassigned")
                    for row in recent
                ]
            },
        )
        st.caption("Open Attendance Records to see saved attendance.")
        return

    if current_user.role == "Teacher":
        own_teacher = _load_records(client, "teachers", {"profile_id": current_user.user_id})
        if own_teacher is None:
            return
        metrics([
            ("Assigned classes", str(len(classes))),
            ("Assigned subjects", str(len(subjects))),
            ("Students in assigned classes", str(len(students))),
        ])
        if not own_teacher:
            st.warning("Your account is not linked to a teacher record yet. Ask an Admin to link it.")
        st.caption("The dashboard and directory are restricted by Supabase row-level security.")
        return

    own_student = _load_records(client, "students", {"profile_id": current_user.user_id})
    if own_student is None:
        return
    class_id = own_student[0].get("class_id") if own_student else None
    class_name = _class_labels(classes).get(class_id, "Not assigned")
    metrics([
        ("Class", class_name),
        ("Subjects", str(len(subjects))),
        ("Profile status", "Linked" if own_student else "Not linked"),
    ])
    if not own_student:
        st.info("Your account is not linked to a student record yet. Ask an Admin to link it.")
    st.caption("Open Attendance Records to see your attendance percentage.")


def profile_page(client: Client, current_user: AuthenticatedUser) -> None:
    heading("My Profile", "Your account identity and linked academic record.")
    st.markdown(f"**Name:** {current_user.full_name}")
    st.markdown(f"**Email:** {current_user.email}")
    st.markdown(f"**Role:** {current_user.role}")
    st.caption(f"Account ID: {current_user.user_id}")

    if current_user.role == "Student":
        records = _load_records(client, "students", {"profile_id": current_user.user_id})
    elif current_user.role == "Teacher":
        records = _load_records(client, "teachers", {"profile_id": current_user.user_id})
    else:
        st.info("Admin accounts do not require a separate academic record.")
        return
    if records is None:
        return
    if not records:
        st.info("This account has not been linked to an academic record yet.")
        return

    record = records[0]
    if current_user.role == "Student":
        classes = _load_records(client, "classes")
        if classes is None:
            return
        subjects = _load_records(
            client,
            "subjects",
            {"class_id": record.get("class_id")},
        ) if record.get("class_id") else []
        if subjects is None:
            return
        class_name = _class_labels(classes).get(record.get("class_id"), "Not assigned")
        st.subheader("Academic information")
        st.markdown(f'**Student number:** {record["student_number"]}')
        st.markdown(f"**Class:** {class_name}")
        st.markdown(
            f'**Roll number:** {record.get("roll_number") or "Not assigned"}'
        )
        if subjects:
            st.markdown("**Subjects:** " + ", ".join(row["subject_name"] for row in subjects))
        else:
            st.caption("No subjects are assigned to your class yet.")
        return

    classes = _load_records(client, "classes")
    subjects = _load_records(client, "subjects")
    if classes is None or subjects is None:
        return
    assigned_class_ids = {row["id"] for row in classes}
    assigned_subjects = [
        row for row in subjects
        if row.get("teacher_id") == record["id"]
    ]
    st.subheader("Teaching assignments")
    st.markdown(f'**Employee number:** {record["employee_number"]}')
    st.markdown(
        "**Classes:** "
        + (", ".join(row["class_name"] for row in classes) if classes else "None assigned")
    )
    st.markdown(
        "**Subjects:** "
        + (
            ", ".join(
                f'{row["subject_name"]} · '
                f'{_class_labels(classes).get(row["class_id"], "Class unavailable")}'
                for row in assigned_subjects
            )
            if assigned_subjects
            else "None assigned"
        )
    )
    st.caption(f"{len(assigned_class_ids)} assigned classes are visible to your account.")

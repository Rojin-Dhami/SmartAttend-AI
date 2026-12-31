"""Small, role-aware PostgREST helpers for academic records."""

from typing import Any

from supabase import Client


RECORD_COLUMNS = {
    "students": (
        "id, student_number, profile_id, full_name, email, phone, "
        "class_id, roll_number, enrollment_date, created_at"
    ),
    "teachers": (
        "id, employee_number, profile_id, full_name, email, phone, created_at"
    ),
    "classes": (
        "id, class_name, grade_level, section, room, description, "
        "class_teacher_id, created_at"
    ),
    "subjects": (
        "id, subject_name, subject_code, class_id, teacher_id, description, created_at"
    ),
    # Encrypted templates are left out; face_templates.py and voice_templates.py read them.
    "face_templates": (
        "id, student_id, model_name, photo_count, consent_given_by, consent_at, "
        "registered_by, created_at"
    ),
    "voice_templates": (
        "id, student_id, model_name, recording_count, consent_given_by, consent_at, "
        "registered_by, created_at"
    ),
}

RECORD_ORDER = {
    "students": "student_number",
    "teachers": "full_name",
    "classes": "class_name",
    "subjects": "subject_name",
    "face_templates": "consent_at",
    "voice_templates": "consent_at",
}

RECORD_FILTERS = {
    "students": {"class_id", "profile_id"},
    "teachers": {"profile_id"},
    "classes": {"class_teacher_id"},
    "subjects": {"class_id", "teacher_id"},
    "face_templates": {"student_id"},
    "voice_templates": {"student_id"},
}


def _record_table(client: Client, table: str):
    if table not in RECORD_COLUMNS:
        raise ValueError(f"Unknown academic table: {table}")
    return client.table(table)


def list_records(
    client: Client,
    table: str,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Fetch records; Supabase RLS determines which rows the user can see."""
    query = _record_table(client, table).select(RECORD_COLUMNS[table])
    for field, value in (filters or {}).items():
        if field not in RECORD_FILTERS[table]:
            raise ValueError(f"Unsupported {table} filter: {field}")
        if value is not None:
            query = query.eq(field, value)
    result = query.order(RECORD_ORDER[table]).execute()
    return result.data or []


def create_record(client: Client, table: str, values: dict[str, Any]) -> dict[str, Any]:
    result = _record_table(client, table).insert(values).execute()
    if not result.data:
        raise RuntimeError("The insert completed without returning the created record.")
    return result.data[0]


def update_record(
    client: Client,
    table: str,
    record_id: str,
    values: dict[str, Any],
) -> dict[str, Any]:
    result = _record_table(client, table).update(values).eq("id", record_id).execute()
    if not result.data:
        raise LookupError("Record not found or update was denied by row-level security.")
    return result.data[0]


def delete_record(client: Client, table: str, record_id: str) -> None:
    result = _record_table(client, table).delete().eq("id", record_id).execute()
    if not result.data:
        raise LookupError("Record not found or delete was denied by row-level security.")

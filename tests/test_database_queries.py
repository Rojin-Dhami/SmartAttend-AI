import unittest
from types import SimpleNamespace

from database.queries import create_record, delete_record, list_records, update_record


class TableQuery:
    def __init__(self, client, table):
        self.client = client
        self.table_name = table
        self.filters = []
        self.action = "select"
        self.values = None
        self.order_field = None

    def select(self, _columns):
        self.selected_columns = _columns
        return self

    def eq(self, field, value):
        self.filters.append((field, value))
        return self

    def order(self, field):
        self.order_field = field
        return self

    def maybe_single(self):
        return self

    def insert(self, values):
        self.action = "insert"
        self.values = values
        return self

    def update(self, values):
        self.action = "update"
        self.values = values
        return self

    def delete(self):
        self.action = "delete"
        return self

    def execute(self):
        rows = self.client.rows[self.table_name]
        if self.action == "select":
            result = [
                dict(row) for row in rows
                if all(row.get(field) == value for field, value in self.filters)
            ]
            if self.order_field:
                result.sort(key=lambda row: row.get(self.order_field) or "")
            return SimpleNamespace(data=result)
        if self.action == "insert":
            row = {"id": f"record-{len(rows) + 1}", **self.values}
            rows.append(row)
            return SimpleNamespace(data=[dict(row)])

        targets = [
            row for row in rows
            if all(row.get(field) == value for field, value in self.filters)
        ]
        if self.action == "update":
            for row in targets:
                row.update(self.values)
            return SimpleNamespace(data=[dict(row) for row in targets])
        self.client.rows[self.table_name] = [
            row for row in rows if row not in targets
        ]
        return SimpleNamespace(data=[dict(row) for row in targets])


class QueryClient:
    def __init__(self):
        self.rows = {
            "students": [
                {"id": "s1", "student_number": "ST001", "class_id": "c1"},
                {"id": "s2", "student_number": "ST002", "class_id": "c2"},
            ],
            "teachers": [],
            "classes": [],
            "subjects": [],
        }

    def table(self, name):
        return TableQuery(self, name)


class DatabaseQueryTests(unittest.TestCase):
    def setUp(self):
        self.client = QueryClient()

    def test_list_records_applies_allowed_filter_and_order(self):
        result = list_records(self.client, "students", {"class_id": "c1"})
        self.assertEqual([row["student_number"] for row in result], ["ST001"])

    def test_create_update_and_delete_record(self):
        created = create_record(
            self.client,
            "teachers",
            {"employee_number": "T01", "full_name": "Priya Sharma"},
        )
        self.assertEqual(created["id"], "record-1")

        updated = update_record(
            self.client,
            "teachers",
            created["id"],
            {"full_name": "Priya S."},
        )
        self.assertEqual(updated["full_name"], "Priya S.")

        delete_record(self.client, "teachers", created["id"])
        self.assertEqual(self.client.rows["teachers"], [])

    def test_update_missing_record_is_not_reported_as_success(self):
        with self.assertRaises(LookupError):
            update_record(self.client, "students", "missing", {"full_name": "Unknown"})

    def test_delete_missing_record_is_not_reported_as_success(self):
        with self.assertRaises(LookupError):
            delete_record(self.client, "students", "missing")

    def test_rejects_unrecognized_table_and_filter(self):
        with self.assertRaises(ValueError):
            list_records(self.client, "profiles")
        with self.assertRaises(ValueError):
            list_records(self.client, "students", {"email": "not-allowed@example.edu"})


if __name__ == "__main__":
    unittest.main()

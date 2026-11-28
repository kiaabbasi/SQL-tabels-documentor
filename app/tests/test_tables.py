import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

import main
from app.core.config import settings
from app.core.services import table_service
from app.db import mariadb as mariadb_db
from app.db.repositories import description_repository, table_repository

PAGE_SIZE = settings.PAGINATIONSIZE


def _offset(page):
    return (page - 1) * PAGE_SIZE


class TablesEndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def test_list_tables_envelope(self):
        tables = [{"name": "Projects"}]

        with patch.object(
            table_service, "get_all_tables", return_value=(tables, True)
        ) as get_all_tables:
            response = self.client.get("/api/v1/tables/?page=2")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"tables": tables, "page": 2, "page_size": PAGE_SIZE, "has_next": True},
        )
        get_all_tables.assert_called_once_with(page=2, page_size=PAGE_SIZE)

    def test_list_tables_rejects_page_zero(self):
        self.assertEqual(self.client.get("/api/v1/tables/?page=0").status_code, 422)

    def test_tables_without_description(self):
        payload = {"items": [{"id": 1, "name": "X"}], "has_more_page": True}

        with patch.object(
            table_service,
            "get_tables_without_description_service",
            return_value=payload,
        ) as service:
            response = self.client.get("/api/v1/tables/without-description/?page=3")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"tables": payload["items"], "has_next": True}
        )
        service.assert_called_once_with(limit=PAGE_SIZE, offset=_offset(3))

    def test_fields_without_description_is_nested(self):
        payload = {"items": [{"id": 7}], "has_more_page": False}

        with patch.object(
            table_service,
            "get_fields_without_description_service",
            return_value=payload,
        ):
            response = self.client.get("/api/v1/tables/fields/without-description/")

        self.assertEqual(response.status_code, 200)
        # Documented asymmetry: the repository envelope is passed through as-is.
        self.assertEqual(response.json(), {"fields": payload})

    def test_field_data_mappings_without_description_is_nested(self):
        payload = {"items": [{"FieldsDataMappingID": 5}], "has_more_page": True}

        with patch.object(
            table_service,
            "get_field_data_mappings_without_show_value_service",
            return_value=payload,
        ):
            response = self.client.get(
                "/api/v1/tables/field-data-mappings/without-description/"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"field_data_mappings": payload})

    def test_table_field_data_mappings(self):
        rows = [{"FieldsDataMappingID": 5, "TableName": "Projects"}]

        with patch.object(
            table_service, "get_field_data_mappings_service", return_value=rows
        ) as service:
            response = self.client.get("/api/v1/tables/Projects/field-data-mappings/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"table": "Projects", "field_data_mappings": rows},
        )
        service.assert_called_once_with("Projects")

    def test_table_relations(self):
        with patch.object(
            table_service,
            "get_table_relations_service",
            return_value=(["read-page"], ["write-page"], ["other-page"]),
        ):
            response = self.client.get("/api/v1/tables/Projects/relations/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "table": "Projects",
                "read": ["read-page"],
                "write": ["write-page"],
                "other": ["other-page"],
            },
        )

    def test_table_relations_404(self):
        with patch.object(
            table_service, "get_table_relations_service", return_value=None
        ):
            response = self.client.get("/api/v1/tables/Missing/relations/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "Table 'Missing' does not exist."})

    def test_table_fields(self):
        with patch.object(
            table_service, "get_table_fields_service", return_value=[]
        ):
            response = self.client.get("/api/v1/tables/Projects/fields/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"table": "Projects", "fields": []})

    def test_table_field(self):
        row = {"id": 3, "TableName": "Projects", "FieldName": "Code"}

        with patch.object(
            table_service, "get_table_field_service", return_value=row
        ) as service:
            response = self.client.get("/api/v1/tables/Projects/fields/Code/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"table": "Projects", "field": row}
        )
        service.assert_called_once_with("Projects", "Code")

    def test_table_field_name_is_url_decoded(self):
        row = {"id": 9, "TableName": "Projects", "FieldName": "First Name"}

        with patch.object(
            table_service, "get_table_field_service", return_value=row
        ) as service:
            response = self.client.get("/api/v1/tables/Projects/fields/First%20Name/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"table": "Projects", "field": row})
        service.assert_called_once_with("Projects", "First Name")

    def test_table_field_404(self):
        with patch.object(
            table_service, "get_table_field_service", return_value=None
        ):
            response = self.client.get("/api/v1/tables/Projects/fields/Nope/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(),
            {"detail": "Field 'Nope' of table 'Projects' does not exist."},
        )

    def test_table_fields_list_is_not_shadowed_by_field_route(self):
        with patch.object(
            table_service, "get_table_fields_service", return_value=[{"id": 1}]
        ) as service:
            response = self.client.get("/api/v1/tables/Projects/fields/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"table": "Projects", "fields": [{"id": 1}]})
        service.assert_called_once_with("Projects")

    def test_table_information(self):
        row = {"id": 12, "name": "Projects"}

        with patch.object(
            table_service, "get_table_information_service", return_value=row
        ):
            response = self.client.get("/api/v1/tables/Projects/info/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), row)

    def test_table_information_404(self):
        with patch.object(
            table_service, "get_table_information_service", return_value=None
        ):
            response = self.client.get("/api/v1/tables/Missing/info/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "Table 'Missing' does not exist."})


class TableServiceTests(unittest.TestCase):
    def test_relations_are_bucketed_by_action(self):
        relations = [
            {"page_name": "p-read", "actions": ["Read"]},
            {"page_name": "p-both", "actions": ["Read", "Write"]},
            {"page_name": "p-other", "actions": ["Other"]},
            {"page_name": "p-none", "actions": []},
        ]

        with patch.object(
            table_service, "fetch_table_pages_relations", return_value=relations
        ):
            read, write, other = table_service.get_table_relations_service("T")

        self.assertEqual(read, ["p-read", "p-both"])
        self.assertEqual(write, ["p-both"])
        self.assertEqual(other, ["p-other"])

    def test_relations_none_when_table_missing(self):
        with patch.object(
            table_service, "fetch_table_pages_relations", return_value=None
        ):
            self.assertIsNone(table_service.get_table_relations_service("Missing"))

    def test_table_field_service_is_a_passthrough(self):
        field = {"id": 3, "TableName": "Projects", "FieldName": "Code"}

        with patch.object(
            table_service, "fetch_table_field", return_value=field
        ) as fetch_table_field:
            result = table_service.get_table_field_service("Projects", "Code")

        self.assertEqual(result, field)
        fetch_table_field.assert_called_once_with("Projects", "Code")

    def test_table_field_service_returns_none_when_missing(self):
        with patch.object(table_service, "fetch_table_field", return_value=None):
            self.assertIsNone(table_service.get_table_field_service("T", "Nope"))


class DescriptionRepositoryTests(unittest.TestCase):
    """Paging and filtering of app/db/repositories/description_repository.py."""

    def test_limit_asks_for_one_extra_row_and_trims(self):
        rows = [{"id": i} for i in range(11)]

        with patch.object(description_repository, "fetch_rows", return_value=rows) as fetch_rows:
            page = description_repository.fetch_tables_without_description(
                limit=10, offset=20
            )

        query = " ".join(fetch_rows.call_args.args[0].split())
        self.assertIn("`MIS_Tables`", query)
        self.assertIn("description IS NULL", query)
        self.assertIn("description = 'نامشخص'", query)
        self.assertIn("ORDER BY id", query)
        self.assertIn("LIMIT 11", query)
        self.assertIn("OFFSET 20", query)
        self.assertEqual(len(page["items"]), 10)
        self.assertIs(page["has_more_page"], True)

    def test_last_page_has_no_more(self):
        rows = [{"id": i} for i in range(9)]

        with patch.object(description_repository, "fetch_rows", return_value=rows):
            page = description_repository.fetch_tables_without_description(limit=10)

        self.assertEqual(len(page["items"]), 9)
        self.assertIs(page["has_more_page"], False)

    def test_offset_without_limit_uses_mariadb_max_limit(self):
        with patch.object(description_repository, "fetch_rows", return_value=[]) as fetch_rows:
            description_repository.fetch_fields_without_description(offset=5)

        query = " ".join(fetch_rows.call_args.args[0].split())
        self.assertIn("LIMIT 18446744073709551615 OFFSET 5", query)

    def test_after_id_uses_a_keyset_condition(self):
        with patch.object(description_repository, "fetch_rows", return_value=[]) as fetch_rows:
            description_repository.fetch_fields_without_description(limit=10, after_id=42)

        query = " ".join(fetch_rows.call_args.args[0].split())
        self.assertIn("AND id > ?", query)
        self.assertIn("LIMIT 11", query)
        self.assertNotIn("OFFSET", query)
        self.assertEqual(fetch_rows.call_args.args[1], (42,))

    def test_count_fields_without_description(self):
        with patch.object(
            description_repository, "fetch_rows", return_value=[{"total": 7}]
        ) as fetch_rows:
            total = description_repository.count_fields_without_description()

        self.assertEqual(total, 7)

        query = " ".join(fetch_rows.call_args.args[0].split())
        self.assertIn("SELECT COUNT(*) AS total", query)
        self.assertIn("`MIS_TableFields`", query)
        self.assertIn("description = 'نامشخص'", query)

    def test_no_limit_returns_everything(self):
        rows = [{"id": 1}, {"id": 2}]

        with patch.object(description_repository, "fetch_rows", return_value=rows) as fetch_rows:
            page = description_repository.fetch_field_data_mappings_without_show_value()

        query = " ".join(fetch_rows.call_args.args[0].split())
        self.assertIn("ShowValue", query)
        self.assertIn("ORDER BY FieldsDataMappingID", query)
        self.assertNotIn("LIMIT", query)
        self.assertEqual(page, {"items": rows, "has_more_page": False})

    def test_update_field_descriptions_updates_one_row_per_field(self):
        with patch.object(description_repository, "execute", return_value=1) as execute:
            updated = description_repository.update_field_descriptions(
                "Projects", {"Title": "عنوان", "Code": "شناسه"}
            )

        self.assertEqual(updated, 2)
        self.assertEqual(execute.call_count, 2)

        query, params = execute.call_args_list[0].args
        flat = " ".join(query.split())
        self.assertTrue(flat.startswith("UPDATE"))
        self.assertIn(f"`{settings.MARIADB_DATABASE}`.`MIS_TableFields`", flat)
        self.assertIn("SET description = ?", flat)
        self.assertIn("WHERE TableName = ? AND FieldName = ?", flat)
        self.assertEqual(params, ("عنوان", "Projects", "Title"))


class TableRepositoryTests(unittest.TestCase):
    def test_fetch_table_fields_is_parameterized(self):
        with patch.object(table_repository, "fetch_rows", return_value=[]) as fetch_rows:
            table_repository.fetch_table_fields("Projects")

        query, params = fetch_rows.call_args.args
        flat = " ".join(query.split())
        self.assertIn(f"`{settings.MARIADB_DATABASE}`.`MIS_TableFields`", flat)
        self.assertIn("WHERE TableName = ?", flat)
        self.assertEqual(params, ("Projects",))

    def test_fetch_table_field_is_parameterized_and_returns_one_row(self):
        rows = [
            {"id": 3, "TableName": "Projects", "FieldName": "Code"},
            {"id": 4, "TableName": "Projects", "FieldName": "Code"},
        ]

        with patch.object(table_repository, "fetch_rows", return_value=rows) as fetch_rows:
            field = table_repository.fetch_table_field("Projects", "Code")

        query, params = fetch_rows.call_args.args
        flat = " ".join(query.split())
        self.assertIn(f"`{settings.MARIADB_DATABASE}`.`MIS_TableFields`", flat)
        self.assertIn("WHERE TableName = ? AND FieldName = ?", flat)
        self.assertEqual(params, ("Projects", "Code"))
        self.assertEqual(field, rows[0])

    def test_fetch_table_field_returns_none_when_missing(self):
        with patch.object(table_repository, "fetch_rows", return_value=[]):
            self.assertIsNone(table_repository.fetch_table_field("Projects", "Nope"))

    def test_fetch_field_data_mappings_is_parameterized(self):
        with patch.object(table_repository, "fetch_rows", return_value=[]) as fetch_rows:
            table_repository.fetch_field_data_mappings("Projects")

        query, params = fetch_rows.call_args.args
        self.assertIn("`FieldDataMappings`", query)
        self.assertEqual(params, ("Projects",))

    def test_fetch_table_information_returns_row_or_none(self):
        with patch.object(table_repository, "fetch_rows", return_value=[{"id": 1}]):
            self.assertEqual(table_repository.fetch_table_information("T"), {"id": 1})

        with patch.object(table_repository, "fetch_rows", return_value=[]):
            self.assertIsNone(table_repository.fetch_table_information("T"))

    def test_relations_returns_none_when_table_missing(self):
        class FakeSession:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def run(self, query, **kwargs):
                return []

        class FakeDriver:
            def session(self):
                return FakeSession()

        with patch.object(table_repository, "get_driver", return_value=FakeDriver()):
            self.assertIsNone(table_repository.fetch_table_pages_relations("Missing"))

    def test_relations_drop_null_pages_and_default_actions(self):
        class FakeRecord(dict):
            pass

        class FakeSession:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def run(self, query, **kwargs):
                return [
                    FakeRecord(page_name="p1", actions=["Read"]),
                    FakeRecord(page_name=None, actions=None),
                    FakeRecord(page_name="p2", actions=None),
                ]

        class FakeDriver:
            def session(self):
                return FakeSession()

        with patch.object(table_repository, "get_driver", return_value=FakeDriver()):
            relations = table_repository.fetch_table_pages_relations("T")

        self.assertEqual(
            relations,
            [
                {"page_name": "p1", "actions": ["Read"]},
                {"page_name": "p2", "actions": []},
            ],
        )


class MariaDbExecuteTests(unittest.TestCase):
    """app/db/mariadb.py::execute"""

    def _pool(self, rowcount=1, error=None):
        cursor = MagicMock()
        cursor.rowcount = rowcount
        if error is not None:
            cursor.execute.side_effect = error

        connection = MagicMock()
        connection.cursor.return_value = cursor

        pool = MagicMock()
        pool.get_connection.return_value = connection

        return pool, connection, cursor

    def test_commits_and_returns_the_row_count(self):
        pool, connection, cursor = self._pool(rowcount=2)

        with patch.object(mariadb_db, "get_connection_pool", return_value=pool):
            updated = mariadb_db.execute("UPDATE t SET a = ?", ("x",))

        self.assertEqual(updated, 2)
        cursor.execute.assert_called_once_with("UPDATE t SET a = ?", ("x",))
        cursor.close.assert_called_once_with()
        connection.commit.assert_called_once_with()
        connection.rollback.assert_not_called()
        connection.close.assert_called_once_with()

    def test_rolls_back_and_closes_on_error(self):
        pool, connection, cursor = self._pool(error=RuntimeError("boom"))

        with patch.object(mariadb_db, "get_connection_pool", return_value=pool):
            with self.assertRaises(RuntimeError):
                mariadb_db.execute("UPDATE t SET a = ?")

        cursor.close.assert_called_once_with()
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once_with()
        connection.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()

import json
import unittest
from datetime import datetime
from unittest.mock import patch

import httpx

from fastapi.testclient import TestClient

import main
from app.core import job_registry
from app.core.services import documentor_service, page_service, table_service

INFORMATION = {
    "id": 12,
    "name": "Projects",
    "description": "پروژه‌ها",
    "created_at": datetime(2026, 1, 2, 3, 4, 5),
    "owner": None,
}
FIELDS = [
    {"id": 3, "TableName": "Projects", "FieldName": "Code", "Description": "شناسه"},
    {"id": 4, "TableName": "Projects", "FieldName": "Title", "Description": ""},
]
RELATIONS = (["گزارش پروژه‌ها"], ["مدیریت پروژه‌ها"], [])
WRITE_PAGES = [
    {
        "page": {"name": "مدیریت پروژه‌ها", "path": "/projects/manage.php"},
        "content": [
            {
                "Id": 1,
                "name": "مدیریت پروژه‌ها",
                "path": "projects/manage.php",
                "content": "<?php echo $project->title; ?>",
            }
        ],
    }
]
MAPPINGS = [
    {"FieldsDataMappingID": 7, "TableName": "Projects", "FieldName": "Status",
     "ShowValue": "فعال"},
]


class DocumentorEndpointTests(unittest.TestCase):
    """GET /api/v1/documentor/{table_name}/context/"""

    def setUp(self):
        self.client = TestClient(main.app)

    def test_returns_context_string(self):
        with patch.object(
            documentor_service, "build_table_context", return_value="Table: Projects"
        ) as build:
            response = self.client.get("/api/v1/documentor/Projects/context/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"table": "Projects", "context": "Table: Projects"}
        )
        build.assert_called_once_with("Projects")

    def test_missing_table_is_404(self):
        with patch.object(documentor_service, "build_table_context", return_value=None):
            response = self.client.get("/api/v1/documentor/Missing/context/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(), {"detail": "Table 'Missing' does not exist."}
        )

    def test_table_name_is_url_decoded(self):
        with patch.object(
            documentor_service, "build_table_context", return_value="ctx"
        ) as build:
            response = self.client.get("/api/v1/documentor/Project%20Items/context/")

        self.assertEqual(response.status_code, 200)
        build.assert_called_once_with("Project Items")

    def test_trailing_slash_is_kept(self):
        response = self.client.get(
            "/api/v1/documentor/Projects/context", follow_redirects=False
        )

        self.assertEqual(response.status_code, 307)


class DocumentorJobEndpointTests(unittest.TestCase):
    """GET /api/v1/documentor/{table_name}/start_documentor/"""

    def setUp(self):
        self.client = TestClient(main.app)
        job_registry.registry.clear()

    def test_returns_a_pending_job_and_starts_it(self):
        with patch.object(
            table_service, "get_table_information_service", return_value=INFORMATION
        ) as information, patch.object(
            documentor_service, "run_table_context_job"
        ) as job:
            response = self.client.get("/api/v1/documentor/Projects/start_documentor/")

        self.assertEqual(response.status_code, 200)

        body = response.json()
        self.assertEqual(body["table"], "Projects")
        self.assertEqual(len(body["job_id"]), 32)
        self.assertTrue(all(char in "0123456789abcdef" for char in body["job_id"]))

        information.assert_called_once_with("Projects")
        job.assert_called_once_with(body["job_id"], "Projects")

        # Queued, not started: nothing has run yet.
        stored = job_registry.registry.get(body["job_id"])
        self.assertEqual(stored["status"], job_registry.PENDING)
        self.assertIsNone(stored["result"])

    def test_missing_table_is_404_and_starts_no_job(self):
        with patch.object(
            table_service, "get_table_information_service", return_value=None
        ), patch.object(documentor_service, "run_table_context_job") as job:
            response = self.client.get("/api/v1/documentor/Missing/start_documentor/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(), {"detail": "Table 'Missing' does not exist."}
        )
        job.assert_not_called()

    def test_trailing_slash_is_kept(self):
        response = self.client.get(
            "/api/v1/documentor/Projects/start_documentor", follow_redirects=False
        )

        self.assertEqual(response.status_code, 307)


class DocumentorJobStatusTests(unittest.TestCase):
    """GET /api/v1/documentor/jobs/{job_id}/"""

    def setUp(self):
        self.client = TestClient(main.app)
        job_registry.registry.clear()

    def test_pending_job_has_no_result(self):
        job_id = job_registry.registry.create("Projects")

        response = self.client.get(f"/api/v1/documentor/jobs/{job_id}/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "job_id": job_id,
                "table": "Projects",
                "status": job_registry.PENDING,
                "result": None,
                "error": None,
            },
        )

    def test_running_job_returns_the_partial_answer(self):
        job_id = job_registry.registry.create("Projects")
        job_registry.registry.start(job_id)
        job_registry.registry.append(job_id, '{"fields": [')

        body = self.client.get(f"/api/v1/documentor/jobs/{job_id}/").json()

        self.assertEqual(body["status"], job_registry.RUNNING)
        self.assertEqual(body["result"], '{"fields": [')

    def test_completed_job_returns_the_full_answer(self):
        job_id = job_registry.registry.create("Projects")
        job_registry.registry.start(job_id)
        job_registry.registry.append(job_id, "one")
        job_registry.registry.append(job_id, "two")
        job_registry.registry.complete(job_id)

        body = self.client.get(f"/api/v1/documentor/jobs/{job_id}/").json()

        self.assertEqual(body["status"], job_registry.COMPLETED)
        self.assertEqual(body["result"], "onetwo")
        self.assertIsNone(body["error"])

    def test_failed_job_returns_the_error(self):
        job_id = job_registry.registry.create("Projects")
        job_registry.registry.fail(job_id, "boom")

        body = self.client.get(f"/api/v1/documentor/jobs/{job_id}/").json()

        self.assertEqual(body["status"], job_registry.FAILED)
        self.assertEqual(body["error"], "boom")

    def test_unknown_job_is_404(self):
        response = self.client.get("/api/v1/documentor/jobs/nope/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(), {"detail": "Job 'nope' does not exist."}
        )

    def test_trailing_slash_is_kept(self):
        response = self.client.get(
            "/api/v1/documentor/jobs/nope", follow_redirects=False
        )

        self.assertEqual(response.status_code, 307)

class DocumentorJobTests(unittest.TestCase):
    """Tests for documentor_service.run_table_context_job."""

    def setUp(self):
        job_registry.registry.clear()
        self.job_id = job_registry.registry.create("Projects")

    def _run(self, response):
        with patch.object(
            table_service,
            "get_table_fields_service",
            return_value=[
                {"FieldName": "Code", "description": None},
                {"FieldName": "Title", "description": "موجود"},
            ],
        ), patch.object(
            documentor_service,
            "build_table_context",
            return_value="Table: Projects",
        ), patch.object(
            documentor_service.ai_client,
            "query_llm_unified",
            return_value=response,
        ):
            documentor_service.run_table_context_job(
                self.job_id,
                "Projects",
            )

        return job_registry.registry.get(self.job_id)

    def test_only_undocumented_fields_are_sent_and_job_completes(self):
        prompts = []

        def unified(system_prompt, query, server_id):
            prompts.append((system_prompt, query, server_id))
            return '{"fields": []}'

        with patch.object(
            table_service,
            "get_table_fields_service",
            return_value=[
                {"FieldName": "Code", "description": None},
                {"FieldName": "Title", "description": "موجود"},
            ],
        ), patch.object(
            documentor_service,
            "build_table_context",
            return_value="Table: Projects",
        ), patch.object(
            documentor_service.ai_client,
            "query_llm_unified",
            side_effect=unified,
        ):
            documentor_service.run_table_context_job(
                self.job_id,
                "Projects",
            )

        job = job_registry.registry.get(self.job_id)

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["result"], '{"fields": []}')
        self.assertIsNone(job["error"])

        system_prompt, query, server_id = prompts[0]

        self.assertIn("Persian", system_prompt)
        self.assertIn("1. Code", query)
        self.assertIn("Table: Projects", query)
        self.assertNotIn("Title", query)
        self.assertEqual(server_id, documentor_service.ai_client.LLM_SERVER_ID)
        
    def test_invalid_json_response_marks_job_as_failed(self):
        with self.assertLogs("app", level="ERROR"):
            job = self._run("nope")

        self.assertEqual(job["status"], job_registry.FAILED)
        self.assertIn("JSONDecodeError", job["error"])
    
    def test_empty_response_is_handled(self):
        job = self._run("")

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["result"], "")
        self.assertIsNone(job["error"])
        
        
class DocumentorServiceTests(unittest.TestCase):
    """app/core/services/documentor_service.py"""

    def _patch_services(self, information=INFORMATION, fields=None, relations=RELATIONS,
                        mappings=None, write_pages=None):
        return (
            patch.object(
                table_service, "get_table_information_service", return_value=information
            ),
            patch.object(
                table_service,
                "get_table_fields_service",
                return_value=FIELDS if fields is None else fields,
            ),
            patch.object(
                table_service, "get_table_relations_service", return_value=relations
            ),
            patch.object(
                table_service,
                "get_field_data_mappings_service",
                return_value=MAPPINGS if mappings is None else mappings,
            ),
            patch.object(
                page_service,
                "get_pages_by_name",
                return_value=WRITE_PAGES if write_pages is None else write_pages,
            ),
        )

    def test_unknown_table_returns_none_and_skips_other_lookups(self):
        with patch.object(
            table_service, "get_table_information_service", return_value=None
        ), patch.object(table_service, "get_table_fields_service") as fields, patch.object(
            table_service, "get_table_relations_service"
        ) as relations, patch.object(
            table_service, "get_field_data_mappings_service"
        ) as mappings, patch.object(page_service, "get_pages_by_name") as pages:
            self.assertIsNone(documentor_service.build_table_context("Missing"))

        fields.assert_not_called()
        relations.assert_not_called()
        mappings.assert_not_called()
        pages.assert_not_called()

    def test_context_contains_every_section(self):
        information, fields, relations, mappings, pages = self._patch_services()

        with information as get_information, fields as get_fields, relations as get_relations, mappings as get_mappings, pages as get_pages:
            context = documentor_service.build_table_context("Projects")

        get_information.assert_called_once_with("Projects")
        get_fields.assert_called_once_with("Projects")
        get_relations.assert_called_once_with("Projects")
        get_mappings.assert_called_once_with("Projects")
        get_pages.assert_called_once_with("مدیریت پروژه‌ها")

        self.assertIsInstance(context, str)
        self.assertTrue(context.startswith("Table: Projects"))
        # Table information, including datetime rendering and skipped nulls.
        self.assertIn("- name: Projects", context)
        self.assertIn("- description: پروژه‌ها", context)
        self.assertIn("- created_at: 2026-01-02 03:04:05", context)
        self.assertNotIn("owner", context)
        # Fields are numbered, labelled by FieldName, empty columns dropped.
        self.assertIn("## Fields (2)", context)
        self.assertIn("1. Code — id=3, TableName=Projects, Description=شناسه", context)
        self.assertIn("2. Title — id=4, TableName=Projects", context)
        # Relations split by action; the write page also contributes content.
        self.assertIn("Read: گزارش پروژه‌ها", context)
        self.assertIn("Write: مدیریت پروژه‌ها", context)
        self.assertIn("Other: (none)", context)
        self.assertIn("## Write page content (مدیریت پروژه‌ها)", context)
        self.assertIn("<?php echo $project->title; ?>", context)
        # Mappings.
        self.assertIn("## Field data mappings (1)", context)
        self.assertIn("1. Status — FieldsDataMappingID=7, TableName=Projects", context)
        self.assertIn("ShowValue=فعال", context)

    def test_empty_collections_are_described(self):
        information, fields, relations, mappings, pages = self._patch_services(
            fields=[], relations=([], [], []), mappings=[]
        )

        with information, fields, relations, mappings, pages as get_pages:
            context = documentor_service.build_table_context("Projects")

        self.assertIn("## Fields (0)", context)
        self.assertIn("(no fields recorded for this table)", context)
        self.assertIn("(no field data mappings recorded for this table)", context)
        self.assertIn("Read: (none)\nWrite: (none)\nOther: (none)", context)
        self.assertIn("## Write page content\n(no write page for this table)", context)
        get_pages.assert_not_called()

    def test_missing_graph_node_is_reported(self):
        information, fields, relations, mappings, pages = self._patch_services(relations=None)

        with information, fields, relations, mappings, pages:
            context = documentor_service.build_table_context("Projects")

        self.assertIn(
            "(no Table node for this table in the graph)", context
        )
        self.assertIn("## Write page content\n(no write page for this table)", context)

    def test_relations_are_capped_per_action(self):
        read = [f"read{i:02d}" for i in range(25)]
        write = [f"write{i:02d}" for i in range(22)]
        other = [f"other{i:02d}" for i in range(11)]
        information, fields, relations, mappings, pages = self._patch_services(
            relations=(read, write, other), write_pages=[]
        )

        with information, fields, relations, mappings, pages:
            context = documentor_service.build_table_context("Projects")

        # 10 read, 10 write, 10 other; the rest is only counted.
        self.assertIn("read09", context)
        self.assertNotIn("read10", context)
        self.assertIn("write09", context)
        self.assertNotIn("write10", context)
        self.assertIn("other09", context)
        self.assertNotIn("other10", context)
        self.assertIn("(+15 more)", context)
        self.assertIn("(+12 more)", context)
        self.assertIn("(+1 more)", context)

    def test_skips_write_pages_without_content(self):
        information, fields, relations, mappings, pages = self._patch_services(
            relations=([], ["empty-page", "full-page"], [])
        )

        with information, fields, relations, mappings, pages as get_pages:
            get_pages.side_effect = lambda name: [] if name == "empty-page" else WRITE_PAGES
            context = documentor_service.build_table_context("Projects")

        self.assertIn("## Write page content (full-page)", context)
        self.assertIn("<?php echo $project->title; ?>", context)
        self.assertEqual(
            [call.args for call in get_pages.call_args_list],
            [("empty-page",), ("full-page",)],
        )

    def test_write_page_without_content_is_reported(self):
        information, fields, relations, mappings, pages = self._patch_services(
            write_pages=[]
        )

        with information, fields, relations, mappings, pages:
            context = documentor_service.build_table_context("Projects")

        self.assertIn("## Write page content (مدیریت پروژه‌ها)", context)
        self.assertIn("(no content recorded for this write page)", context)

    def test_rows_without_a_name_field_fall_back_to_position(self):
        information, fields, relations, mappings, pages = self._patch_services(
            fields=[{"id": 9, "Description": "بدون نام"}]
        )

        with information, fields, relations, mappings, pages:
            context = documentor_service.build_table_context("Projects")

        self.assertIn("1. field 1 — id=9, Description=بدون نام", context)


class DocumentAllStartTests(unittest.TestCase):
    """GET /api/v1/documentor/all/start/"""

    def setUp(self):
        self.client = TestClient(main.app)
        job_registry.registry.clear()

    def test_returns_a_pending_job_and_queues_the_worker(self):
        with patch.object(documentor_service, "run_all_tables_job") as worker:
            response = self.client.get("/api/v1/documentor/all/start/")

        self.assertEqual(response.status_code, 200)

        body = response.json()
        self.assertEqual(body["status"], job_registry.PENDING)
        # There is only one job, so no id is exposed.
        self.assertNotIn("job_id", body)
        worker.assert_called_once()
        self.assertEqual(len(worker.call_args.args), 1)
        self.assertEqual(
            job_registry.registry.get_batch()["status"], job_registry.PENDING
        )

    def test_second_start_while_active_is_409(self):
        with patch.object(documentor_service, "run_all_tables_job"):
            self.client.get("/api/v1/documentor/all/start/")
            response = self.client.get("/api/v1/documentor/all/start/")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json(), {"detail": "A documentation job is already running."}
        )

    def test_a_finished_batch_does_not_block_a_new_one(self):
        first = job_registry.registry.create_batch()
        job_registry.registry.complete_batch(first)

        with patch.object(documentor_service, "run_all_tables_job"):
            response = self.client.get("/api/v1/documentor/all/start/")

        self.assertEqual(response.status_code, 200)

    def test_trailing_slash_is_kept(self):
        response = self.client.get(
            "/api/v1/documentor/all/start", follow_redirects=False
        )

        self.assertEqual(response.status_code, 307)


class DocumentAllStatusTests(unittest.TestCase):
    """GET /api/v1/documentor/all/"""

    def setUp(self):
        self.client = TestClient(main.app)
        job_registry.registry.clear()

    def test_reports_progress_current_table_and_log(self):
        job_id = job_registry.registry.create_batch()
        job_registry.registry.start_batch(job_id)
        job_registry.registry.set_batch_progress(job_id, 1, 3)
        job_registry.registry.record_batch_table(
            job_id,
            "Projects",
            job_registry.COMPLETED,
            "child-1",
            saved_fields=["Title", "Code"],
            missing_fields=["Notes"],
        )
        job_registry.registry.record_batch_table(
            job_id, "Users", job_registry.FAILED, "child-2", error="boom"
        )
        job_registry.registry.set_batch_current(job_id, "Orders", 3)

        body = self.client.get("/api/v1/documentor/all/").json()

        self.assertNotIn("job_id", body)
        self.assertEqual(body["status"], job_registry.RUNNING)
        self.assertIsNotNone(body["started_at"])
        self.assertIsNone(body["finished_at"])
        self.assertEqual(body["batches"], 1)
        self.assertEqual(body["batch_size"], 3)
        self.assertEqual(body["batch_position"], 3)
        self.assertEqual(body["tables_done"], 2)
        self.assertEqual(body["tables_failed"], 1)
        self.assertEqual(body["fields_saved"], 2)
        self.assertEqual(body["current_table"], "Orders")
        self.assertEqual(body["consecutive_errors"], 1)
        self.assertTrue(all(entry.pop("time") for entry in body["log"]))
        self.assertEqual(
            body["log"],
            [
                {
                    "table": "Projects",
                    "status": job_registry.COMPLETED,
                    "job_id": "child-1",
                    "saved_fields": ["Title", "Code"],
                    "missing_fields": ["Notes"],
                    "error": None,
                },
                {
                    "table": "Users",
                    "status": job_registry.FAILED,
                    "job_id": "child-2",
                    "saved_fields": [],
                    "missing_fields": [],
                    "error": "boom",
                },
            ],
        )

    def test_a_finished_batch_reports_when_it_ended(self):
        job_id = job_registry.registry.create_batch()
        job_registry.registry.start_batch(job_id)
        job_registry.registry.complete_batch(job_id)

        body = self.client.get("/api/v1/documentor/all/").json()

        self.assertEqual(body["status"], job_registry.COMPLETED)
        self.assertIsNotNone(body["finished_at"])
        self.assertIsNone(body["current_table"])

    def test_without_a_started_batch_is_404(self):
        response = self.client.get("/api/v1/documentor/all/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(), {"detail": "No documentation job has been started."}
        )

    def test_a_per_table_job_is_not_the_batch_job(self):
        job_registry.registry.create("Projects")

        response = self.client.get("/api/v1/documentor/all/")

        self.assertEqual(response.status_code, 404)


class DocumentAllStopTests(unittest.TestCase):
    """GET /api/v1/documentor/all/stop/"""

    def setUp(self):
        self.client = TestClient(main.app)
        job_registry.registry.clear()

    def test_sets_the_stop_flag_on_the_running_job(self):
        job_id = job_registry.registry.create_batch()
        job_registry.registry.start_batch(job_id)

        body = self.client.get("/api/v1/documentor/all/stop/").json()

        self.assertEqual(body["status"], job_registry.RUNNING)
        self.assertTrue(body["stop_requested"])
        self.assertTrue(job_registry.registry.batch_stop_requested(job_id))

    def test_stopping_a_finished_job_changes_nothing(self):
        job_id = job_registry.registry.create_batch()
        job_registry.registry.complete_batch(job_id)

        body = self.client.get("/api/v1/documentor/all/stop/").json()

        self.assertEqual(body["status"], job_registry.COMPLETED)
        self.assertFalse(body["stop_requested"])

    def test_without_a_started_batch_is_404(self):
        response = self.client.get("/api/v1/documentor/all/stop/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(), {"detail": "No documentation job has been started."}
        )


class FakeFieldsTable:
    """Stand-in for ``MIS_TableFields``.

    ``undocumented`` is the list behind ``/tables/fields/without-description/``:
    a saved description removes the field from it, exactly like the real
    filter, so the next request starts again at the front.
    """

    def __init__(self, fields, stale=()):
        self.fields = {table: list(names) for table, names in fields.items()}
        self.undocumented = [
            (table, name) for table, names in fields.items() for name in names
        ]
        self.stale = set(stale)
        self.saved = []

    def page(self, limit, offset):
        rows = [
            {"id": index, "TableName": table, "FieldName": name}
            for index, (table, name) in enumerate(self.undocumented, start=1)
        ]
        window = rows[offset : offset + limit + 1]

        return {"items": window[:limit], "has_more_page": len(window) > limit}

    def table_fields(self, table_name):
        # A "stale" table was documented by someone else after the list was read.
        missing = (
            set()
            if table_name in self.stale
            else {name for table, name in self.undocumented if table == table_name}
        )

        return [
            {
                "FieldName": name,
                "description": None if name in missing else "موجود",
            }
            for name in self.fields.get(table_name, [])
        ]

    def save(self, table_name, descriptions):
        self.saved.append((table_name, dict(descriptions)))
        self.undocumented = [
            (table, name)
            for table, name in self.undocumented
            if not (table == table_name and name in descriptions)
        ]

        return len(descriptions)


class DocumentAllJobTests(unittest.TestCase):
    """app/core/services/documentor_service.py::run_all_tables_job"""

    FIELDS = {"Projects": ["Title", "Code"], "Users": ["Name"]}

    def setUp(self):
        job_registry.registry.clear()
        self.job_id = job_registry.registry.create_batch()
        sleep = patch.object(documentor_service.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def _run(
        self,
        fields=None,
        answer=None,
        fail_tables=(),
        stop_after=None,
        page_size=50,
        stale=(),
        extra_rows=(),
    ):
        """Run the batch worker with a fake database and a fake per-table job.

        ``answer(table)`` builds the LLM text stored in the child job; the
        default is valid JSON describing every undocumented field of the table.
        """
        database = FakeFieldsTable(self.FIELDS if fields is None else fields, stale)
        database.undocumented.extend(extra_rows)
        runs = []

        def fake_run(table_job_id, table_name):
            runs.append(table_name)
            job_registry.registry.start(table_job_id)

            if table_name in fail_tables:
                job_registry.registry.fail(table_job_id, f"boom {table_name}")
                return

            text = (
                answer(table_name)
                if answer is not None
                else json.dumps(
                    {
                        "fields": [
                            {
                                "field_name": name,
                                "description": f"توضیح {name}",
                                "confidence": 90,
                            }
                            for table, name in database.undocumented
                            if table == table_name
                        ]
                    },
                    ensure_ascii=False,
                )
            )
            job_registry.registry.append(table_job_id, text)
            job_registry.registry.complete(table_job_id)

            if stop_after == table_name:
                job_registry.registry.request_batch_stop(self.job_id)

        with patch.object(
            documentor_service.settings, "PAGINATIONSIZE", page_size
        ), patch.object(
            table_service,
            "get_fields_without_description_service",
            side_effect=database.page,
        ) as service, patch.object(
            table_service, "get_table_fields_service", side_effect=database.table_fields
        ), patch.object(
            table_service, "set_field_descriptions_service", side_effect=database.save
        ), patch.object(
            documentor_service, "run_table_context_job", side_effect=fake_run
        ):
            documentor_service.run_all_tables_job(self.job_id)

        offsets = [call.kwargs["offset"] for call in service.call_args_list]

        return job_registry.registry.get_batch(self.job_id), database, runs, offsets

    def test_documents_every_table_once_and_saves_descriptions(self):
        job, database, runs, _ = self._run()

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertIsNotNone(job["started_at"])
        self.assertIsNotNone(job["finished_at"])
        self.assertEqual(job["batches"], 1)
        self.assertEqual(job["tables_done"], 2)
        self.assertEqual(job["tables_failed"], 0)
        self.assertEqual(job["fields_saved"], 3)
        self.assertIsNone(job["current_table"])
        # Projects has two undocumented fields but one answer describes both.
        self.assertEqual(runs, ["Projects", "Users"])
        self.assertEqual(
            database.saved,
            [
                ("Projects", {"Title": "توضیح Title", "Code": "توضیح Code"}),
                ("Users", {"Name": "توضیح Name"}),
            ],
        )
        self.assertEqual(database.undocumented, [])
        self.assertEqual(
            [(entry["table"], entry["status"]) for entry in job["log"]],
            [
                ("Projects", job_registry.COMPLETED),
                ("Users", job_registry.COMPLETED),
            ],
        )
        self.assertEqual(job["log"][0]["saved_fields"], ["Code", "Title"])
        self.assertEqual(job["log"][0]["missing_fields"], [])
        self.assertIsNotNone(job["log"][0]["job_id"])

    def test_takes_batch_after_batch_until_the_list_is_empty(self):
        fields = {name: ["Field"] for name in ("A", "B", "C", "D", "E")}
        job, database, runs, offsets = self._run(fields=fields, page_size=2)

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["batches"], 3)
        self.assertEqual(job["tables_done"], 5)
        self.assertEqual(runs, ["A", "B", "C", "D", "E"])
        self.assertEqual(database.undocumented, [])
        # Documented tables leave the list, so every request starts at the front.
        self.assertEqual(offsets, [0, 0, 0, 0])

    def test_a_failed_table_does_not_stop_the_next_one_and_is_not_retried(self):
        job, database, runs, offsets = self._run(
            fields={"Projects": ["Title"], "Users": ["Name"]},
            fail_tables=("Projects",),
            page_size=1,
        )

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["tables_done"], 2)
        self.assertEqual(job["tables_failed"], 1)
        self.assertEqual(job["consecutive_errors"], 0)
        self.assertEqual(job["log"][0]["status"], job_registry.FAILED)
        self.assertEqual(job["log"][0]["error"], "boom Projects")
        self.assertEqual(job["log"][0]["saved_fields"], [])
        # Projects stays in the list, so it is skipped by moving to the next page.
        self.assertEqual(runs, ["Projects", "Users"])
        self.assertEqual(offsets, [0, 0, 1, 1])
        self.assertEqual([table for table, _ in database.saved], ["Users"])

    def test_max_consecutive_failures_stop_the_batch(self):
        limit = documentor_service.MAX_CONSECUTIVE_FAILURES
        names = [f"T{i}" for i in range(limit + 2)]
        job, database, runs, _ = self._run(
            fields={name: ["Field"] for name in names}, fail_tables=set(names)
        )

        self.assertEqual(job["status"], job_registry.FAILED)
        self.assertEqual(job["tables_done"], limit)
        self.assertEqual(job["tables_failed"], limit)
        self.assertIn(f"{limit} consecutive table failures", job["error"])
        self.assertIn(f"boom T{limit - 1}", job["error"])
        self.assertIsNotNone(job["finished_at"])
        self.assertEqual(runs, names[:limit])
        self.assertEqual(database.saved, [])

    def test_a_success_resets_the_failure_streak(self):
        names = [f"T{i}" for i in range(8)]
        job, _, _, _ = self._run(
            fields={name: ["Field"] for name in names},
            fail_tables={"T0", "T1", "T2", "T3", "T5", "T6", "T7"},
        )

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["tables_failed"], 7)

    def test_stop_request_ends_the_batch_after_the_current_table(self):
        job, _, runs, _ = self._run(stop_after="Projects")

        self.assertEqual(job["status"], job_registry.STOPPED)
        self.assertTrue(job["stop_requested"])
        self.assertEqual(job["tables_done"], 1)
        self.assertIn("Stopped by request", job["error"])
        self.assertEqual(runs, ["Projects"])
        self.assertEqual([entry["table"] for entry in job["log"]], ["Projects"])

    def test_an_unparseable_answer_counts_as_a_failed_table(self):
        job, database, _, _ = self._run(
            fields={"Projects": ["Title"]}, answer=lambda name: "nope"
        )

        self.assertEqual(job["tables_done"], 1)
        self.assertEqual(job["tables_failed"], 1)
        self.assertTrue(job["log"][0]["error"].startswith("ValueError: "))
        self.assertIn("no description", job["log"][0]["error"])
        self.assertEqual(database.saved, [])

    def test_only_the_undocumented_fields_are_saved(self):
        answer = json.dumps(
            {
                "fields": [
                    {"field_name": "Title", "description": "درست"},
                    {"field_name": "Other", "description": "نباید ذخیره شود"},
                ]
            },
            ensure_ascii=False,
        )
        job, database, _, _ = self._run(
            fields={"Projects": ["Title"]}, answer=lambda name: answer
        )

        self.assertEqual(database.saved, [("Projects", {"Title": "درست"})])
        self.assertEqual(job["fields_saved"], 1)

    def test_a_partial_answer_is_logged_and_not_retried_in_the_same_run(self):
        answer = json.dumps(
            {"fields": [{"field_name": "Title", "description": "عنوان"}]},
            ensure_ascii=False,
        )
        job, database, runs, _ = self._run(
            fields={"Projects": ["Title", "Code"]}, answer=lambda name: answer
        )

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["tables_failed"], 0)
        self.assertEqual(job["log"][0]["saved_fields"], ["Title"])
        self.assertEqual(job["log"][0]["missing_fields"], ["Code"])
        self.assertEqual(runs, ["Projects"])
        self.assertEqual(database.undocumented, [("Projects", "Code")])

    def test_a_table_documented_in_the_meantime_is_skipped_without_the_llm(self):
        job, database, runs, _ = self._run(
            fields={"Projects": ["Title"]}, stale=("Projects",)
        )

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["tables_done"], 1)
        self.assertEqual(job["log"][0]["status"], job_registry.COMPLETED)
        self.assertIsNone(job["log"][0]["job_id"])
        self.assertEqual(runs, [])
        self.assertEqual(database.saved, [])

    def test_a_field_row_without_a_table_name_is_skipped(self):
        with self.assertLogs("app", level="WARNING"):
            job, _, runs, _ = self._run(
                fields={}, extra_rows=[(None, "Orphan")]
            )

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["tables_done"], 0)
        self.assertEqual(runs, [])

    def test_an_empty_list_completes_without_running_anything(self):
        job, _, runs, offsets = self._run(fields={})

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["batches"], 0)
        self.assertEqual(job["tables_done"], 0)
        self.assertEqual(runs, [])
        self.assertEqual(offsets, [0])
        self.sleep.assert_not_called()

    def test_an_error_while_reading_the_list_fails_the_batch(self):
        with patch.object(
            table_service,
            "get_fields_without_description_service",
            side_effect=RuntimeError("db down"),
        ), self.assertLogs("app", level="ERROR"):
            documentor_service.run_all_tables_job(self.job_id)

        job = job_registry.registry.get_batch(self.job_id)

        self.assertEqual(job["status"], job_registry.FAILED)
        self.assertEqual(job["error"], "RuntimeError: db down")

    def test_waits_one_second_between_tables(self):
        fields = {name: ["Field"] for name in ("A", "B", "C")}
        self._run(fields=fields)

        self.assertEqual(
            [call.args[0] for call in self.sleep.call_args_list],
            [documentor_service.TABLE_DELAY_SECONDS] * 2,
        )

    def test_waits_five_seconds_after_a_failed_table(self):
        self._run(fail_tables=("Projects",))

        self.assertEqual(
            [call.args[0] for call in self.sleep.call_args_list],
            [documentor_service.ERROR_DELAY_SECONDS],
        )


class DocumentAllHelperTests(unittest.TestCase):
    """The small helpers behind ``run_all_tables_job``."""

    def test_fetch_batch_passes_limit_and_offset_and_returns_the_flag(self):
        page = {"items": [{"TableName": "Projects"}], "has_more_page": True}

        with patch.object(
            documentor_service.settings, "PAGINATIONSIZE", 7
        ), patch.object(
            table_service, "get_fields_without_description_service", return_value=page
        ) as service:
            items, has_more_page = documentor_service._fetch_fields_batch(14)

        self.assertEqual(items, [{"TableName": "Projects"}])
        self.assertTrue(has_more_page)
        service.assert_called_once_with(limit=7, offset=14)

    def test_fetch_batch_tolerates_a_missing_items_key(self):
        with patch.object(
            table_service,
            "get_fields_without_description_service",
            return_value={"has_more_page": False},
        ):
            items, has_more_page = documentor_service._fetch_fields_batch(0)

        self.assertEqual(items, [])
        self.assertFalse(has_more_page)

    def test_tables_are_distinct_in_order_and_skip_the_attempted_ones(self):
        items = [
            {"TableName": "B", "FieldName": "x"},
            {"TableName": "A", "FieldName": "x"},
            {"TableName": "B", "FieldName": "y"},
            {"TableName": "C", "FieldName": "x"},
            {"TableName": " ", "FieldName": "z"},
        ]

        with self.assertLogs("app", level="WARNING"):
            tables = documentor_service._tables_to_document(items, {"A"})

        self.assertEqual(tables, ["B", "C"])

    def test_the_undocumented_rule_matches_the_without_description_list(self):
        for value in (None, "", "  ", "null", "NULL", "نامشخص"):
            self.assertTrue(documentor_service._is_undocumented(value), value)

        self.assertFalse(documentor_service._is_undocumented("شناسه"))


class DocumentorErrorTests(unittest.TestCase):
    """Saved errors keep the exception type, not just the message."""

    def setUp(self):
        job_registry.registry.clear()

    def test_connect_error_is_reported_with_its_qualified_type(self):
        job_id = job_registry.registry.create("aa")

        def unified(system_prompt, query, server_id):
            raise httpx.ConnectError("[Errno -2] Name or service not known")

        with patch.object(
            documentor_service.table_service,
            "get_table_fields_service",
            return_value=[{"FieldName": "col1", "description": None}],
        ), patch.object(
            documentor_service, "build_table_context", return_value="Table: aa"
        ), patch.object(
            documentor_service.ai_client, "query_llm_unified", side_effect=unified
        ):
            with self.assertLogs("app", level="ERROR"):
                documentor_service.run_table_context_job(job_id, "aa")

        job = job_registry.registry.get(job_id)

        self.assertEqual(job["status"], job_registry.FAILED)
        self.assertEqual(
            job["error"],
            "httpx.ConnectError: [Errno -2] Name or service not known",
        )


if __name__ == "__main__":
    unittest.main()
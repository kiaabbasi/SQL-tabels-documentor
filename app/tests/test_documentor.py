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
    """app/core/services/documentor_service.py::run_table_context_job"""

    def setUp(self):
        job_registry.registry.clear()
        self.job_id = job_registry.registry.create("Projects")

    def _run(self, stream):
        with patch.object(
            table_service,
            "get_table_fields_service",
            return_value=[
                {"FieldName": "Code", "description": None},
                {"FieldName": "Title", "description": "موجود"},
            ],
        ), patch.object(
            documentor_service, "build_table_context", return_value="Table: Projects"
        ), patch.object(
            documentor_service.ai_client, "query_llm_stream", side_effect=stream
        ):
            documentor_service.run_table_context_job(self.job_id, "Projects")

        return job_registry.registry.get(self.job_id)

    def test_streams_only_undocumented_fields_and_completes(self):
        prompts = []

        def stream(system_prompt, query, server_id):
            prompts.append((system_prompt, query, server_id))
            yield "{\"fields\": "
            yield "[]}"

        job = self._run(stream)

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["result"], '{"fields": []}')
        self.assertIsNone(job["error"])

        system_prompt, query, server_id = prompts[0]
        self.assertIn("Persian", system_prompt)
        self.assertIn("['Code']", query)
        self.assertIn("Table: Projects", query)
        self.assertNotIn("Title", query)
        self.assertEqual(server_id, 1)

    def test_status_is_running_while_the_stream_is_open(self):
        seen = []

        def stream(system_prompt, query, server_id):
            yield "first"
            seen.append(job_registry.registry.get(self.job_id)["status"])
            yield "second"

        self._run(stream)

        self.assertEqual(seen, [job_registry.RUNNING])

    def test_failure_is_recorded_instead_of_raised(self):
        def stream(system_prompt, query, server_id):
            raise ValueError("AI_X_API_KEY is not set in app/.env")
            yield  # pragma: no cover - keeps this a generator

        with self.assertLogs("app", level="ERROR"):
            job = self._run(stream)

        self.assertEqual(job["status"], job_registry.FAILED)
        self.assertEqual(
            job["error"],
            "ValueError: AI_X_API_KEY is not set in app/.env",
        )
        self.assertIsNone(job["result"])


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

    def test_reports_progress_current_field_and_log(self):
        job_id = job_registry.registry.create_batch()
        job_registry.registry.start_batch(job_id)
        job_registry.registry.set_batch_total(job_id, 3)
        job_registry.registry.record_batch_field(
            job_id, "Projects", "Title", job_registry.COMPLETED, "child-1"
        )
        job_registry.registry.record_batch_field(
            job_id, "Users", "Name", job_registry.FAILED, "child-2", "boom"
        )
        job_registry.registry.set_batch_current(job_id, "Orders", "Total")

        body = self.client.get("/api/v1/documentor/all/").json()

        self.assertNotIn("job_id", body)
        self.assertEqual(body["status"], job_registry.RUNNING)
        self.assertEqual(body["total_fields"], 3)
        self.assertEqual(body["done"], 2)
        self.assertEqual(body["failed"], 1)
        self.assertEqual(body["remaining"], 1)
        self.assertEqual(body["current_table"], "Orders")
        self.assertEqual(body["current_field"], "Total")
        self.assertEqual(body["consecutive_errors"], 1)
        self.assertEqual(
            body["log"],
            [
                {
                    "table": "Projects",
                    "field": "Title",
                    "status": job_registry.COMPLETED,
                    "job_id": "child-1",
                    "error": None,
                },
                {
                    "table": "Users",
                    "field": "Name",
                    "status": job_registry.FAILED,
                    "job_id": "child-2",
                    "error": "boom",
                },
            ],
        )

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


class DocumentAllJobTests(unittest.TestCase):
    """app/core/services/documentor_service.py::run_all_tables_job"""

    ROWS = [
        {"TableName": "Projects", "FieldName": "Title"},
        {"TableName": "Projects", "FieldName": "Code"},
        {"TableName": "Users", "FieldName": "Name"},
    ]
    FIELDS = {"Projects": ["Title", "Code"], "Users": ["Name"]}

    def setUp(self):
        job_registry.registry.clear()
        self.job_id = job_registry.registry.create_batch()
        sleep = patch.object(documentor_service.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def _run(
        self,
        rows=None,
        answer=None,
        fail_tables=(),
        stop_after=None,
    ):
        """Run the batch worker with a fake per-table job.

        ``answer(table)`` builds the LLM text stored in the child job; the
        default is valid JSON describing every field of that table.
        """
        rows = self.ROWS if rows is None else rows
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
                                "field_name": field_name,
                                "description": f"توضیح {field_name}",
                                "confidence": 90,
                            }
                            for field_name in self.FIELDS[table_name]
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
            documentor_service, "fetch_undocumented_fields", return_value=rows
        ), patch.object(
            documentor_service, "run_table_context_job", side_effect=fake_run
        ), patch.object(
            documentor_service.table_service,
            "set_field_descriptions_service",
            return_value=1,
        ) as save:
            documentor_service.run_all_tables_job(self.job_id)

        return job_registry.registry.get_batch(self.job_id), save, runs

    def test_documents_every_field_and_saves_descriptions(self):
        job, save, runs = self._run()

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["total_fields"], 3)
        self.assertEqual(job["done"], 3)
        self.assertEqual(job["failed"], 0)
        self.assertEqual(job["remaining"], 0)
        self.assertIsNone(job["current_table"])
        self.assertIsNone(job["current_field"])
        self.assertEqual(
            [(entry["table"], entry["field"]) for entry in job["log"]],
            [("Projects", "Title"), ("Projects", "Code"), ("Users", "Name")],
        )
        self.assertTrue(
            all(entry["status"] == job_registry.COMPLETED for entry in job["log"])
        )
        # The first Projects answer describes Title and Code, so Code's own row
        # is not sent to the LLM again.
        self.assertEqual(runs, ["Projects", "Users"])
        self.assertEqual(
            [call.args for call in save.call_args_list],
            [
                (
                    "Projects",
                    {"Title": "توضیح Title", "Code": "توضیح Code"},
                ),
                ("Users", {"Name": "توضیح Name"}),
            ],
        )

    def test_a_failed_field_does_not_stop_the_next_one(self):
        rows = [
            {"TableName": "Projects", "FieldName": "Title"},
            {"TableName": "Users", "FieldName": "Name"},
        ]
        job, save, _ = self._run(rows=rows, fail_tables=("Projects",))

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["done"], 2)
        self.assertEqual(job["failed"], 1)
        self.assertEqual(job["consecutive_errors"], 0)
        self.assertEqual(job["log"][0]["status"], job_registry.FAILED)
        self.assertEqual(job["log"][0]["error"], "boom Projects")
        self.assertEqual([call.args[0] for call in save.call_args_list], ["Users"])

    def test_five_consecutive_failures_stop_the_batch(self):
        rows = [{"TableName": f"T{i}", "FieldName": "Field"} for i in range(7)]
        fail_tables = {f"T{i}" for i in range(7)}
        job, save, _ = self._run(rows=rows, fail_tables=fail_tables)

        self.assertEqual(job["status"], job_registry.FAILED)
        self.assertEqual(job["total_fields"], 7)
        self.assertEqual(job["done"], 5)
        self.assertEqual(job["failed"], 5)
        self.assertEqual(job["remaining"], 2)
        self.assertIn("5 consecutive field failures", job["error"])
        self.assertIn("boom T4", job["error"])
        save.assert_not_called()

    def test_stop_request_ends_the_batch_after_the_current_field(self):
        job, _, _ = self._run(stop_after="Projects")

        self.assertEqual(job["status"], job_registry.STOPPED)
        self.assertTrue(job["stop_requested"])
        self.assertEqual(job["done"], 1)
        self.assertEqual(job["remaining"], 2)
        self.assertIn("Stopped by request", job["error"])
        self.assertEqual(
            [(entry["table"], entry["field"]) for entry in job["log"]],
            [("Projects", "Title")],
        )

    def test_an_unparseable_answer_counts_as_a_failed_field(self):
        rows = [{"TableName": "Projects", "FieldName": "Title"}]
        job, save, _ = self._run(rows=rows, answer=lambda name: "nope")

        self.assertEqual(job["done"], 1)
        self.assertEqual(job["failed"], 1)
        self.assertTrue(job["log"][0]["error"].startswith("ValueError: "))
        self.assertIn("no description", job["log"][0]["error"])
        save.assert_not_called()

    def test_only_the_requested_fields_are_saved(self):
        rows = [{"TableName": "Projects", "FieldName": "Title"}]
        answer = json.dumps(
            {
                "fields": [
                    {"field_name": "Title", "description": "درست"},
                    {"field_name": "Other", "description": "نباید ذخیره شود"},
                ]
            },
            ensure_ascii=False,
        )
        job, save, _ = self._run(rows=rows, answer=lambda name: answer)

        save.assert_called_once_with("Projects", {"Title": "درست"})
        self.assertEqual(job["done"], 1)

    def test_a_field_already_saved_in_the_run_is_skipped(self):
        job, _, runs = self._run()

        self.assertEqual(runs, ["Projects", "Users"])
        code_entry = job["log"][1]
        self.assertEqual(code_entry["field"], "Code")
        self.assertEqual(code_entry["status"], job_registry.COMPLETED)
        self.assertIsNone(code_entry["job_id"])

    def test_a_field_row_without_names_counts_as_a_failure(self):
        rows = [{"TableName": None, "FieldName": "Orphan"}]
        job, _, runs = self._run(rows=rows)

        self.assertEqual(runs, [])
        self.assertEqual(job["done"], 1)
        self.assertEqual(job["failed"], 1)
        self.assertIn("no TableName", job["log"][0]["error"])

    def test_an_empty_work_list_completes_without_running_anything(self):
        job, _, runs = self._run(rows=[])

        self.assertEqual(job["status"], job_registry.COMPLETED)
        self.assertEqual(job["total_fields"], 0)
        self.assertEqual(job["done"], 0)
        self.assertEqual(runs, [])
        self.sleep.assert_not_called()

    def test_waits_one_second_between_fields(self):
        self._run()

        self.assertEqual(
            [call.args[0] for call in self.sleep.call_args_list],
            [documentor_service.FIELD_DELAY_SECONDS] * 2,
        )

    def test_waits_five_seconds_after_a_failed_field(self):
        rows = [
            {"TableName": "Projects", "FieldName": "Title"},
            {"TableName": "Users", "FieldName": "Name"},
        ]
        self._run(rows=rows, fail_tables=("Projects",))

        self.assertEqual(
            [call.args[0] for call in self.sleep.call_args_list],
            [documentor_service.ERROR_DELAY_SECONDS],
        )


class DocumentAllFetchTests(unittest.TestCase):
    """app/core/services/documentor_service.py::fetch_undocumented_fields"""

    def test_walks_every_page_with_limit_and_offset(self):
        pages = {
            0: {
                "items": [
                    {"TableName": "Projects", "FieldName": "Title"},
                    {"TableName": "Projects", "FieldName": "Code"},
                ],
                "has_more_page": True,
            },
            2: {
                "items": [{"TableName": "Users", "FieldName": "Name"}],
                "has_more_page": False,
            },
        }

        def fetch(limit, offset):
            self.assertEqual(limit, 2)
            return pages[offset]

        with patch.object(documentor_service.settings, "PAGINATIONSIZE", 2), patch.object(
            table_service, "get_fields_without_description_service", side_effect=fetch
        ) as service:
            fields = documentor_service.fetch_undocumented_fields()

        self.assertEqual(
            [row["FieldName"] for row in fields], ["Title", "Code", "Name"]
        )
        self.assertEqual(
            [call.kwargs for call in service.call_args_list],
            [{"limit": 2, "offset": 0}, {"limit": 2, "offset": 2}],
        )

    def test_stops_on_an_empty_page_even_if_more_is_claimed(self):
        with patch.object(documentor_service.settings, "PAGINATIONSIZE", 2), patch.object(
            table_service,
            "get_fields_without_description_service",
            return_value={"items": [], "has_more_page": True},
        ) as service:
            fields = documentor_service.fetch_undocumented_fields()

        self.assertEqual(fields, [])
        service.assert_called_once()

    def test_accepts_a_plain_list(self):
        rows = [{"TableName": "Projects", "FieldName": "Title"}]

        with patch.object(
            table_service, "get_fields_without_description_service", return_value=rows
        ):
            fields = documentor_service.fetch_undocumented_fields()

        self.assertEqual(fields, rows)


class DocumentorErrorTests(unittest.TestCase):
    """Saved errors keep the exception type, not just the message."""

    def setUp(self):
        job_registry.registry.clear()

    def test_connect_error_is_reported_with_its_qualified_type(self):
        job_id = job_registry.registry.create("aa")

        def stream(system_prompt, query, server_id):
            raise httpx.ConnectError("[Errno -2] Name or service not known")
            yield  # pragma: no cover - keeps this a generator

        with patch.object(
            documentor_service.table_service,
            "get_table_fields_service",
            return_value=[{"FieldName": "col1", "description": None}],
        ), patch.object(
            documentor_service, "build_table_context", return_value="Table: aa"
        ), patch.object(
            documentor_service.ai_client, "query_llm_stream", side_effect=stream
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

# Documentor API — `/api/v1/documentor`

Source: `app/api/v1/endpoints/documentor.py` (logic in
`app/core/services/documentor_service.py`). Router tag: `Documentor`.

The per-table routes do not add data: they combine the metadata exposed by
`/api/v1/tables/...` into one text block meant to be pasted into an AI prompt.
The batch routes (`/all/...`) are the exception — that job writes the generated
field descriptions back to MariaDB.

## Endpoints

| Method | Path | Store | Success | Error |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/documentor/{table_name}/context/` | Neo4j + MariaDB | `200` context text | `404` table row missing |
| `GET` | `/api/v1/documentor/{table_name}/start_documentor/` | MariaDB + Neo4j + LLM | `200` job id | `404` table row missing |
| `GET` | `/api/v1/documentor/jobs/{job_id}/` | in-memory registry | `200` job state | `404` unknown job |
| `GET` | `/api/v1/documentor/all/start/` | in-memory registry | `200` batch state | `409` batch already active |
| `GET` | `/api/v1/documentor/all/` | in-memory registry | `200` batch state | `404` no batch started |
| `GET` | `/api/v1/documentor/all/stop/` | in-memory registry | `200` batch state | `404` no batch started |

---

## `GET /api/v1/documentor/{table_name}/context/`

One human-readable description of a table: its `MIS_Tables` row, its
`MIS_TableFields` rows, the system pages that read/other it, the source content
of the first page that writes it, and its `FieldDataMappings` rows.

### Path parameters

| Name | Type | Description |
| --- | --- | --- |
| `table_name` | string | `MIS_Tables.name` (URL-encode spaces) |

### Response `200`

```json
{
  "table": "Projects",
  "context": "Table: Projects\n\n## Table information\n- id: 12\n- name: Projects\n- description: پروژه‌ها\n\n## Fields (2)\n1. Code — id=3, TableName=Projects, Description=شناسه\n2. Title — id=4, TableName=Projects\n\n## System pages using this table\nRead: گزارش پروژه‌ها\nWrite: مدیریت پروژه‌ها\nOther: (none)\n\n## Write page content (مدیریت پروژه‌ها)\n<?php echo $project->title; ?>\n\n## Field data mappings (1)\n1. Status — FieldsDataMappingID=7, TableName=Projects, ShowValue=فعال"
}
```

`context` is a single string with six parts separated by a blank line:

1. `Table: <name>` — one-line heading.
2. `## Table information` — every non-empty column of the `MIS_Tables` row as
   `- column: value`.
3. `## Fields (<n>)` — one numbered line per field, labelled by `FieldName`
   (or `field <i>` when the row has no name) followed by its remaining
   non-empty columns as `column=value`.
4. `## System pages using this table` — `Read:`, `Write:` and `Other:` lines
   with comma-separated page names, capped at **10 read, 10 write and 10
   other** (`MAX_READ_RELATIONS`, `MAX_WRITE_RELATIONS`, `MAX_OTHER_RELATIONS`
   in `documentor_service.py`). These are maximums, not targets: a bucket with
   fewer entries shows them all. A capped line ends with ` … (+N more)`, e.g.
   `Read: a, b, … (+5 more)`; the uncapped lists stay available on
   `/api/v1/tables/{table_name}/relations/`.
5. `## Write page content (<page name>)` — the `PageContent.content` column of
   one of the write pages, so the prompt gets real code alongside the file
   name. Write pages are tried in list order and the first one that has content
   wins (at most 10 are tried, `MAX_WRITE_RELATIONS`); several content rows of
   that page are separated by a blank line. When the table has no write page
   the section reads `(no write page for this table)`; when no tried page has
   content it reads `(no content recorded for this write page)`.
6. `## Field data mappings (<n>)` — same numbered layout as the fields.

Formatting rules:

- `NULL`/empty values are omitted to keep the text compact; empty collections
  are stated instead of removed (`(no fields recorded for this table)`,
  `Read: (none)`, ...).
- `date`/`datetime` values render as ISO-8601 (`2026-01-02 03:04:05` for
  datetimes).
- Column order follows the database row order; nothing is sorted or renamed.

### Response `404`

```json
{ "detail": "Table 'Missing' does not exist." }
```

Raised when MariaDB has no `MIS_Tables` row with that `name`. A table that only
exists in Neo4j still returns `200` — its relations section then reads
`(no Table node for this table in the graph)`.

### Implementation

1. `documentor_service.build_table_context(name)` calls
   `table_service.get_table_information_service` first and returns `None`
   (→ `404`) when the row is missing, without touching the other stores.
2. It then calls `get_table_fields_service`, `get_table_relations_service` and
   `get_field_data_mappings_service`, formats each result with the private
   helpers (`_information_section`, `_numbered_section`, `_relations_section`)
   and joins the sections with blank lines.
3. `_write_page_content_section` walks the relations' write bucket (at most 10
   entries) and calls `page_service.get_pages_by_name(name)` — the same batch
   reader `/api/v1/pages/{page_name}` uses — until a page returns rows, then
   keeps only the `content` column. No Neo4j/SQL runs in this service. The
   display caps apply when formatting only: the repository/service still return
   every relation, so the lookup can reach any of the first 10 write pages.
4. `documentor.get_table_context` wraps the string as
   `{"table": ..., "context": ...}`.

One request performs four table lookups (one MariaDB query for the table's own
rows, one for fields, one for mappings, plus one Cypher query) and, when a
write page exists, one extra Cypher query plus one MariaDB query for that
page's content. There is no caching, so each call re-reads the stores.

---

## `GET /api/v1/documentor/{table_name}/start_documentor/`

Starts a background job that asks the LLM for a short Persian description of
the table's undocumented fields, and returns its id immediately. The job runs
in the API process (Starlette `BackgroundTasks`), so its state lives in memory
only — see `GET /jobs/{job_id}/`.

### Path parameters

| Name | Type | Description |
| --- | --- | --- |
| `table_name` | string | `MIS_Tables.name` (URL-encode spaces) |

### Response `200`

```json
{ "table": "Projects", "job_id": "9f8c1e0d5b7a4c3f8e2d1a6b0c4f7e93" }
```

`job_id` is a fresh `uuid.uuid4().hex` per request, registered as `pending`
before the response is sent.

### Response `404`

```json
{ "detail": "Table 'Missing' does not exist." }
```

Raised before the job is queued when MariaDB has no `MIS_Tables` row.

### Implementation

1. `documentor.create_document_table_job` calls
   `table_service.get_table_information_service(name)` as the existence check
   (→ `404` when it returns `None`).
2. `job_registry.registry.create(name)` stores the job as `pending`
   and returns its id.
3. `background_tasks.add_task(_run_table_context_job, job_id, name)` hands the
   job to Starlette's `BackgroundTasks`: it starts after the response is sent,
   in the AnyIO threadpool, because `_run_table_context_job` is a plain `def`.
4. `_run_table_context_job` marks the job `running`, collects the
   `FieldName` of every field whose `description` is `NULL`, `''` or `'null'`,
   builds the context block shown above, and streams one LLM answer with
   `ai_client.query_llm_stream`. Every chunk is appended to the job as it
   arrives. Success sets `status` to `completed`; an exception is logged and
   sets it to `failed` with the message in `error` — it never escapes the
   background task.

This route writes nothing back to either store: the generated descriptions
stay in the job, which is why the status route returns the raw text. Saving
descriptions is done only by the batch job below.

---

## `GET /api/v1/documentor/jobs/{job_id}/`

Current state of one job, read from the in-memory registry at request time.
There is no push/streaming: a client polls this route.

### Path parameters

| Name | Type | Description |
| --- | --- | --- |
| `job_id` | string | The id returned by `start_documentor` |

### Response `200`

```json
{
  "job_id": "9f8c1e0d5b7a4c3f8e2d1a6b0c4f7e93",
  "table": "Projects",
  "status": "running",
  "result": "{\"fields\": [{\"field_name\": \"Code\", ...",
  "error": null
}
```

| Field | Meaning |
| --- | --- |
| `status` | `pending`, `running`, `completed` or `failed` |
| `result` | LLM text received so far, joined in order; `null` until the first chunk, so a `running` job shows a partial answer |
| `error` | Failure message when `status` is `failed`, else `null`; it starts with the exception type, e.g. `httpx.ConnectError: [Errno -2] Name or service not known` |

### Response `404`

```json
{ "detail": "Job 'abc' does not exist." }
```

Raised for an unknown id — including a job that was dropped because the
process restarted, or that ran in a different uvicorn worker (each worker has
its own registry, and nothing is persisted). The registry is never pruned, so
ids accumulate for the lifetime of the process.

The batch routes below have no id of their own: there is only one batch job,
served by `GET /api/v1/documentor/all/`.

---

## `GET /api/v1/documentor/all/start/`

Starts the one background job that documents **every field** that still has no
description, and returns its state immediately. There is only one such job and
no id: starting a new run drops the previous finished one.

### Response `200`

```json
{
  "status": "pending",
  "total_fields": 0,
  "done": 0,
  "remaining": 0,
  "failed": 0,
  "current_table": null,
  "current_field": null,
  "consecutive_errors": 0,
  "stop_requested": false,
  "error": null,
  "log": []
}
```

### Response `409`

```json
{ "detail": "A documentation job is already running." }
```

Returned when another batch is `pending` or `running`; one batch runs at a time.
A finished (`completed`, `failed` or `stopped`) batch does not block a new one.

### What the job does

1. `documentor_service.run_all_tables_job` records the work-list size with one
   `SELECT COUNT(*)` (`table_service.count_fields_without_description_service`),
   then streams the rows behind `/api/v1/tables/fields/without-description/`
   through `documentor_service.iter_undocumented_fields`: one page of
   `settings.PAGINATIONSIZE` rows at a time, fetched inside the loop just before
   it is needed. Nothing is collected up front, so the job starts documenting
   immediately and never holds the whole table in memory. Paging uses a
   **keyset cursor** (the `id` of the last row, `AND id > ?`) rather than
   `offset`: saving descriptions removes rows from that filter, so an offset
   would drift and skip fields.
2. Each row is handled one at a time. Its `TableName` is passed to
   `documentor_service.run_table_context_job` — the same function
   `start_documentor` uses — wrapped in a normal per-table job. The child job id
   is stored in the batch log, so the full LLM answer stays available from
   `GET /jobs/{child_job_id}/`. The child job returns the field names it asked
   about, which is what the answer is filtered against.
3. A completed answer is parsed as
   `{"fields": [{"field_name", "description", ...}]}` (code fences and
   surrounding text are tolerated), filtered to the fields the child job
   requested for that table, and written with
   `description_repository.update_field_descriptions`: one parameterized
   `UPDATE MIS_TableFields SET description = ? WHERE TableName = ? AND
   FieldName = ?` per field. Fields the LLM invented are ignored, and values
   that still count as empty (`null`, `نامشخص`) are dropped.
4. One answer usually describes every undocumented field of its table, so the
   saved names are remembered: their own rows are not sent to the LLM again and
   are logged as `completed` with `job_id: null`.
5. A field that fails — LLM error, empty/unparseable answer, a missing
   description for that field, or a database error while saving — is recorded
   as `failed` and the batch **continues with the next field**. After **5
   consecutive failures** (`MAX_CONSECUTIVE_FAILURES`) the batch stops itself
   with `status="failed"` and an `error` naming the last failure; the remaining
   fields are not attempted. Every saved `error` starts with the exception type
   (`httpx.ConnectError: ...`, `ValueError: ...`), so a network failure is
   distinguishable from a database one.
6. A stop request ends the batch before the next field, so the field in progress
   is always finished and saved. The batch then reports `status="stopped"`.
7. Fields are handled strictly one after another inside the single background
   task — no thread pool and no parallel LLM calls. Before each next field the
   job waits `FIELD_DELAY_SECONDS` (1 s); after a failed field it waits
   `ERROR_DELAY_SECONDS` (5 s) instead.

The returned snapshot is taken before the background task runs, so it always
reports `status="pending"` and `total_fields=0`; both change within a poll or
two.

---

## `GET /api/v1/documentor/all/`

Progress and log of the batch job, read from the in-memory registry.

### Response `200`

```json
{
  "status": "running",
  "total_fields": 420,
  "done": 37,
  "remaining": 383,
  "failed": 2,
  "current_table": "Payments",
  "current_field": "Amount",
  "consecutive_errors": 0,
  "stop_requested": false,
  "error": null,
  "log": [
    { "table": "Projects", "field": "Title", "status": "completed", "job_id": "9f8c…", "error": null },
    { "table": "Users", "field": "Name", "status": "failed", "job_id": "1a2b…", "error": "boom" }
  ]
}
```

| Field | Meaning |
| --- | --- |
| `status` | `pending`, `running`, `completed`, `failed` or `stopped` |
| `total_fields` | Field rows with no description, from one `COUNT(*)` when the worker starts |
| `done` | Finished field rows, successful **and** failed |
| `remaining` | `total_fields - done` |
| `failed` | Finished field rows that failed |
| `current_table` | Table of the field being documented right now, `null` between fields |
| `current_field` | Field being documented right now, `null` between fields |
| `consecutive_errors` | Failures since the last success; reaching 5 ends the batch |
| `stop_requested` | `true` once a stop was asked for, while the current field finishes |
| `error` | Reason for `failed`/`stopped`, else `null`; failures include the exception type |
| `log` | One entry per finished field row: `table`, `field`, `status`, the child `job_id` and its `error` |

### Response `404`

```json
{ "detail": "No documentation job has been started." }
```

Returned before the first `start` (per-table jobs are not batch jobs).

---

## `GET /api/v1/documentor/all/stop/`

Asks the batch to stop. The worker checks the flag **before each field**, so the
field in progress is completed and saved first, then the batch ends with
`status="stopped"` and `error="Stopped by request before the next field."`.

### Response `200`

Same body as `GET /api/v1/documentor/all/` at that moment, with
`stop_requested: true`.

Stopping is idempotent: a finished batch is returned unchanged. `404` with the
same body as the status route when no batch has been started.

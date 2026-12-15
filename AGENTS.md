# AGENTS.md

Guidance for coding agents working in this repository.

## What this project is

A **FastAPI backend / API** that exposes read-only information about an internal
project-management system. Metadata lives in two stores:

- **Neo4j** (graph) — `Page` and `Table` nodes and the relations between them.
- **MariaDB** — relational metadata tables (`MIS_Tables`, `MIS_TableFields`,
  `FieldDataMappings`, ...).

No authentication, no server-side HTML. Every endpoint returns raw JSON built
from the database results. The only write path is the documentor batch job
(`GET /api/v1/documentor/all/start/`), which saves generated field descriptions
to `MIS_TableFields`; the per-table `start_documentor` route still writes nothing.

## Quickstart

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
# create app/.env manually (no example file is committed)
uvicorn main:app --reload --port 8000
```

- Swagger UI (offline, assets served from `static/swagger`): http://localhost:8000/docs
- Health check: `GET /health` → `{" OK ": true}`
- Docker: `docker compose up --build` (compose passes `app/.env` via `env_file`).

Entry point is `main.py`; it mounts `/static`, registers
`app.include_router(..., prefix="/api/v1")` for the `tables`, `pages` and
`documentor` routers, adds CORS and `RequestContextMiddleware`.

## Environment variables

Read from `app/.env` (git-ignored) through `app/core/config.py`. Missing values
default to `None`, so the app **starts** without them but fails on the first
database access.

| Variable | Purpose |
| --- | --- |
| `NEO4J_ADDRESS` | Bolt URI, e.g. `bolt://localhost:7687` |
| `NEO4J_USERNAME`, `NEO4J_PASSWORD` | Neo4j credentials |
| `MARIADB_ADDRESS` | `host:port` (split on the last `:`) |
| `MARIADB_USERNAME`, `MARIADB_PASSWORD` | MariaDB credentials |
| `MARIADB_DATABASE` | Schema name, default `myDataBase` |
| `<TABLE>_ADDRESS`, `_USERNAME`, `_PASSWORD`, `_DATABASE` | Per-table override; `<TABLE>` is `MIS_TABLES`, `MIS_TABLE_FIELDS`, `FIELD_DATA_MAPPINGS` or `PAGE_CONTENT`. Empty or missing values fall back to the `MARIADB_*` values above. |
| `AI_X_API_KEY` | API key for the internal LLM gateway (`app/utils/ai_client.py`), sent as the `X-API-Key` header |
| `DEBUG` | Enables DEBUG logging, default `True` |
| `PAGINATIONSIZE` | Page size for every paginated endpoint, default `50` |
| `ROOT_PATH` | Read in `main.py`, currently only logged/available as a constant |

`app/.env` is tracked by git, so only put real settings there, not local-only secrets.

## Architecture — keep this layering

```
app/api/v1/endpoints/*.py   HTTP layer: routers, Query params, HTTPException
        ↓
app/core/services/*.py      Thin business logic / orchestration, returns plain dicts
        ↓
app/db/repositories/*.py    Cypher + SQL, one module per data domain
        ↓
app/db/neo4j.py             Lazy Neo4j driver singleton
app/db/mariadb.py           Lazy MariaDB connection pool + fetch_rows()/execute()
```

Rules that follow from this:

- **Endpoints must not contain Cypher/SQL.** Call a service, translate `None`
  into `HTTPException`.
- **Repositories must not raise HTTP exceptions** (except `session.py`'s engine
  factory legacy code). Return `None`/`[]`/`{}` and let the caller decide.
- **Services are thin wrappers.** Keep pass-throughs one line (e.g.
  `table_service.get_table_fields_service`). Put real logic in the service only
  when it belongs between the stores and the transport:
  `page_service.get_pages_by_name` normalizes the Neo4j path, fetches the
  `PageContent` rows for all same-name nodes at once and returns
  `[{"page": ..., "content": ...}, ...]`, and `table_service.get_table_relations_service`
  reshapes rows into read/write/other lists.
- Query text stays in repositories; no ORM models exist yet
  (`app/db/models/__init__.py` and `app/db/schemas/__init__.py` are empty).

## Data access conventions

**Neo4j** (`app/db/neo4j.py`): `get_driver()` is a lazy singleton. Use parameter
maps, never f-strings:

```python
with get_driver().session() as session:
    result = session.run(query, table_name=table_name)
    records = list(result)
```

Return `record["x"]._properties` / `dict(node)` when the endpoint should emit a
flat JSON object. An empty result is the signal for "does not exist" (→ 404 at
the endpoint layer).

**MariaDB** (`app/db/mariadb.py`): reads go through
`fetch_rows(query, params, table="MIS_Tables")`, which borrows from the pool for
that table (`pool_size=5`), maps rows to `dict` via `cursor.description`, and
closes the connection. Write statements go through
`execute(query, params, table="MIS_TableFields")`; it commits, rolls back on
error and returns the row count. The table name selects the connection settings
(`settings.mariadb(table)`); tables with the same address/user/password/database
share one lazy pool. Parameter style is the driver's `?`, and the schema is
qualified explicitly so pooled connections on another default schema still work:

```python
database = settings.mariadb("MIS_Tables").database
query = f"SELECT * FROM `{database}`.`MIS_Tables` WHERE name = ?"
return fetch_rows(query, (table_name,), table="MIS_Tables")
```

Do not add a per-request connection.

**MariaDB result shapes:** `fetch_rows` returns `list[dict]` of raw column values
(dates come back as `datetime`/`date`, `Decimal` for numeric columns). Endpoints
return those dicts as-is; FastAPI serializes them. Prefer
`app/utils/datetime_helper.py` (`to_jalali_date`, `to_jalali_datetime`) if a
Jalali representation is needed.

## Pagination

Two helpers exist and both are in use — reuse them instead of hand-rolling:

- `app/api/v1/dependencies/pagination.py::get_pagination` → `?page=N` (1-indexed,
  `ge=1`) mapped to `PaginationParams` (`app/core/pagination.py`, frozen
  dataclass) exposing `.page`, `.page_size`, `.offset`, `.limit`.
- `app/db/repositories/description_repository.py::_fetch_page` implements the
  "fetch `limit + 1` rows, trim, report `has_more_page`" pattern and returns
  `{"items": [...], "has_more_page": bool}`.

`table_repository.fetch_tables` uses the same fetch-one-extra trick for Neo4j
(`SKIP`/`LIMIT page_size + 1`) and returns `(rows, has_next_page)`;
`page_repository.fetch_pages` follows it exactly. When a listing needs data from
the other store, fetch it **once** for the whole page and group in memory
(`page_repository.fetch_pages_content` → `WHERE name IN (...)`), never one query
per row.

`page_size` always comes from `settings.PAGINATIONSIZE`; there is no client
override.

## Code conventions

- Python 3.12 (see `Dockerfile`), `from __future__` style not used; `X | None`
  type hints are used throughout.
- Import via absolute `app.*` paths; `PYTHONPATH=/app` in the container.
- Routers: `APIRouter(prefix="/tables", tags=["Tables"])` per endpoint module,
  registered in `main.py`.
- Logging: `from app.core.logging_config import logger`. Do not use `print`
  (except the legacy dev prints in `app/db/session.py`).
- Endpoint handlers may be `def` (run in the threadpool) — that is correct for
  the blocking neo4j/mariadb drivers. Do not convert them to `async def` unless
  the driver call is made non-blocking.
- API paths are plural, lowercase, hyphen-separated, and continue to end in `/`
  where they already do. Preserve trailing slashes: FastAPI answers the
  slash-less variant with a 307 redirect.

## Testing

The suite lives in `app/tests/` and is written with `unittest.TestCase` +
`fastapi.testclient.TestClient`, so both runners work (pytest also collects
`TestCase` classes; `pytest.ini` pins `testpaths = app/tests`):

```bash
python -m unittest discover -s app/tests -t .   # works without pytest installed
pytest                                         # same tests, CI runner
python -m unittest app.tests.test_pages        # single module
```

Tests never touch a real database: they patch `app.db.mariadb.fetch_rows` and
`app.db.neo4j.get_driver`, or the repository/service functions themselves. Note
that `table_service` binds its imports directly
(`from ... import fetch_tables`), so its collaborators are patched on
`app.core.services.table_service`, while `page_service` keeps the module
(`page_repository.fetch_pages_by_name`) and is patched on the repository module.

`app/tests/__init__.py` registers a stand-in for the native `mariadb` client only
when it cannot be imported, so the suite runs on machines without libmariadb. The
stand-in raises on instantiation, so accidentally reaching the real connection
path fails loudly instead of passing silently.

Adding a route? Add a test class to `app/tests/test_<module>.py` covering the
success envelope, the 404/422 cases and — for repository changes — the generated
query text and parameters.

Verify a change with:

```bash
python -m unittest discover -s app/tests -t .   # test suite
python -c "import main"                        # import check (needs mariadb + neo4j drivers installed)
uvicorn main:app --port 8000                   # then GET /docs and exercise the route
```

## Known issues / traps

- `app/utils/mg_broker.py` reads `settings.RABBITMQ_PORT` and
  `settings.RABBITMQ_QUEUE`, but `Settings` only declares `NEO4J_*` and
  `MARIADB_*`. Importing it raises
  `AttributeError: 'Settings' object has no attribute 'RABBITMQ_PORT'`. It is
  imported by `app/db/session.py`, so `session.py` is currently unimportable. No
  endpoint uses `session.py` yet; `main.py` does not import it.
- `app/core/constants.py` hardcodes RabbitMQ host/user/password. Do not extend
  this pattern — move broker settings into `Settings` and `.env`.
- `app/utils/datetime_helper.py` imports `persiantools`, which is **not** in
  `requirements.txt`.
- Only one MariaDB access path is live (`app/db/mariadb.py`); the SQLAlchemy
  engine/session code in `app/db/session.py` (with its RabbitMQ query audit
  logging) is legacy scaffolding.
- `app/api/v1/endpoints/pages.py` imports `settings`, `Query`, `Depends`,
  `get_pagination` and `PaginationParams` without using them — unused imports
  here are a smell, not a pattern to copy.

## Endpoint reference

- [docs/pages.md](docs/pages.md) — `/api/v1/pages`
- [docs/tables.md](docs/tables.md) — `/api/v1/tables`
- [docs/documentor.md](docs/documentor.md) — `/api/v1/documentor` (AI context text built from the table services)
- [docs/README.md](docs/README.md) — docs index and conventions shared by all routes

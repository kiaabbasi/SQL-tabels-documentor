# API documentation

Reference for every route registered in `main.py`. One file per endpoint module:

| Module | Prefix | Doc |
| --- | --- | --- |
| `app/api/v1/endpoints/pages.py` | `/api/v1/pages` | [pages.md](pages.md) |
| `app/api/v1/endpoints/tables.py` | `/api/v1/tables` | [tables.md](tables.md) |

Non-router routes defined directly on `app`:

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Liveness probe, returns `{" OK ": true }` |
| `GET` | `/docs` | Offline Swagger UI (assets from `/static/swagger`) |
| `GET` | `/openapi.json` | Generated OpenAPI schema |

## Conventions shared by all routes

- **Base path:** every router is mounted with `prefix="/api/v1"`.
- **Content type:** `application/json` only. There are no file uploads, form
  bodies or writes — the API is read-only (`GET` only).
- **Auth:** none. Headers such as `PERSON-ID` are only read by
  `RequestContextMiddleware` and the (currently unused) SQLAlchemy audit logger.
- **Trailing slash:** paths are declared with a trailing slash (`/tables/`), so
  the slash-less variant returns **307 Temporary Redirect**. Follow redirects
  with `curl -L`.
- **Errors:** FastAPI's default body, `{"detail": "..."}`. Only `404` is raised
  explicitly; unhandled database failures return `500`.
- **Response models:** none. Handlers return raw dicts built from Neo4j node
  properties or MariaDB rows, so the exact keys depend on the database schema.
  `null` values are serialized as `null`; MariaDB `date`/`datetime` values
  serialize as ISO-8601 strings.
- **Pagination:** `?page=N`, 1-indexed, validated `ge=1`. Page size is fixed by
  `PAGINATIONSIZE` (`.env`, default `50`) and cannot be set by the client. Only
  `GET /tables/` returns `page`/`page_size` in the body; the other paginated
  routes return a `has_next`/`has_more_page` flag instead.
- **"Missing description"** means the column is `NULL`, `''`, or the placeholder
  `'نامشخص'` (see `_EMPTY_DESCRIPTION` in
  `app/db/repositories/description_repository.py`).

Open `http://localhost:8000/docs` for the interactive version of this reference.

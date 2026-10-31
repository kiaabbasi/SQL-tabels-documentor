# Pages API — `/api/v1/pages`

Source: `app/api/v1/endpoints/pages.py` · Router tag: `Pages` · Data store: Neo4j

## Endpoints

| Method | Path | Success | Error |
| --- | --- | --- | --- |
| `GET` | `/api/v1/pages/` | `200` paginated pages with content | — |
| `GET` | `/api/v1/pages/{page_name}` | `200` list of matching pages + content | `404` no page with that name |

---

## `GET /api/v1/pages/`

List every `Page` node, alphabetically by `name`, with its `PageContent` rows.

### Query parameters

| Name | Type | Default | Description |
| --- | --- | --- | --- |
| `page` | integer | `1` | Page number, 1-indexed, `ge=1` (out of range → `422`) |

Page size is `settings.PAGINATIONSIZE` (default `50`) and cannot be set by the
client, same as `/api/v1/tables/`.

### Response `200`

```json
{
  "pages": [
    {
      "page": { "name": "A.php", "path": "/library/a/A.php" },
      "content": [ { "Id": 1, "name": "A.php", "path": "library/a/A.php" } ]
    },
    {
      "page": { "name": "B.php" },
      "content": []
    }
  ],
  "page": 1,
  "page_size": 50,
  "has_next": true
}
```

Each item keeps the detail route's `{"page": ..., "content": ...}` shape, so the
envelope's `page` (pagination number) and an item's `page` (node properties) are
both present — read them by nesting level.

`content` follows exactly the same rule as the detail route: rows must match the
node's `name` **and** contain the node's slash-stripped `path`. Items without a
`name` or `path` therefore always have `content: []`.

### Implementation

1. `page_repository.fetch_pages` — Cypher paging with the `has_next` trick:

   ```cypher
   MATCH (p:Page)
   RETURN p
   ORDER BY p.name
   SKIP $skip
   LIMIT $limit          -- page_size + 1
   ```

   `skip = (page - 1) * page_size`, and the extra node is dropped afterwards.
2. `page_repository.fetch_pages_content(names)` — **one** MariaDB query for the
   whole page of names, so listing does not fan out into N+1 queries:

   ```sql
   SELECT * FROM `<MARIADB_DATABASE>`.`PageContent` WHERE name IN (?, ?)
   ```
3. `page_service.get_pages` groups those rows by name and filters them per page
   by path, returning `(items, has_next)`.
4. The handler builds the envelope (`pages`, `page`, `page_size`, `has_next`).

### Example

```bash
curl "http://localhost:8000/api/v1/pages/?page=2"
```

---

## `GET /api/v1/pages/{page_name}`

Return **every** `Page` node with this name — `Page.name` is not unique in the
graph, so the same file name can exist under several directories — each with its
rows from the MariaDB `PageContent` table.

### Path parameters

| Name | Type | Required | Description |
| --- | --- | --- | --- |
| `page_name` | string | yes | Exact, case-sensitive `Page.name` value |

### Query parameters

None. No pagination, no filtering, no field selection.

### Responses

**`200 OK`** — a plain JSON array with one `{"page", "content"}` item per
matching node, in whatever order the graph returns them (the query has no
`ORDER BY`). The shape is identical to an item of `GET /api/v1/pages/`, only
without the pagination envelope. `page` holds the node properties
(schema-defined by the graph database, so the keys below are illustrative) and
`content` the matching `PageContent` rows:

```json
[
  {
    "page": {
      "name": "ConnectionTest.php",
      "path": "/library/sub/ConnectionTest.php",
      "is_in_syspage": false
    },
    "content": [
      { "Id": 1, "name": "ConnectionTest.php", "path": "library/sub/ConnectionTest.php" }
    ]
  },
  {
    "page": { "name": "ConnectionTest.php", "path": "/tools/old/ConnectionTest.php" },
    "content": []
  }
]
```

Each item's `content` is empty when no `PageContent` row matches that node's
`name` **and** `path`, or when the node lacks a `path`/`name` property. A name
that matches no node is still only a `404`; missing content is never an error.

**`404 Not Found`** — no `Page` node matched the name:

```json
{ "detail": "Page not found" }
```

### Example

```bash
curl "http://localhost:8000/api/v1/pages/گزارش%20پروژه‌ها"
```

### Implementation

1. `pages.get_page_info` → `page_service.get_pages_by_name(page_name)`
   (`app/core/services/page_service.py`).
2. → `page_repository.fetch_pages_by_name` (Neo4j):

   ```cypher
   MATCH (p:Page {name: $page_name})
   RETURN p
   ```

   Every record becomes `dict(record["p"])`; an empty result list means no such
   page (→ 404).
3. The service collects the distinct names of the matched nodes that have both a
   `name` and a `path` (slashes stripped from `path`) and fetches their content
   with **one** query — the batch helper the listing route uses, so N matches do
   not become N SQL round-trips:

   ```sql
   SELECT * FROM `<MARIADB_DATABASE>`.`PageContent` WHERE name IN (?, ?)
   ```

   When no node has a path the query is skipped entirely.
4. Each node then gets the rows that contain **its** slash-stripped path
   (`/library/sub/ConnectionTest.php` → `library/sub/ConnectionTest.php`), so
   two nodes with the same name under different directories do not share rows.
5. Response is `[{"page": <node properties>, "content": [<rows>]}, ...]`, and
   the handler raises `404` when the list is empty.

### Notes

- Name matching is delegated to Neo4j, so it is exact and case-sensitive —
  URL-encode non-ASCII page names.
- Every match is returned; there is no limit on how many nodes share a name.
- Properties are returned verbatim inside `page`; multi-valued or nested
  properties come back as Cypher lists/maps.
- The graph hit is authoritative: a page can exist in Neo4j with no matching
  `PageContent` row, and the reverse (a `PageContent` row whose `Page` node is
  absent) is simply unreachable through this route.
- `name` is matched exactly in SQL and `path` as a substring (`LIKE %…%`), so a
  page under a shared directory picks up every row whose path contains that
  directory path.
- The handler is a plain `def`, so it runs in FastAPI's threadpool (the Neo4j
  driver is blocking). Keep it that way unless the driver call is awaited.

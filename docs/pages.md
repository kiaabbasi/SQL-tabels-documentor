# Pages API — `/api/v1/pages`

Source: `app/api/v1/endpoints/pages.py` · Router tag: `Pages` · Data store: Neo4j

## Endpoints

| Method | Path | Success | Error |
| --- | --- | --- | --- |
| `GET` | `/api/v1/pages/` | `200` paginated pages with content | — |
| `GET` | `/api/v1/pages/{page_name}` | `200` Page node properties + content | `404` page not found |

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

Return a single `Page` node with all of its properties, plus its rows from the
MariaDB `PageContent` table.

### Path parameters

| Name | Type | Required | Description |
| --- | --- | --- | --- |
| `page_name` | string | yes | Exact, case-sensitive `Page.name` value |

### Query parameters

None. No pagination, no filtering, no field selection.

### Responses

**`200 OK`** — `page` holds the node properties (schema-defined by the graph
database, so the keys below are illustrative) and `content` holds the matching
`PageContent` rows. The query has no `ORDER BY`, so their order is whatever the
table returns:

```json
{
  "page": {
    "name": "ConnectionTest.php",
    "path": "/library/sub/ConnectionTest.php",
    "is_in_syspage": false
  },
  "content": [
    { "Id": 1, "name": "ConnectionTest.php", "path": "library/sub/ConnectionTest.php" }
  ]
}
```

`content` is an empty list when the page has no `PageContent` row, or when the
node has no `path`/`name` property to query with. A missing page is still only a
`404`; content is never reported as an error.

**`404 Not Found`** — no `Page` node matched the name:

```json
{ "detail": "Page not found" }
```

### Example

```bash
curl "http://localhost:8000/api/v1/pages/گزارش%20پروژه‌ها"
```

### Implementation

1. `pages.get_page_info` → `page_service.get_page(page_name)`
   (`app/core/services/page_service.py`).
2. → `page_repository.fetch_page` (Neo4j):

   ```cypher
   MATCH (p:Page {name: $page_name})
   RETURN p
   ```

   `result.single()` → `dict(record["p"])`, or `None` when nothing matched (→ 404).
3. The service strips the surrounding `/` from the node's `path`
   (`/library/sub/ConnectionTest.php` → `library/sub/ConnectionTest.php`) and
   calls `page_repository.fetch_page_content` with the node's `name` property:

   ```sql
   SELECT * FROM `<MARIADB_DATABASE>`.`PageContent`
   WHERE name = ? AND path LIKE ?        -- ('ConnectionTest.php', '%library/sub/ConnectionTest.php%')
   ```

4. Response is `{"page": <node properties>, "content": [<rows>]}`.

### Notes

- Name matching is delegated to Neo4j, so it is exact and case-sensitive —
  URL-encode non-ASCII page names.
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
- The module imports `settings`, `Query`, `Depends`, `get_pagination` and
  `PaginationParams`, none of which this route uses — omit them in new modules.

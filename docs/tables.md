# Tables API — `/api/v1/tables`

Source: `app/api/v1/endpoints/tables.py` · Router tag: `Tables`

Data stores: **Neo4j** for the table list and page relations, **MariaDB**
(`MIS_Tables`, `MIS_TableFields`, `FieldDataMappings`) for the rest.

## Endpoints

| Method | Path | Store | Success | Error |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/tables/` | Neo4j | `200` paginated table list | — |
| `GET` | `/api/v1/tables/without-description/` | MariaDB | `200` tables missing a description | — |
| `GET` | `/api/v1/tables/fields/without-description/` | MariaDB | `200` fields missing a description | — |
| `GET` | `/api/v1/tables/field-data-mappings/without-description/` | MariaDB | `200` mappings missing `ShowValue` | — |
| `GET` | `/api/v1/tables/{table_name}/field-data-mappings/` | MariaDB | `200` mapping list | — |
| `GET` | `/api/v1/tables/{table_name}/relations/` | Neo4j | `200` read/write/other pages | `404` table node missing |
| `GET` | `/api/v1/tables/{table_name}/fields/` | MariaDB | `200` field list | — |
| `GET` | `/api/v1/tables/{table_name}/fields/{field_name}/` | MariaDB | `200` one field | `404` field row missing |
| `GET` | `/api/v1/tables/{table_name}/info/` | MariaDB | `200` table row | `404` table row missing |

Pagination applies to the first four routes: `?page=N` (default `1`, must be
`>= 1`), page size from `settings.PAGINATIONSIZE` (default `50`, not overridable).

---

## `GET /api/v1/tables/`

List `Table` nodes alphabetically, one page at a time.

### Query parameters

| Name | Type | Default | Description |
| --- | --- | --- | --- |
| `page` | integer | `1` | Page number, 1-indexed, `ge=1` |

### Response `200`

```json
{
  "tables": [
    { "name": "Projects", "description": "پروژه‌ها" }
  ],
  "page": 1,
  "page_size": 50,
  "has_next": true
}
```

`tables` items are the raw Neo4j node properties. `has_next` is computed by
fetching `page_size + 1` rows (`SKIP`/`LIMIT`) and checking for the extra one;
`page_size` is echoed from configuration.

### Implementation

`tables.get_tables` → `table_service.get_all_tables` →
`table_repository.fetch_tables`, which returns `(rows, has_next_page)`.

---

## `GET /api/v1/tables/without-description/`

List `MIS_Tables` rows whose `description` is empty (`NULL`, `''`, or
`'نامشخص'`), ordered by `id`.

### Query parameters

| Name | Type | Default | Description |
| --- | --- | --- | --- |
| `page` | integer | `1` | Page number, 1-indexed |

### Response `200`

```json
{ "tables": [ { "id": 12, "name": "Projects", "description": null } ], "has_next": false }
```

The paginator fetches `limit + 1` rows and trims, so `has_next` costs no extra
query. `page`/`page_size` are **not** echoed here — unlike `/tables/`.

### Implementation

`table_service.get_tables_without_description_service` →
`description_repository.fetch_tables_without_description` →
`_fetch_page("MIS_Tables", "description", "id", limit, offset)`.

---

## `GET /api/v1/tables/fields/without-description/`

List `MIS_TableFields` rows whose `description` is empty, ordered by `id`.

### Query parameters

| Name | Type | Default |
| --- | --- | --- |
| `page` | integer | `1` |

### Response `200`

The repository returns `{"items": [...], "has_more_page": bool}` and the handler
passes that object through unchanged, so it is **nested** under `fields`:

```json
{
  "fields": {
    "items": [ { "id": 3, "TableName": "Projects", "FieldName": "Code", "description": "" } ],
    "has_more_page": false
  }
}
```

> Inconsistent with `/tables/without-description/`, which flattens the same
> structure into `tables` + `has_next`. Match the endpoint you are extending;
> if you change this shape, update consumers of `fields.items` first.

---

## `GET /api/v1/tables/field-data-mappings/without-description/`

List `FieldDataMappings` rows whose `ShowValue` is empty, ordered by
`FieldsDataMappingID`.

### Query parameters

| Name | Type | Default |
| --- | --- | --- |
| `page` | integer | `1` |

### Response `200`

Same nesting as the previous route:

```json
{
  "field_data_mappings": {
    "items": [ { "FieldsDataMappingID": 7, "TableName": "Projects", "ShowValue": null } ],
    "has_more_page": true
  }
}
```

---

## `GET /api/v1/tables/{table_name}/field-data-mappings/`

Every `FieldDataMappings` row for one table.

### Path parameters

| Name | Type | Description |
| --- | --- | --- |
| `table_name` | string | Value of `FieldDataMappings.TableName` |

### Response `200`

```json
{ "table": "Projects", "field_data_mappings": [ { "FieldsDataMappingID": 7 } ] }
```

An unknown table returns `200` with an empty list — this route reads MariaDB
only and never checks Neo4j.

### Implementation

`table_service.get_field_data_mappings_service` →
`table_repository.fetch_field_data_mappings` (parameterized `SELECT * ... WHERE
TableName = ?`, schema-qualified with `settings.MARIADB_DATABASE`).

---

## `GET /api/v1/tables/{table_name}/relations/`

System pages related to a table, split by the actions recorded on the relation.

### Path parameters

| Name | Type | Description |
| --- | --- | --- |
| `table_name` | string | `Table.name` in Neo4j |

### Response `200`

```json
{
  "table": "Projects",
  "read": ["گزارش پروژه‌ها"],
  "write": ["مدیریت پروژه‌ها"],
  "other": []
}
```

A page with several actions appears in several lists. Pages without a name are
dropped; a table with no related page returns three empty lists.

### Response `404`

```json
{ "detail": "Table 'Projects' does not exist." }
```

Returned only when the `Table` node itself is absent (the query yields no
records). A table that exists but has no `Page` relations is **not** a 404.

### Implementation

1. `table_repository.fetch_table_pages_relations`:

   ```cypher
   MATCH (t:Table {name: $table_name})
   OPTIONAL MATCH (p:Page {is_in_syspage: TRUE})-[r]-(t)
   RETURN p.name AS page_name, r.actions AS actions
   ```

   `actions` defaults to `[]` when the relationship/property is missing. Only
   pages flagged `is_in_syspage: TRUE` are reported.
2. `table_service.get_table_relations_service` buckets the page names into
   `read` / `write` / `other` by checking whether the actions list contains
   `"Read"`, `"Write"`, `"Other"`.

---

## `GET /api/v1/tables/{table_name}/fields/`

Every `MIS_TableFields` row of a table.

### Path parameters

| Name | Type | Description |
| --- | --- | --- |
| `table_name` | string | Value of `MIS_TableFields.TableName` |

### Response `200`

```json
{
  "table": "Projects",
  "fields": [ { "id": 3, "TableName": "Projects", "FieldName": "Code" } ]
}
```

Never `404`: an unknown table yields `"fields": []`. `SELECT *` is used, so
column names come from the database schema.

---

## `GET /api/v1/tables/{table_name}/fields/{field_name}/`

One `MIS_TableFields` row: the definition of a single field of a table.

### Path parameters

| Name | Type | Description |
| --- | --- | --- |
| `table_name` | string | Value of `MIS_TableFields.TableName` |
| `field_name` | string | Value of `MIS_TableFields.FieldName` (URL-encode spaces/`%`) |

### Response `200`

The row keeps the same `table` + `field` wrapper as the field list route, in
singular form:

```json
{
  "table": "Projects",
  "field": { "id": 3, "TableName": "Projects", "FieldName": "Code" }
}
```

### Response `404`

```json
{ "detail": "Field 'Code' of table 'Projects' does not exist." }
```

### Implementation

`tables.get_table_field` → `table_service.get_table_field_service` →
`table_repository.fetch_table_field`, a parameterized `SELECT *`:

```sql
SELECT * FROM `<MARIADB_DATABASE>`.`MIS_TableFields`
WHERE TableName = ? AND FieldName = ?
```

The first matching row is returned (the table/field pair is expected to be
unique); an empty result becomes `None` → `404`.

---

## `GET /api/v1/tables/{table_name}/info/`

The `MIS_Tables` row describing a table.

### Path parameters

| Name | Type | Description |
| --- | --- | --- |
| `table_name` | string | `MIS_Tables.name` |

### Response `200`

The whole row, unmodified:

```json
{ "id": 12, "name": "Projects", "description": "پروژه‌ها" }
```

No `table` wrapper on this route — the response *is* the row.

### Response `404`

```json
{ "detail": "Table 'Projects' does not exist." }
```

Raised when the query returns no row.

---

## Notes for new routes in this module

- Declare fixed paths before `/{table_name}/...` paths so literal segments are
  never shadowed.
- Keep the layering: Cypher/SQL in `app/db/repositories`, reshaping in
  `app/core/services`, `HTTPException` only here.
- Routes declared with a trailing slash answer `/tables` with a `307` redirect;
  preserve the slash when adding siblings.
- `/tables/{table_name}/...` routes read MariaDB directly and do not verify the
  table exists in Neo4j; only `/relations/` can 404 on the graph side.

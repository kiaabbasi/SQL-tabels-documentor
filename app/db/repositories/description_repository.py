from app.core.config import settings
from app.db.mariadb import execute, fetch_rows

# A description counts as "missing" when it is NULL, an empty string,
# or the placeholder text "نامشخص" (unknown).
_EMPTY_DESCRIPTION = "({0} IS NULL OR {0} = '' OR {0} = 'نامشخص')"


def _fetch_page(
    table: str,
    column: str,
    order_by: str,
    limit: int | None = None,
    offset: int | None = None,
    after: int | None = None,
) -> dict:
    """Select rows of `table` where `column` is empty, with optional limit/offset.

    If limit and offset are not set, all rows are returned.
    ``after`` is a keyset cursor: only rows whose ``order_by`` column is greater
    than it are returned. A caller that writes while paging has to use it
    instead of ``offset``, because written rows leave the filter and an offset
    would then drift over untouched rows.
    Returns {"items": [...], "has_more_page": bool}.
    """
    where = _EMPTY_DESCRIPTION.format(column)

    if after is not None:
        where += f" AND {order_by} > ?"

    database = settings.mariadb(table).database

    query = f"""
    SELECT * FROM `{database}`.`{table}`
    WHERE {where}
    ORDER BY {order_by}
    """

    params = () if after is None else (after,)

    if limit is not None:
        # Ask for one extra row to know if there is another page.
        query += f" LIMIT {int(limit) + 1}"
        if offset:
            query += f" OFFSET {int(offset)}"
    elif offset:
        # MariaDB does not allow OFFSET without LIMIT, so use the max value.
        query += f" LIMIT 18446744073709551615 OFFSET {int(offset)}"

    rows = fetch_rows(query, params, table=table)

    has_more_page = False
    if limit is not None and len(rows) > limit:
        has_more_page = True
        rows = rows[:limit]

    return {"items": rows, "has_more_page": has_more_page}


def fetch_tables_without_description(
    limit: int | None = None,
    offset: int | None = None,
) -> dict:
    """Fetch MIS_Tables rows whose description is empty.

    Returns {"items": [...], "has_more_page": bool}.
    """
    return _fetch_page("MIS_Tables", "description", "id", limit, offset)


def fetch_field_data_mappings_without_show_value(
    limit: int | None = None,
    offset: int | None = None,
) -> dict:
    """Fetch FieldDataMappings rows whose ShowValue is empty.

    Returns {"items": [...], "has_more_page": bool}.
    """
    return _fetch_page(
        "FieldDataMappings", "ShowValue", "FieldsDataMappingID", limit, offset
    )


def fetch_fields_without_description(
    limit: int | None = None,
    offset: int | None = None,
    after_id: int | None = None,
) -> dict:
    """Fetch MIS_TableFields rows whose description is empty.

    ``after_id`` continues after the last ``id`` already handled, so a caller
    that writes descriptions between pages does not skip rows.
    Returns {"items": [...], "has_more_page": bool}.
    """
    return _fetch_page(
        "MIS_TableFields", "description", "id", limit, offset, after=after_id
    )




def update_field_descriptions(
    table_name: str,
    descriptions: dict[str, str],
) -> int:
    """Write generated descriptions into MIS_TableFields.

    One ``UPDATE`` per field, keyed by table and field name so only the intended
    row changes. Returns the number of rows updated.
    """
    database = settings.mariadb("MIS_TableFields").database

    query = (
        f"UPDATE `{database}`.`MIS_TableFields`"
        " SET description = ? WHERE TableName = ? AND FieldName = ?"
    )

    updated = 0

    for field_name, description in descriptions.items():
        updated += execute(
            query, (description, table_name, field_name), table="MIS_TableFields"
        )

    return updated

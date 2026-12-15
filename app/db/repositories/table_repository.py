from app.core.config import settings
from app.db.mariadb import fetch_rows
from app.db.neo4j import get_driver


def fetch_table_pages_relations(table_name: str) -> list[dict] | None:
    query = """
    MATCH (t:Table {name: $table_name})

    OPTIONAL MATCH (p:Page {is_in_syspage:TRUE})-[r]-(t)

    RETURN
        p.name AS page_name,
        r.actions AS actions
    """

    with get_driver().session() as session:
        result = session.run(
            query,
            table_name=table_name,
        )

        records = list(result)

        if not records:
            return None

        return [
            {
                "page_name": record["page_name"],
                "actions": record["actions"] or [],
            }
            for record in records
            if record["page_name"] is not None
        ]
        
        
def fetch_tables(
    page: int,
    page_size: int,
) -> tuple[list[dict], bool]:
    query = """
    MATCH (t:Table)
    RETURN t AS table
    ORDER BY t.name
    SKIP $skip
    LIMIT $limit
    """

    skip = (page - 1) * page_size

    with get_driver().session() as session:
        result = session.run(
            query,
            skip=skip,
            limit=page_size + 1,
        )

        rows = [
            record["table"]._properties
            for record in result
        ]

    has_next_page = len(rows) > page_size

    return rows[:page_size], has_next_page


def fetch_table_fields(table_name: str) -> list[dict]:
    """Fetch every MIS_TableFields row of a table from MariaDB.

    The database name is qualified explicitly so the query works no matter
    which schema the pooled connection is using.
    """
    database = settings.mariadb("MIS_TableFields").database

    query = f"""
    SELECT * FROM `{database}`.`MIS_TableFields`
    WHERE TableName = ?
    """
    return fetch_rows(query, (table_name,), table="MIS_TableFields")





def fetch_table_field(table_name: str, field_name: str) -> dict | None:
    """Fetch one MIS_TableFields row of a table (None when it does not exist)."""
    database = settings.mariadb("MIS_TableFields").database

    query = f"""
    SELECT * FROM `{database}`.`MIS_TableFields`
    WHERE TableName = ? AND FieldName = ?
    """

    rows = fetch_rows(query, (table_name, field_name), table="MIS_TableFields")

    return rows[0] if rows else None



def fetch_field_data_mappings(table_name: str) -> list[dict]:
    """Fetch every FieldDataMappings row of a table from MariaDB."""
    database = settings.mariadb("FieldDataMappings").database

    query = f"""
    SELECT * FROM `{database}`.`FieldDataMappings`
    WHERE TableName = ?
    """
    return fetch_rows(query, (table_name,), table="FieldDataMappings")





def fetch_table_information(table_name: str) -> dict | None:
    """Fetch the MIS_Tables row of a table from MariaDB (None when missing)."""
    database = settings.mariadb("MIS_Tables").database

    query = f"""
    SELECT * FROM `{database}`.`MIS_Tables`
    WHERE name = ?
    """

    rows = fetch_rows(query, (table_name,), table="MIS_Tables")

    return rows[0] if rows else None
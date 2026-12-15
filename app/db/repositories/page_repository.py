from app.core.config import settings
from app.db.mariadb import fetch_rows
from app.db.neo4j import get_driver


def fetch_pages_by_name(page_name: str) -> list[dict]:
    """Fetch every Page node with the given name, or [] if there is none.

    ``Page.name`` is not unique: the same file name can live under several
    directories, so one name may match more than one node.
    """
    query = """
    MATCH (p:Page {name: $page_name})
    RETURN p
    """

    with get_driver().session() as session:
        result = session.run(query, page_name=page_name)

        return [dict(record["p"]) for record in result]


def fetch_pages(page: int, page_size: int) -> tuple[list[dict], bool]:
    """Fetch one page of Page nodes ordered by name, plus a has-next-page flag."""
    query = """
    MATCH (p:Page)
    RETURN p
    ORDER BY p.name
    SKIP $skip
    LIMIT $limit
    """

    skip = (page - 1) * page_size

    with get_driver().session() as session:
        result = session.run(
            query,
            skip=skip,
            # Ask for one extra node to know if there is another page.
            limit=page_size + 1,
        )

        rows = [dict(record["p"]) for record in result]

    has_next_page = len(rows) > page_size

    return rows[:page_size], has_next_page


def fetch_pages_content(page_names: list[str]) -> list[dict]:
    """Fetch PageContent rows for several page names in a single query."""
    if not page_names:
        return []

    placeholders = ", ".join("?" for _ in page_names)

    database = settings.mariadb("PageContent").database

    query = f"""
    SELECT * FROM `{database}`.`PageContent`
    WHERE name IN ({placeholders})
    """

    return fetch_rows(query, tuple(page_names), table="PageContent")

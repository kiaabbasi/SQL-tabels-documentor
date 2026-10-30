from app.db.repositories import page_repository


def _normalize_path(path: str | None) -> str:
    """Neo4j stores "/library/file.php"; PageContent.path is "library/file.php"."""
    return (path or "").strip("/")


def _content_for(page: dict, rows_by_name: dict[str, list[dict]]) -> list[dict]:
    """Select the content rows that belong to one page (same rule as get_page)."""
    page_name = page.get("name")
    path = _normalize_path(page.get("path"))

    # Without both a name and a path the LIKE would match unrelated rows.
    if not page_name or not path:
        return []

    return [
        row
        for row in rows_by_name.get(page_name, [])
        if path in (row.get("path") or "")
    ]


def get_page(name: str) -> dict | None:
    """Return the graph page together with its MariaDB content rows."""
    page = page_repository.fetch_page(name)

    if page is None:
        return None

    page_name = page.get("name")
    path = _normalize_path(page.get("path"))

    content = (
        page_repository.fetch_page_content(page_name, path)
        if page_name and path
        else []
    )

    return {"page": page, "content": content}


def get_pages(page: int, page_size: int) -> tuple[list[dict], bool]:
    """Return one page of graph pages, each with its MariaDB content rows.

    Content is fetched with a single query for the whole page of names and
    grouped in memory, so listing does not fan out into one query per page.
    """
    pages, has_next_page = page_repository.fetch_pages(page, page_size)

    # Deduplicate while keeping the graph order, so the IN (...) list is stable.
    page_names = list(dict.fromkeys(p["name"] for p in pages if p.get("name")))

    rows_by_name: dict[str, list[dict]] = {}
    for row in page_repository.fetch_pages_content(page_names):
        rows_by_name.setdefault(row.get("name"), []).append(row)

    items = [
        {"page": graph_page, "content": _content_for(graph_page, rows_by_name)}
        for graph_page in pages
    ]

    return items, has_next_page

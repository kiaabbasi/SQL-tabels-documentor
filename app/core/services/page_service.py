from app.db.repositories import page_repository


def _normalize_path(path: str | None) -> str:
    """Neo4j stores "/library/file.php"; PageContent.path is "library/file.php"."""
    return (path or "").strip("/")


def _content_for(page: dict, rows_by_name: dict[str, list[dict]]) -> list[dict]:
    """Select the content rows that belong to one page (name + path rule)."""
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


def get_pages_by_name(name: str) -> list[dict]:
    """Return every graph page with this name, each with its MariaDB content.

    ``Page.name`` is not unique, so one name can match several nodes under
    different paths. Content is fetched once for the whole match set and
    filtered per node, so this stays one SQL query regardless of how many
    nodes matched. Returns [] when the name matches no page.
    """
    pages = page_repository.fetch_pages_by_name(name)

    if not pages:
        return []

    # Only nodes that can own content need a lookup: content is matched by name
    # and path, so a node missing either one always gets []. Deduplicate while
    # keeping the graph order, so the IN (...) list is stable.
    page_names = list(
        dict.fromkeys(
            page["name"]
            for page in pages
            if page.get("name") and _normalize_path(page.get("path"))
        )
    )

    rows_by_name: dict[str, list[dict]] = {}
    for row in page_repository.fetch_pages_content(page_names):
        rows_by_name.setdefault(row.get("name"), []).append(row)

    return [
        {"page": graph_page, "content": _content_for(graph_page, rows_by_name)}
        for graph_page in pages
    ]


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

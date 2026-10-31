import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
from app.core.config import settings
from app.core.services import page_service
from app.db.repositories import page_repository

PAGE_SIZE = settings.PAGINATIONSIZE


class _RepoTestCase(unittest.TestCase):
    """Shared TestClient plus helpers for patching the page repository."""

    def setUp(self):
        self.client = TestClient(main.app)


class PagesListEndpointTests(_RepoTestCase):
    """GET /api/v1/pages/"""

    def test_returns_page_and_content_envelope(self):
        pages = [
            {"name": "A.php", "path": "/library/a/A.php"},
            {"name": "B.php"},
        ]
        rows = [
            {"Id": 1, "name": "A.php", "path": "library/a/A.php"},
            {"Id": 2, "name": "A.php", "path": "other/A.php"},
            {"Id": 3, "name": "B.php", "path": "x/B.php"},
        ]

        with patch.object(
            page_repository, "fetch_pages", return_value=(pages, True)
        ) as fetch_pages, patch.object(
            page_repository, "fetch_pages_content", return_value=rows
        ) as fetch_content:
            response = self.client.get("/api/v1/pages/")

        self.assertEqual(response.status_code, 200)
        body = response.json()

        self.assertEqual(set(body), {"pages", "page", "page_size", "has_next"})
        self.assertEqual(body["page"], 1)
        self.assertEqual(body["page_size"], PAGE_SIZE)
        self.assertIs(body["has_next"], True)

        # Content is fetched once for the whole page of names, not per page.
        fetch_content.assert_called_once()
        self.assertEqual(fetch_content.call_args.args[0], ["A.php", "B.php"])

        first, second = body["pages"]
        self.assertEqual(first["page"], pages[0])
        # Same-name row under a different path is filtered out.
        self.assertEqual([row["Id"] for row in first["content"]], [1])
        # A page without a path never gets content.
        self.assertEqual(second["content"], [])

    def test_page_parameter_reaches_repository(self):
        with patch.object(
            page_repository, "fetch_pages", return_value=([], False)
        ) as fetch_pages, patch.object(
            page_repository, "fetch_pages_content", return_value=[]
        ):
            response = self.client.get("/api/v1/pages/?page=3")

        self.assertEqual(response.status_code, 200)
        # page 3 with no names -> content lookup is skipped entirely.
        fetch_pages.assert_called_once_with(3, PAGE_SIZE)
        self.assertEqual(response.json()["pages"], [])

    def test_empty_page_skips_content_query(self):
        with patch.object(
            page_repository, "fetch_pages", return_value=([], False)
        ), patch.object(
            page_repository, "fetch_pages_content"
        ) as fetch_content:
            self.client.get("/api/v1/pages/")

        fetch_content.assert_called_once_with([])

    def test_page_below_zero_is_rejected(self):
        response = self.client.get("/api/v1/pages/?page=0")

        self.assertEqual(response.status_code, 422)

    def test_non_numeric_page_is_rejected(self):
        response = self.client.get("/api/v1/pages/?page=abc")

        self.assertEqual(response.status_code, 422)


class PageDetailEndpointTests(_RepoTestCase):
    """GET /api/v1/pages/{page_name}"""

    def test_returns_every_page_with_that_name(self):
        pages = [
            {"name": "Index.php", "path": "/a/Index.php"},
            {"name": "Index.php", "path": "/b/Index.php"},
        ]
        rows = [
            {"Id": 1, "name": "Index.php", "path": "a/Index.php"},
            {"Id": 2, "name": "Index.php", "path": "b/Index.php"},
        ]

        with patch.object(
            page_repository, "fetch_pages_by_name", return_value=pages
        ) as fetch_by_name, patch.object(
            page_repository, "fetch_pages_content", return_value=rows
        ) as fetch_content:
            response = self.client.get("/api/v1/pages/Index.php")

        self.assertEqual(response.status_code, 200)
        body = response.json()

        # The route answers with a plain list of page/content items.
        self.assertIsInstance(body, list)
        self.assertEqual([item["page"] for item in body], pages)
        # Each node gets only the content rows whose path it owns.
        self.assertEqual([row["Id"] for row in body[0]["content"]], [1])
        self.assertEqual([row["Id"] for row in body[1]["content"]], [2])

        fetch_by_name.assert_called_once_with("Index.php")
        # One SQL query for the whole match set, duplicate names collapsed.
        fetch_content.assert_called_once_with(["Index.php"])

    def test_page_name_is_url_decoded(self):
        page = {"name": "Project Report.php", "path": "/reports/Project Report.php"}

        with patch.object(
            page_repository, "fetch_pages_by_name", return_value=[page]
        ) as fetch_by_name, patch.object(
            page_repository, "fetch_pages_content", return_value=[]
        ):
            response = self.client.get("/api/v1/pages/Project%20Report.php")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [{"page": page, "content": []}])
        fetch_by_name.assert_called_once_with("Project Report.php")

    def test_unknown_page_is_404(self):
        with patch.object(page_repository, "fetch_pages_by_name", return_value=[]):
            response = self.client.get("/api/v1/pages/Missing.php")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "Page not found"})

    def test_page_without_path_has_no_content(self):
        page = {"name": "Orphan.php"}

        with patch.object(
            page_repository, "fetch_pages_by_name", return_value=[page]
        ), patch.object(
            page_repository, "fetch_pages_content"
        ) as fetch_content:
            response = self.client.get("/api/v1/pages/Orphan.php")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [{"page": page, "content": []}])
        # A node without a name never triggers the SQL lookup.
        fetch_content.assert_called_once_with([])


class PageServiceTests(unittest.TestCase):
    def test_path_normalization(self):
        self.assertEqual(page_service._normalize_path("/library/x/"), "library/x")
        self.assertEqual(page_service._normalize_path("library/x"), "library/x")
        self.assertEqual(page_service._normalize_path("//a/b//"), "a/b")
        self.assertEqual(page_service._normalize_path(None), "")
        self.assertEqual(page_service._normalize_path(""), "")

    def test_get_pages_by_name_returns_empty_when_page_missing(self):
        with patch.object(
            page_repository, "fetch_pages_by_name", return_value=[]
        ), patch.object(page_repository, "fetch_pages_content") as fetch_content:
            self.assertEqual(page_service.get_pages_by_name("nope"), [])

        # No node matched, so there is nothing to look up in MariaDB.
        fetch_content.assert_not_called()

    def test_get_pages_by_name_filters_content_per_node(self):
        pages = [
            {"name": "Index.php", "path": "/a/Index.php"},
            {"name": "Index.php", "path": "/b/Index.php"},
            {"name": "NoPath.php"},
        ]
        rows = [
            {"Id": 1, "name": "Index.php", "path": "a/Index.php"},
            {"Id": 2, "name": "Index.php", "path": "b/Index.php"},
        ]

        with patch.object(
            page_repository, "fetch_pages_by_name", return_value=pages
        ), patch.object(
            page_repository, "fetch_pages_content", return_value=rows
        ) as fetch_content:
            items = page_service.get_pages_by_name("Index.php")

        self.assertEqual(len(items), 3)
        self.assertEqual([row["Id"] for row in items[0]["content"]], [1])
        self.assertEqual([row["Id"] for row in items[1]["content"]], [2])
        self.assertEqual(items[2]["content"], [])
        fetch_content.assert_called_once_with(["Index.php"])

    def test_get_pages_returns_empty_items_for_empty_input(self):
        with patch.object(
            page_repository, "fetch_pages", return_value=([], False)
        ), patch.object(page_repository, "fetch_pages_content", return_value=[]):
            items, has_next = page_service.get_pages(1, 10)

        self.assertEqual(items, [])
        self.assertIs(has_next, False)


class PageRepositoryTests(unittest.TestCase):
    """Query text and paging math of app/db/repositories/page_repository.py."""

    def test_pages_by_name_returns_every_match(self):
        class FakeRecord:
            def __init__(self, name, path):
                self.node = {"name": name, "path": path}

            def __getitem__(self, key):
                assert key == "p"
                return dict(self.node)

        class FakeSession:
            def __init__(self):
                self.calls = []

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def run(self, query, **kwargs):
                self.calls.append((query, kwargs))
                return [
                    FakeRecord("Index.php", "/a/Index.php"),
                    FakeRecord("Index.php", "/b/Index.php"),
                ]

        class FakeDriver:
            def __init__(self):
                self.session_obj = FakeSession()

            def session(self):
                return self.session_obj

        driver = FakeDriver()

        with patch.object(page_repository, "get_driver", return_value=driver):
            pages = page_repository.fetch_pages_by_name("Index.php")

        query, kwargs = driver.session_obj.calls[0]
        self.assertIn("MATCH (p:Page {name: $page_name})", " ".join(query.split()))
        self.assertEqual(kwargs, {"page_name": "Index.php"})
        self.assertEqual(
            pages,
            [
                {"name": "Index.php", "path": "/a/Index.php"},
                {"name": "Index.php", "path": "/b/Index.php"},
            ],
        )

    def test_pages_by_name_returns_empty_list_when_nothing_matches(self):
        class FakeSession:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def run(self, query, **kwargs):
                return []

        class FakeDriver:
            def session(self):
                return FakeSession()

        with patch.object(page_repository, "get_driver", return_value=FakeDriver()):
            self.assertEqual(page_repository.fetch_pages_by_name("Missing.php"), [])

    def test_pages_content_batches_names(self):
        with patch.object(page_repository, "fetch_rows", return_value=[]) as fetch_rows:
            page_repository.fetch_pages_content(["A.php", "B.php"])

        query, params = fetch_rows.call_args.args
        self.assertIn("WHERE name IN (?, ?)", " ".join(query.split()))
        self.assertEqual(params, ("A.php", "B.php"))

    def test_pages_content_skips_query_without_names(self):
        with patch.object(page_repository, "fetch_rows") as fetch_rows:
            self.assertEqual(page_repository.fetch_pages_content([]), [])

        fetch_rows.assert_not_called()

    def test_fetch_pages_paging_math(self):
        class FakeNode(dict):
            pass

        class FakeRecord:
            def __getitem__(self, key):
                return FakeNode(name="P", path="/x/P.php")

        class FakeSession:
            def __init__(self):
                self.calls = []

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def run(self, query, **kwargs):
                self.calls.append((query, kwargs))
                # One extra node proves has_next.
                return [FakeRecord() for _ in range(kwargs["limit"])]

        class FakeDriver:
            def __init__(self):
                self.session_obj = FakeSession()

            def session(self):
                return self.session_obj

        driver = FakeDriver()

        with patch.object(page_repository, "get_driver", return_value=driver):
            rows, has_next = page_repository.fetch_pages(page=3, page_size=50)

        query, kwargs = driver.session_obj.calls[0]
        flat_query = " ".join(query.split())
        self.assertIn("ORDER BY p.name", flat_query)
        self.assertIn("SKIP $skip LIMIT $limit", flat_query)
        self.assertEqual(kwargs, {"skip": 100, "limit": 51})
        self.assertEqual(len(rows), 50)
        self.assertIs(has_next, True)

    def test_fetch_pages_reports_no_next_page(self):
        class FakeSession:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def run(self, query, **kwargs):
                return [{"p": {"name": f"P{i}"}} for i in range(2)]

        class FakeDriver:
            def session(self):
                return FakeSession()

        with patch.object(page_repository, "get_driver", return_value=FakeDriver()):
            rows, has_next = page_repository.fetch_pages(page=1, page_size=5)

        self.assertEqual(len(rows), 2)
        self.assertIs(has_next, False)


if __name__ == "__main__":
    unittest.main()

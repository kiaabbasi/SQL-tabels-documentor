import unittest

from fastapi.testclient import TestClient

import main


class AppRoutesTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def test_health(self):
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {" OK ": True})

    def test_swagger_ui_is_served_offline(self):
        response = self.client.get("/docs")

        self.assertEqual(response.status_code, 200)
        self.assertIn("/static/swagger/swagger-ui-bundle.js", response.text)

    def test_openapi_lists_every_route(self):
        paths = self.client.get("/openapi.json").json()["paths"]

        self.assertEqual(
            set(paths),
            {
                "/health",
                "/api/v1/pages/",
                "/api/v1/pages/{page_name}",
                "/api/v1/tables/",
                "/api/v1/tables/without-description/",
                "/api/v1/tables/fields/without-description/",
                "/api/v1/tables/field-data-mappings/without-description/",
                "/api/v1/tables/{table_name}/field-data-mappings/",
                "/api/v1/tables/{table_name}/relations/",
                "/api/v1/tables/{table_name}/fields/",
                "/api/v1/tables/{table_name}/fields/{field_name}/",
                "/api/v1/tables/{table_name}/info/",
                "/api/v1/documentor/{table_name}/context/",
                "/api/v1/documentor/{table_name}/start_documentor/",
                "/api/v1/documentor/jobs/{job_id}/",
                "/api/v1/documentor/all/",
                "/api/v1/documentor/all/start/",
                "/api/v1/documentor/all/stop/",
            },
        )

    def test_trailing_slash_redirects(self):
        response = self.client.get("/api/v1/pages", follow_redirects=False)

        self.assertEqual(response.status_code, 307)


if __name__ == "__main__":
    unittest.main()

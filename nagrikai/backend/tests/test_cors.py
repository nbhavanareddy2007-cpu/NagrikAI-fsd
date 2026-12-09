import unittest

from fastapi.testclient import TestClient

from app.main import app


class CorsTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_system_status_allows_127_0_0_1_development_origin(self):
        response = self.client.get(
            "/api/system/status",
            headers={"Origin": "http://127.0.0.1:5501"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["access-control-allow-origin"],
            "http://127.0.0.1:5501",
        )

    def test_register_preflight_allows_required_headers(self):
        response = self.client.options(
            "/api/auth/register",
            headers={
                "Origin": "http://127.0.0.1:5501",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["access-control-allow-origin"],
            "http://127.0.0.1:5501",
        )
        allowed_methods = set(
            response.headers["access-control-allow-methods"].split(", ")
        )
        self.assertTrue(
            {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}.issubset(
                allowed_methods
            )
        )
        allowed_headers = response.headers["access-control-allow-headers"].lower()
        self.assertIn("authorization", allowed_headers)
        self.assertIn("content-type", allowed_headers)
        self.assertNotIn("access-control-allow-credentials", response.headers)

    def test_system_status_allows_localhost_development_origin(self):
        response = self.client.get(
            "/api/system/status",
            headers={"Origin": "http://localhost:5501"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["access-control-allow-origin"],
            "http://localhost:5501",
        )


if __name__ == "__main__":
    unittest.main()

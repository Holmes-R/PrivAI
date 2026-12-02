import re
import secrets

from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework.test import APIClient, APITestCase


class AccountFlowTests(APITestCase):
    def setUp(self):
        self.client = APIClient(enforce_csrf_checks=True)
        self.account = dict(
            first_name="Sample",
            last_name="Reader",
            email="reader@example.test",
            password=secrets.token_urlsafe(24),
        )
        cache.clear()
        self.addCleanup(cache.clear)

    def token(self, path):
        page = self.client.get(path)
        self.assertEqual(page.status_code, 200)
        return re.search(r'name="csrf-token" content="([^"]+)"', page.content.decode())[
            1
        ]

    def test_session_lifecycle_and_csrf_rotation(self):
        token = self.token("/register/")
        for route in ("login", "register"):
            response = self.client.post(f"/auth/session/{route}/", self.account)
            self.assertEqual(response.status_code, 403)
        registered = self.client.post(
            "/auth/session/register/", self.account, HTTP_X_CSRFTOKEN=token
        )
        self.assertEqual(registered.status_code, 201)
        self.assertEqual(set(registered.data), {"user"})
        self.assertTrue(self.client.cookies["sessionid"]["httponly"])
        self.assertTrue(self.client.cookies["csrftoken"]["httponly"])
        self.assertEqual(self.client.get("/auth/me/").status_code, 200)
        profile = {"last_name": "Updated"}
        for headers in ({}, {"HTTP_X_CSRFTOKEN": token}):
            self.assertEqual(
                self.client.patch(
                    "/auth/me/", profile, format="json", **headers
                ).status_code,
                403,
            )
        token = self.token("/documents/")
        self.assertEqual(
            self.client.patch(
                "/auth/me/", profile, format="json", HTTP_X_CSRFTOKEN=token
            ).status_code,
            200,
        )
        self.assertEqual(self.client.post("/auth/session/logout/").status_code, 403)
        self.assertEqual(
            self.client.post(
                "/auth/session/logout/", HTTP_X_CSRFTOKEN=token
            ).status_code,
            204,
        )
        self.assertEqual(self.client.get("/auth/me/").status_code, 401)
        self.assertEqual(self.client.get("/documents/").status_code, 302)
        login = self.client.post(
            "/auth/session/login/", self.account, HTTP_X_CSRFTOKEN=self.token("/login/")
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(set(login.data), {"user"})
        self.assertEqual(self.client.get("/documents/").status_code, 200)

    def test_validators_and_inactive_accounts_on_both_flows(self):
        token = self.token("/login/")
        get_user_model().objects.create_user(**self.account, is_active=False)
        for prefix in ("/auth", "/auth/session"):
            with self.subTest(prefix=prefix):
                weak = dict(
                    self.account, email="another@example.test", password="123456789"
                )
                rejected = self.client.post(
                    prefix + "/register/", weak, HTTP_X_CSRFTOKEN=token
                )
                self.assertEqual(rejected.status_code, 400)
                self.assertIn("password", rejected.data)
                self.assertEqual(
                    self.client.post(
                        prefix + "/login/", self.account, HTTP_X_CSRFTOKEN=token
                    ).status_code,
                    401,
                )

    def test_login_limit_shared_between_endpoints(self):
        token = self.token("/login/")
        for _ in range(10):
            self.assertEqual(self.client.post("/auth/login/", {}).status_code, 400)
        limited = self.client.post(
            "/auth/session/login/", self.account, HTTP_X_CSRFTOKEN=token
        )
        self.assertEqual(limited.status_code, 429)
        self.assertGreater(int(limited["Retry-After"]), 0)
        self.assertEqual(
            self.client.post("/auth/login/", {}, REMOTE_ADDR="192.0.2.20").status_code,
            400,
        )

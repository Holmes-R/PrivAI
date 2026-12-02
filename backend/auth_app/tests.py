from rest_framework import status
from rest_framework.test import APITestCase


class AuthPermissionTests(APITestCase):
    def test_registration_is_public(self):
        response = self.client.post(
            "/auth/register/",
            {
                "email": "new-user@example.com",
                "first_name": "New",
                "last_name": "User",
                "password": "StrongPass123!",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)

    def test_login_is_public(self):
        self.client.post(
            "/auth/register/",
            {
                "email": "login-user@example.com",
                "first_name": "Login",
                "last_name": "User",
                "password": "StrongPass123!",
            },
            format="json",
        )
        self.client.credentials()  # Drop any Authorization header.

        response = self.client.post(
            "/auth/login/",
            {
                "email": "login-user@example.com",
                "password": "StrongPass123!",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        refreshed = self.client.post("/auth/token/refresh/", {"refresh": response.data["refresh"]})
        self.assertEqual(refreshed.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + refreshed.data["access"])
        profile = self.client.get("/auth/me/")
        self.assertEqual(profile.status_code, status.HTTP_200_OK)
        self.assertEqual(profile.data["email"], "login-user@example.com")

    def test_profile_requires_authentication(self):
        response = self.client.get("/auth/me/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_document_list_requires_authentication(self):
        response = self.client.get("/api/documents/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_default_permission_requires_authentication(self):
        from rest_framework.permissions import IsAuthenticated
        from rest_framework.views import APIView

        self.assertEqual(list(APIView.permission_classes), [IsAuthenticated])

"""
apps.accounts.tests.test_platform_settings
------------------------------------------
Platform settings: administrators turn self-registration on or off.
"""

from __future__ import annotations

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import PlatformSettings, Role, User

PASSWORD = "Str0ng-Lab-Passw0rd!"
SIGN_UP = {"email": "new@example.edu", "first_name": "New", "last_name": "Person",
           "password": PASSWORD, "password_confirm": PASSWORD}


class PlatformSettingsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user(email="admin@example.edu", password=PASSWORD, role=Role.ADMIN,
                                              first_name="Ada", last_name="Admin")
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.anon = APIClient()

    def test_open_by_default(self):
        self.assertEqual(self.anon.get("/api/v1/settings/public/").data, {"allow_self_registration": True})
        res = self.client.get("/api/v1/settings/")
        self.assertEqual(res.data["allow_self_registration"], True)
        self.assertEqual(self.anon.post("/api/v1/auth/register/", SIGN_UP, format="json").status_code, 201)

    def test_turned_off_refuses_sign_up(self):
        res = self.client.patch("/api/v1/settings/", {"allow_self_registration": False}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["updated_by"], "Ada Admin")
        self.assertEqual(self.anon.get("/api/v1/settings/public/").data, {"allow_self_registration": False})
        res = self.anon.post("/api/v1/auth/register/", SIGN_UP, format="json")
        self.assertEqual(res.status_code, 403)
        self.assertIn("Ask an administrator", res.data["error"]["message"])
        self.assertFalse(User.objects.filter(email="new@example.edu").exists())
        # Administrators can still add people.
        res = self.client.post("/api/v1/users/", {"email": "added@example.edu", "first_name": "A",
                                                  "last_name": "B", "role": "student", "password": PASSWORD},
                               format="json")
        self.assertIn(res.status_code, (200, 201), res.data)
        # And back on.
        self.client.patch("/api/v1/settings/", {"allow_self_registration": True}, format="json")
        self.assertEqual(self.anon.post("/api/v1/auth/register/", SIGN_UP, format="json").status_code, 201)
        self.assertEqual(PlatformSettings.objects.count(), 1)

    def test_admins_only(self):
        student = User.objects.create_user(email="s@example.edu", password=PASSWORD)
        client = APIClient()
        client.force_authenticate(user=student)
        self.assertEqual(client.get("/api/v1/settings/").status_code, 403)
        self.assertEqual(client.patch("/api/v1/settings/", {"allow_self_registration": False},
                                      format="json").status_code, 403)
        self.assertEqual(self.anon.get("/api/v1/settings/").status_code, 401)

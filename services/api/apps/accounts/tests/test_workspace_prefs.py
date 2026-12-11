"""
The lab workspace options on the settings page (grid, spacing, snapping):
defaults, partial changes merged, bad values refused.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, Role, User, UserProfile

ME = "/api/v1/auth/me/"


class WorkspacePrefsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="grid@netlab.test", password="x-Long-enough-9", first_name="Grid", last_name="User",
            role=Role.STUDENT, status=AccountStatus.ACTIVE)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def workspace(self, response=None):
        if response is None:
            # As a real request does: the user loaded afresh, not the cached profile.
            self.client.force_authenticate(User.objects.get(pk=self.user.pk))
        body = (response or self.client.get(ME)).json()
        return body["profile"]["workspace"]

    def test_the_defaults_until_changed(self):
        UserProfile.objects.get_or_create(user=self.user)
        self.assertEqual(self.workspace(), {"grid": "lines", "grid_size": 20, "snap": True})

    def test_a_change_keeps_the_other_options(self):
        r = self.client.patch(ME, {"workspace": {"snap": False}}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.workspace(r), {"grid": "lines", "grid_size": 20, "snap": False})
        r = self.client.patch(ME, {"workspace": {"grid": "dots", "grid_size": 40}}, format="json")
        self.assertEqual(self.workspace(r), {"grid": "dots", "grid_size": 40, "snap": False})
        self.assertEqual(self.workspace(), {"grid": "dots", "grid_size": 40, "snap": False})

    def test_names_alone_leave_the_options_alone(self):
        self.client.patch(ME, {"workspace": {"grid": "none"}}, format="json")
        self.client.patch(ME, {"first_name": "Ada"}, format="json")
        self.assertEqual(self.workspace()["grid"], "none")

    def test_bad_values_are_refused(self):
        for bad in ({"grid": "hex"}, {"grid_size": 7}, {"snap": "maybe"}, {"colour": "red"}):
            with self.subTest(bad=bad):
                r = self.client.patch(ME, {"workspace": bad}, format="json")
                self.assertEqual(r.status_code, 400, r.content)
                self.assertIn("workspace", r.json()["error"]["detail"])

    def test_stale_stored_values_fall_back_to_the_defaults(self):
        profile, _ = UserProfile.objects.get_or_create(user=self.user)
        profile.workspace = {"grid": "hex", "grid_size": 25, "old": 1}
        profile.save()
        self.assertEqual(self.workspace(), {"grid": "lines", "grid_size": 25, "snap": True})

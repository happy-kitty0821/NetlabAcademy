"""
apps.accounts.tests.test_user_summary
-------------------------------------
GET /api/v1/users/summary/: the account counts on the admin Users page.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, Role, User
from apps.courses.models import Course, Enrollment

PASSWORD = "Str0ng-Lab-Passw0rd!"
URL = "/api/v1/users/summary/"


class UserSummaryTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(email="admin@example.edu", password=PASSWORD, role=Role.ADMIN)
        teacher = User.objects.create_user(email="teach@example.edu", password=PASSWORD, role=Role.INSTRUCTOR)
        enrolled = User.objects.create_user(email="in@example.edu", password=PASSWORD)
        User.objects.create_user(email="out@example.edu", password=PASSWORD)
        User.objects.create_user(email="new@example.edu", password=PASSWORD, status=AccountStatus.INVITED)
        User.objects.create_user(email="gone@example.edu", password=PASSWORD, status=AccountStatus.SUSPENDED)
        course = Course.objects.create(name="Routing", instructor=teacher, join_code="ABCD2345")
        Enrollment.objects.create(course=course, student=enrolled)
        self.client = APIClient()

    def test_counts_by_role_status_and_course(self):
        self.client.force_authenticate(user=self.admin)
        res = self.client.get(URL)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {
            "total": 6,
            "roles": {"admin": 1, "instructor": 1, "student": 4},
            "statuses": {"invited": 1, "active": 4, "suspended": 1, "archived": 0},
            "no_course": 3,
        })

    def test_admins_only(self):
        student = User.objects.get(email="in@example.edu")
        self.client.force_authenticate(user=student)
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(URL).status_code, 401)

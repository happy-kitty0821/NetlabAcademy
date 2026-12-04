"""
apps.courses.tests.test_dashboard
---------------------------------
GET /api/v1/courses/dashboard/: what each role needs to look at next.
"""

from __future__ import annotations

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, Role, User
from apps.courses.models import (
    Assignment,
    AssignmentStatus,
    Course,
    CourseStatus,
    Enrollment,
    Submission,
    SubmissionStatus,
)

URL = "/api/v1/courses/dashboard/"


class DashboardTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.teacher = User.objects.create_user(
            email="teach@example.com", password="x", role=Role.INSTRUCTOR)
        self.other_teacher = User.objects.create_user(
            email="teach2@example.com", password="x", role=Role.INSTRUCTOR)
        self.admin = User.objects.create_user(email="admin@example.com", password="x", role=Role.ADMIN)
        self.sam = User.objects.create_user(email="sam@example.com", password="x", role=Role.STUDENT)
        self.kit = User.objects.create_user(email="kit@example.com", password="x", role=Role.STUDENT)
        self.loner = User.objects.create_user(email="lone@example.com", password="x", role=Role.STUDENT)
        self.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.teacher)
        self.archived = Course.objects.create(
            name="Old", code="OLD", instructor=self.teacher, status=CourseStatus.ARCHIVED)
        self.elsewhere = Course.objects.create(name="Other", code="OTH", instructor=self.other_teacher)
        for s in (self.sam, self.kit):
            Enrollment.objects.create(course=self.course, student=s)
        Enrollment.objects.create(course=self.archived, student=self.sam)

    def assignment(self, title, course=None, due_in=None, status=AssignmentStatus.PUBLISHED):
        return Assignment.objects.create(
            course=course or self.course, title=title, status=status,
            due_at=self.now + due_in if due_in is not None else None)

    def get(self, user) -> dict:
        client = APIClient()
        client.force_authenticate(user=user)
        res = client.get(URL)
        self.assertEqual(res.status_code, 200, res.content)
        return res.data

    def test_student_todo_and_grades(self):
        overdue = self.assignment("Overdue", due_in=timedelta(days=-1))
        soon = self.assignment("Soon", due_in=timedelta(days=1))
        later = self.assignment("Later", due_in=timedelta(days=5))
        undated = self.assignment("Whenever")
        self.assignment("Draft", status=AssignmentStatus.DRAFT)
        self.assignment("Archived course", course=self.archived)
        done = self.assignment("Done")
        graded = self.assignment("Graded")
        Submission.objects.create(assignment=later, student=self.sam, status=SubmissionStatus.IN_PROGRESS)
        Submission.objects.create(assignment=done, student=self.sam, status=SubmissionStatus.SUBMITTED,
                                  submitted_at=self.now)
        Submission.objects.create(assignment=graded, student=self.sam, status=SubmissionStatus.RETURNED,
                                  submitted_at=self.now, returned_at=self.now, grade=77)

        data = self.get(self.sam)
        self.assertEqual(data["role"], "student")
        self.assertEqual(
            [(t["title"], t["state"]) for t in data["todo"]],
            [("Overdue", "missing"), ("Soon", "not_started"), ("Later", "in_progress"),
             ("Whenever", "not_started")])
        self.assertEqual(data["todo_count"], 4)
        self.assertEqual([(g["title"], g["grade"]) for g in data["recent_grades"]], [("Graded", 77)])
        self.assertEqual([c["code"] for c in data["courses"]], ["NET101"])
        self.assertEqual(data["courses"][0]["student_count"], 2)
        self.assertFalse(data["courses"][0]["teaching"])
        self.assertIsNone(data["stats"])
        self.assertEqual(data["to_review"], [])
        del overdue, soon, undated

    def test_teacher_to_review_and_upcoming(self):
        a = self.assignment("Lab A", due_in=timedelta(days=2))
        b = self.assignment("Lab B", due_in=timedelta(days=1))
        self.assignment("Past", due_in=timedelta(days=-2))
        self.assignment("Elsewhere", course=self.elsewhere)
        Submission.objects.create(assignment=a, student=self.sam, status=SubmissionStatus.SUBMITTED,
                                  submitted_at=self.now - timedelta(hours=1))
        Submission.objects.create(assignment=b, student=self.sam, status=SubmissionStatus.SUBMITTED,
                                  submitted_at=self.now - timedelta(hours=5))
        Submission.objects.create(assignment=b, student=self.kit, status=SubmissionStatus.RETURNED,
                                  submitted_at=self.now, returned_at=self.now)
        # A student who left the course isn't counted.
        Submission.objects.create(assignment=a, student=self.loner, status=SubmissionStatus.SUBMITTED,
                                  submitted_at=self.now - timedelta(days=3))

        data = self.get(self.teacher)
        self.assertEqual([r["title"] for r in data["to_review"]], ["Lab B", "Lab A"])
        lab_b = data["to_review"][0]
        self.assertEqual((lab_b["turned_in"], lab_b["returned"], lab_b["students"]), (1, 1, 2))
        self.assertEqual(data["to_review_count"], 2)
        self.assertEqual([r["title"] for r in data["upcoming"]], ["Lab B", "Lab A"])
        self.assertEqual([c["code"] for c in data["courses"]], ["NET101"])
        self.assertTrue(data["courses"][0]["teaching"])
        self.assertEqual(data["todo"], [])

    def test_admin_stats(self):
        self.loner.status = AccountStatus.SUSPENDED
        self.loner.save()
        a = self.assignment("Lab")
        Submission.objects.create(assignment=a, student=self.sam, status=SubmissionStatus.SUBMITTED,
                                  submitted_at=self.now)
        stats = self.get(self.admin)["stats"]
        self.assertEqual(stats["students"], 2)
        self.assertEqual(stats["instructors"], 2)
        self.assertEqual(stats["admins"], 1)
        self.assertEqual(stats["inactive"], 1)
        self.assertEqual(stats["suspended"], 1)
        self.assertEqual(stats["courses"], 2)
        self.assertEqual(stats["assignments"], 1)
        self.assertEqual(stats["awaiting_review"], 1)
        self.assertEqual(stats["unenrolled_students"], 0)

    def test_requires_sign_in(self):
        self.assertEqual(APIClient().get(URL).status_code, 401)

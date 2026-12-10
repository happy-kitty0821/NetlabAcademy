"""Shared set-up for the exam tests: people, a course and quick ways to make questions."""

from __future__ import annotations

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.courses.models import Course, Enrollment
from apps.exams.models import Exam, ExamAttempt, Question

API = "/api/v1/exams/"


def single(prompt="Which protocol is link-state?", right="OSPF", wrong=("RIP", "EIGRP", "BGP"), **extra):
    return {
        "kind": "single", "prompt": prompt, "status": "published",
        "options": [{"text": right, "correct": True}, *({"text": w} for w in wrong)],
        "explanation": f"SECRET {right} is right.", **extra,
    }


def multiple(prompt="Which two are private?", right=("10.0.0.1", "192.168.1.1"),
             wrong=("8.8.8.8", "1.1.1.1"), **extra):
    return {
        "kind": "multiple", "prompt": prompt, "status": "published",
        "options": [*({"text": r, "correct": True} for r in right), *({"text": w} for w in wrong)],
        **extra,
    }


class ExamTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        mk = User.objects.create_user
        cls.teacher = mk(email="teach@example.com", password="x", first_name="Ivy", role=Role.INSTRUCTOR)
        cls.other_teacher = mk(email="teach2@example.com", password="x", role=Role.INSTRUCTOR)
        cls.admin = mk(email="admin@example.com", password="x", role=Role.ADMIN)
        cls.sam = mk(email="sam@example.com", password="x", first_name="Sam", role=Role.STUDENT)
        cls.kit = mk(email="kit@example.com", password="x", first_name="Kit", role=Role.STUDENT)
        cls.outsider = mk(email="out@example.com", password="x", role=Role.STUDENT)
        cls.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=cls.teacher)
        for s in (cls.sam, cls.kit):
            Enrollment.objects.create(course=cls.course, student=s)

    # ── Requests ──────────────────────────────────────────────────────────────

    def call(self, user, method, path, data=None, expect=200, format="json"):
        client = APIClient()
        client.force_authenticate(user=user)
        res = getattr(client, method)(API + path, data, format=format)
        self.assertEqual(res.status_code, expect, getattr(res, "data", res.content))
        return res.data

    # ── Making things ─────────────────────────────────────────────────────────

    def question(self, user=None, **data) -> dict:
        return self.call(user or self.teacher, "post", "questions/", data or single(), 201)

    def exam(self, questions=None, publish=True, points=None, **settings) -> Exam:
        """An exam with these question payloads (two by default)."""
        payloads = questions if questions is not None else [single(), multiple()]
        exam = self.call(self.teacher, "post", f"courses/{self.course.pk}/",
                         {"title": "Midterm", **settings}, 201)
        rows = [{"question_id": self.question(**p)["id"], "points": (points or {}).get(n, 1)}
                for n, p in enumerate(payloads)]
        self.call(self.teacher, "put", f"{exam['id']}/questions/", {"questions": rows})
        if publish:
            self.call(self.teacher, "patch", f"{exam['id']}/", {"status": "published"})
        return Exam.objects.get(pk=exam["id"])

    # ── Taking an exam ────────────────────────────────────────────────────────

    def start(self, exam, student=None, expect=201) -> dict:
        student = student or self.sam
        data = self.call(student, "post", f"{exam.pk}/start/", expect=expect)
        return self.call(student, "get", f"attempts/{data['id']}/") if expect < 300 else data

    def choose(self, attempt, item, *texts, student=None, expect=200):
        ids = [o["id"] for o in item["options"] if o["text"] in texts]
        return self.call(student or self.sam, "patch",
                         f"attempts/{attempt['id']}/items/{item['position']}/", {"answer": ids}, expect)

    def answer_all(self, attempt, right=True, student=None):
        """Answer every question rightly, or all wrongly."""
        for item in attempt["items"]:
            version = Question.objects.get(current__prompt=item["prompt"]).current
            correct = [o["text"] for o in version.options if o["id"] in version.answer]
            wrong = [o["text"] for o in version.options if o["id"] not in version.answer]
            self.choose(attempt, item, *(correct if right else wrong[:1]), student=student)

    def submit(self, attempt, student=None) -> dict:
        return self.call(student or self.sam, "post", f"attempts/{attempt['id']}/submit/")

    def take(self, exam, right=True, student=None) -> dict:
        attempt = self.start(exam, student)
        self.answer_all(attempt, right, student)
        return self.submit(attempt, student)

    def run_out(self, attempt, seconds=60):
        """Move the attempt's deadline into the past."""
        ExamAttempt.objects.filter(pk=attempt["id"]).update(
            deadline=timezone.now() - timedelta(seconds=seconds))

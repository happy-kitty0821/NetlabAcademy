"""
apps.courses.tests.test_instructor_tools
----------------------------------------
The instructor's tools around assignments: the course gradebook, copying an
assignment (to the same or another course), per-student extensions, and
course announcements.
"""

from __future__ import annotations

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.courses.models import (
    Announcement, Assignment, AssignmentStatus, Course, CourseStatus, Enrollment, Extension,
    Submission, SubmissionStatus,
)
from apps.labs.models import Lab
from apps.notifications.models import Notification, NotificationKind

CANVAS = {
    "nodes": [{"id": "pc1", "type": "cisco-pc", "position": {"x": 0, "y": 0},
               "data": {"hostname": "PC1", "model": "host", "catalogId": "cisco-pc"}}],
    "edges": [],
}


def api(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


class Base(TestCase):
    def setUp(self):
        mk = User.objects.create_user
        self.teacher = mk(email="teach@example.com", password="x", role=Role.INSTRUCTOR,
                          first_name="Tess")
        self.other_teacher = mk(email="other@example.com", password="x", role=Role.INSTRUCTOR)
        self.ann = mk(email="ann@example.com", password="x", role=Role.STUDENT, first_name="Ann")
        self.bob = mk(email="bob@example.com", password="x", role=Role.STUDENT, first_name="Bob")
        self.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.teacher)
        for s in (self.ann, self.bob):
            Enrollment.objects.create(course=self.course, student=s)
        self.now = timezone.now()

    def assignment(self, title="Lab 1", course=None, **extra) -> Assignment:
        fields = {"status": AssignmentStatus.PUBLISHED, "points": 10, "starter_topology": CANVAS}
        fields.update(extra)
        return Assignment.objects.create(course=course or self.course, title=title, **fields)

    def submit(self, assignment, student, *, at=None, grade=None) -> Submission:
        lab = Lab.objects.create(owner=student, name="work", topology=CANVAS)
        sub = Submission.objects.create(
            assignment=assignment, student=student, lab=lab, status=SubmissionStatus.SUBMITTED,
            submitted_at=at or self.now)
        if grade is not None:
            sub.status, sub.grade, sub.returned_at = SubmissionStatus.RETURNED, grade, self.now
            sub.save()
        return sub


class GradebookTests(Base):
    url = staticmethod(lambda c: f"/api/v1/courses/{c.pk}/gradebook/")

    def test_grid_totals_and_states(self):
        a1 = self.assignment("Lab 1", due_at=self.now - timedelta(days=2))
        a2 = self.assignment("Lab 2", due_at=self.now + timedelta(days=2))
        self.assignment("Draft lab", status=AssignmentStatus.DRAFT)
        self.submit(a1, self.ann, at=self.now - timedelta(days=3), grade=8)
        self.submit(a2, self.ann)  # turned in, not graded
        data = api(self.teacher).get(self.url(self.course)).data

        self.assertEqual([a["title"] for a in data["assignments"]], ["Lab 1", "Lab 2"])  # no drafts
        ann, bob = data["students"]
        self.assertEqual(ann["student"]["email"], "ann@example.com")
        self.assertEqual(ann["cells"][str(a1.pk)]["grade"], 8)
        self.assertEqual(ann["cells"][str(a2.pk)]["state"], "submitted")
        self.assertEqual((ann["earned"], ann["possible"], ann["percent"]), (8, 10, 80.0))
        self.assertEqual(bob["cells"][str(a1.pk)]["state"], "missing")
        self.assertEqual(bob["cells"][str(a2.pk)]["state"], "not_started")
        self.assertEqual((bob["percent"], bob["missing"]), (None, 1))
        lab1 = data["assignments"][0]
        self.assertEqual((lab1["average"], lab1["graded"], lab1["missing"]), (8.0, 1, 1))
        self.assertEqual(data["assignments"][1]["to_grade"], 1)

    def test_only_managers(self):
        self.assertEqual(api(self.ann).get(self.url(self.course)).status_code, 403)
        self.assertEqual(api(self.other_teacher).get(self.url(self.course)).status_code, 404)


class DuplicateTests(Base):
    url = staticmethod(lambda a: f"/api/v1/courses/assignments/{a.pk}/duplicate/")

    def test_copy_in_same_course_is_a_draft_with_checks(self):
        checks = [{"id": "c1", "kind": "address", "device": "pc1", "address": "10.0.0.1/24",
                   "points": 5}]
        a = self.assignment(instructions="Do it", checks=checks, due_at=self.now)
        self.submit(a, self.ann, grade=7)
        res = api(self.teacher).post(self.url(a), {}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["title"], "Lab 1 (copy)")
        self.assertEqual(res.data["status"], "draft")
        copy_ = Assignment.objects.get(pk=res.data["id"])
        self.assertEqual((copy_.instructions, copy_.checks, copy_.points), ("Do it", checks, 10))
        self.assertEqual(copy_.starter_topology, CANVAS)
        self.assertFalse(copy_.submissions.exists())
        # Students aren't told about a draft.
        self.assertFalse(Notification.objects.filter(kind=NotificationKind.ASSIGNMENT_PUBLISHED).exists())

    def test_copy_to_another_course(self):
        a = self.assignment()
        other = Course.objects.create(name="CCNA 2", instructor=self.teacher)
        res = api(self.teacher).post(self.url(a), {"course_id": str(other.pk), "title": " New "},
                                     format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual((res.data["course_id"], res.data["title"]), (str(other.pk), "New"))

    def test_refused_targets(self):
        a = self.assignment()
        theirs = Course.objects.create(name="Not mine", instructor=self.other_teacher)
        archived = Course.objects.create(name="Old", instructor=self.teacher,
                                         status=CourseStatus.ARCHIVED)
        teach = api(self.teacher)
        self.assertEqual(teach.post(self.url(a), {"course_id": str(theirs.pk)}, format="json").status_code, 404)
        self.assertEqual(teach.post(self.url(a), {"course_id": str(archived.pk)}, format="json").status_code, 400)
        self.assertEqual(api(self.ann).post(self.url(a), {}, format="json").status_code, 403)


class ExtensionTests(Base):
    def url(self, a, student):
        return f"/api/v1/courses/assignments/{a.pk}/submissions/{student.pk}/extension/"

    def test_extension_clears_missing_and_late(self):
        a = self.assignment(due_at=self.now - timedelta(hours=1))
        later = self.now + timedelta(days=1)
        teach = api(self.teacher)

        res = teach.put(self.url(a, self.bob), {"due_at": later.isoformat()}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["state"], "not_started")  # was missing
        self.assertTrue(Notification.objects.filter(
            recipient=self.bob, kind=NotificationKind.EXTENSION_GRANTED).exists())

        rows = {r["student"]["email"]: r for r in teach.get(
            f"/api/v1/courses/assignments/{a.pk}/submissions/").data}
        self.assertEqual(rows["ann@example.com"]["state"], "missing")
        self.assertEqual(rows["bob@example.com"]["state"], "not_started")
        self.assertIsNotNone(rows["bob@example.com"]["extension_due_at"])

        # Bob sees his own date, turns in after the original date: not late.
        mine = api(self.bob).get(f"/api/v1/courses/assignments/{a.pk}/").data
        self.assertEqual(mine["my_due_at"][:16], later.isoformat()[:16])
        sub = self.submit(a, self.bob)
        self.assertFalse(sub.late)
        self.assertTrue(self.submit(a, self.ann).late)

        # Taking it back makes the work late again.
        res = teach.delete(self.url(a, self.bob))
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.data["extension_due_at"])
        self.assertTrue(Submission.objects.get(pk=sub.pk).late)

    def test_student_dashboard_uses_the_extension(self):
        a = self.assignment(due_at=self.now - timedelta(hours=1))
        Extension.objects.create(assignment=a, student=self.bob, due_at=self.now + timedelta(days=1))
        todo = api(self.bob).get("/api/v1/courses/dashboard/").data["todo"]
        self.assertEqual(todo[0]["state"], "not_started")

    def test_validation(self):
        no_due = self.assignment("No due")
        a = self.assignment(due_at=self.now)
        teach = api(self.teacher)
        self.assertEqual(teach.put(self.url(no_due, self.bob), {"due_at": self.now.isoformat()},
                                   format="json").status_code, 400)
        res = teach.put(self.url(a, self.bob), {"due_at": (self.now - timedelta(days=1)).isoformat()},
                        format="json")
        self.assertIn("after the assignment", str(res.data))
        self.assertEqual(teach.put(self.url(a, self.bob), {"due_at": "soon"}, format="json").status_code, 400)
        stranger = User.objects.create_user(email="s@example.com", password="x", role=Role.STUDENT)
        self.assertEqual(teach.put(self.url(a, stranger), {"due_at": self.now.isoformat()},
                                   format="json").status_code, 404)
        self.assertEqual(api(self.ann).put(self.url(a, self.ann), {}, format="json").status_code, 403)

    def test_an_extension_never_shortens(self):
        a = self.assignment(due_at=self.now)
        Extension.objects.create(assignment=a, student=self.bob, due_at=self.now + timedelta(days=1))
        a.due_at = self.now + timedelta(days=5)
        a.save()
        sub = self.submit(a, self.bob, at=self.now + timedelta(days=3))
        self.assertFalse(Submission.objects.get(pk=sub.pk).late)


class AnnouncementTests(Base):
    def url(self, course=None):
        return f"/api/v1/courses/{(course or self.course).pk}/announcements/"

    def test_post_notifies_students_and_everyone_reads(self):
        res = api(self.teacher).post(self.url(), {"title": " Lab moved ", "body": "To room 4."},
                                     format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["title"], "Lab moved")
        self.assertEqual(Notification.objects.filter(kind=NotificationKind.ANNOUNCEMENT).count(), 2)
        listed = api(self.ann).get(self.url()).data
        self.assertEqual([a["title"] for a in listed], ["Lab moved"])
        self.assertEqual(listed[0]["author"]["email"], "teach@example.com")

    def test_edit_and_delete(self):
        a = Announcement.objects.create(course=self.course, author=self.teacher, title="Hi")
        detail = f"/api/v1/courses/announcements/{a.pk}/"
        teach = api(self.teacher)
        res = teach.patch(detail, {"body": "More"}, format="json")
        self.assertEqual((res.status_code, res.data["body"]), (200, "More"))
        self.assertEqual(api(self.ann).delete(detail).status_code, 403)
        self.assertEqual(teach.delete(detail).status_code, 204)
        self.assertFalse(Announcement.objects.exists())

    def test_refused(self):
        stranger = User.objects.create_user(email="s@example.com", password="x", role=Role.STUDENT)
        self.assertEqual(api(stranger).get(self.url()).status_code, 404)
        self.assertEqual(api(self.ann).post(self.url(), {"title": "x"}, format="json").status_code, 403)
        self.assertEqual(api(self.teacher).post(self.url(), {"title": "  "}, format="json").status_code, 400)
        self.course.status = CourseStatus.ARCHIVED
        self.course.save()
        self.assertEqual(api(self.teacher).post(self.url(), {"title": "x"}, format="json").status_code, 400)

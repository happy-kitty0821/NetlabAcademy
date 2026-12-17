"""
apps.courses.tests.test_assignments
-----------------------------------
Assignments: set by a course's instructor, worked on by its students in
their own copy of the starter lab, turned in (which locks the lab), and
returned with a grade and feedback.
"""

from __future__ import annotations

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import AccountStatus, Role, User
from apps.courses.models import (
    Assignment, AssignmentStatus, Course, CourseStatus, Enrollment, Submission, SubmissionStatus,
)
from apps.labs.models import Lab

TOPOLOGY = {
    "nodes": [{"id": "r1", "type": "router", "data": {"hostname": "R1"}},
              {"id": "pc1", "type": "host", "data": {"hostname": "PC1"}}],
    "edges": [{"id": "e1", "source": "r1", "target": "pc1"}],
}


def list_url(course):
    return f"/api/v1/courses/{course.pk}/assignments/"


def url(assignment, action=""):
    return f"/api/v1/courses/assignments/{assignment.pk}/{action + '/' if action else ''}"


def lab_url(lab_id):
    return f"/api/v1/labs/labs/{lab_id}/"


class AssignmentTestCase(TestCase):
    def setUp(self):
        mk = User.objects.create_user
        self.instructor = mk(email="teach@example.com", password="x", first_name="Ivy",
                             last_name="Instructor", role=Role.INSTRUCTOR)
        self.other_instructor = mk(email="teach2@example.com", password="x", role=Role.INSTRUCTOR)
        self.student = mk(email="stu@example.com", password="x", first_name="Sam",
                          last_name="Student", role=Role.STUDENT)
        self.classmate = mk(email="mate@example.com", password="x", first_name="Cam",
                            last_name="Classmate", role=Role.STUDENT)
        self.outsider = mk(email="out@example.com", password="x", role=Role.STUDENT)
        self.admin = mk(email="admin@example.com", password="x", role=Role.ADMIN)
        self.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.instructor)
        Enrollment.objects.create(course=self.course, student=self.student)
        Enrollment.objects.create(course=self.course, student=self.classmate)
        self.starter = Lab.objects.create(owner=self.instructor, name="OSPF starter", topology=TOPOLOGY)

    def client_for(self, user) -> APIClient:
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def make(self, **kwargs) -> Assignment:
        data = {"title": "Configure OSPF", "starter_lab_id": str(self.starter.pk),
                "status": "published", **kwargs}
        res = self.client_for(self.instructor).post(list_url(self.course), data, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        return Assignment.objects.get(pk=res.data["id"])

    def start(self, assignment, user=None):
        return self.client_for(user or self.student).post(url(assignment, "start"))


class SettingAssignmentsTests(AssignmentTestCase):
    def test_instructor_creates_with_starter_snapshot(self):
        a = self.make(instructions="  Area 0 only  ", points=50)
        self.assertEqual(a.starter_topology, TOPOLOGY)
        self.assertEqual(a.instructions, "Area 0 only")
        self.assertIsNotNone(a.published_at)
        # Later edits to the starter lab don't reach the assignment.
        self.starter.topology = {"nodes": [], "edges": []}
        self.starter.save()
        a.refresh_from_db()
        self.assertEqual(len(a.starter_topology["nodes"]), 2)

    def test_draft_has_no_published_time_and_empty_starter_allowed(self):
        a = self.make(status="draft", starter_lab_id=None)
        self.assertIsNone(a.published_at)
        self.assertEqual(a.starter_topology, {"nodes": [], "edges": []})

    def test_students_cannot_set_assignments(self):
        res = self.client_for(self.student).post(list_url(self.course), {"title": "X"}, format="json")
        self.assertEqual(res.status_code, 403)

    def test_starter_must_be_own_or_shared(self):
        private = Lab.objects.create(owner=self.other_instructor, name="Theirs", topology=TOPOLOGY)
        res = self.client_for(self.instructor).post(
            list_url(self.course), {"title": "X", "starter_lab_id": str(private.pk)}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_points_range(self):
        res = self.client_for(self.instructor).post(
            list_url(self.course), {"title": "X", "points": 0}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_archived_course_takes_no_new_assignments(self):
        self.course.status = CourseStatus.ARCHIVED
        self.course.save()
        res = self.client_for(self.instructor).post(list_url(self.course), {"title": "X"}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_cannot_unpublish_once_started(self):
        a = self.make()
        self.start(a)
        res = self.client_for(self.instructor).patch(url(a), {"status": "draft"}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_delete_keeps_student_labs(self):
        a = self.make()
        lab_id = self.start(a).data["lab_id"]
        self.assertEqual(self.client_for(self.instructor).delete(url(a)).status_code, 204)
        self.assertTrue(Lab.objects.filter(pk=lab_id, owner=self.student).exists())


class VisibilityTests(AssignmentTestCase):
    def test_students_see_published_only(self):
        published = self.make(title="Live")
        draft = self.make(title="Draft", status="draft")
        res = self.client_for(self.student).get(list_url(self.course))
        self.assertEqual([a["title"] for a in res.data], ["Live"])
        self.assertIsNone(res.data[0]["counts"])
        self.assertIsNone(res.data[0]["my_submission"])
        self.assertEqual(self.client_for(self.student).get(url(draft)).status_code, 404)
        self.assertEqual(self.client_for(self.student).get(url(published)).status_code, 200)

    def test_outsiders_get_404(self):
        a = self.make()
        self.assertEqual(self.client_for(self.outsider).get(url(a)).status_code, 404)
        self.assertEqual(self.client_for(self.outsider).get(list_url(self.course)).status_code, 404)

    def test_a_student_taken_off_the_course_loses_the_assignment(self):
        a = self.make()
        self.start(a)
        self.course.enrollments.filter(student=self.student).delete()
        client = self.client_for(self.student)
        self.assertEqual(client.get(url(a)).status_code, 404)
        for action in ("start", "submit", "unsubmit", "check", "reset"):
            self.assertEqual(client.post(url(a, action)).status_code, 404, action)

    def test_a_suspended_account_is_out_at_once(self):
        a = self.make()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.student)}")
        self.assertEqual(client.get(url(a)).status_code, 200)
        self.student.status = AccountStatus.SUSPENDED
        self.student.save()
        self.assertEqual(client.get(url(a)).status_code, 401)

    def test_managers_see_counts(self):
        a = self.make()
        self.start(a)
        self.client_for(self.student).post(url(a, "submit"))
        res = self.client_for(self.instructor).get(list_url(self.course))
        self.assertEqual(res.data[0]["counts"],
                         {"students": 2, "started": 1, "turned_in": 1, "returned": 0})

    def test_due_soonest_first(self):
        now = timezone.now()
        self.make(title="Later", due_at=(now + timedelta(days=9)).isoformat())
        self.make(title="No date")
        self.make(title="Soon", due_at=(now + timedelta(days=1)).isoformat())
        res = self.client_for(self.student).get(list_url(self.course))
        self.assertEqual([a["title"] for a in res.data], ["Soon", "Later", "No date"])


class StudentWorkTests(AssignmentTestCase):
    def test_start_copies_starter_into_students_own_lab(self):
        a = self.make()
        res = self.start(a)
        self.assertEqual(res.status_code, 201, res.data)
        lab = Lab.objects.get(pk=res.data["lab_id"])
        self.assertEqual(lab.owner, self.student)
        self.assertEqual(lab.topology, TOPOLOGY)
        self.assertEqual(lab.parent, self.starter)
        self.assertIn("Configure OSPF", lab.name)
        # Starting again returns the same lab.
        again = self.start(a)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.data["lab_id"], res.data["lab_id"])

    def test_deleted_lab_can_be_started_again(self):
        a = self.make()
        first = self.start(a).data["lab_id"]
        self.assertEqual(self.client_for(self.student).delete(lab_url(first)).status_code, 204)
        res = self.start(a)
        self.assertEqual(res.status_code, 201)
        self.assertNotEqual(res.data["lab_id"], first)

    def test_only_students_of_the_course_start(self):
        a = self.make()
        self.assertEqual(self.start(a, self.instructor).status_code, 403)
        self.assertEqual(self.start(a, self.outsider).status_code, 404)

    def test_archived_course_work_is_frozen(self):
        a = self.make()
        self.course.status = CourseStatus.ARCHIVED
        self.course.save()
        self.assertEqual(self.start(a).status_code, 400)

    def test_submit_locks_the_lab_until_unsubmitted(self):
        a = self.make()
        lab_id = self.start(a).data["lab_id"]
        client = self.client_for(self.student)
        res = client.post(url(a, "submit"))
        self.assertEqual(res.data["status"], "submitted")
        self.assertTrue(res.data["locked"])
        self.assertEqual(client.patch(lab_url(lab_id), {"name": "x"}, format="json").status_code, 403)
        self.assertEqual(client.delete(lab_url(lab_id)).status_code, 403)
        # Filing it in a folder is still fine.
        self.assertEqual(client.patch(lab_url(lab_id), {"folder": None}, format="json").status_code, 200)
        lab = client.get(lab_url(lab_id)).data
        self.assertEqual(lab["assignment"]["title"], "Configure OSPF")
        self.assertTrue(lab["assignment"]["locked"])

        res = client.post(url(a, "unsubmit"))
        self.assertEqual(res.data["status"], "in_progress")
        self.assertIsNone(res.data["submitted_at"])
        self.assertEqual(client.patch(lab_url(lab_id), {"name": "x"}, format="json").status_code, 200)

    def test_submit_needs_a_lab(self):
        a = self.make()
        self.assertEqual(self.client_for(self.student).post(url(a, "submit")).status_code, 400)

    def test_late_flag(self):
        a = self.make(due_at=(timezone.now() - timedelta(hours=1)).isoformat())
        self.start(a)
        res = self.client_for(self.student).post(url(a, "submit"))
        self.assertTrue(res.data["late"])

    def test_my_submission_in_list(self):
        a = self.make()
        self.start(a)
        res = self.client_for(self.student).get(list_url(self.course))
        self.assertEqual(res.data[0]["my_submission"]["status"], "in_progress")
        # The classmate's view doesn't include Sam's work.
        res = self.client_for(self.classmate).get(list_url(self.course))
        self.assertIsNone(res.data[0]["my_submission"])


class ReviewTests(AssignmentTestCase):
    def test_instructor_opens_student_lab_read_only(self):
        a = self.make()
        lab_id = self.start(a).data["lab_id"]
        res = self.client_for(self.instructor).get(lab_url(lab_id))
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.data["is_owner"])
        self.assertEqual(res.data["assignment"]["course_name"], "CCNA 1")
        self.assertEqual(
            self.client_for(self.instructor).patch(lab_url(lab_id), {"name": "x"}, format="json").status_code,
            403)
        # Other people still can't open it; admins can.
        self.assertEqual(self.client_for(self.other_instructor).get(lab_url(lab_id)).status_code, 404)
        self.assertEqual(self.client_for(self.classmate).get(lab_url(lab_id)).status_code, 404)
        self.assertEqual(self.client_for(self.admin).get(lab_url(lab_id)).status_code, 200)

    def test_submissions_list_includes_everyone(self):
        a = self.make(due_at=(timezone.now() - timedelta(days=1)).isoformat())
        self.start(a)
        res = self.client_for(self.instructor).get(url(a, "submissions"))
        self.assertEqual(res.status_code, 200)
        by_email = {row["student"]["email"]: row for row in res.data}
        self.assertEqual(by_email["stu@example.com"]["state"], "missing")
        self.assertEqual(by_email["mate@example.com"]["status"], "not_started")
        self.assertEqual(by_email["mate@example.com"]["state"], "missing")
        self.assertEqual(self.client_for(self.student).get(url(a, "submissions")).status_code, 403)

    def test_return_with_grade(self):
        a = self.make(points=20)
        self.start(a)
        return_url = url(a, f"submissions/{self.student.pk}/return")
        client = self.client_for(self.instructor)
        # Not turned in yet.
        self.assertEqual(client.post(return_url, {"grade": 10}, format="json").status_code, 400)
        self.client_for(self.student).post(url(a, "submit"))
        self.assertEqual(client.post(return_url, {"grade": 21}, format="json").status_code, 400)
        res = client.post(return_url, {"grade": 18, "feedback": " Good, but check the DR. "}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["status"], "returned")
        self.assertEqual(res.data["feedback"], "Good, but check the DR.")

        mine = self.client_for(self.student).get(url(a)).data["my_submission"]
        self.assertEqual(mine["grade"], 18)
        self.assertFalse(mine["locked"])
        # Returned work can be changed and turned in again.
        self.assertEqual(
            self.client_for(self.student).post(url(a, "submit")).data["status"], "submitted")

    def test_grade_hidden_from_student_until_returned(self):
        a = self.make()
        self.start(a)
        Submission.objects.filter(student=self.student).update(grade=5, feedback="draft")
        mine = self.client_for(self.student).get(url(a)).data["my_submission"]
        self.assertIsNone(mine["grade"])
        self.assertEqual(mine["feedback"], "")

    def test_admin_manages_any_course_assignments(self):
        a = self.make()
        client = self.client_for(self.admin)
        self.assertEqual(client.get(url(a, "submissions")).status_code, 200)
        self.assertEqual(client.patch(url(a), {"title": "Renamed"}, format="json").status_code, 200)
        self.assertEqual(Assignment.objects.get(pk=a.pk).title, "Renamed")

    def test_status_values(self):
        self.assertEqual(AssignmentStatus.PUBLISHED, "published")
        self.assertEqual(SubmissionStatus.SUBMITTED, "submitted")

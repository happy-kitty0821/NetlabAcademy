"""
apps.courses.tests.test_co_instructors
--------------------------------------
Co-instructors teach a course alongside its lead instructor.

They manage it as the lead instructor does (students, join code, settings,
assignments, grading, students' labs) and hear what the lead instructor
hears.  Only the lead instructor and admins delete the course or choose its
co-instructors; a co-instructor may leave.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, Role, User
from apps.courses.models import Assignment, CoInstructor, Course, Enrollment
from apps.labs.models import Lab
from apps.notifications.models import Notification, NotificationKind

TOPOLOGY = {"nodes": [{"id": "r1", "type": "router", "data": {"hostname": "R1"}}], "edges": []}
LIST_URL = "/api/v1/courses/"
JOIN_URL = "/api/v1/courses/join/"
DASHBOARD_URL = "/api/v1/courses/dashboard/"


def detail_url(course) -> str:
    return f"/api/v1/courses/{course.pk}/"


def co_url(course, user=None) -> str:
    return f"/api/v1/courses/{course.pk}/co-instructors/" + (f"{user.pk}/" if user else "")


def assignment_url(assignment, action="") -> str:
    return f"/api/v1/courses/assignments/{assignment.pk}/{action + '/' if action else ''}"


class CoInstructorTestCase(TestCase):
    def setUp(self):
        mk = User.objects.create_user
        self.lead = mk(email="lead@example.com", password="x", first_name="Lee",
                       last_name="Lead", role=Role.INSTRUCTOR)
        self.co = mk(email="co@example.com", password="x", first_name="Cora",
                     last_name="Co", role=Role.INSTRUCTOR)
        self.third = mk(email="third@example.com", password="x", role=Role.INSTRUCTOR)
        self.student = mk(email="stu@example.com", password="x", first_name="Sam", role=Role.STUDENT)
        self.admin = mk(email="admin@example.com", password="x", role=Role.ADMIN)
        self.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.lead)
        Enrollment.objects.create(course=self.course, student=self.student)

    def client_for(self, user) -> APIClient:
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def add(self, email="co@example.com", by=None):
        return self.client_for(by or self.lead).post(co_url(self.course), {"email": email}, format="json")


class AddAndRemoveTests(CoInstructorTestCase):
    def test_lead_adds_a_co_instructor_who_then_teaches_it(self):
        res = self.add(" CO@example.com ")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["email"], "co@example.com")

        n = Notification.objects.get(recipient=self.co)
        self.assertEqual(n.kind, NotificationKind.COURSE_ADDED)
        self.assertIn("co-instructor", n.title)

        co = self.client_for(self.co)
        self.assertEqual([c["code"] for c in co.get(LIST_URL).data], ["NET101"])
        data = co.get(detail_url(self.course)).data
        self.assertTrue(data["can_manage"])
        self.assertFalse(data["can_administer"])
        self.assertEqual(data["join_code"], self.course.join_code)
        self.assertEqual([p["email"] for p in data["co_instructors"]], ["co@example.com"])

        lead = self.client_for(self.lead).get(detail_url(self.course)).data
        self.assertTrue(lead["can_administer"])
        # Students see who teaches the course too.
        student = self.client_for(self.student).get(detail_url(self.course)).data
        self.assertEqual([p["email"] for p in student["co_instructors"]], ["co@example.com"])
        self.assertFalse(student["can_manage"])

    def test_only_active_instructors_and_not_twice(self):
        self.assertEqual(self.add("stu@example.com").status_code, 400)
        self.assertEqual(self.add("nobody@example.com").status_code, 400)
        self.assertEqual(self.add("admin@example.com").status_code, 400)
        res = self.add("lead@example.com")
        self.assertEqual(res.status_code, 400)
        self.assertIn("already this course's instructor", str(res.data))
        self.third.status = AccountStatus.SUSPENDED
        self.third.save(update_fields=["status"])
        self.assertEqual(self.add("third@example.com").status_code, 400)
        self.assertEqual(self.add().status_code, 201)
        res = self.add()
        self.assertEqual(res.status_code, 400)
        self.assertIn("already a co-instructor", str(res.data))
        self.assertEqual(CoInstructor.objects.count(), 1)

    def test_only_lead_and_admins_choose_co_instructors(self):
        self.add()
        self.assertEqual(self.add("third@example.com", by=self.co).status_code, 403)
        self.assertEqual(self.add("third@example.com", by=self.student).status_code, 403)
        self.assertEqual(self.client_for(self.third).post(
            co_url(self.course), {"email": "third@example.com"}, format="json").status_code, 404)
        self.assertEqual(self.add("third@example.com", by=self.admin).status_code, 201)
        # Removing someone else is the lead instructor's call too.
        self.assertEqual(self.client_for(self.co).delete(co_url(self.course, self.third)).status_code, 403)
        self.assertEqual(self.client_for(self.lead).delete(co_url(self.course, self.third)).status_code, 204)
        self.assertEqual(self.client_for(self.lead).delete(co_url(self.course, self.third)).status_code, 404)

    def test_co_instructors_list(self):
        self.add()
        res = self.client_for(self.co).get(co_url(self.course))
        self.assertEqual(res.status_code, 200)
        self.assertEqual([r["email"] for r in res.data], ["co@example.com"])
        self.assertEqual(self.client_for(self.student).get(co_url(self.course)).status_code, 403)
        self.assertEqual(self.client_for(self.third).get(co_url(self.course)).status_code, 404)

    def test_co_instructor_leaves(self):
        self.add()
        co = self.client_for(self.co)
        self.assertEqual(co.delete(co_url(self.course, self.co)).status_code, 204)
        self.assertEqual(co.get(detail_url(self.course)).status_code, 404)
        self.assertEqual(co.get(LIST_URL).data, [])

    def test_new_lead_stops_being_a_co_instructor(self):
        self.add()
        res = self.client_for(self.admin).patch(
            detail_url(self.course), {"instructor_id": str(self.co.pk)}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["instructor"]["email"], "co@example.com")
        self.assertEqual(res.data["co_instructors"], [])
        self.assertFalse(CoInstructor.objects.exists())


class ManagingTests(CoInstructorTestCase):
    def setUp(self):
        super().setUp()
        self.add()

    def test_co_instructor_manages_but_cannot_delete(self):
        co = self.client_for(self.co)
        res = co.patch(detail_url(self.course), {"description": "Routing"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(co.post(f"/api/v1/courses/{self.course.pk}/join-code/").status_code, 200)
        self.assertEqual(co.get(f"/api/v1/courses/{self.course.pk}/members/").status_code, 200)
        # They can't make themselves the lead instructor.
        res = co.patch(detail_url(self.course), {"instructor_id": str(self.co.pk)}, format="json")
        self.assertEqual(res.status_code, 403)
        res = co.delete(detail_url(self.course))
        self.assertEqual(res.status_code, 403)
        self.assertTrue(Course.objects.filter(pk=self.course.pk).exists())
        self.assertEqual(self.client_for(self.lead).delete(detail_url(self.course)).status_code, 204)

    def test_co_instructor_sets_and_grades_assignments(self):
        starter = Lab.objects.create(owner=self.co, name="Starter", topology=TOPOLOGY)
        co = self.client_for(self.co)
        res = co.post(f"/api/v1/courses/{self.course.pk}/assignments/",
                      {"title": "OSPF", "starter_lab_id": str(starter.pk), "status": "published"},
                      format="json")
        self.assertEqual(res.status_code, 201, res.data)
        a = Assignment.objects.get(pk=res.data["id"])

        lab_id = self.client_for(self.student).post(assignment_url(a, "start")).data["lab_id"]
        self.client_for(self.student).post(assignment_url(a, "submit"))
        # Both teachers hear about it; both open the student's lab.
        for teacher in (self.lead, self.co):
            self.assertTrue(Notification.objects.filter(
                recipient=teacher, kind=NotificationKind.WORK_TURNED_IN).exists())
            res = self.client_for(teacher).get(f"/api/v1/labs/labs/{lab_id}/")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.data["assignment"]["course_name"], "CCNA 1")
        self.assertEqual(self.client_for(self.third).get(f"/api/v1/labs/labs/{lab_id}/").status_code, 404)

        self.assertEqual(co.get(assignment_url(a, "submissions")).status_code, 200)
        res = co.post(assignment_url(a, f"submissions/{self.student.pk}/return"),
                      {"grade": 90, "feedback": "Good"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)

    def test_dashboard_counts_co_taught_courses(self):
        data = self.client_for(self.co).get(DASHBOARD_URL).data
        self.assertEqual([c["code"] for c in data["courses"]], ["NET101"])
        self.assertTrue(data["courses"][0]["teaching"])
        self.assertEqual(data["courses"][0]["instructor"], "Lee Lead")

    def test_students_joining_notify_every_teacher(self):
        newcomer = User.objects.create_user(email="new@example.com", password="x", role=Role.STUDENT)
        res = self.client_for(newcomer).post(JOIN_URL, {"code": self.course.join_code}, format="json")
        self.assertEqual(res.status_code, 201)
        for teacher in (self.lead, self.co):
            self.assertTrue(Notification.objects.filter(
                recipient=teacher, kind=NotificationKind.STUDENT_JOINED).exists())

    def test_no_longer_an_instructor_no_longer_manages(self):
        self.co.role = Role.STUDENT
        self.co.save(update_fields=["role"])
        self.assertEqual(self.client_for(self.co).get(detail_url(self.course)).status_code, 404)

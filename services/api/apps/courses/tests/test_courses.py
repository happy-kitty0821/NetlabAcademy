"""
apps.courses.tests.test_courses
-------------------------------
Courses, join codes and enrolment.

Instructors and admins create courses; students join with the course's code
or are added by email.  A course's instructor and admins manage it, its
students can see it (but not its code or roster), and anyone else gets 404.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, Role, User
from apps.courses.models import Course, CourseStatus, Enrollment, normalise_join_code

LIST_URL = "/api/v1/courses/"
JOIN_URL = "/api/v1/courses/join/"
ADMIN_URL = "/api/v1/courses/admin/"
STATS_URL = "/api/v1/courses/admin/stats/"


def detail_url(course) -> str:
    return f"/api/v1/courses/{course.pk}/"


def members_url(course) -> str:
    return f"/api/v1/courses/{course.pk}/members/"


def member_url(course, user) -> str:
    return f"/api/v1/courses/{course.pk}/members/{user.pk}/"


class CourseTestCase(TestCase):
    def setUp(self):
        self.instructor = User.objects.create_user(
            email="teach@example.com", password="x", first_name="Ivy",
            last_name="Instructor", role=Role.INSTRUCTOR)
        self.other_instructor = User.objects.create_user(
            email="teach2@example.com", password="x", first_name="Otto",
            last_name="Other", role=Role.INSTRUCTOR)
        self.student = User.objects.create_user(
            email="stu@example.com", password="x", first_name="Sam",
            last_name="Student", role=Role.STUDENT)
        self.outsider = User.objects.create_user(
            email="out@example.com", password="x", first_name="Olive",
            last_name="Outsider", role=Role.STUDENT)
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", first_name="Ada",
            last_name="Admin", role=Role.ADMIN)
        self.course = Course.objects.create(
            name="CCNA 1", code="NET101", instructor=self.instructor)

    def client_for(self, user) -> APIClient:
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def enrol(self, user=None, course=None):
        return Enrollment.objects.create(course=course or self.course, student=user or self.student)


class JoinCodeTests(CourseTestCase):
    def test_new_course_gets_unambiguous_code(self):
        code = self.course.join_code
        self.assertEqual(len(code), 8)
        self.assertFalse(set(code) & set("01OIL"))

    def test_normalise(self):
        self.assertEqual(normalise_join_code(" abcd-efgh "), "ABCDEFGH")


class CreateAndListTests(CourseTestCase):
    def test_instructor_creates_course_they_teach(self):
        res = self.client_for(self.instructor).post(
            LIST_URL, {"name": "  Routing  ", "code": "net201", "description": "OSPF"}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["name"], "Routing")
        self.assertEqual(res.data["code"], "NET201")
        self.assertEqual(res.data["instructor"]["id"], str(self.instructor.pk))
        self.assertEqual(res.data["student_count"], 0)
        self.assertTrue(res.data["can_manage"])
        self.assertEqual(len(res.data["join_code"]), 8)

    def test_student_cannot_create(self):
        res = self.client_for(self.student).post(LIST_URL, {"name": "Mine"}, format="json")
        self.assertEqual(res.status_code, 403)

    def test_blank_name_rejected(self):
        res = self.client_for(self.instructor).post(LIST_URL, {"name": "   "}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_instructor_cannot_create_for_someone_else(self):
        res = self.client_for(self.instructor).post(
            LIST_URL, {"name": "X", "instructor_id": str(self.other_instructor.pk)}, format="json")
        self.assertEqual(res.status_code, 403)

    def test_admin_creates_course_for_instructor(self):
        res = self.client_for(self.admin).post(
            LIST_URL, {"name": "X", "instructor_id": str(self.other_instructor.pk)}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["instructor"]["id"], str(self.other_instructor.pk))

    def test_admin_cannot_make_student_the_instructor(self):
        res = self.client_for(self.admin).post(
            LIST_URL, {"name": "X", "instructor_id": str(self.student.pk)}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_list_shows_taught_and_enrolled_courses_only(self):
        other = Course.objects.create(name="Other", instructor=self.other_instructor)
        self.enrol()
        teach = self.client_for(self.instructor).get(LIST_URL)
        self.assertEqual([c["id"] for c in teach.data], [str(self.course.pk)])
        stud = self.client_for(self.student).get(LIST_URL)
        self.assertEqual([c["id"] for c in stud.data], [str(self.course.pk)])
        self.assertIsNone(stud.data[0]["join_code"])
        self.assertFalse(stud.data[0]["can_manage"])
        self.assertIsNotNone(stud.data[0]["joined_at"])
        self.assertEqual(self.client_for(self.outsider).get(LIST_URL).data, [])
        self.assertNotIn(str(other.pk), [c["id"] for c in teach.data])

    def test_list_filters_by_status(self):
        Course.objects.create(name="Old", instructor=self.instructor, status=CourseStatus.ARCHIVED)
        client = self.client_for(self.instructor)
        self.assertEqual(len(client.get(LIST_URL).data), 2)
        self.assertEqual([c["name"] for c in client.get(LIST_URL + "?status=archived").data], ["Old"])
        self.assertEqual([c["name"] for c in client.get(LIST_URL + "?status=active").data], ["CCNA 1"])

    def test_student_count(self):
        self.enrol()
        self.enrol(self.outsider)
        res = self.client_for(self.instructor).get(detail_url(self.course))
        self.assertEqual(res.data["student_count"], 2)
        # Lists filter through enrolments too; the count must not be skewed.
        for user in (self.instructor, self.student):
            res = self.client_for(user).get(LIST_URL)
            self.assertEqual([c["student_count"] for c in res.data], [2], user.email)


class DetailAccessTests(CourseTestCase):
    def test_outsider_gets_404(self):
        self.assertEqual(self.client_for(self.outsider).get(detail_url(self.course)).status_code, 404)
        self.assertEqual(
            self.client_for(self.other_instructor).get(detail_url(self.course)).status_code, 404)

    def test_student_sees_course_without_code(self):
        self.enrol()
        res = self.client_for(self.student).get(detail_url(self.course))
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.data["join_code"])

    def test_student_cannot_change_or_delete(self):
        self.enrol()
        client = self.client_for(self.student)
        self.assertEqual(
            client.patch(detail_url(self.course), {"name": "Hacked"}, format="json").status_code, 403)
        self.assertEqual(client.delete(detail_url(self.course)).status_code, 403)

    def test_instructor_edits_and_archives(self):
        res = self.client_for(self.instructor).patch(
            detail_url(self.course),
            {"name": "CCNA 1 (2027)", "status": "archived", "join_enabled": False}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.course.refresh_from_db()
        self.assertEqual(self.course.name, "CCNA 1 (2027)")
        self.assertEqual(self.course.status, CourseStatus.ARCHIVED)
        self.assertFalse(self.course.join_enabled)

    def test_instructor_cannot_hand_course_over(self):
        res = self.client_for(self.instructor).patch(
            detail_url(self.course), {"instructor_id": str(self.other_instructor.pk)}, format="json")
        self.assertEqual(res.status_code, 403)

    def test_admin_reassigns_instructor(self):
        res = self.client_for(self.admin).patch(
            detail_url(self.course), {"instructor_id": str(self.other_instructor.pk)}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["instructor"]["email"], "teach2@example.com")
        # The new instructor manages it; the old one no longer sees it.
        self.assertTrue(
            self.client_for(self.other_instructor).get(detail_url(self.course)).data["can_manage"])
        self.assertEqual(self.client_for(self.instructor).get(detail_url(self.course)).status_code, 404)

    def test_instructor_deletes_course(self):
        self.enrol()
        res = self.client_for(self.instructor).delete(detail_url(self.course))
        self.assertEqual(res.status_code, 204)
        self.assertFalse(Course.objects.exists())
        self.assertFalse(Enrollment.objects.exists())

    def test_regenerate_join_code(self):
        old = self.course.join_code
        url = f"/api/v1/courses/{self.course.pk}/join-code/"
        self.enrol()
        self.assertEqual(self.client_for(self.student).post(url).status_code, 403)
        res = self.client_for(self.instructor).post(url)
        self.assertEqual(res.status_code, 200)
        self.assertNotEqual(res.data["join_code"], old)
        # The old code no longer works.
        res = self.client_for(self.outsider).post(JOIN_URL, {"code": old}, format="json")
        self.assertEqual(res.status_code, 400)


class JoinTests(CourseTestCase):
    def test_student_joins_with_code_in_any_case_and_format(self):
        code = self.course.join_code
        typed = f"{code[:4].lower()}-{code[4:].lower()}"
        res = self.client_for(self.student).post(JOIN_URL, {"code": typed}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["id"], str(self.course.pk))
        enrollment = Enrollment.objects.get()
        self.assertEqual(enrollment.student, self.student)
        self.assertIsNone(enrollment.added_by)

    def test_joining_twice_is_harmless(self):
        self.enrol()
        res = self.client_for(self.student).post(JOIN_URL, {"code": self.course.join_code}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(Enrollment.objects.count(), 1)

    def test_unknown_code(self):
        res = self.client_for(self.student).post(JOIN_URL, {"code": "ZZZZZZZZ"}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("code", res.data["error"]["detail"])

    def test_closed_or_archived_course_refuses(self):
        for change in ({"join_enabled": False}, {"status": CourseStatus.ARCHIVED}):
            course = Course.objects.create(name="Closed", instructor=self.instructor, **change)
            res = self.client_for(self.student).post(JOIN_URL, {"code": course.join_code}, format="json")
            self.assertEqual(res.status_code, 400, change)
        self.assertFalse(Enrollment.objects.exists())

    def test_only_students_join(self):
        for user in (self.other_instructor, self.admin):
            res = self.client_for(user).post(JOIN_URL, {"code": self.course.join_code}, format="json")
            self.assertEqual(res.status_code, 403)


class MemberTests(CourseTestCase):
    def test_instructor_lists_members(self):
        self.enrol()
        res = self.client_for(self.instructor).get(members_url(self.course))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data[0]["email"], "stu@example.com")
        self.assertEqual(res.data[0]["full_name"], "Sam Student")
        self.assertIsNone(res.data[0]["added_by"])

    def test_student_cannot_see_roster(self):
        self.enrol()
        self.assertEqual(self.client_for(self.student).get(members_url(self.course)).status_code, 403)

    def test_add_by_email(self):
        res = self.client_for(self.instructor).post(
            members_url(self.course), {"email": "STU@example.com"}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["added_by"], "Ivy Instructor")
        # Again → already in the course.
        res = self.client_for(self.instructor).post(
            members_url(self.course), {"email": "stu@example.com"}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_add_ignores_join_switch_but_not_archive(self):
        self.course.join_enabled = False
        self.course.save()
        client = self.client_for(self.instructor)
        self.assertEqual(
            client.post(members_url(self.course), {"email": "stu@example.com"}, format="json").status_code, 201)
        self.course.status = CourseStatus.ARCHIVED
        self.course.save()
        self.assertEqual(
            client.post(members_url(self.course), {"email": "out@example.com"}, format="json").status_code, 400)

    def test_add_rejects_non_students_and_unknown_and_inactive(self):
        self.outsider.status = AccountStatus.SUSPENDED
        self.outsider.save()
        client = self.client_for(self.instructor)
        for email in ("teach2@example.com", "nobody@example.com", "out@example.com"):
            res = client.post(members_url(self.course), {"email": email}, format="json")
            self.assertEqual(res.status_code, 400, email)

    def test_instructor_removes_student(self):
        self.enrol()
        res = self.client_for(self.instructor).delete(member_url(self.course, self.student))
        self.assertEqual(res.status_code, 204)
        self.assertFalse(Enrollment.objects.exists())

    def test_student_leaves_but_cannot_remove_others(self):
        self.enrol()
        self.enrol(self.outsider)
        client = self.client_for(self.student)
        self.assertEqual(client.delete(member_url(self.course, self.outsider)).status_code, 403)
        self.assertEqual(client.delete(member_url(self.course, self.student)).status_code, 204)
        # Once out, the course is gone for them.
        self.assertEqual(client.get(detail_url(self.course)).status_code, 404)

    def test_remove_missing_member(self):
        res = self.client_for(self.instructor).delete(member_url(self.course, self.outsider))
        self.assertEqual(res.status_code, 404)


class AdminTests(CourseTestCase):
    def test_admin_only(self):
        for user in (self.instructor, self.student):
            self.assertEqual(self.client_for(user).get(ADMIN_URL).status_code, 403)
            self.assertEqual(self.client_for(user).get(STATS_URL).status_code, 403)

    def test_lists_every_course_paginated(self):
        Course.objects.create(name="Switching", instructor=self.other_instructor)
        res = self.client_for(self.admin).get(ADMIN_URL)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["count"], 2)
        self.assertTrue(all(c["can_manage"] for c in res.data["results"]))
        self.assertTrue(all(c["join_code"] for c in res.data["results"]))

    def test_filters(self):
        Course.objects.create(name="Switching", instructor=self.other_instructor,
                              status=CourseStatus.ARCHIVED)
        client = self.client_for(self.admin)

        def names(query):
            return [c["name"] for c in client.get(ADMIN_URL + query).data["results"]]

        self.assertEqual(names("?search=net101"), ["CCNA 1"])
        self.assertEqual(names("?search=otto"), ["Switching"])
        self.assertEqual(names("?status=archived"), ["Switching"])
        self.assertEqual(names(f"?instructor={self.instructor.pk}"), ["CCNA 1"])
        self.assertEqual(client.get(ADMIN_URL + "?instructor=nope").status_code, 400)

    def test_admin_manages_any_course(self):
        client = self.client_for(self.admin)
        self.assertEqual(client.get(members_url(self.course)).status_code, 200)
        self.assertEqual(
            client.post(members_url(self.course), {"email": "stu@example.com"}, format="json").status_code, 201)
        self.assertEqual(client.delete(detail_url(self.course)).status_code, 204)

    def test_stats(self):
        Course.objects.create(name="Old", instructor=self.other_instructor, status=CourseStatus.ARCHIVED)
        self.enrol()
        self.enrol(self.outsider)
        res = self.client_for(self.admin).get(STATS_URL)
        self.assertEqual(res.data, {
            "courses": 2, "active": 1, "archived": 1, "instructors": 2,
            "enrollments": 2, "students": 2,
        })

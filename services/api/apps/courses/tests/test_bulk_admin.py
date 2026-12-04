"""
apps.courses.tests.test_bulk_admin
----------------------------------
Administrators acting on many students at once: enrol them in a course, move
them from one course to another, and activate or deactivate their accounts.
Also the users list's course filter and ``courses`` field that drive it.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, Role, User
from apps.courses.models import Course, CourseStatus, Enrollment

ENROL_URL = "/api/v1/courses/admin/enrol/"
STATUS_URL = "/api/v1/users/bulk-status/"
USERS_URL = "/api/v1/users/"


class BulkTestCase(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", first_name="Ada", role=Role.ADMIN)
        self.instructor = User.objects.create_user(
            email="teach@example.com", password="x", first_name="Ivy", role=Role.INSTRUCTOR)
        self.students = [
            User.objects.create_user(
                email=f"s{i}@example.com", password="x", first_name=f"S{i}", role=Role.STUDENT)
            for i in range(4)
        ]
        self.course_a = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.instructor)
        self.course_b = Course.objects.create(name="CCNA 2", code="NET201", instructor=self.instructor)

    def client_for(self, user) -> APIClient:
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def ids(self, users) -> list[str]:
        return [str(u.pk) for u in users]

    def enrolled(self, course) -> set[str]:
        return {e.student.email for e in course.enrollments.select_related("student")}


class BulkEnrolTests(BulkTestCase):
    def test_admin_only(self):
        body = {"student_ids": self.ids(self.students), "course_id": str(self.course_a.pk)}
        for user in (self.instructor, self.students[0]):
            res = self.client_for(user).post(ENROL_URL, body, format="json")
            self.assertEqual(res.status_code, 403)
        self.assertFalse(Enrollment.objects.exists())

    def test_enrols_students_and_reports_counts(self):
        Enrollment.objects.create(course=self.course_a, student=self.students[0])
        res = self.client_for(self.admin).post(ENROL_URL, {
            "student_ids": self.ids(self.students), "course_id": str(self.course_a.pk),
        }, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data["enrolled"], 3)
        self.assertEqual(res.data["already_enrolled"], 1)
        self.assertEqual(res.data["removed"], 0)
        self.assertEqual(res.data["skipped"], [])
        self.assertEqual(res.data["course"]["code"], "NET101")
        self.assertIsNone(res.data["from_course"])
        self.assertEqual(self.enrolled(self.course_a), {s.email for s in self.students})
        added = Enrollment.objects.get(course=self.course_a, student=self.students[1])
        self.assertEqual(added.added_by, self.admin)

    def test_skips_non_students_inactive_and_unknown(self):
        self.students[1].status = AccountStatus.SUSPENDED
        self.students[1].save()
        ghost = "00000000-0000-0000-0000-000000000001"
        res = self.client_for(self.admin).post(ENROL_URL, {
            "student_ids": [str(self.students[0].pk), str(self.students[1].pk),
                            str(self.instructor.pk), ghost, str(self.students[0].pk)],
            "course_id": str(self.course_a.pk),
        }, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data["enrolled"], 1)
        reasons = {s["email"]: s["reason"] for s in res.data["skipped"]}
        self.assertEqual(reasons, {
            "s1@example.com": "Account is not active.",
            "teach@example.com": "Not a student account.",
            None: "No such account.",
        })
        self.assertEqual(self.enrolled(self.course_a), {"s0@example.com"})

    def test_moves_students_between_courses(self):
        for s in self.students[:3]:
            Enrollment.objects.create(course=self.course_a, student=s)
        Enrollment.objects.create(course=self.course_b, student=self.students[2])
        res = self.client_for(self.admin).post(ENROL_URL, {
            "student_ids": self.ids(self.students[1:]),
            "course_id": str(self.course_b.pk),
            "from_course_id": str(self.course_a.pk),
        }, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        # s1 moved, s2 was already in B (still leaves A), s3 wasn't in A.
        self.assertEqual(res.data["enrolled"], 2)
        self.assertEqual(res.data["already_enrolled"], 1)
        self.assertEqual(res.data["removed"], 2)
        self.assertEqual(res.data["from_course"]["code"], "NET101")
        self.assertEqual(self.enrolled(self.course_a), {"s0@example.com"})
        self.assertEqual(self.enrolled(self.course_b), {"s1@example.com", "s2@example.com", "s3@example.com"})

    def test_refuses_archived_target_same_course_and_unknown_courses(self):
        admin = self.client_for(self.admin)
        ids = self.ids(self.students[:1])
        self.course_b.status = CourseStatus.ARCHIVED
        self.course_b.save()
        cases = [
            ({"course_id": str(self.course_b.pk)}, "course_id"),
            ({"course_id": str(self.course_a.pk), "from_course_id": str(self.course_a.pk)}, "from_course_id"),
            ({"course_id": "00000000-0000-0000-0000-000000000002"}, "course_id"),
            ({"course_id": str(self.course_a.pk),
              "from_course_id": "00000000-0000-0000-0000-000000000002"}, "from_course_id"),
            ({"course_id": str(self.course_a.pk), "student_ids": []}, "student_ids"),
        ]
        for extra, field in cases:
            res = admin.post(ENROL_URL, {"student_ids": ids, **extra}, format="json")
            self.assertEqual(res.status_code, 400, (extra, res.content))
            self.assertIn(field, res.data["error"]["detail"], extra)
        self.assertFalse(Enrollment.objects.exists())

    def test_moving_out_of_an_archived_course_is_allowed(self):
        Enrollment.objects.create(course=self.course_a, student=self.students[0])
        self.course_a.status = CourseStatus.ARCHIVED
        self.course_a.save()
        res = self.client_for(self.admin).post(ENROL_URL, {
            "student_ids": self.ids(self.students[:1]),
            "course_id": str(self.course_b.pk), "from_course_id": str(self.course_a.pk),
        }, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.enrolled(self.course_a), set())
        self.assertEqual(self.enrolled(self.course_b), {"s0@example.com"})


class BulkStatusTests(BulkTestCase):
    def test_admin_only(self):
        res = self.client_for(self.instructor).post(STATUS_URL, {
            "user_ids": self.ids(self.students), "status": "suspended",
        }, format="json")
        self.assertEqual(res.status_code, 403)

    def test_deactivates_and_reactivates(self):
        self.students[0].status = AccountStatus.SUSPENDED
        self.students[0].save()
        admin = self.client_for(self.admin)
        res = admin.post(STATUS_URL, {"user_ids": self.ids(self.students), "status": "suspended"}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.data["updated"], res.data["unchanged"]), (3, 1))
        for s in self.students:
            s.refresh_from_db()
            self.assertEqual(s.status, AccountStatus.SUSPENDED)
            self.assertFalse(s.is_active)

        res = admin.post(STATUS_URL, {"user_ids": self.ids(self.students[:2]), "status": "active"}, format="json")
        self.assertEqual(res.data["updated"], 2)
        self.students[1].refresh_from_db()
        self.assertTrue(self.students[1].is_active)

    def test_skips_own_account_and_unknown_ids(self):
        ghost = "00000000-0000-0000-0000-000000000003"
        res = self.client_for(self.admin).post(STATUS_URL, {
            "user_ids": [str(self.admin.pk), ghost, str(self.students[0].pk)], "status": "suspended",
        }, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data["updated"], 1)
        self.assertEqual(
            [(s["email"], s["reason"]) for s in res.data["skipped"]],
            [("admin@example.com", "You can't change your own account."), (None, "No such account.")])
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.status, AccountStatus.ACTIVE)

    def test_only_active_or_suspended(self):
        res = self.client_for(self.admin).post(STATUS_URL, {
            "user_ids": self.ids(self.students[:1]), "status": "archived",
        }, format="json")
        self.assertEqual(res.status_code, 400)

    def test_deactivated_student_is_signed_out(self):
        client = APIClient()
        token = client.post("/api/v1/auth/token/", {"email": "s0@example.com", "password": "x"}, format="json")
        self.assertEqual(token.status_code, 200, token.content)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token.data['access']}")
        self.assertEqual(client.get("/api/v1/auth/me/").status_code, 200)
        self.client_for(self.admin).post(STATUS_URL, {
            "user_ids": self.ids(self.students[:1]), "status": "suspended",
        }, format="json")
        self.assertEqual(client.get("/api/v1/auth/me/").status_code, 401)


class UserListCourseTests(BulkTestCase):
    def test_lists_students_courses(self):
        Enrollment.objects.create(course=self.course_a, student=self.students[0])
        Enrollment.objects.create(course=self.course_b, student=self.students[0])
        res = self.client_for(self.admin).get(USERS_URL, {"search": "s0@"})
        self.assertEqual(res.status_code, 200)
        [row] = res.data["results"]
        self.assertEqual([c["code"] for c in row["courses"]], ["NET101", "NET201"])

    def test_filters_by_course_and_no_course(self):
        Enrollment.objects.create(course=self.course_a, student=self.students[0])
        Enrollment.objects.create(course=self.course_a, student=self.students[1])
        Enrollment.objects.create(course=self.course_b, student=self.students[1])
        admin = self.client_for(self.admin)
        res = admin.get(USERS_URL, {"course": str(self.course_a.pk)})
        self.assertEqual([u["email"] for u in res.data["results"]], ["s0@example.com", "s1@example.com"])
        res = admin.get(USERS_URL, {"course": "none"})
        self.assertEqual([u["email"] for u in res.data["results"]], ["s2@example.com", "s3@example.com"])
        res = admin.get(USERS_URL, {"course": "nope"})
        self.assertEqual(res.status_code, 400)

    def test_list_query_count_does_not_grow_with_rows(self):
        for s in self.students:
            Enrollment.objects.create(course=self.course_a, student=s)
        admin = self.client_for(self.admin)
        with self.assertNumQueries(4):
            # count, page, enrolments prefetch, courses prefetch
            admin.get(USERS_URL)

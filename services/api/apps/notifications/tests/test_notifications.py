"""
apps.notifications.tests.test_notifications
-------------------------------------------
The notify() service, the /notifications/ API, and the course and
assignment events that send them.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.courses.models import Assignment, Course, Enrollment, Submission, SubmissionStatus
from apps.labs.models import Lab
from apps.notifications.models import Notification, NotificationKind
from apps.notifications.services import notify

LIST_URL = "/api/v1/notifications/"
SUMMARY_URL = "/api/v1/notifications/summary/"
READ_ALL_URL = "/api/v1/notifications/read-all/"


def read_url(n) -> str:
    return f"/api/v1/notifications/{n.pk}/read/"


class NotifyTestCase(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            email="teach@example.com", password="x", first_name="Ivy", last_name="Teach",
            role=Role.INSTRUCTOR)
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", first_name="Ada", role=Role.ADMIN)
        self.sam = User.objects.create_user(
            email="sam@example.com", password="x", first_name="Sam", last_name="Student",
            role=Role.STUDENT)
        self.kit = User.objects.create_user(
            email="kit@example.com", password="x", first_name="Kit", last_name="Learner",
            role=Role.STUDENT)
        self.lee = User.objects.create_user(
            email="lee@example.com", password="x", first_name="Lee", last_name="Other",
            role=Role.STUDENT)
        self.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.teacher)

    def client_for(self, user) -> APIClient:
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def notes(self, user, kind=None) -> list[Notification]:
        qs = Notification.objects.filter(recipient=user)
        if kind:
            qs = qs.filter(kind=kind)
        return list(qs.order_by("-created_at"))


class ServiceTests(NotifyTestCase):
    def test_actor_is_never_notified(self):
        sent = notify([self.sam, self.teacher, self.sam.pk], kind=NotificationKind.COURSE_ADDED,
                      title="Hi", actor=self.teacher)
        self.assertEqual(sent, 1)
        self.assertEqual(len(self.notes(self.sam)), 1)
        self.assertEqual(self.notes(self.teacher), [])

    def test_grouped_counts_distinct_actors_while_unread(self):
        def send(actor):
            notify([self.teacher], kind=NotificationKind.WORK_TURNED_IN, actor=actor,
                   title=lambda n: f"{n} turned in", group_key="turned_in:x")
        send(self.sam)
        send(self.kit)
        send(self.sam)  # same student again: still 2
        [n] = self.notes(self.teacher)
        self.assertEqual((n.count, n.title), (2, "2 turned in"))
        self.assertEqual(n.actor, self.sam)

        n.read_at = n.created_at
        n.save()
        send(self.lee)  # once read, a new one starts
        notes = self.notes(self.teacher)
        self.assertEqual([x.title for x in notes], ["1 turned in", "2 turned in"])


class ApiTests(NotifyTestCase):
    def setUp(self):
        super().setUp()
        for i in range(3):
            notify([self.sam], kind=NotificationKind.COURSE_ADDED, title=f"n{i}", actor=self.teacher)
        notify([self.kit], kind=NotificationKind.COURSE_ADDED, title="kit's", actor=self.teacher)

    def test_list_summary_and_read(self):
        sam = self.client_for(self.sam)
        res = sam.get(LIST_URL)
        self.assertEqual(res.status_code, 200)
        self.assertEqual([n["title"] for n in res.data["results"]], ["n2", "n1", "n0"])
        self.assertEqual(res.data["results"][0]["actor_name"], "Ivy Teach")
        self.assertFalse(res.data["results"][0]["read"])
        self.assertEqual(sam.get(SUMMARY_URL).data["unread"], 3)

        first = self.notes(self.sam)[0]
        res = sam.post(read_url(first))
        self.assertTrue(res.data["read"])
        self.assertEqual(sam.get(SUMMARY_URL).data["unread"], 2)
        self.assertEqual(len(sam.get(LIST_URL, {"unread": "1"}).data["results"]), 2)

        self.assertEqual(sam.post(READ_ALL_URL).data["updated"], 2)
        summary = sam.get(SUMMARY_URL).data
        self.assertEqual((summary["unread"], summary["latest_at"]), (0, None))
        # Kit's are untouched.
        self.assertEqual(self.client_for(self.kit).get(SUMMARY_URL).data["unread"], 1)

    def test_cannot_touch_someone_elses(self):
        kits = self.notes(self.kit)[0]
        res = self.client_for(self.sam).post(read_url(kits))
        self.assertEqual(res.status_code, 404)
        kits.refresh_from_db()
        self.assertIsNone(kits.read_at)

    def test_requires_sign_in(self):
        self.assertEqual(APIClient().get(SUMMARY_URL).status_code, 401)


class CourseEventTests(NotifyTestCase):
    def test_added_by_email(self):
        self.client_for(self.teacher).post(
            f"/api/v1/courses/{self.course.pk}/members/", {"email": "sam@example.com"}, format="json")
        [n] = self.notes(self.sam)
        self.assertEqual((n.kind, n.title), (NotificationKind.COURSE_ADDED, "You were added to CCNA 1"))
        self.assertEqual(n.link, f"/courses/{self.course.pk}")
        self.assertEqual(n.body, "Added by Ivy Teach")

    def test_joining_with_code_is_grouped_for_the_instructor(self):
        for student in (self.sam, self.kit, self.lee):
            res = self.client_for(student).post(
                "/api/v1/courses/join/", {"code": self.course.join_code}, format="json")
            self.assertEqual(res.status_code, 201)
        # Joining again changes nothing.
        self.client_for(self.lee).post("/api/v1/courses/join/", {"code": self.course.join_code}, format="json")
        [n] = self.notes(self.teacher)
        self.assertEqual(n.title, "Lee Other and 2 others joined NET101")
        self.assertEqual(n.count, 3)
        self.assertEqual(self.notes(self.sam), [])

    def test_bulk_enrol_and_move(self):
        other = Course.objects.create(name="CCNA 2", code="NET201", instructor=self.teacher)
        Enrollment.objects.create(course=self.course, student=self.sam)
        Enrollment.objects.create(course=other, student=self.kit)
        admin = self.client_for(self.admin)
        admin.post("/api/v1/courses/admin/enrol/", {
            "student_ids": [str(self.sam.pk), str(self.kit.pk)],
            "course_id": str(other.pk), "from_course_id": str(self.course.pk),
        }, format="json")
        [n] = self.notes(self.sam)
        self.assertEqual(n.title, "You were moved to CCNA 2")
        self.assertEqual(n.body, "Moved from CCNA 1 by Ada")
        # Kit was already in CCNA 2: nothing to tell them.
        self.assertEqual(self.notes(self.kit), [])

        admin.post("/api/v1/courses/admin/enrol/", {
            "student_ids": [str(self.lee.pk)], "course_id": str(self.course.pk),
        }, format="json")
        self.assertEqual([n.title for n in self.notes(self.lee)], ["You were added to CCNA 1"])


class AssignmentEventTests(NotifyTestCase):
    def setUp(self):
        super().setUp()
        for s in (self.sam, self.kit):
            Enrollment.objects.create(course=self.course, student=s)
        self.teach = self.client_for(self.teacher)

    def create(self, **extra):
        res = self.teach.post(f"/api/v1/courses/{self.course.pk}/assignments/",
                              {"title": "Lab 1", **extra}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        return Assignment.objects.get(pk=res.data["id"])

    def test_publishing_notifies_students_once(self):
        a = self.create(status="draft")
        self.assertEqual(self.notes(self.sam), [])
        url = f"/api/v1/courses/assignments/{a.pk}/"
        self.teach.patch(url, {"status": "published"}, format="json")
        self.teach.patch(url, {"status": "draft"}, format="json")
        self.teach.patch(url, {"status": "published"}, format="json")
        for s in (self.sam, self.kit):
            [n] = self.notes(s)
            self.assertEqual(n.title, "New assignment: Lab 1")
            self.assertEqual(n.link, f"/courses/{self.course.pk}/assignments/{a.pk}")
        self.assertEqual(self.notes(self.teacher), [])
        self.assertEqual(self.notes(self.lee), [])

    def test_created_published(self):
        self.create(status="published", points=50)
        self.assertEqual(self.notes(self.sam)[0].body, "CCNA 1 · 50 points")

    def test_turn_in_and_return(self):
        a = self.create(status="published")
        base = f"/api/v1/courses/assignments/{a.pk}"
        for s in (self.sam, self.kit):
            c = self.client_for(s)
            c.post(f"{base}/start/")
            c.post(f"{base}/submit/")
        sam = self.client_for(self.sam)
        sam.post(f"{base}/unsubmit/")
        sam.post(f"{base}/submit/")  # turning in again doesn't double-count
        [n] = self.notes(self.teacher)
        self.assertEqual(n.kind, NotificationKind.WORK_TURNED_IN)
        self.assertEqual(n.title, "Sam Student and 1 other turned in Lab 1")

        self.teach.post(f"{base}/submissions/{self.sam.pk}/return/",
                        {"grade": 90, "feedback": "Good"}, format="json")
        returned = self.notes(self.sam, NotificationKind.WORK_RETURNED)
        self.assertEqual([(n.title, n.body) for n in returned],
                         [("Lab 1 was returned", "Grade 90/100 · CCNA 1")])
        self.assertEqual(Submission.objects.get(student=self.sam).status, SubmissionStatus.RETURNED)

    def test_starting_creates_no_notification(self):
        a = self.create(status="published")
        Notification.objects.all().delete()
        self.client_for(self.sam).post(f"/api/v1/courses/assignments/{a.pk}/start/")
        self.assertFalse(Notification.objects.exists())
        self.assertTrue(Lab.objects.filter(owner=self.sam).exists())

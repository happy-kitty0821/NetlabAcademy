"""
apps.courses.tests.test_late_resubmits
--------------------------------------
What happens after the due date and after turning in: assignments that close
instead of taking late work, the limit on resubmissions (and one more for a
single student), and grading work that was never turned in.
"""

from __future__ import annotations

from datetime import timedelta
from importlib import import_module

from django.apps import apps as django_apps
from django.utils import timezone

from apps.courses.models import Assignment, Enrollment, Extension, Submission, SubmissionStatus
from apps.notifications.models import Notification, NotificationKind

from .test_assignments import AssignmentTestCase, lab_url, list_url, url


class Base(AssignmentTestCase):
    def setUp(self):
        super().setUp()
        self.sam = self.client_for(self.student)
        self.teach = self.client_for(self.instructor)

    def due(self, assignment, **delta):
        """Move the due date, e.g. ``hours=-1`` for an hour ago."""
        assignment.due_at = timezone.now() + timedelta(**delta)
        assignment.save()

    def extend(self, assignment, student=None, **delta):
        Extension.objects.update_or_create(
            assignment=assignment, student=student or self.student,
            defaults={"due_at": timezone.now() + timedelta(**delta)})

    def return_(self, assignment, student=None, **body):
        return self.teach.post(
            url(assignment, f"submissions/{(student or self.student).pk}/return"), body, format="json")

    def post(self, assignment, action, client=None):
        return (client or self.sam).post(url(assignment, action))


class SettingsTests(Base):
    def test_defaults_keep_today_s_behaviour(self):
        data = self.teach.get(url(self.make())).data
        self.assertIs(data["accept_late"], True)
        self.assertIsNone(data["max_resubmits"])

    def test_managers_set_them_and_students_see_them(self):
        a = self.make(accept_late=False, max_resubmits=2)
        mine = self.sam.get(url(a)).data
        self.assertEqual((mine["accept_late"], mine["max_resubmits"]), (False, 2))
        res = self.client_for(self.admin).patch(
            url(a), {"accept_late": True, "max_resubmits": None}, format="json")
        self.assertEqual((res.data["accept_late"], res.data["max_resubmits"]), (True, None))
        self.assertEqual(self.sam.patch(url(a), {"max_resubmits": 9}, format="json").status_code, 403)

    def test_limit_range(self):
        for bad in (-1, 101, "many"):
            res = self.teach.post(list_url(self.course), {"title": "X", "max_resubmits": bad}, format="json")
            self.assertEqual(res.status_code, 400, bad)

    def test_duplicate_copies_them(self):
        a = self.make(accept_late=False, max_resubmits=0)
        copy = Assignment.objects.get(pk=self.teach.post(url(a, "duplicate"), {}, format="json").data["id"])
        self.assertEqual((copy.accept_late, copy.max_resubmits), (False, 0))


class ClosedTests(Base):
    def closed(self):
        return self.make(accept_late=False)

    def test_no_start_or_turn_in_after_the_due_date(self):
        a = self.closed()
        lab_id = self.start(a).data["lab_id"]
        self.assertIsNone(self.sam.get(lab_url(lab_id)).data["assignment"]["turn_in_block"])
        self.due(a, hours=-1)
        res = self.post(a, "submit")
        self.assertEqual(res.status_code, 400)
        self.assertIn("late work", str(res.data))
        self.assertEqual(self.sam.get(lab_url(lab_id)).data["assignment"]["turn_in_block"], "closed")
        # The classmate never started: refused, and no empty row is left behind.
        self.assertEqual(self.start(a, self.classmate).status_code, 400)
        self.assertFalse(Submission.objects.filter(student=self.classmate).exists())
        # A student who already has a lab still gets to it.
        self.assertEqual(self.start(a).status_code, 200)

    def test_on_time_work_stays_turned_in(self):
        a = self.closed()
        self.start(a)
        self.assertEqual(self.post(a, "submit").status_code, 200)
        self.due(a, hours=1)  # still open: it can be taken back
        self.assertEqual(self.post(a, "unsubmit").status_code, 200)
        self.post(a, "submit")
        sub = Submission.objects.get()
        Submission.objects.update(submitted_at=sub.submitted_at - timedelta(days=1))
        self.due(a, hours=-1)
        self.assertEqual(self.post(a, "unsubmit").status_code, 400)
        mine = self.sam.get(url(a)).data["my_submission"]
        self.assertEqual((mine["state"], mine["late"]), ("submitted", False))

    def test_an_extension_reopens_it_for_that_student(self):
        a = self.closed()
        self.due(a, hours=-1)
        self.extend(a, days=1)
        self.assertEqual(self.start(a).status_code, 201)
        self.assertFalse(self.post(a, "submit").data["late"])
        self.assertEqual(self.start(a, self.classmate).status_code, 400)

    def test_returned_work_needs_an_extension_to_come_back(self):
        a = self.closed()
        self.start(a)
        self.post(a, "submit")
        self.due(a, hours=-1)
        self.return_(a, grade=10)
        self.assertEqual(self.post(a, "submit").status_code, 400)
        self.extend(a, days=1)
        self.assertEqual(self.post(a, "submit").status_code, 200)

    def test_closed_work_leaves_the_to_do_list(self):
        a = self.closed()
        self.due(a, hours=-1)
        todo = lambda: self.sam.get("/api/v1/courses/dashboard/").data["todo_count"]  # noqa: E731
        self.assertEqual(todo(), 0)
        self.extend(a, days=1)
        self.assertEqual(todo(), 1)
        Extension.objects.all().delete()
        Assignment.objects.update(accept_late=True)
        self.assertEqual(todo(), 1)

    def test_no_due_date_never_closes(self):
        a = self.closed()
        self.start(a)
        self.assertEqual(self.post(a, "submit").status_code, 200)


class ResubmitLimitTests(Base):
    def test_unlimited_by_default(self):
        a = self.make()
        self.start(a)
        for _ in range(4):
            self.assertEqual(self.post(a, "submit").status_code, 200)
            res = self.post(a, "unsubmit")
            self.assertEqual(res.status_code, 200)
        self.assertEqual((res.data["turn_ins"], res.data["turn_ins_left"]), (4, None))

    def test_limit_counts_unsubmits_and_returns(self):
        a = self.make(max_resubmits=2)
        self.assertEqual(self.start(a).data["turn_ins_left"], 3)
        self.assertEqual(self.post(a, "submit").data["turn_ins_left"], 2)
        # Turning in what is already turned in uses nothing.
        self.assertEqual(self.post(a, "submit").data["turn_ins_left"], 2)
        self.post(a, "unsubmit")
        self.assertEqual(self.post(a, "submit").data["turn_ins_left"], 1)
        self.return_(a, grade=50)
        self.assertEqual(self.post(a, "submit").data["turn_ins_left"], 0)
        # The last one can't be taken back: it couldn't be turned in again.
        self.assertEqual(self.post(a, "unsubmit").status_code, 400)
        self.assertEqual(Submission.objects.get().status, SubmissionStatus.SUBMITTED)
        self.return_(a, grade=60)
        res = self.post(a, "submit")
        self.assertEqual(res.status_code, 400)
        self.assertIn("as often as you can", str(res.data))

    def test_no_resubmitting(self):
        a = self.make(max_resubmits=0)
        lab_id = self.start(a).data["lab_id"]
        self.assertEqual(self.post(a, "submit").status_code, 200)
        self.assertEqual(self.post(a, "unsubmit").status_code, 400)
        self.return_(a, grade=50)
        self.assertEqual(self.post(a, "submit").status_code, 400)
        self.assertEqual(self.sam.get(lab_url(lab_id)).data["assignment"]["turn_in_block"], "limit")
        # Deleting the lab doesn't get around it.
        self.assertEqual(self.sam.delete(lab_url(lab_id)).status_code, 204)
        self.assertEqual(self.start(a).status_code, 400)

    def test_instructor_allows_one_more(self):
        a = self.make(max_resubmits=0)
        self.start(a)
        self.post(a, "submit")
        res = self.return_(a, grade=50, allow_resubmit=True)
        self.assertEqual((res.status_code, res.data["turn_ins_left"]), (200, 1))
        # Saying it again doesn't add up while one is left.
        self.assertEqual(self.return_(a, grade=50, allow_resubmit=True).data["turn_ins_left"], 1)
        self.assertEqual(self.post(a, "submit").data["turn_ins_left"], 0)
        self.return_(a, grade=70)
        self.assertEqual(self.post(a, "submit").status_code, 400)

    def test_changing_the_limit_later(self):
        a = self.make()
        self.start(a)
        for _ in range(3):
            self.post(a, "submit")
            self.return_(a, grade=1)
        Assignment.objects.update(max_resubmits=1)
        self.assertEqual(self.sam.get(url(a)).data["my_submission"]["turn_ins_left"], 0)
        self.assertEqual(self.post(a, "submit").status_code, 400)
        # One more means one, even though they're over the new limit.
        self.assertEqual(self.return_(a, grade=1, allow_resubmit=True).data["turn_ins_left"], 1)
        Assignment.objects.update(max_resubmits=None)
        self.assertEqual(self.post(a, "submit").status_code, 200)

    def test_migration_counts_work_already_turned_in(self):
        a = self.make()
        self.start(a)
        self.post(a, "submit")
        self.start(a, self.classmate)
        Submission.objects.update(turn_ins=0)
        import_module("apps.courses.migrations.0005_late_work_resubmits").count_turned_in(django_apps, None)
        self.assertEqual(Submission.objects.get(student=self.student).turn_ins, 1)
        self.assertEqual(Submission.objects.get(student=self.classmate).turn_ins, 0)


class GradeMissingTests(Base):
    def gradebook(self):
        data = self.teach.get(f"/api/v1/courses/{self.course.pk}/gradebook/").data
        return {r["student"]["email"]: r for r in data["students"]}

    def test_zero_for_a_student_who_never_started(self):
        a = self.make()
        self.assertEqual(self.return_(a, grade=0).status_code, 400)  # no due date: not missing
        self.due(a, hours=1)
        self.assertEqual(self.return_(a, grade=0).status_code, 400)  # not due yet
        self.due(a, hours=-1)
        self.assertEqual(self.return_(a).status_code, 400)  # a grade is needed
        self.assertFalse(Submission.objects.exists())
        self.assertIsNone(self.gradebook()["stu@example.com"]["percent"])

        res = self.return_(a, grade=0, feedback="Nothing turned in.")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual((res.data["state"], res.data["grade"], res.data["lab_id"]), ("missing", 0, None))
        self.assertEqual(self.gradebook()["stu@example.com"]["percent"], 0.0)
        mine = self.sam.get(url(a)).data["my_submission"]
        self.assertEqual((mine["grade"], mine["feedback"]), (0, "Nothing turned in."))
        note = Notification.objects.get(recipient=self.student, kind=NotificationKind.WORK_RETURNED)
        self.assertIn("graded as missing", note.title)
        # They aren't counted as having started or turned in.
        self.assertEqual(self.teach.get(url(a)).data["counts"],
                         {"students": 2, "started": 0, "turned_in": 0, "returned": 0})
        # With more time they start afresh.
        self.extend(a, days=1)
        self.assertEqual(self.sam.get(url(a)).data["my_submission"]["state"], "not_started")

    def test_late_work_replaces_the_zero(self):
        a = self.make(max_resubmits=0)
        self.due(a, hours=-1)
        self.return_(a, grade=0)
        self.assertEqual(self.start(a).status_code, 201)
        res = self.post(a, "submit")
        self.assertEqual((res.status_code, res.data["late"]), (200, True))
        self.assertEqual(self.return_(a, grade=70).data["state"], "returned")
        self.assertEqual(self.gradebook()["stu@example.com"]["percent"], 70.0)

    def test_zero_for_all_missing_work(self):
        a = self.make()
        extended = self.outsider
        Enrollment.objects.create(course=self.course, student=extended)
        self.extend(a, extended, days=1)
        self.start(a)  # Sam started but won't turn it in
        self.due(a, hours=-1)
        res = self.teach.post(url(a, "grade-missing"))
        self.assertEqual((res.status_code, res.data), (200, {"graded": 2}))
        grades = {s.student_id: s.grade for s in Submission.objects.all()}
        self.assertEqual(grades, {self.student.pk: 0, self.classmate.pk: 0})
        self.assertIsNotNone(Submission.objects.get(student=self.student).lab_id)
        self.assertEqual(self.teach.post(url(a, "grade-missing")).data, {"graded": 0})

    def test_bulk_leaves_turned_in_and_graded_work_alone(self):
        a = self.make()
        self.start(a)
        self.post(a, "submit")
        self.due(a, hours=-1)
        self.return_(a, self.classmate, grade=5)
        self.assertEqual(self.teach.post(url(a, "grade-missing")).data, {"graded": 0})
        self.assertEqual(Submission.objects.get(student=self.classmate).grade, 5)
        self.assertIsNone(Submission.objects.get(student=self.student).grade)

    def test_only_managers_and_members(self):
        a = self.make()
        self.due(a, hours=-1)
        self.assertEqual(self.post(a, "grade-missing").status_code, 403)
        self.assertEqual(self.client_for(self.other_instructor).post(url(a, "grade-missing")).status_code, 404)
        self.assertEqual(self.return_(a, self.outsider, grade=0).status_code, 404)
        self.assertEqual(self.client_for(self.admin).post(url(a, "grade-missing")).status_code, 200)

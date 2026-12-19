"""
The exam's locks: leaving the page, copying and pasting are warnings, and the
last one hands the attempt in.
"""

from __future__ import annotations

from django.utils import timezone

from apps.courses.tests.test_checks import STARTER, finished
from apps.exams.models import Exam, ExamAttempt

from .base import ExamTestCase, single
from .test_labs import LabQuestionCase


class LockTests(ExamTestCase):
    def left(self, attempt, what="left", expect=200, user=None):
        return self.call(user or self.sam, "post", f"attempts/{attempt['id']}/left/", {"what": what}, expect)

    def test_without_locks_leaving_is_only_counted(self):
        attempt = self.start(self.exam())
        for what in ("left", "copy", "paste"):
            self.left(attempt, what, expect=204)
        row = ExamAttempt.objects.get()
        self.assertEqual((row.times_left, row.warnings, row.status), (1, 0, "in_progress"))

    def test_the_last_warning_hands_in_what_was_saved(self):
        exam = self.exam([single()], lock_copy=True, lock_tabs=True, lock_limit=3)
        attempt = self.start(exam)
        self.assertEqual({k: attempt["exam"][k] for k in ("lock_copy", "lock_tabs", "lock_limit")},
                         {"lock_copy": True, "lock_tabs": True, "lock_limit": 3})
        self.choose(attempt, attempt["items"][0], "OSPF")
        self.assertEqual(self.left(attempt), {"warnings": 1, "limit": 3, "submitted": False})
        self.assertEqual(self.left(attempt, "copy")["warnings"], 2)
        # Coming back doesn't start the count again.
        self.assertEqual(self.call(self.sam, "get", f"attempts/{attempt['id']}/")["warnings"], 2)
        self.assertEqual(self.left(attempt, "paste"), {"warnings": 3, "limit": 3, "submitted": True})

        self.choose(attempt, attempt["items"][0], "RIP", expect=400)
        done = self.call(self.sam, "get", f"attempts/{attempt['id']}/")
        self.assertEqual((done["status"], done["locked_out"], done["timed_out"], done["percent"]),
                         ("submitted", True, False, 100))
        self.assertEqual(done["warning_log"], [])           # for instructors
        # A report still on its way changes nothing.
        self.assertEqual(self.left(attempt), {"warnings": 3, "limit": 3, "submitted": True})
        self.assertEqual(ExamAttempt.objects.get().times_left, 1)

        seen = self.call(self.teacher, "get", f"attempts/{attempt['id']}/")
        self.assertEqual([w["what"] for w in seen["warning_log"]], ["left", "copy", "paste"])
        row = next(s for s in self.call(self.teacher, "get", f"{exam.pk}/results/")["students"] if s["attempts"])
        self.assertEqual((row["attempts"][0]["warnings"], row["attempts"][0]["locked_out"]), (3, True))

    def test_each_lock_counts_only_its_own(self):
        for lock, counted, ignored in (("lock_copy", "paste", "left"), ("lock_tabs", "left", "copy")):
            with self.subTest(lock):
                exam = self.exam(**{lock: True}, lock_limit=1)
                attempt = self.start(exam)
                self.assertEqual(self.left(attempt, ignored), {"warnings": 0, "limit": 1, "submitted": False})
                self.assertTrue(self.left(attempt, counted)["submitted"])

    def test_without_a_limit_it_only_warns(self):
        attempt = self.start(self.exam(lock_tabs=True))
        for n in range(1, 120):
            answer = self.left(attempt)
        self.assertEqual(answer, {"warnings": 119, "limit": None, "submitted": False})
        self.assertEqual(len(ExamAttempt.objects.get().warning_log), 100)

    def test_a_report_sent_again_counts_once(self):
        attempt = self.start(self.exam(lock_tabs=True, lock_limit=2))
        path = f"attempts/{attempt['id']}/left/"
        for _ in range(3):
            answer = self.call(self.sam, "post", path, {"what": "left", "key": "a"})
        self.assertEqual(answer, {"warnings": 1, "limit": 2, "submitted": False})
        self.assertTrue(self.call(self.sam, "post", path, {"what": "left", "key": "b"})["submitted"])

    def test_only_the_student_is_warned(self):
        attempt = self.start(self.exam(lock_tabs=True, lock_limit=1))
        self.left(attempt, user=self.kit, expect=204)
        self.left(attempt, user=self.teacher, expect=204)
        self.left(attempt, "screenshot", expect=400)
        self.assertEqual(ExamAttempt.objects.get().status, "in_progress")

    def test_after_the_deadline_it_is_time_that_ran_out(self):
        attempt = self.start(self.exam(time_limit=10, lock_tabs=True, lock_limit=1))
        self.run_out(attempt)
        self.assertFalse(self.left(attempt)["submitted"])
        done = self.call(self.sam, "get", f"attempts/{attempt['id']}/")
        self.assertEqual((done["timed_out"], done["locked_out"]), (True, False))

    def test_settings(self):
        exam = self.exam(lock_limit=3)
        self.assertIsNone(exam.lock_limit)                  # nothing to count
        self.call(self.teacher, "patch", f"{exam.pk}/", {"lock_tabs": True, "lock_limit": 0}, 400)
        self.call(self.teacher, "patch", f"{exam.pk}/", {"lock_tabs": True, "lock_limit": 2})
        copy = self.call(self.teacher, "post", f"{exam.pk}/duplicate/", {}, 201)
        self.assertEqual((copy["lock_copy"], copy["lock_tabs"], copy["lock_limit"]), (False, True, 2))

        # They can change while students take it: warnings given stay, and a
        # lower limit waits for the next one.
        attempt = self.start(exam)
        self.left(attempt)
        self.call(self.teacher, "patch", f"{exam.pk}/", {"lock_limit": 1})
        self.assertEqual(ExamAttempt.objects.get().status, "in_progress")
        self.assertTrue(self.left(attempt)["submitted"])
        off = self.call(self.teacher, "patch", f"{exam.pk}/", {"lock_tabs": False})
        self.assertIsNone(off["lock_limit"])
        self.assertIsNone(Exam.objects.get(pk=exam.pk).lock_limit)

    def test_one_way_exams_keep_the_question_they_are_at(self):
        exam = self.exam(one_way=True, shuffle_questions=False, lock_tabs=True, lock_limit=2)
        attempt = self.start(exam)
        self.choose(attempt, attempt["items"][0], "OSPF")
        self.left(attempt)
        self.assertEqual(self.call(self.sam, "get", f"attempts/{attempt['id']}/")["position"], 1)
        self.left(attempt)
        row = ExamAttempt.objects.get()
        self.assertEqual((row.locked_out, row.earned, row.possible), (True, 1, 2))


class LabLockTests(LabQuestionCase):
    def test_a_lab_is_graded_as_it_was_saved(self):
        exam = self.exam([self.lab_question()], lock_tabs=True, lock_limit=1, points={0: 4})
        attempt = self.start(exam)
        lab = self.open(attempt)
        self.assertEqual((lab["lock_tabs"], lab["lock_copy"], lab["lock_limit"], lab["warnings"]), (True, False, 1, 0))
        self.save(attempt, finished(STARTER))
        answer = self.call(self.sam, "post", f"attempts/{attempt['id']}/left/", {"what": "left"})
        self.assertTrue(answer["submitted"])
        self.save(attempt, STARTER, expect=400)
        done = self.call(self.sam, "get", f"attempts/{attempt['id']}/")
        self.assertEqual((done["grading"], done["earned"], done["locked_out"]), (False, 3, True))
        self.assertLess(ExamAttempt.objects.get().submitted_at, timezone.now())

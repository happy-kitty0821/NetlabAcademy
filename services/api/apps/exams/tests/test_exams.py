"""
apps.exams.tests.test_exams
---------------------------
Setting an exam, taking it, its deadline and scoring, what students may see
and when, and the results.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from datetime import timedelta
from types import SimpleNamespace

from django.utils import timezone
from rest_framework.renderers import JSONRenderer
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import AccountStatus
from apps.courses.models import CourseStatus
from apps.exams import engine
from apps.exams.models import Exam, ExamAllowance, ExamAttempt, ExamQuestion, Question
from apps.notifications.models import Notification

from .base import ExamTestCase, multiple, single


def text_of(data) -> str:
    return JSONRenderer().render(data).decode()


class SettingTests(ExamTestCase):
    def test_only_managers_set_exams(self):
        url = f"courses/{self.course.pk}/"
        self.call(self.sam, "post", url, {"title": "x"}, 403)
        self.call(self.other_teacher, "post", url, {"title": "x"}, 404)
        self.call(self.admin, "post", url, {"title": "x"}, 201)
        self.course.status = CourseStatus.ARCHIVED
        self.course.save()
        self.call(self.teacher, "post", url, {"title": "x"}, 400)

    def test_drafts_and_other_courses_are_hidden_from_students(self):
        draft = self.exam(publish=False)
        self.assertEqual(self.call(self.sam, "get", f"courses/{self.course.pk}/"), [])
        self.call(self.sam, "get", f"{draft.pk}/", expect=404)
        self.call(self.sam, "post", f"{draft.pk}/start/", expect=404)
        open_exam = self.exam([single(prompt="Another")])
        self.call(self.outsider, "get", f"{open_exam.pk}/", expect=404)
        self.call(self.outsider, "post", f"{open_exam.pk}/start/", expect=404)
        for path in ("questions/", "results/"):
            self.call(self.sam, "get", f"{open_exam.pk}/{path}", expect=403)

    def test_a_student_taken_off_the_course_loses_the_exam(self):
        exam = self.exam(feedback="each")
        taken = self.take(exam, student=self.kit)
        attempt = self.start(exam)
        item, path = attempt["items"][0], f"attempts/{attempt['id']}/"
        enrollment = self.course.enrollments.get(student=self.sam)
        self.course.enrollments.all().delete()
        self.call(self.kit, "get", f"attempts/{taken['id']}/", expect=404)      # handed in before
        self.call(self.sam, "get", f"{exam.pk}/", expect=404)
        self.call(self.sam, "get", path, expect=404)
        self.choose(attempt, item, item["options"][0]["text"], expect=404)
        self.call(self.sam, "post", f"{path}items/{item['position']}/check/", {}, 404)
        self.call(self.sam, "post", f"{path}submit/", {}, 404)
        self.assertEqual(ExamAttempt.objects.get(pk=attempt["id"]).status, "in_progress")
        self.call(self.teacher, "get", f"attempts/{taken['id']}/")              # kept for the instructor
        enrollment.save(force_insert=True)                                      # back on the course
        self.call(self.sam, "post", f"{path}submit/", {})

    def test_a_suspended_account_is_out_at_once(self):
        exam = self.exam()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.sam)}")
        urls = [f"/api/v1/exams/{exam.pk}/", f"/api/v1/exams/attempts/{self.start(exam)['id']}/"]
        self.assertEqual([client.get(u).status_code for u in urls], [200, 200])
        self.sam.status = AccountStatus.SUSPENDED
        self.sam.save()
        self.assertEqual([client.get(u).status_code for u in urls], [401, 401])

    def test_settings_are_checked(self):
        now = timezone.now()
        url = f"courses/{self.course.pk}/"
        for bad in ({"opens_at": now, "closes_at": now - timedelta(hours=1)},
                    {"feedback": "close"}, {"time_limit": 0}, {"pass_percent": 101},
                    {"points": 0}, {"status": "published"}):
            with self.subTest(bad=bad):
                self.call(self.teacher, "post", url, {"title": "x", **bad}, 400)
        exam = self.exam(publish=False, draw_count=3)
        self.call(self.teacher, "patch", f"{exam.pk}/", {"status": "published"}, 400)  # has two

    def test_publishing_tells_the_students_once(self):
        exam = self.exam()
        self.call(self.teacher, "patch", f"{exam.pk}/", {"status": "draft"})
        self.call(self.teacher, "patch", f"{exam.pk}/", {"status": "published"})
        sent = Notification.objects.filter(kind="exam_published")
        self.assertEqual({n.recipient_id for n in sent}, {self.sam.pk, self.kit.pk})
        self.assertEqual(sent.count(), 2)

    def test_only_usable_questions_can_be_added(self):
        exam = self.exam(publish=False)
        put = lambda q, code: self.call(  # noqa: E731
            self.teacher, "put", f"{exam.pk}/questions/", {"questions": [{"question_id": q["id"]}]}, code)
        put(self.question(**single(prompt="d", status="draft")), 400)
        put(self.question(self.other_teacher, **single(prompt="private")), 400)
        put(self.question(self.other_teacher, **single(prompt="shared", shared=True)), 200)

    def test_exam_keeps_the_version_it_was_set_with(self):
        exam = self.exam([single()])
        q = Question.objects.get()
        self.call(self.teacher, "patch", f"questions/{q.pk}/", {"prompt": "Edited"})
        row = self.call(self.teacher, "get", f"{exam.pk}/questions/")[0]
        self.assertEqual((row["prompt"], row["outdated"]), (single()["prompt"], True))
        # Saving the list again doesn't slip the edit in; asking for it does.
        rows = {"questions": [{"question_id": str(q.pk), "points": 2}]}
        self.assertTrue(self.call(self.teacher, "put", f"{exam.pk}/questions/", rows)[0]["outdated"])
        rows["questions"][0]["latest"] = True
        row = self.call(self.teacher, "put", f"{exam.pk}/questions/", rows)[0]
        self.assertEqual((row["prompt"], row["outdated"], row["points"]), ("Edited", False, 2))

    def test_started_exams_are_fixed(self):
        exam = self.exam()
        self.start(exam)
        self.call(self.teacher, "put", f"{exam.pk}/questions/", {"questions": []}, 400)
        for change in ({"status": "draft"}, {"draw_count": 1}, {"partial_credit": True}):
            self.call(self.teacher, "patch", f"{exam.pk}/", change, 400)
        self.call(self.teacher, "patch", f"{exam.pk}/", {"title": "Renamed", "draw_count": None})

    def test_duplicate(self):
        closes = timezone.now() + timedelta(days=1)
        exam = self.exam(closes_at=closes, feedback="close", time_limit=30)
        self.take(exam)
        copy = self.call(self.teacher, "post", f"{exam.pk}/duplicate/", {}, 201)
        self.assertEqual((copy["status"], copy["closes_at"], copy["time_limit"], copy["bank_count"]),
                         ("draft", None, 30, 2))
        self.assertEqual(copy["counts"]["submitted"], 0)
        self.assertEqual(Exam.objects.get(pk=exam.pk).attempts.count(), 1)

    def test_delete_with_attempts(self):
        exam = self.exam()
        self.take(exam)
        self.call(self.sam, "delete", f"{exam.pk}/", expect=403)
        self.call(self.teacher, "delete", f"{exam.pk}/", expect=204)
        self.assertFalse(ExamAttempt.objects.exists())
        self.assertEqual(Question.objects.count(), 2)
        self.course.delete()


class SecrecyTests(ExamTestCase):
    """Nothing a student can fetch gives the answers away early."""

    def assert_secret(self, data):
        text = text_of(data)
        self.assertNotIn("SECRET", text)                 # every explanation says it
        self.assertNotIn('"correct"', text)

    def test_nothing_leaks_while_the_exam_runs(self):
        exam = self.exam(feedback="submit")
        self.assert_secret(self.call(self.sam, "get", f"{exam.pk}/"))
        attempt = self.start(exam)
        self.assert_secret(attempt)
        item = attempt["items"][0]
        self.assert_secret(self.choose(attempt, item, item["options"][0]["text"]))
        self.call(self.sam, "post", f"attempts/{attempt['id']}/items/1/check/", expect=400)
        self.assertEqual(set(item), {
            "position", "kind", "prompt", "exhibit", "options", "choose", "points", "answer",
            "flagged", "checked", "result", "targets", "many", "fields", "lab", "diagram", "capture", "ai_request"})
        self.assertEqual(attempt["topics"], [])
        self.assertIn("SECRET", text_of(self.submit(attempt)))

    def test_option_ids_do_not_follow_the_authors_order(self):
        for n in range(6):
            self.question(**single(prompt=f"q{n}"))
        sorted_first = [min(v.options, key=lambda o: o["id"])["text"] == "OSPF"
                        for v in (q.current for q in Question.objects.all())]
        self.assertFalse(all(sorted_first))

    def test_score_only(self):
        exam = self.exam(feedback="score")
        result = self.take(exam)
        self.assert_secret(result)
        self.assertEqual((result["percent"], result["items"], result["released"]), (100, [], False))
        self.assertTrue(result["topics"])
        # The instructor sees the whole attempt.
        self.assertEqual(len(self.call(self.teacher, "get", f"attempts/{result['id']}/")["items"]), 2)

    def test_answers_wait_until_nobody_can_still_take_it(self):
        now = timezone.now()
        exam = self.exam(feedback="close", closes_at=now + timedelta(hours=1))
        result = self.take(exam)
        url = f"attempts/{result['id']}/"
        self.assert_secret(result)
        self.assertEqual((result["percent"], result["topics"]), (100, []))

        allowance = ExamAllowance.objects.create(
            exam=exam, student=self.kit, closes_at=now + timedelta(days=1))
        Exam.objects.filter(pk=exam.pk).update(closes_at=now - timedelta(minutes=1))
        self.assert_secret(self.call(self.sam, "get", url))      # Kit still has until tomorrow

        theirs = self.start(exam, self.kit)
        allowance.delete()
        self.assert_secret(self.call(self.sam, "get", url))      # ...and is taking it now

        self.submit(theirs, self.kit)
        self.assertIn("SECRET", text_of(self.call(self.sam, "get", url)))

    def test_attempts_are_private(self):
        exam = self.exam()
        attempt = self.start(exam)
        for user in (self.kit, self.outsider, self.other_teacher):
            self.call(user, "get", f"attempts/{attempt['id']}/", expect=404)
            self.call(user, "patch", f"attempts/{attempt['id']}/items/1/", {"answer": []}, 404)
            self.call(user, "post", f"attempts/{attempt['id']}/submit/", expect=404)
        self.call(self.teacher, "get", f"attempts/{attempt['id']}/", expect=400)   # still running
        self.call(self.teacher, "post", f"attempts/{attempt['id']}/submit/", expect=404)
        self.call(self.teacher, "post", f"{exam.pk}/start/", expect=403)

    def test_signed_out(self):
        exam = self.exam()
        self.assertEqual(APIClient().get(f"/api/v1/exams/{exam.pk}/").status_code, 401)


class TakingTests(ExamTestCase):
    def test_answers_are_saved_and_the_attempt_resumes(self):
        exam = self.exam(shuffle_questions=False)
        attempt = self.start(exam)
        first, second = attempt["items"]
        self.assertEqual((first["choose"], second["choose"]), (1, 2))
        self.choose(attempt, first, "OSPF")
        self.call(self.sam, "patch", f"attempts/{attempt['id']}/items/2/", {"flagged": True})
        again = self.start(exam, expect=200)
        self.assertEqual(again["id"], attempt["id"])
        self.assertEqual([i["options"] for i in again["items"]], [i["options"] for i in attempt["items"]])
        self.assertEqual(len(again["items"][0]["answer"]), 1)
        self.assertTrue(again["items"][1]["flagged"])
        self.choose(attempt, first)                              # clearing an answer
        self.assertEqual(self.submit(attempt)["earned"], 0)

    def test_bad_answers_are_refused(self):
        attempt = self.start(self.exam(shuffle_questions=False))
        first, second = attempt["items"]
        self.choose(attempt, first, "OSPF", "RIP", expect=400)
        self.choose(attempt, second, "10.0.0.1", "192.168.1.1", "8.8.8.8", expect=400)
        url = f"attempts/{attempt['id']}/items/1/"
        self.call(self.sam, "patch", url, {"answer": [second["options"][0]["id"]]}, 400)
        self.call(self.sam, "patch", url, {"answer": "x"}, 400)
        self.call(self.sam, "patch", f"attempts/{attempt['id']}/items/9/", {"answer": []}, 404)

    def test_submitting_twice_keeps_the_first(self):
        exam = self.exam()
        attempt = self.start(exam)
        self.answer_all(attempt)
        first = self.submit(attempt)
        second = self.submit(attempt)
        self.assertEqual(first["submitted_at"], second["submitted_at"])
        self.choose(attempt, attempt["items"][0], "RIP", expect=400)
        self.assertEqual(Notification.objects.filter(kind="exam_submitted").count(), 1)

    def test_attempt_limit(self):
        exam = self.exam(max_attempts=2)
        self.take(exam, right=False)
        self.take(exam)
        self.start(exam, expect=400)
        mine = self.call(self.sam, "get", f"{exam.pk}/")["mine"]
        self.assertEqual((mine["attempts_left"], mine["can_start"], mine["percent"]), (0, False, 100))
        unlimited = self.exam([single(prompt="u")], max_attempts=None)
        for _ in range(3):
            self.take(unlimited)

    def test_opening_and_closing(self):
        now = timezone.now()
        exam = self.exam(opens_at=now + timedelta(hours=1), closes_at=now + timedelta(hours=2))
        self.assertEqual(self.call(self.sam, "get", f"{exam.pk}/")["mine"]["state"], "upcoming")
        self.start(exam, expect=400)
        Exam.objects.filter(pk=exam.pk).update(opens_at=None, closes_at=now - timedelta(minutes=1))
        self.assertEqual(self.call(self.sam, "get", f"{exam.pk}/")["mine"]["state"], "closed")
        self.start(exam, expect=400)

    def test_archived_course(self):
        exam = self.exam()
        self.course.status = CourseStatus.ARCHIVED
        self.course.save()
        self.start(exam, expect=400)

    def test_study_mode_checks_one_answer_at_a_time(self):
        exam = self.exam(feedback="each", shuffle_questions=False)
        attempt = self.start(exam)
        url = f"attempts/{attempt['id']}/items/1/check/"
        self.call(self.sam, "post", url, expect=400)             # nothing chosen yet
        self.choose(attempt, attempt["items"][0], "RIP")
        checked = self.call(self.sam, "post", url)
        self.assertEqual(checked["result"]["credit"], 0)
        self.assertIn("SECRET", checked["result"]["explanation"])
        self.choose(attempt, attempt["items"][0], "OSPF", expect=400)   # fixed once checked
        again = self.call(self.sam, "get", f"attempts/{attempt['id']}/")
        self.assertIsNotNone(again["items"][0]["result"])
        self.assertIsNone(again["items"][1]["result"])

    def test_leaving_and_reopening_are_counted(self):
        attempt = self.start(self.exam())
        self.call(self.sam, "post", f"attempts/{attempt['id']}/left/", expect=204)
        self.call(self.kit, "post", f"attempts/{attempt['id']}/left/", expect=204)   # not theirs
        self.call(self.sam, "get", f"attempts/{attempt['id']}/")
        row = ExamAttempt.objects.get()
        self.assertEqual((row.times_left, row.times_opened), (1, 2))


class DeadlineTests(ExamTestCase):
    def test_deadline_is_the_earlier_of_limit_and_closing(self):
        now = timezone.now()
        attempt = self.start(self.exam(time_limit=30, closes_at=now + timedelta(minutes=10)))
        self.assertTrue(590 <= attempt["seconds_left"] <= 600)
        attempt = self.start(self.exam([single(prompt="b")], time_limit=30))
        self.assertTrue(1790 <= attempt["seconds_left"] <= 1800)
        self.assertIsNone(self.start(self.exam([single(prompt="c")]))["seconds_left"])

    def test_time_running_out_keeps_what_was_saved(self):
        exam = self.exam([single(), single(prompt="second")], time_limit=10, shuffle_questions=False)
        attempt = self.start(exam)
        self.choose(attempt, attempt["items"][0], "OSPF")
        self.run_out(attempt)
        self.choose(attempt, attempt["items"][1], "OSPF", expect=400)
        result = self.call(self.sam, "get", f"attempts/{attempt['id']}/")
        self.assertEqual((result["status"], result["timed_out"], result["percent"]),
                         ("submitted", True, 50))
        self.assertEqual(ExamAttempt.objects.get().submitted_at, ExamAttempt.objects.get().deadline)

    def test_answers_a_moment_late_still_count(self):
        attempt = self.start(self.exam([single()], time_limit=10))
        self.run_out(attempt, seconds=2)
        self.choose(attempt, attempt["items"][0], "OSPF")
        result = self.submit(attempt)
        self.assertEqual((result["percent"], result["timed_out"]), (100, True))

    def test_results_close_overdue_attempts(self):
        exam = self.exam(time_limit=10)
        self.run_out(self.start(exam))
        row = next(r for r in self.call(self.teacher, "get", f"{exam.pk}/results/")["students"]
                   if r["student"]["email"] == self.sam.email)
        self.assertEqual((row["state"], row["percent"]), ("submitted", 0))

    def test_an_overdue_attempt_does_not_block_the_next(self):
        exam = self.exam(time_limit=10, max_attempts=2)
        first = self.start(exam)
        self.run_out(first)
        self.assertNotEqual(self.start(exam)["id"], first["id"])

    def test_allowance(self):
        exam = self.exam(time_limit=10)
        attempt = self.start(exam)
        url = f"{exam.pk}/allowances/{self.sam.pk}/"
        self.call(self.sam, "put", url, {"extra_minutes": 60}, 403)
        self.call(self.teacher, "put", url, {}, 400)
        self.call(self.teacher, "put", f"{exam.pk}/allowances/{self.outsider.pk}/", {"extra_minutes": 5}, 404)
        self.call(self.teacher, "put", url, {"extra_minutes": 10, "extra_attempts": 1})
        left = self.call(self.sam, "get", f"attempts/{attempt['id']}/")["seconds_left"]
        self.assertTrue(1190 <= left <= 1200)                    # the running attempt too
        self.submit(attempt)
        self.start(exam)                                         # the extra attempt
        self.assertEqual(self.call(self.kit, "get", f"{exam.pk}/")["mine"]["time_limit"], 10)
        self.assertEqual(Notification.objects.get(kind="exam_allowance").recipient, self.sam)
        self.call(self.teacher, "delete", url, expect=204)

    def test_later_closing_for_one_student(self):
        now = timezone.now()
        exam = self.exam(closes_at=now - timedelta(minutes=1))
        self.call(self.teacher, "put", f"{exam.pk}/allowances/{self.sam.pk}/",
                  {"closes_at": (now + timedelta(hours=1)).isoformat()})
        self.start(exam, self.kit, expect=400)
        self.start(exam)

    def test_changing_the_limit_never_takes_time_away(self):
        exam = self.exam(time_limit=30)
        attempt = self.start(exam)
        seconds = lambda: self.call(self.sam, "get", f"attempts/{attempt['id']}/")["seconds_left"]  # noqa: E731
        self.call(self.teacher, "patch", f"{exam.pk}/", {"time_limit": 5})
        self.assertGreater(seconds(), 1700)
        self.call(self.teacher, "patch", f"{exam.pk}/", {"time_limit": 60})
        self.assertGreater(seconds(), 3500)
        self.call(self.teacher, "patch", f"{exam.pk}/", {"time_limit": None})
        self.assertIsNone(seconds())


class ScoringTests(ExamTestCase):
    def test_points_weigh_the_score(self):
        exam = self.exam([single(), single(prompt="heavy")], points={1: 3}, shuffle_questions=False,
                         pass_percent=75)
        attempt = self.start(exam)
        self.choose(attempt, attempt["items"][1], "OSPF")
        result = self.submit(attempt)
        self.assertEqual((result["earned"], result["possible"], result["percent"], result["passed"]),
                         (3, 4, 75, True))

    def test_credit(self):
        version = SimpleNamespace(kind="multiple", answer=["a", "b", "c"])
        cases = [("abc", 1, 1), ("ab", 0, 2 / 3), ("abx", 0, 1 / 3), ("ax", 0, 0), ("xy", 0, 0), ("", 0, 0)]
        for answer, strict, partial in cases:
            with self.subTest(answer=answer):
                self.assertEqual(engine.credit_for(version, list(answer), False), strict)
                self.assertAlmostEqual(engine.credit_for(version, list(answer), True), partial)
        one = SimpleNamespace(kind="single", answer=["a"])
        self.assertEqual(engine.credit_for(one, ["b"], True), 0)

    def test_partial_credit_end_to_end(self):
        exam = self.exam([multiple()], partial_credit=True)
        attempt = self.start(exam)
        self.choose(attempt, attempt["items"][0], "10.0.0.1")
        self.assertEqual(self.submit(attempt)["percent"], 50)

    def test_best_or_latest(self):
        exam = self.exam(max_attempts=None, points={})
        self.take(exam)
        self.take(exam, right=False)
        mine = lambda: self.call(self.sam, "get", f"{exam.pk}/")["mine"]  # noqa: E731
        self.assertEqual((mine()["percent"], mine()["grade"]), (100, 100))
        self.call(self.teacher, "patch", f"{exam.pk}/", {"score_policy": "latest"})
        self.assertEqual(mine()["percent"], 0)

    def test_excluding_a_question_scores_everyone_again(self):
        exam = self.exam([single(), single(prompt="broken")], shuffle_questions=False)
        attempt = self.start(exam)
        self.choose(attempt, attempt["items"][0], "OSPF")
        self.assertEqual(self.submit(attempt)["percent"], 50)
        broken = ExamQuestion.objects.get(exam=exam, version__prompt="broken")
        url = f"{exam.pk}/questions/{broken.pk}/exclude/"
        self.call(self.sam, "post", url, {"excluded": True}, 403)
        self.assertEqual(self.call(self.teacher, "post", url, {"excluded": True})["rescored"], 1)
        result = self.call(self.sam, "get", f"attempts/{attempt['id']}/")
        self.assertEqual((result["percent"], result["items"][1]["result"]["excluded"]), (100, True))
        other = ExamQuestion.objects.exclude(pk=broken.pk).get(exam=exam)
        self.call(self.teacher, "post", f"{exam.pk}/questions/{other.pk}/exclude/", {"excluded": True}, 400)
        self.call(self.teacher, "post", url, {"excluded": False})
        self.assertEqual(self.call(self.sam, "get", f"attempts/{attempt['id']}/")["percent"], 50)


class DrawTests(ExamTestCase):
    def fake(self, topics: str):
        return [SimpleNamespace(pk=n, question=SimpleNamespace(track="", domain="", topic=t))
                for n, t in enumerate(topics)]

    def test_draw_keeps_the_mix_of_topics(self):
        pool = self.fake("a" * 10 + "b" * 6 + "c" * 4)
        for seed in range(30):
            picked = engine.draw(pool, 10, random.Random(seed))
            self.assertEqual(Counter(q.question.topic for q in picked), {"a": 5, "b": 3, "c": 2})
            self.assertEqual([q.pk for q in picked], sorted(q.pk for q in picked))

    def test_draw_always_gives_the_number_asked_for(self):
        for topics in ("abcdefg", "aaab", "aabbccd"):
            pool = self.fake(topics)
            for count in range(1, len(pool) + 1):
                self.assertEqual(len(engine.draw(pool, count, random.Random(count))), count)

    def test_each_student_gets_their_own_draw_and_order(self):
        exam = self.exam([single(prompt=f"q{n}") for n in range(12)], draw_count=6)
        mine, theirs = self.start(exam), self.start(exam, self.kit)
        self.assertEqual((len(mine["items"]), len(theirs["items"])), (6, 6))
        show = lambda a: [(i["prompt"], [o["id"] for o in i["options"]]) for i in a["items"]]  # noqa: E731
        self.assertNotEqual(show(mine), show(theirs))
        self.assertEqual(self.call(self.sam, "get", f"{exam.pk}/")["question_count"], 6)

    def test_the_seed_reproduces_an_attempt(self):
        exam = self.exam([single(prompt=f"q{n}") for n in range(8)], draw_count=5)
        self.start(exam)
        attempt = ExamAttempt.objects.get()
        again = engine._build_items(exam, attempt)
        self.assertEqual([(i.exam_question_id, i.option_order) for i in again],
                         [(i.exam_question_id, i.option_order) for i in attempt.items.all()])

    def test_options_stay_in_order_when_asked(self):
        texts = ["OSPF", "RIP", "EIGRP", "BGP"]
        exam = self.exam([single(shuffle=False)])
        fixed_exam = self.exam([single(prompt="also fixed")], shuffle_options=False)
        for e in (exam, fixed_exam):
            for student in (self.sam, self.kit):
                item = self.start(e, student)["items"][0]
                self.assertEqual([o["text"] for o in item["options"]], texts)


class ReportTests(ExamTestCase):
    def test_results(self):
        exam = self.exam([single(topic="OSPF"), multiple(topic="Addressing")], pass_percent=60,
                         shuffle_questions=False, max_attempts=None)
        self.take(exam)
        attempt = self.start(exam, self.kit)
        self.choose(attempt, attempt["items"][0], "RIP", student=self.kit)
        self.submit(attempt, self.kit)
        data = self.call(self.teacher, "get", f"{exam.pk}/results/")
        s = data["summary"]
        self.assertEqual((s["submitted"], s["average"], s["highest"], s["lowest"], s["passed"]),
                         (2, 50, 100, 0, 1))
        self.assertEqual((s["buckets"][0], s["buckets"][9], sum(s["buckets"])), (1, 1, 2))
        ospf, addressing = data["questions"]
        picks = {o["text"]: ospf["picks"][o["id"]] for o in ospf["options"]}
        self.assertEqual(picks, {"OSPF": 1, "RIP": 1, "EIGRP": 0, "BGP": 0})
        self.assertEqual((ospf["percent"], addressing["skipped"], addressing["right"]), (50, 1, 1))
        self.assertEqual({t["topic"]: t["percent"] for t in data["topics"]},
                         {"OSPF": 50, "Addressing": 50})
        json.loads(text_of(data))

    def test_students_who_left_are_not_counted(self):
        exam = self.exam()
        self.take(exam)
        self.course.enrollments.filter(student=self.sam).delete()
        data = self.call(self.teacher, "get", f"{exam.pk}/results/")
        self.assertEqual((data["summary"]["students"], data["summary"]["submitted"]), (1, 0))

    def book(self):
        client = APIClient()
        client.force_authenticate(self.teacher)
        return client.get(f"/api/v1/courses/{self.course.pk}/gradebook/").data

    def test_gradebook(self):
        exam = self.exam([single(), single(prompt="b"), single(prompt="c")], points={},
                         shuffle_questions=False)
        Exam.objects.filter(pk=exam.pk).update(points=50)
        self.exam([single(prompt="p")], graded=False)            # practice stays out
        attempt = self.start(exam)
        for item in attempt["items"][:2]:
            self.choose(attempt, item, "OSPF")
        self.submit(attempt)
        Exam.objects.filter(pk=exam.pk).update(closes_at=timezone.now() - timedelta(days=1))
        book = self.book()
        self.assertEqual([(c["type"], c["id"], c["average"], c["missing"]) for c in book["assignments"]],
                         [("exam", str(exam.pk), 33.3, 1)])
        rows = {r["student"]["email"]: r for r in book["students"]}
        sam, kit = rows[self.sam.email], rows[self.kit.email]
        self.assertEqual((sam["earned"], sam["possible"], sam["percent"], sam["missing"]),
                         (33.3, 50, 66.6, 0))
        self.assertEqual((kit["cells"][str(exam.pk)]["state"], kit["percent"], kit["missing"]),
                         ("missing", None, 1))

    def test_dashboard(self):
        now = timezone.now()
        running = self.exam([single(prompt="1")], title="Running")
        self.start(running)
        self.exam([single(prompt="2")], title="Open", closes_at=now + timedelta(days=1))
        self.exam([single(prompt="3")], title="Later", opens_at=now + timedelta(days=1))
        self.take(self.exam([single(prompt="4")], title="Done", max_attempts=None))
        self.exam([single(prompt="5")], title="Draft", publish=False)
        client = APIClient()
        client.force_authenticate(self.sam)
        rows = client.get("/api/v1/courses/dashboard/").data["exams"]
        self.assertEqual([(r["title"], r["state"]) for r in rows],
                         [("Running", "in_progress"), ("Open", "open"), ("Later", "upcoming")])
        client.force_authenticate(self.teacher)
        self.assertEqual(client.get("/api/v1/courses/dashboard/").data["exams"], [])

"""Lab questions: writing them, working in the lab, saving, grading and who sees what."""

from __future__ import annotations

import json
from unittest import mock

from django.utils import timezone
from rest_framework.test import APIClient

from apps.courses.tests.test_checks import STARTER, finished
from apps.exams import engine, labs
from apps.exams.models import AttemptItem, AttemptLab, Exam, ExamAttempt, Question, QuestionLab
from apps.labs.models import Lab, LabVisibility
from apps.labs.services import simulation_adapter as adapter

from .base import ExamTestCase, single

CHECKS = [
    {"kind": "ping", "device": "pc1", "target": "10.0.0.2", "points": 3, "label": "The PCs reach each other",
     "hint": "PC2 needs an address."},
    {"kind": "config", "device": "sw1", "line": "hostname SECRETNAME", "points": 1},
]
SIMS = "/api/v1/labs/simulations/"


class LabQuestionCase(ExamTestCase):
    def setUp(self):
        self.lab = Lab.objects.create(owner=self.teacher, name="Two PCs", topology=STARTER)

    def lab_question(self, checks=CHECKS, **extra) -> dict:
        return {"kind": "lab", "prompt": "Give PC2 an address.", "status": "published",
                "lab_id": str(self.lab.pk), "checks": checks, "explanation": "Use 10.0.0.2/24.", **extra}

    def lab_path(self, attempt, position=1) -> str:
        return f"attempts/{attempt['id']}/items/{position}/lab/"

    def open(self, attempt, position=1, student=None, expect=200, **body):
        return self.call(student or self.sam, "post", self.lab_path(attempt, position), body, expect)

    def save(self, attempt, canvas, position=1, student=None, expect=200):
        return self.call(student or self.sam, "put", self.lab_path(attempt, position), {"topology": canvas}, expect)


class WritingTests(LabQuestionCase):
    def test_needs_a_lab_and_checks(self):
        for change, field in (({"lab_id": None}, "lab_id"), ({"checks": []}, "checks"),
                              ({"checks": "x"}, "checks")):
            self.assertIn(field, self.call(
                self.teacher, "post", "questions/", {**self.lab_question(), **change}, 400)["error"]["detail"])
        bad = self.call(self.teacher, "post", "questions/", self.lab_question(
            checks=[{"kind": "ping", "device": "nope", "target": "10.0.0.2"}]), 400)
        self.assertIn("device from the starting lab", str(bad))

    def test_lab_must_be_yours_or_shared_and_have_devices(self):
        theirs = Lab.objects.create(owner=self.other_teacher, name="Private", topology=STARTER)
        self.call(self.teacher, "post", "questions/", self.lab_question(lab_id=str(theirs.pk)), 400)
        Lab.objects.filter(pk=theirs.pk).update(visibility=LabVisibility.PUBLIC)
        self.question(**self.lab_question(lab_id=str(theirs.pk)))
        empty = Lab.objects.create(owner=self.teacher, name="Empty", topology={"nodes": [], "edges": []})
        res = self.call(self.teacher, "post", "questions/", self.lab_question(lab_id=str(empty.pk)), 400)
        self.assertIn("no devices", str(res))

    def test_the_question_keeps_its_own_copy_of_the_lab(self):
        q = self.question(**self.lab_question())
        self.assertEqual([d["hostname"] for d in q["lab"]["devices"]], ["PC1", "PC2", "SW1"])
        self.assertEqual([c["points"] for c in q["checks"]], [3, 1])
        Lab.objects.filter(pk=self.lab.pk).update(topology={"nodes": STARTER["nodes"][:1], "edges": []})
        version = Question.objects.get(pk=q["id"]).current
        self.assertEqual(len(version.starting_lab.topology["nodes"]), 3)

        # Other changes keep it; naming the lab again takes it as it is now.
        same = self.call(self.teacher, "patch", f"questions/{q['id']}/", {"prompt": "Fix it."})
        self.assertEqual((same["version"], len(same["lab"]["devices"])), (2, 3))
        self.assertEqual(QuestionLab.objects.count(), 1)
        res = self.call(self.teacher, "patch", f"questions/{q['id']}/", {"lab_id": str(self.lab.pk)}, 400)
        self.assertIn("checks", res["error"]["detail"])        # SW1 is gone, and a check names it
        new = self.call(self.teacher, "patch", f"questions/{q['id']}/", {
            "lab_id": str(self.lab.pk),
            "checks": [{"kind": "ping", "device": "pc1", "target": "10.0.0.2"}]})
        self.assertEqual((new["version"], len(new["lab"]["devices"])), (3, 1))

    def test_saving_it_unchanged_makes_no_version(self):
        q = self.question(**self.lab_question())
        again = self.call(self.teacher, "patch", f"questions/{q['id']}/", {
            "kind": "lab", "prompt": q["prompt"], "lab_id": str(self.lab.pk), "checks": q["checks"],
            "explanation": q["explanation"]})
        self.assertEqual(again["version"], 1)
        self.assertEqual(QuestionLab.objects.count(), 1)

    def test_can_become_another_kind_and_back(self):
        q = self.question(**self.lab_question())
        other = self.call(self.teacher, "patch", f"questions/{q['id']}/", single())
        self.assertEqual((other["kind"], other["lab"], other["checks"]), ("single", None, []))
        self.call(self.teacher, "patch", f"questions/{q['id']}/", {"kind": "lab"}, 400)
        self.call(self.teacher, "patch", f"questions/{q['id']}/", self.lab_question())

    def test_copy_and_delete(self):
        q = self.question(**self.lab_question(), shared=True)
        copy = self.call(self.other_teacher, "post", f"questions/{q['id']}/duplicate/", expect=201)
        self.assertEqual(copy["checks"], q["checks"])
        self.call(self.teacher, "delete", f"questions/{q['id']}/", expect=204)
        self.assertEqual(QuestionLab.objects.count(), 1)
        self.call(self.other_teacher, "post", "questions/bulk/", {"ids": [copy["id"]], "action": "delete"})
        self.assertEqual(QuestionLab.objects.count(), 0)

    def test_devices_and_suggestions(self):
        devices = self.call(self.teacher, "get", f"questions/lab-devices/{self.lab.pk}/")["devices"]
        self.assertEqual([d["id"] for d in devices], ["pc1", "pc2", "sw1"])
        solution = Lab.objects.create(owner=self.teacher, name="Done", topology=finished(STARTER))
        ask = {"lab_id": str(self.lab.pk), "solution_id": str(solution.pk)}
        found = self.call(self.teacher, "post", "questions/suggest-checks/", ask)
        self.assertTrue(any("10.0.0.2" in s["description"] for s in found["suggestions"]))
        q = self.question(**self.lab_question())
        from_question = self.call(self.teacher, "post", "questions/suggest-checks/",
                                  {"question_id": q["id"], "solution_id": str(solution.pk)})
        self.assertEqual(len(from_question["suggestions"]), len(found["suggestions"]))
        self.call(self.teacher, "post", "questions/suggest-checks/", {"solution_id": str(solution.pk)}, 404)
        self.call(self.sam, "post", "questions/suggest-checks/", ask, 403)
        self.call(self.sam, "get", f"questions/lab-devices/{self.lab.pk}/", expect=403)

    def test_checks_are_looked_over_before_saving(self):
        ask = {"lab_id": str(self.lab.pk), "checks": CHECKS}
        cleaned = self.call(self.teacher, "post", "questions/clean-checks/", ask)["checks"]
        self.assertTrue(all(c["id"] for c in cleaned))
        # Saving them afterwards keeps their ids.
        q = self.question(**self.lab_question(checks=cleaned))
        self.assertEqual([c["id"] for c in q["checks"]], [c["id"] for c in cleaned])
        bad = [{"kind": "ping", "device": "pc1", "target": "x y"}]
        for data, words in (({**ask, "checks": bad}, "Check 1"), ({**ask, "checks": CHECKS * 26}, "at most 50")):
            self.assertIn(words, str(self.call(self.teacher, "post", "questions/clean-checks/", data, 400)))
        self.call(self.teacher, "post", "questions/clean-checks/", {"question_id": q["id"], "checks": CHECKS})
        self.call(self.sam, "post", "questions/clean-checks/", ask, 403)


class TakingTests(LabQuestionCase):
    def lab_exam(self, *more, **settings) -> Exam:
        return self.exam([self.lab_question(), *more], shuffle_questions=False, **settings)

    def test_open_save_and_grade(self):
        exam = self.lab_exam(points={0: 4})
        attempt = self.start(exam)
        item = attempt["items"][0]
        self.assertEqual((item["kind"], item["lab"]), ("lab", {"opened": False, "saved_at": None}))
        self.save(attempt, finished(STARTER), expect=400)       # not opened yet
        lab = self.open(attempt)
        self.assertTrue(lab["editable"])
        self.assertEqual(len(lab["topology"]["nodes"]), 3)
        self.save(attempt, finished(STARTER))
        again = self.call(self.sam, "get", self.lab_path(attempt))
        self.assertEqual(again["topology"]["nodes"][1]["data"]["ip"], "10.0.0.2/24")

        done = self.submit(attempt)
        # The ping passes (3 of 4 points), the host name doesn't.
        self.assertEqual((done["earned"], done["possible"], done["percent"], done["grading"]),
                         (3.0, 4, 75.0, False))
        result = done["items"][0]["result"]
        self.assertEqual([(c["passed"], c["earned"]) for c in result["checks"]], [(True, 3), (False, 0)])
        self.assertEqual(result["checks"][0]["hint"], "PC2 needs an address.")
        # Reading it again runs nothing.
        with mock.patch("apps.courses.checks.run_checks", side_effect=AssertionError):
            self.call(self.sam, "get", f"attempts/{attempt['id']}/")

    def test_checks_stay_secret_until_the_answers_are_shown(self):
        exam = self.lab_exam(feedback="score")
        attempt = self.start(exam)
        lab = self.open(attempt)
        for data in (attempt, lab, self.call(self.sam, "get", f"attempts/{attempt['id']}/")):
            text = json.dumps(data, default=str)
            for secret in ("SECRETNAME", "reach each other", "needs an address", "10.0.0.2/24"):
                self.assertNotIn(secret, text)
        done = self.submit(attempt)
        self.assertEqual(done["items"], [])
        self.call(self.sam, "get", self.lab_path(attempt), expect=403)
        self.assertFalse(self.call(self.teacher, "get", self.lab_path(attempt))["editable"])

    def test_never_opened_is_worth_nothing(self):
        with mock.patch("apps.courses.checks.run_checks", side_effect=AssertionError):
            done = self.submit(self.start(self.lab_exam()))
        self.assertEqual((done["earned"], done["grading"]), (0, False))
        self.assertEqual([c["detail"] for c in done["items"][0]["result"]["checks"]], ["Not run."] * 2)

    def test_lab_closes_with_the_attempt(self):
        exam = self.lab_exam(time_limit=30)
        attempt = self.start(exam)
        self.open(attempt)
        self.save(attempt, finished(STARTER))
        self.run_out(attempt)
        self.save(attempt, STARTER, expect=400)
        self.open(attempt, expect=400)
        done = self.call(self.sam, "get", f"attempts/{attempt['id']}/")
        self.assertEqual((done["timed_out"], done["percent"]), (True, 75.0))
        self.assertFalse(self.call(self.sam, "get", self.lab_path(attempt))["editable"])
        self.save(attempt, STARTER, expect=400)

    def test_labs_of_a_closed_attempt_are_graded_by_whoever_reads_it_next(self):
        exam = self.lab_exam(time_limit=30)
        attempt = self.start(exam)
        self.open(attempt)
        self.save(attempt, finished(STARTER))
        self.run_out(attempt)
        engine.close_overdue(ExamAttempt.objects.all())
        row = ExamAttempt.objects.get(pk=attempt["id"])
        self.assertEqual((row.status, row.earned, engine.being_graded(row)), ("submitted", None, True))
        # No time left for it: the results say it's being graded, and have no score to average.
        with mock.patch("apps.exams.exam_views.GRADING_SECONDS", -1):
            results = self.call(self.teacher, "get", f"{exam.pk}/results/")
        sam = next(r for r in results["students"] if r["attempts"])
        self.assertTrue(sam["attempts"][0]["grading"])
        self.assertEqual((sam["percent"], results["summary"]["submitted"]), (None, 0))
        results = self.call(self.teacher, "get", f"{exam.pk}/results/")
        sam = next(r for r in results["students"] if r["attempts"])
        self.assertEqual((sam["attempts"][0]["grading"], sam["percent"]), (False, 75.0))
        self.assertEqual([(p["text"], p["right"]) for p in results["questions"][0]["parts"]],
                         [("The PCs reach each other", 1), (results["questions"][0]["parts"][1]["text"], 0)])

    def test_two_requests_do_not_both_grade(self):
        attempt = self.start(self.lab_exam())
        self.open(attempt)
        AttemptLab.objects.update(grading_since=timezone.now())
        done = self.submit(attempt)
        self.assertEqual((done["grading"], done["percent"]), (True, None))
        # The other request never came back.
        AttemptLab.objects.update(grading_since=timezone.now() - labs.GRADING_LIMIT * 2)
        done = self.call(self.sam, "get", f"attempts/{attempt['id']}/")
        self.assertEqual((done["grading"], done["percent"]), (False, 0.0))

    def test_a_lab_that_cannot_start(self):
        attempt = self.start(self.lab_exam())
        self.open(attempt)
        self.save(attempt, {"nodes": [], "edges": []})
        done = self.submit(attempt)
        self.assertEqual(done["percent"], 0)
        self.assertIn("no devices", done["items"][0]["result"]["lab_error"])
        for bad in ("x", {"nodes": []}, {"nodes": ["x"], "edges": []}):
            self.save(attempt, bad, expect=400)

    def test_coming_back_from_the_lab_is_not_opening_the_exam_again(self):
        attempt = self.start(self.lab_exam())
        self.call(self.sam, "get", f"attempts/{attempt['id']}/?from=lab")
        self.assertEqual(ExamAttempt.objects.get(pk=attempt["id"]).times_opened, 1)

    def test_start_over(self):
        attempt = self.start(self.lab_exam())
        self.open(attempt)
        self.save(attempt, finished(STARTER))
        self.assertIn("ip", self.open(attempt)["topology"]["nodes"][1]["data"])      # opening keeps it
        fresh = self.open(attempt, start_over=True)
        self.assertNotIn("ip", fresh["topology"]["nodes"][1]["data"])
        self.assertIsNone(fresh["saved_at"])

    def test_only_its_student_reaches_it(self):
        exam = self.lab_exam()
        attempt = self.start(exam)
        self.open(attempt, student=self.kit, expect=404)
        self.open(attempt)
        for user, expect in ((self.kit, 404), (self.outsider, 404), (self.teacher, 400)):
            self.call(user, "get", self.lab_path(attempt), expect=expect)
            self.call(user, "put", self.lab_path(attempt), {"topology": STARTER}, 404)

    def test_it_is_not_one_of_the_students_labs(self):
        attempt = self.start(self.lab_exam())
        self.open(attempt)
        self.assertFalse(Lab.objects.filter(owner=self.sam).exists())

    def test_one_way_exam_opens_only_the_current_lab(self):
        second = self.lab_question(prompt="The second lab.")
        exam = self.lab_exam(second, one_way=True)
        attempt = self.start(exam)
        self.open(attempt, 2, expect=400)
        self.open(attempt, 1)
        self.save(attempt, finished(STARTER), 1)
        moved = self.call(self.sam, "post", f"attempts/{attempt['id']}/next/", {"position": 1, "answer": []})
        self.assertEqual(moved["position"], 2)
        self.save(attempt, STARTER, 1, expect=400)
        self.call(self.sam, "get", self.lab_path(attempt, 1), expect=400)
        self.open(attempt, 2)
        done = self.call(self.sam, "post", f"attempts/{attempt['id']}/next/", {"position": 2})
        self.assertEqual((done["status"], done["earned"], done["grading"]), ("submitted", 0.75, False))

    def test_feedback_after_each_question(self):
        attempt = self.start(self.lab_exam(single(), feedback="each"))
        check = f"attempts/{attempt['id']}/items/1/check/"
        self.call(self.sam, "post", check, expect=400)      # not opened
        self.open(attempt)
        self.save(attempt, finished(STARTER))
        result = self.call(self.sam, "post", check)["result"]
        self.assertEqual((result["credit"], len(result["checks"])), (0.75, 2))
        # From here on it's fixed.
        self.save(attempt, STARTER, expect=400)
        self.open(attempt, start_over=True, expect=400)
        self.assertFalse(self.call(self.sam, "get", self.lab_path(attempt))["editable"])
        with mock.patch("apps.courses.checks.run_checks", side_effect=AssertionError):
            self.call(self.sam, "post", check)
            done = self.submit(attempt)
        self.assertEqual(done["earned"], 0.75)

    def test_other_answers_are_refused(self):
        attempt = self.start(self.lab_exam(single()))
        self.call(self.sam, "post", self.lab_path(attempt, 2), expect=404)     # not a lab question
        path = f"attempts/{attempt['id']}/items/1/"
        self.call(self.sam, "patch", path, {"answer": ["x"], "flagged": True})
        item = AttemptItem.objects.get(attempt=attempt["id"], position=1)
        self.assertEqual((item.answer, item.flagged), ([], True))

    def test_excluding_the_lab_gives_a_score_without_it(self):
        exam = self.lab_exam(single())
        attempt = self.start(exam)
        self.open(attempt)
        AttemptLab.objects.update(grading_since=timezone.now())
        self.submit(attempt)
        lab_row = exam.exam_questions.get(version__kind="lab")
        self.call(self.teacher, "post", f"{exam.pk}/questions/{lab_row.pk}/exclude/", {"excluded": True})
        row = ExamAttempt.objects.get(pk=attempt["id"])
        self.assertEqual((row.earned, row.possible), (0, 1))


class RunningConfigTests(LabQuestionCase):
    """Saving a running lab, without the student having to type ``write memory``."""

    def get(self, user, sid, expect=200):
        client = APIClient()
        client.force_authenticate(user=user)
        res = client.get(f"{SIMS}{sid}/running-configs/")
        self.assertEqual(res.status_code, expect, res.data)
        return res.data

    def test_running_configuration_is_saved_and_the_lab_untouched(self):
        from apps.courses.checks import lab_document
        session = adapter.create_session(lab_document(STARTER), owner_id=self.sam.pk)
        self.addCleanup(adapter.delete_session, session.id)
        cli = adapter.get_or_create_cli_session(session, "sw1")
        for line in ("enable", "configure terminal", "hostname SECRETNAME", "end"):
            cli.execute(line)
        kept = self.get(self.sam, session.id)["devices"]
        self.assertIn("hostname SECRETNAME", kept["sw1"]["startup_config"])
        self.assertIsNone(adapter.get_lab_configs(session)["devices"]["sw1"]["startup_config"])
        self.get(self.kit, session.id, 404)

    def test_untouched_devices_stay_unconfigured(self):
        from apps.courses.checks import lab_document
        session = adapter.create_session(lab_document(STARTER), owner_id=self.sam.pk)
        self.addCleanup(adapter.delete_session, session.id)
        self.assertIsNone(self.get(self.sam, session.id)["devices"]["sw1"]["startup_config"])

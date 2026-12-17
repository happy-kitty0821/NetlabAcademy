"""
apps.exams.tests.test_review
----------------------------
Diagrams shown with questions, AI answers to judge, having a question
reviewed, and points changed by hand.
"""

from __future__ import annotations

import json

from apps.accounts.models import AccountStatus, Role, User
from apps.courses.models import CoInstructor
from apps.exams.models import AttemptItem, ExamAttempt, GradeChange, Question, QuestionReview
from apps.notifications.models import Notification

from .base import ExamTestCase, multiple, single


def diagram(**extra):
    return {
        "nodes": [
            {"id": "router-1700", "type": "cisco-2911", "label": "R1", "note": "10.0.0.1/24", "x": 0, "y": 0},
            {"id": "pc-1701", "type": "cisco-pc", "label": "PC1", "x": 200, "y": 120},
        ],
        "links": [{"a": "router-1700", "b": "pc-1701", "port_a": "G0/0", "port_b": "Eth0"}],
        **extra,
    }


def ai(**extra):
    return {
        "kind": "ai_answer", "prompt": "Judge each part of the assistant's answer.", "status": "published",
        "ai_request": "How do I secure remote access to a switch?",
        "options": [
            {"text": "Use SSH version 2.", "verdict": "correct", "note": "SECRET SSH encrypts the session."},
            {"text": "Paste the running-config into the chat so I can check it.", "verdict": "risky",
             "note": "SECRET it holds passwords."},
            {"text": "Telnet encrypts passwords too.", "verdict": "wrong"},
        ],
        "explanation": "SECRET check what an assistant says.", **extra,
    }


class DiagramTests(ExamTestCase):
    def test_only_the_drawing_is_kept(self):
        sent = diagram()
        sent["nodes"][0]["password"] = sent["nodes"][0]["savedConfig"] = "enable secret cisco"
        sent["starting"] = "enable secret cisco"
        question = self.question(**single(diagram=sent))
        kept = question["diagram"]
        self.assertNotIn("secret", json.dumps(kept))
        self.assertEqual(set(kept["nodes"][0]), {"id", "type", "label", "note", "x", "y"})
        self.assertEqual([n["id"] for n in kept["nodes"]], ["n1", "n2"])      # not the lab's ids
        self.assertEqual((kept["links"][0]["a"], kept["links"][0]["b"]), ("n1", "n2"))
        self.assertTrue(kept["ports"])

    def test_bad_diagrams_are_refused(self):
        for bad in (diagram(nodes=[]), diagram(links=[{"a": "router-1700", "b": "gone"}]),
                    diagram(nodes=[diagram()["nodes"][0]] * 2, links=[]),
                    diagram(nodes=[{**diagram()["nodes"][0], "type": "<svg>"}], links=[])):
            self.call(self.teacher, "post", "questions/", single(diagram=bad), 400)

    def test_it_belongs_to_the_version_and_can_be_removed(self):
        question = self.question(**single(diagram=diagram()))
        path = f"questions/{question['id']}/"
        self.assertEqual(self.call(self.teacher, "patch", path, {"diagram": question["diagram"]})["version"], 1)
        self.assertIsNotNone(self.call(self.teacher, "patch", path, {"prompt": "Other?"})["diagram"])
        copy = self.call(self.teacher, "post", f"{path}duplicate/", expect=201)
        self.assertEqual(copy["diagram"], question["diagram"])
        self.assertIsNone(self.call(self.teacher, "patch", path, {"diagram": None})["diagram"])

    def test_the_student_sees_it_with_the_question(self):
        attempt = self.start(self.exam([single(diagram=diagram()), multiple()], shuffle_questions=False))
        self.assertEqual(attempt["items"][0]["diagram"]["nodes"][0]["label"], "R1")
        self.assertIsNone(attempt["items"][1]["diagram"])

    def test_hidden_port_names_are_not_sent(self):
        attempt = self.start(self.exam([single(diagram=diagram(ports=False))]))
        link = attempt["items"][0]["diagram"]["links"][0]
        self.assertEqual((link["port_a"], link["port_b"]), ("", ""))
        bank = self.call(self.teacher, "get", "questions/")["results"][0]
        self.assertEqual(bank["diagram"]["links"][0]["port_a"], "G0/0")       # the author keeps them


class AiAnswerTests(ExamTestCase):
    def verdicts(self, attempt, *verdicts):
        item = attempt["items"][0]
        answer = [f"{o['id']}>{v}" for o, v in zip(item["options"], verdicts) if v]
        return self.call(self.sam, "patch", f"attempts/{attempt['id']}/items/1/", {"answer": answer})

    def test_every_part_needs_a_verdict(self):
        payload = ai()
        payload["options"][2].pop("verdict")
        self.call(self.teacher, "post", "questions/", payload, 400)
        self.call(self.teacher, "post", "questions/", ai(options=ai()["options"][:1]), 400)

    def test_the_author_gets_it_back_as_written(self):
        question = self.question(**ai())
        self.assertEqual(question["ai_request"], "How do I secure remote access to a switch?")
        self.assertEqual([o["verdict"] for o in question["options"]], ["correct", "risky", "wrong"])
        self.assertEqual(question["options"][2]["note"], "")
        path = f"questions/{question['id']}/"
        self.assertEqual(self.call(self.teacher, "patch", path, {"options": question["options"]})["version"], 1)
        changed = self.call(self.teacher, "patch", path, {"ai_request": "Is Telnet safe?"})
        self.assertEqual((changed["version"], changed["ai_request"]), (2, "Is Telnet safe?"))

    def test_taking_it(self):
        exam = self.exam([ai()], points={0: 3}, partial_credit=True, shuffle_options=True)
        attempt = self.start(exam)
        item = attempt["items"][0]
        # The parts of an answer stay in their order, and nothing gives the verdicts away.
        self.assertEqual([o["text"][:4] for o in item["options"]], ["Use ", "Past", "Teln"])
        self.assertEqual([t["id"] for t in item["targets"]], ["correct", "risky", "wrong"])
        self.assertEqual((item["choose"], item["many"]), (3, True))
        self.assertNotIn("SECRET", json.dumps(item))
        self.assertTrue(item["ai_request"])
        self.verdicts(attempt, "correct", "wrong", "wrong")
        done = self.submit(attempt)
        self.assertEqual((done["earned"], done["possible"]), (2, 3))
        result = done["items"][0]["result"]
        self.assertEqual(len(result["right"]), 2)
        self.assertEqual(sorted(result["notes"].values()),
                         ["SECRET SSH encrypts the session.", "SECRET it holds passwords."])
        parts = self.call(self.teacher, "get", f"{exam.pk}/results/")["questions"][0]["parts"]
        self.assertEqual([(p["correct"], p["right"]) for p in parts], [("Correct", 1), ("Risky", 0), ("Wrong", 1)])
        self.assertEqual(parts[1]["mistakes"], [{"text": "Wrong", "count": 1}])

    def test_a_made_up_verdict_is_refused(self):
        attempt = self.start(self.exam([ai()]))
        part = attempt["items"][0]["options"][0]["id"]
        self.call(self.sam, "patch", f"attempts/{attempt['id']}/items/1/", {"answer": [f"{part}>maybe"]}, 400)


class ReviewTests(ExamTestCase):
    def setUp(self):
        self.draft = self.question(**single(status="draft"))
        self.path = f"questions/{self.draft['id']}/"

    def step(self, user, action, expect=200, **data):
        return self.call(user, "post", self.path + "review/", {"action": action, **data}, expect)

    def ask(self, **data):
        return self.step(self.teacher, "request", reviewer="Teach2@example.com", **data)

    def test_asking_and_approving(self):
        self.call(self.other_teacher, "get", self.path, expect=404)
        asked = self.ask(comment="Is option B fair?")
        self.assertEqual((asked["status"], asked["reviewer"]["email"]), ("review", "teach2@example.com"))
        self.assertFalse(asked["can_review"])
        note = Notification.objects.get(recipient=self.other_teacher)
        self.assertEqual((note.kind, note.link), ("question_review", f"/questions?question={self.draft['id']}"))

        seen = self.call(self.other_teacher, "get", self.path)
        self.assertEqual((seen["can_review"], seen["can_edit"]), (True, False))
        self.assertEqual(seen["reviews"][0]["comment"], "Is option B fair?")
        waiting = self.call(self.other_teacher, "get", "questions/?owner=review")
        self.assertEqual(waiting["count"], 1)

        done = self.step(self.other_teacher, "approve", version=1)
        self.assertEqual((done["status"], done["reviewer"]), ("published", None))
        self.assertEqual(Notification.objects.get(recipient=self.teacher).kind, "question_reviewed")
        mine = self.call(self.teacher, "get", self.path)
        self.assertEqual(mine["reviewed_by"]["email"], "teach2@example.com")
        self.assertEqual([r["action"] for r in mine["reviews"]], ["requested", "approved"])
        # A question changed afterwards is no longer the one that was approved.
        self.assertIsNone(self.call(self.teacher, "patch", self.path, {"prompt": "New?"})["reviewed_by"])

    def test_sending_it_back_needs_a_comment(self):
        self.ask()
        self.step(self.other_teacher, "return", 400, version=1, comment="  ")
        self.step(self.other_teacher, "return", version=1, comment="Two answers are right.")
        mine = self.call(self.teacher, "get", self.path)
        self.assertEqual((mine["status"], mine["reviews"][-1]["comment"]), ("draft", "Two answers are right."))
        self.call(self.other_teacher, "get", self.path, expect=404)

    def test_who_may_do_what(self):
        self.step(self.teacher, "request", 400)
        for email in ("teach@example.com", "sam@example.com", "nobody@example.com"):
            self.step(self.teacher, "request", 400, reviewer=email)
        User.objects.filter(pk=self.other_teacher.pk).update(status=AccountStatus.SUSPENDED)
        self.step(self.teacher, "request", 400, reviewer="teach2@example.com")
        User.objects.filter(pk=self.other_teacher.pk).update(status=AccountStatus.ACTIVE)
        self.ask()
        self.step(self.teacher, "approve", 403, version=1)
        self.step(self.sam, "approve", 403, version=1)
        third = User.objects.create_user(email="t3@example.com", password="x", role=Role.INSTRUCTOR)
        self.step(third, "approve", 404, version=1)
        self.step(self.other_teacher, "withdraw", 403)
        self.assertEqual(QuestionReview.objects.count(), 1)      # nothing of that was recorded
        self.step(self.admin, "approve", version=1)
        self.step(self.other_teacher, "approve", 404, version=1)
        self.step(self.admin, "approve", 400, version=1)

    def test_a_changed_question_is_not_approved_unseen(self):
        self.ask()
        kept = self.call(self.teacher, "patch", self.path, {"prompt": "Changed?", "status": "review"})
        self.assertEqual((kept["status"], kept["reviewer"]["email"]), ("review", "teach2@example.com"))
        self.step(self.other_teacher, "approve", 400, version=1)
        self.step(self.other_teacher, "approve", 400)
        self.assertEqual(self.step(self.other_teacher, "approve", version=2)["status"], "published")

    def test_saving_keeps_what_the_reviewer_decided(self):
        from apps.exams.question_serializers import QuestionSerializer
        self.ask()
        read = Question.objects.get(pk=self.draft["id"])        # the author's save has begun
        self.step(self.other_teacher, "approve", version=1)
        saving = QuestionSerializer(read, data={"topic": "OSPF"}, partial=True)
        saving.is_valid(raise_exception=True)
        saving.save()
        read.refresh_from_db()
        self.assertEqual((read.status, read.reviewer, read.topic), ("published", None, "OSPF"))

    def test_taking_it_back_and_publishing_without_a_review(self):
        self.ask()
        self.assertEqual(self.step(self.teacher, "withdraw")["status"], "draft")
        self.step(self.teacher, "withdraw", 400)
        self.ask()
        published = self.call(self.teacher, "patch", self.path, {"status": "published"})
        self.assertEqual((published["status"], published["reviewer"], published["reviewed_by"]),
                         ("published", None, None))
        self.step(self.teacher, "request", 400, reviewer="teach2@example.com")
        self.ask_again_after_bulk()

    def ask_again_after_bulk(self):
        self.call(self.teacher, "post", "questions/bulk/", {"ids": [self.draft["id"]], "action": "draft"})
        self.ask()
        self.call(self.teacher, "post", "questions/bulk/", {"ids": [self.draft["id"]], "action": "archive"})
        self.assertIsNone(Question.objects.get(pk=self.draft["id"]).reviewer)

    def test_the_status_alone_does_not_ask_for_a_review(self):
        self.call(self.teacher, "patch", self.path, {"status": "review"}, 400)
        self.call(self.teacher, "post", "questions/", single(status="review"), 400)

    def test_a_question_in_review_is_not_used_in_exams(self):
        self.ask()
        self.call(self.teacher, "patch", self.path, {"shared": True})
        exam = self.exam(publish=False)
        self.call(self.teacher, "put", f"{exam.pk}/questions/",
                  {"questions": [{"question_id": self.draft["id"], "points": 1}]}, 400)

    def test_others_do_not_see_the_comments(self):
        self.ask(comment="private words")
        self.step(self.other_teacher, "approve", version=1)
        self.call(self.teacher, "patch", self.path, {"shared": True})
        third = User.objects.create_user(email="t3@example.com", password="x", role=Role.INSTRUCTOR)
        seen = self.call(third, "get", self.path)
        self.assertEqual((seen["reviews"], seen["reviewed_by"]["email"]), ([], "teach2@example.com"))

    def test_people_to_ask(self):
        self.assertEqual(self.call(self.teacher, "get", "questions/reviewers/"), [])
        CoInstructor.objects.create(course=self.course, user=self.other_teacher, added_by=self.teacher)
        for who, name in ((self.teacher, "teach2"), (self.other_teacher, "teach")):
            people = self.call(who, "get", "questions/reviewers/")
            self.assertEqual([p["email"] for p in people], [f"{name}@example.com"])
        self.call(self.sam, "get", "questions/reviewers/", expect=403)


class PointsTests(ExamTestCase):
    def setUp(self):
        self.quiz = self.exam([single(), multiple()], points={0: 4, 1: 6}, shuffle_questions=False)
        self.attempt = self.take(self.quiz, right=False)
        self.assertEqual(self.attempt["percent"], 0)

    def change(self, points, reason="The wording was unclear.", position=1, user=None, expect=200):
        return self.call(user or self.teacher, "put",
                         f"attempts/{self.attempt['id']}/items/{position}/points/",
                         {"points": points, "reason": reason}, expect)

    def test_changing_points_and_the_record_of_it(self):
        data = self.change(3)
        self.assertEqual((data["earned"], data["possible"], data["percent"]), (3, 10, 30))
        self.assertTrue(data["can_grade"])
        change = data["changes"][0]
        self.assertEqual((change["position"], change["old_points"], change["new_points"], change["possible"]),
                         (1, 0, 3, 4))
        self.assertEqual((change["old_percent"], change["new_percent"], change["reason"], change["by"]["email"]),
                         (0, 30, "The wording was unclear.", "teach@example.com"))
        self.assertEqual(data["items"][0]["result"]["auto_credit"], 0)

        data = self.change(4, "Looked again.")
        self.assertEqual([c["old_points"] for c in data["changes"]], [0, 3])
        self.assertEqual(data["items"][0]["result"]["auto_credit"], 0)      # still the automatic one
        row = next(r for r in self.call(self.teacher, "get", f"{self.quiz.pk}/results/")["students"]
                   if r["student"]["email"] == "sam@example.com")
        self.assertEqual((row["percent"], row["attempts"][0]["changed"]), (40, True))

    def test_back_to_the_automatic_points(self):
        self.change(3)
        data = self.change(None, "My mistake.")
        self.assertEqual((data["percent"], data["items"][0]["result"]["auto_credit"]), (0, None))
        self.assertIsNone(data["items"][0]["result"]["change"])
        self.assertEqual([c["automatic"] for c in data["changes"]], [False, True])
        self.change(None, "Again.", expect=400)

    def test_what_the_student_sees(self):
        self.change(2, position=2)
        self.change(1)
        note = Notification.objects.get(recipient=self.sam, kind="exam_points")       # one for both
        self.assertIn(self.attempt["id"], note.link)
        seen = self.call(self.sam, "get", f"attempts/{self.attempt['id']}/")
        self.assertEqual((seen["percent"], seen["changes"], seen["can_grade"]), (30, [], False))
        self.assertEqual(seen["items"][0]["result"]["change"]["reason"], "The wording was unclear.")

    def test_hidden_answers_stay_hidden(self):
        exam = self.exam([single(prompt="Hidden?")], feedback="score")
        attempt = self.take(exam, right=False)
        self.call(self.teacher, "put", f"attempts/{attempt['id']}/items/1/points/",
                  {"points": 1, "reason": "SECRET reason"})
        seen = self.call(self.sam, "get", f"attempts/{attempt['id']}/")
        self.assertEqual((seen["percent"], seen["items"]), (100, []))
        self.assertNotIn("SECRET", json.dumps(seen, default=str))

    def test_who_may_and_what_is_refused(self):
        self.change(3, user=self.sam, expect=403)
        self.change(3, user=self.other_teacher, expect=404)
        self.change(3, reason=" ", expect=400)
        for points in (5, -1, 0, "nan", "inf", "x"):
            self.change(points, expect=400)
        self.change(3, position=9, expect=404)
        self.assertEqual(GradeChange.objects.count(), 0)
        CoInstructor.objects.create(course=self.course, user=self.other_teacher, added_by=self.teacher)
        self.change(3, user=self.other_teacher)

    def test_not_while_it_is_taken_or_graded(self):
        running = self.start(self.quiz, self.kit)
        path = f"attempts/{running['id']}/items/1/points/"
        self.call(self.teacher, "put", path, {"points": 1, "reason": "x"}, 400)
        ExamAttempt.objects.filter(pk=self.attempt["id"]).update(percent=None, earned=None)
        AttemptItem.objects.filter(attempt=self.attempt["id"], position=1).update(credit=None)
        self.change(3, expect=400)

    def test_excluding_a_question_keeps_the_changed_points(self):
        data = self.change(4)
        self.change(3, position=2)
        other = self.call(self.teacher, "get", f"{self.quiz.pk}/questions/")[1]["id"]
        path = f"{self.quiz.pk}/questions/{other}/exclude/"
        self.call(self.teacher, "post", path, {"excluded": True})
        self.assertEqual(ExamAttempt.objects.get(pk=data["id"]).percent, 100)
        self.change(1, position=2, expect=400)
        self.call(self.teacher, "post", path, {"excluded": False})
        self.assertEqual(ExamAttempt.objects.get(pk=data["id"]).percent, 70)

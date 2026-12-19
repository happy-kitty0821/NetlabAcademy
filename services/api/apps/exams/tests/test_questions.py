"""
apps.exams.tests.test_questions
-------------------------------
The question bank: who sees and changes questions, what a valid question is,
versions, and the CSV import.
"""

from __future__ import annotations

from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile

from apps.exams.models import Question, QuestionVersion

from .base import ExamTestCase, multiple, single


class QuestionTests(ExamTestCase):
    def test_write_and_read_back(self):
        q = self.question(**single(track="ccna-2.0", domain="3", topic="  OSPF   areas ",
                                   exhibit="\n  Gi0/0  up\n    Gi0/1  down\n"))
        self.assertEqual(q["version"], 1)
        self.assertEqual(q["topic"], "OSPF areas")
        self.assertEqual(q["exhibit"], "  Gi0/0  up\n    Gi0/1  down")  # columns still line up
        self.assertEqual([o["text"] for o in q["options"] if o["correct"]], ["OSPF"])
        self.assertTrue(q["can_edit"])

    def test_students_cannot_reach_the_bank(self):
        q = self.question()
        for method, path in (("get", "questions/"), ("get", f"questions/{q['id']}/"),
                             ("get", "questions/topics/"), ("post", "questions/"),
                             ("post", "questions/bulk/"), ("get", "blueprints/")):
            self.call(self.sam, method, path, expect=403)

    def test_other_instructors_see_only_shared_published_questions(self):
        private = self.question()
        shared = self.question(**single(prompt="Shared?", shared=True))
        self.question(**single(prompt="Shared draft?", shared=True, status="draft"))
        seen = self.call(self.other_teacher, "get", "questions/")["results"]
        self.assertEqual([q["id"] for q in seen], [shared["id"]])
        self.assertFalse(seen[0]["can_edit"])
        self.call(self.other_teacher, "get", f"questions/{private['id']}/", expect=404)
        self.call(self.other_teacher, "patch", f"questions/{shared['id']}/", {"topic": "x"}, 403)
        self.call(self.other_teacher, "delete", f"questions/{shared['id']}/", expect=403)
        self.assertEqual(self.call(self.admin, "get", "questions/")["count"], 3)

    def test_copying_a_shared_question_gives_an_own_draft(self):
        shared = self.question(**single(shared=True))
        copy = self.call(self.other_teacher, "post", f"questions/{shared['id']}/duplicate/", expect=201)
        self.assertEqual((copy["status"], copy["shared"], copy["can_edit"]), ("draft", False, True))
        self.assertEqual(copy["prompt"], shared["prompt"])

    def test_options_must_fit_the_kind(self):
        bad = [
            single(wrong=()),                                                   # one option
            {**single(), "options": [{"text": "A"}, {"text": "B"}]},            # none correct
            {**single(), "options": [{"text": "A", "correct": True}, {"text": "B", "correct": True}]},
            single(wrong=("OSPF",)),                                            # two the same
            multiple(right=("one",)),                                           # needs two
            multiple(wrong=()),                                                 # all correct
            single(wrong=[str(n) for n in range(10)]),                          # eleven
            {**single(), "kind": "true_false"},
            {**single(), "prompt": "  "},
            single(track="ccna-2.0", domain="9"),
            single(track="nope"),
        ]
        for data in bad:
            with self.subTest(data=data):
                self.call(self.teacher, "post", "questions/", data, 400)
        self.assertEqual(Question.objects.count(), 0)

    def test_true_false_always_has_the_same_two_options(self):
        q = self.question(kind="true_false", prompt="TCP is connection-oriented.",
                          options=[{"text": "true", "correct": True}])
        self.assertEqual([(o["text"], o["correct"]) for o in q["options"]],
                         [("True", True), ("False", False)])

    def test_editing_adds_a_version_only_when_the_content_changes(self):
        q = self.question()
        url = f"questions/{q['id']}/"
        self.assertEqual(self.call(self.teacher, "patch", url, {"difficulty": "hard"})["version"], 1)
        same = {k: q[k] for k in ("kind", "prompt", "options", "explanation", "exhibit", "shuffle")}
        self.assertEqual(self.call(self.teacher, "patch", url, same)["version"], 1)
        edited = self.call(self.teacher, "patch", url, {"prompt": "Which is link-state?"})
        self.assertEqual(edited["version"], 2)
        self.assertEqual([o["id"] for o in edited["options"]], [o["id"] for o in q["options"]])
        self.assertEqual(QuestionVersion.objects.get(question=q["id"], number=1).prompt, q["prompt"])

    def test_a_question_in_an_exam_cannot_be_deleted(self):
        self.exam([single()])
        q = Question.objects.get()
        self.call(self.teacher, "delete", f"questions/{q.pk}/", expect=400)
        loose = self.question(**single(prompt="Loose"))
        done = self.call(self.teacher, "post", "questions/bulk/",
                         {"ids": [str(q.pk), loose["id"]], "action": "delete"})
        self.assertEqual((done["updated"], done["skipped"]), (1, 1))
        self.call(self.teacher, "delete", f"questions/{q.pk}/", expect=400)

    def test_delete_removes_the_versions(self):
        q = self.question()
        self.call(self.teacher, "patch", f"questions/{q['id']}/", {"prompt": "Changed"})
        self.call(self.teacher, "delete", f"questions/{q['id']}/", expect=204)
        self.assertFalse(QuestionVersion.objects.exists())

    def test_bulk_leaves_other_peoples_questions_alone(self):
        theirs = self.question(**single(shared=True))
        mine = self.question(self.other_teacher, **single(status="draft"))
        done = self.call(self.other_teacher, "post", "questions/bulk/",
                         {"ids": [theirs["id"], mine["id"]], "action": "archive"})
        self.assertEqual((done["updated"], done["skipped"]), (1, 1))
        self.assertEqual(Question.objects.get(pk=theirs["id"]).status, "published")

    def test_filters(self):
        self.question(**single(topic="OSPF", track="ccna-2.0", domain="3", difficulty="hard"))
        self.question(**multiple(topic="Addressing", status="draft"))
        count = lambda q: self.call(self.teacher, "get", f"questions/?{q}")["count"]  # noqa: E731
        self.assertEqual(count("search=link-state"), 1)
        self.assertEqual(count("search=addressing"), 1)
        self.assertEqual(count("kind=multiple"), 1)
        self.assertEqual(count("difficulty=hard&track=ccna-2.0&domain=3"), 1)
        self.assertEqual(count("topic=ospf"), 1)
        self.assertEqual(count("usable=1"), 1)
        self.assertEqual(count("owner=shared"), 0)
        self.assertEqual(self.call(self.teacher, "get", "questions/topics/"),
                         [{"topic": "Addressing", "questions": 1}, {"topic": "OSPF", "questions": 1}])

    def test_counts_per_status_follow_the_other_filters(self):
        self.question(**single(topic="OSPF"))
        self.question(**single(topic="OSPF", status="draft"))
        self.question(**multiple(topic="Addressing", status="archived"))
        self.question(self.other_teacher, **single(topic="OSPF", status="draft"))     # not theirs to see
        counts = lambda q="": self.call(self.teacher, "get", f"questions/counts/?{q}")  # noqa: E731
        self.assertEqual(counts(), {"all": 3, "draft": 1, "review": 0, "published": 1, "archived": 1})
        self.assertEqual(counts("topic=ospf&status=draft"),
                         {"all": 2, "draft": 1, "review": 0, "published": 1, "archived": 0})
        self.call(self.sam, "get", "questions/counts/", expect=403)

    def test_the_blueprints_weigh_100_percent(self):
        for blueprint in self.call(self.teacher, "get", "blueprints/"):
            with self.subTest(blueprint=blueprint["id"]):
                self.assertEqual(sum(d["weight"] for d in blueprint["domains"]), 100)


CSV = """question,type,option_a,option_b,option_c,option_d,correct,explanation,topic,difficulty,track,domain
"Which port does SSH use, by default?",,21,22,23,25,B,"TCP 22, not 23.",SSH,easy,ccna-2.0,4
Which two are private?,multiple,10.0.0.1,8.8.8.8,192.168.1.1,,A C,,Addressing,,CCNA 200-301 v2.0,Network Infrastructure and Connectivity
TCP is connection-oriented.,,,,,,true,,TCP,,,
No right answer?,,a,b,,,,,,,,
Names a missing option?,,a,b,,,D,,,,,
Bad difficulty?,,a,b,,,A,,,extreme,,
"""


class ImportTests(ExamTestCase):
    def upload(self, text, expect=200, user=None, **options):
        file = SimpleUploadedFile("q.csv", text.encode("utf-8"), content_type="text/csv")
        return self.call(user or self.teacher, "post", "questions/import/",
                         {"file": file, **options}, expect, format="multipart")

    def test_preview_then_import(self):
        preview = self.upload(CSV)
        self.assertEqual(preview["counts"], {"add": 3, "skip": 0, "error": 3})
        self.assertEqual([r["kind"] for r in preview["rows"][:3]], ["single", "multiple", "true_false"])
        self.assertFalse(Question.objects.exists())

        done = self.upload(CSV, 201, commit="true")
        self.assertEqual(done["counts"]["add"], 3)
        ssh = Question.objects.get(topic="SSH")
        self.assertEqual((ssh.status, ssh.domain, ssh.difficulty), ("draft", "4", "easy"))
        right = [o["text"] for o in ssh.current.options if o["id"] in ssh.current.answer]
        self.assertEqual(right, ["22"])
        self.assertEqual(Question.objects.get(topic="Addressing").domain, "1")

        again = self.upload(CSV, 201, commit="true", publish="true")
        self.assertEqual(again["counts"], {"add": 0, "skip": 3, "error": 3})
        self.assertEqual(Question.objects.count(), 3)

    def test_same_question_twice_in_a_file(self):
        text = 'question,a,b,correct\nWhich  one?,x,y,A\nwhich one?,p,q,B\n'
        self.assertEqual(self.upload(text)["counts"], {"add": 1, "skip": 1, "error": 0})

    def test_drag_and_drop_ordering_and_typed_answers(self):
        text = ("question,type,a,b,c,correct\n"
                "Ports?,match,SSH => 22,DNS => 53,Telnet,\n"
                "Transport?,drag and drop,SSH => TCP,BGP => TCP,TFTP => UDP,\n"
                "DHCP?,order,Discover,Offer,Request,\n"
                "Command?,fill,,,,show run | include ip || sh run | i ip\n"
                "Hosts?,fill,,,,62\n"
                "Alone?,match,SSH,DNS,,\n")
        result = self.upload(text, 201, commit="true")
        self.assertEqual([r["action"] for r in result["rows"]], ["add"] * 5 + ["error"])
        stored = {q.current.prompt: q.current for q in Question.objects.select_related("current")}
        self.assertEqual([t["text"] for t in stored["Ports?"].config["targets"]], ["22", "53"])
        self.assertEqual((len(stored["Ports?"].answer), stored["Transport?"].config["many"]), (2, True))
        self.assertEqual([o["text"] for o in stored["DHCP?"].options], ["Discover", "Offer", "Request"])
        self.assertEqual(stored["Command?"].answer[0]["accept"], ["show run | include ip", "sh run | i ip"])
        self.assertEqual([f["type"] for f in stored["Hosts?"].config["fields"].values()], ["number"])

    def test_types_that_need_the_form_say_so(self):
        text = "question,type,a,b,correct\nWhich network?,subnetting problem,,,\nConfigure OSPF.,lab,,,\nOdd?,riddle,a,b,A\n"
        subnet, lab, odd = self.upload(text)["rows"]
        self.assertIn("can't be imported", subnet["error"])
        self.assertIn("can't be imported", lab["error"])
        self.assertIn("Unknown type", odd["error"])

    def test_semicolons_and_run_together_letters(self):
        text = "Question;Option A;Option B;Option C;Correct\nPick two, please;x;y;z;AC\n"
        row = self.upload(text)["rows"][0]
        self.assertEqual((row["action"], row["kind"]), ("add", "multiple"))

    def test_unreadable_files(self):
        for text in ("", "email,name\na,b\n", "question,correct\n"):
            with self.subTest(text=text):
                self.upload(text, 400)

    def test_students_cannot_import(self):
        self.upload(CSV, 403, user=self.sam)

    def test_the_sample_file_imports_without_errors(self):
        sample = Path(__file__).parents[5] / "apps/web/public/samples/ccna-starter-questions.csv"
        result = self.upload(sample.read_text(encoding="utf-8"))
        self.assertEqual([r for r in result["rows"] if r["action"] != "add"], [])

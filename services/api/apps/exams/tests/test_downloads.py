"""Questions downloaded as Excel and PDF: who may, what is in them, and what isn't."""

from __future__ import annotations

import csv
import io
import re
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import load_workbook
from rest_framework.test import APIClient

from apps.exams import downloads
from apps.exams.models import PacketCapture, Question, QuestionVersion

from .base import API, ExamTestCase, multiple, single
from .test_kinds import blank, groups, match, order, subnet
from .test_labs import LabQuestionCase

AI = {
    "kind": "ai_answer", "prompt": "Judge the answer.", "status": "published", "ai_request": "How do I secure VTY?",
    "options": [{"text": "Use SSH", "verdict": "correct", "note": "SSH is encrypted"},
                {"text": "Use Telnet too", "verdict": "wrong"}],
}
TRUE = {"kind": "true_false", "prompt": "TCP is connection-oriented.", "status": "published",
        "options": [{"text": "True", "correct": True}, {"text": "False"}]}
DIAGRAM = {"ports": True, "nodes": [
    {"id": "a", "type": "cisco-pc", "label": "PC1", "note": "10.0.0.1/24", "x": 0, "y": 0},
    {"id": "b", "type": "cisco-2911", "label": "Edge", "note": "", "x": 900, "y": 400}],
    "links": [{"a": "a", "b": "b", "port_a": "Fa0", "port_b": "Gi0/7", "note": "uplink"}]}


class DownloadCase(LabQuestionCase):
    def get(self, path, user=None, expect=200, **body):
        client = APIClient()
        client.force_authenticate(user=user or self.teacher)
        # Uncompressed pages, so the text can be read below.
        with mock.patch("reportlab.rl_config.pageCompression", 0):
            res = client.post(API + path, {"format": "xlsx", **body}, format="json")
        self.assertEqual(res.status_code, expect, getattr(res, "data", ""))
        return res

    def sheet(self, res) -> list[dict]:
        rows = list(load_workbook(io.BytesIO(res.content)).active.iter_rows(values_only=True))
        return [dict(zip(rows[0], r)) for r in rows[1:]]

    def text(self, res) -> str:
        self.assertEqual(res.content[:5], b"%PDF-")
        pieces = re.findall(rb"\(((?:[^()\\]|\\.)*)\) Tj", res.content)
        joined = b" ".join(pieces).decode("latin-1")
        joined = re.sub(r"\\(\d{3})", lambda m: bytes([int(m[1], 8)]).decode("cp1252"), joined)
        return re.sub(r"\\(.)", r"\1", joined)

    def assertShows(self, text, *wanted):
        """Wherever the PDF breaks a line or a run of text."""
        squeezed = re.sub(r"\s", "", text)
        for words in wanted:
            self.assertIn(re.sub(r"\s", "", words), squeezed)


class ExamDownloadTests(DownloadCase):
    def every_kind(self, **settings):
        return self.exam([single(topic="OSPF", track="ccna-2.0", domain="3"), multiple(), TRUE, match(), groups(),
                          order(), blank(), subnet(), AI, self.lab_question()], points={0: 4}, **settings)

    def test_excel_with_answers(self):
        res = self.get(f"{self.every_kind().pk}/questions/download/")
        self.assertIn("spreadsheetml", res["Content-Type"])
        self.assertIn("attachment", res["Content-Disposition"])
        rows = self.sheet(res)
        self.assertEqual([r["No."] for r in rows], list(range(1, 11)))
        first = rows[0]
        self.assertEqual((first["Question"], first["Option A"], first["Correct"], first["Points"], first["Topic"]),
                         ("Which protocol is link-state?", "OSPF", "A", 4, "OSPF"))
        self.assertIn("SECRET", first["Explanation"])
        self.assertTrue(first["Certification"].startswith("CCNA") and first["Domain"])
        self.assertEqual([r["Correct"] for r in rows[1:3]], ["A B", "True"])
        self.assertEqual((rows[3]["Option A"], rows[3]["Option D"]), ("SSH => Port 22", "Telnet"))
        self.assertEqual([rows[5][f"Option {x}"] for x in "ABCD"], ["Discover", "Offer", "Request", "Acknowledge"])
        self.assertIn("show ip route or sh ip ro", rows[6]["Correct"])
        self.assertNotIn("{address}", rows[7]["Question"])
        self.assertIn("Network address: ", rows[7]["Correct"])
        self.assertRegex(rows[7]["Explanation"], r"The prefix was \d+\.")
        self.assertIn("A: Correct. SSH is encrypted", rows[8]["Correct"])
        self.assertIn("The PCs reach each other (3 points)", rows[9]["Correct"])

    def test_without_answers_nothing_gives_them_away(self):
        exam = self.every_kind()
        rows = self.sheet(self.get(f"{exam.pk}/questions/download/", answers=False))
        self.assertFalse({"Correct", "Explanation"} & set(rows[0]))
        self.assertNotIn("=>", str(rows))
        self.assertEqual(rows[3]["Places"], "Port 22\nPort 53\nPort 443")
        mixed = [rows[5][f"Option {x}"] for x in "ABCD"]
        self.assertNotEqual(mixed, ["Discover", "Offer", "Request", "Acknowledge"])
        self.assertEqual(sorted(mixed), ["Acknowledge", "Discover", "Offer", "Request"])

        text = self.text(self.get(f"{exam.pk}/questions/download/", format="pdf", answers=False))
        for secret in ("SECRET", "show ip route", "SSH is encrypted", "The PCs reach each other", "belongs nowhere",
                       "Answer"):
            self.assertNotIn(re.sub(r"\s", "", secret), re.sub(r"\s", "", text))
        self.assertShows(text, "Midterm", "Name:", "Question 10", "Which protocol is link-state?", "Choose 2.",
                         "How do I secure VTY?", "Number these in the right order.", "Port 443")

    def test_pdf_with_answers(self):
        text = self.text(self.get(f"{self.every_kind().pk}/questions/download/", format="pdf"))
        self.assertShows(text, "with answers", "SECRET", "SSH -> Port 22", "Telnet: belongs nowhere", "1. Discover",
                         "The PCs reach each other", "Devices: PC1, PC2, SW1", "B: Wrong", "Answer: True")
        self.assertNotIn("Name:", text)
        self.assertNotIn("{prefix}", text)

    def test_markdown_exhibits_diagrams_and_packets(self):
        packets = [{"no": n, "time": n / 10, "where": "PC1 eth0", "src": "10.0.0.1", "dst": "10.0.0.2", "protocol": "ICMP",
                    "length": 74, "info": f"Echo {n}", "fields": {}, "layers": []} for n in range(1, 71)]
        capture = PacketCapture.objects.create(owner=self.teacher, name="NAME-GIVES-IT-AWAY", packets=packets, packet_count=70)
        prompt = ("Look at **R1** and `show ip route`:\n\n- one <b>\n- two & three\n\n```\ninterface Gi0/1\n shutdown\n```\n"
                  "| a | b |\n|---|---|\n| 1 | 2 |\n\n**a *b** c*\n\nस ≥ → नेपाल")
        exam = self.exam([single(prompt, exhibit="R1# " + "x" * 300, diagram=DIAGRAM, capture_id=str(capture.pk)),
                          single("Very long", exhibit="\n".join(f"line {n}" for n in range(400)))])
        text = self.text(self.get(f"{exam.pk}/questions/download/", format="pdf"))
        self.assertShows(text, "two & three", "one <b>", "interface Gi0/1", "| 1 | 2 |", "PC1", "Gi0/7", "uplink", "Echo 60",
                         "10 more packets", ">= ->", "The Excel file has them all", "line 399")
        self.assertNotRegex(text, r"Echo\s+61")
        self.assertNotIn("NAME-GIVES-IT-AWAY", text)
        self.assertIn("नेपाल", self.sheet(self.get(f"{exam.pk}/questions/download/"))[0]["Question"])

    def test_a_formula_stays_text(self):
        exam = self.exam([single('=HYPERLINK("http://x","y")', right="=1+1", wrong=("\x07bell", "-2"))])
        sheet = load_workbook(io.BytesIO(self.get(f"{exam.pk}/questions/download/").content)).active
        self.assertEqual((sheet["B2"].value, sheet["B2"].data_type), ('=HYPERLINK("http://x","y")', "s"))
        self.assertEqual([sheet[c].value for c in ("D2", "E2", "F2")], ["=1+1", "bell", "-2"])

    def test_the_exam_keeps_its_own_version(self):
        exam = self.exam([single()])
        q = Question.objects.get()
        self.call(self.teacher, "patch", f"questions/{q.pk}/", {"prompt": "A newer text"})
        self.assertEqual(self.sheet(self.get(f"{exam.pk}/questions/download/"))[0]["Question"], "Which protocol is link-state?")

    def test_only_those_who_manage_the_exam(self):
        path = f"{self.exam().pk}/questions/download/"
        self.get(path, user=self.admin)
        self.get(path, user=self.sam, expect=403)
        self.assertIn(self.get(path, user=self.other_teacher, expect=404).status_code, (403, 404))
        self.get(path, expect=400, format="docx")
        self.get(f"{self.exam([], publish=False).pk}/questions/download/", expect=400)


class BankDownloadTests(DownloadCase):
    def test_filters_choice_and_whose(self):
        mine = [self.question(**single(f"Mine {n}", topic=t)) for n, t in enumerate(("OSPF", "OSPF", "NAT"))]
        self.question(self.other_teacher, **single("Theirs"))
        self.question(self.other_teacher, **single("Shared", shared=True))
        ask = lambda path="questions/download/", **kw: {r["Question"] for r in self.sheet(self.get(path, **kw))}  # noqa: E731
        self.assertEqual(ask(), {"Mine 0", "Mine 1", "Mine 2", "Shared"})
        self.assertEqual(ask("questions/download/?topic=OSPF&owner=mine"), {"Mine 0", "Mine 1"})
        self.assertEqual(ask(ids=[mine[2]["id"]]), {"Mine 2"})
        theirs = Question.objects.get(current__prompt="Theirs")
        self.get("questions/download/", ids=[str(theirs.pk)], expect=400)
        self.assertEqual(len(ask(user=self.admin)), 5)
        self.get("questions/download/", user=self.sam, expect=403)
        self.assertNotIn("Points", self.sheet(self.get("questions/download/"))[0])
        with mock.patch.object(downloads, "MAX_QUESTIONS", 3):
            self.assertIn("at most 3", str(self.get("questions/download/", expect=400).data))

    def test_excel_saved_as_csv_can_be_imported_again(self):
        one = {"kind": "blank", "prompt": "Which command?", "status": "published",
               "options": [{"text": "", "accept": ["show run", "sh run"]}]}
        for payload in (single(topic="OSPF", difficulty="hard", track="ccna-2.0", domain="3"), multiple(), TRUE, match(), order(), one):
            self.question(**payload)
        rows = self.sheet(self.get("questions/download/"))
        out = io.StringIO()
        writer = csv.DictWriter(out, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
        file = SimpleUploadedFile("q.csv", out.getvalue().encode("utf-8-sig"), content_type="text/csv")
        done = self.call(self.other_teacher, "post", "questions/import/", {"file": file, "commit": "true"}, 201, format="multipart")
        self.assertEqual(done["counts"], {"add": 6, "skip": 0, "error": 0}, done["rows"])
        content = lambda user: sorted(  # noqa: E731
            (v.kind, v.prompt, [o["text"] for o in v.options], len(v.answer), v.explanation, v.question.topic, v.question.domain)
            for v in QuestionVersion.objects.filter(question__author=user).select_related("question"))
        self.assertEqual(content(self.teacher), content(self.other_teacher))


class LookTests(ExamTestCase):
    def test_mixing_always_changes_the_order(self):
        for seed in range(50):
            self.assertNotEqual(downloads._mixed(["a", "b"], seed), ["a", "b"])
        self.assertEqual(downloads._mixed(["a", "a"], 1), ["a", "a"])

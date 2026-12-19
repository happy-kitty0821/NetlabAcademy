"""
apps.exams.tests.test_captures
------------------------------
Packet captures shown with questions: kept from a running lab, put in a
question, and read by the student taking the exam.

    PC1 eth0 ── Fa0/1 SW1 Fa0/2 ── eth0 SRV1 (192.168.1.100)
                      SW1 Vlan1 192.168.1.2 (Telnet)
"""

from __future__ import annotations

import json
from datetime import timedelta

from django.utils import timezone
from rest_framework.test import APIClient

from apps.courses.models import CoInstructor
from apps.exams.models import ExamAttempt, PacketCapture, QuestionVersion
from apps.labs.services import simulation_adapter as adapter
from apps.labs.tests.test_capture_api import TOPOLOGY

from .base import ExamTestCase, multiple, single

LABS = "/api/v1/labs/simulations/"
VTY_PASSWORD = "Vty-Pass-4417"


class LabCaptureTests(ExamTestCase):
    """Keeping packets of a running lab."""

    def setUp(self):
        self.session = self.lab("post", "", TOPOLOGY, 201)["id"]
        self.addCleanup(adapter.delete_session, self.session)

    def lab(self, method, path, data=None, expect=200, user=None):
        client = APIClient()
        client.force_authenticate(user=user or self.teacher)
        res = getattr(client, method)(LABS + path, data, format="json")
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def cli(self, device, *commands):
        for command in commands:
            self.lab("post", f"{self.session}/cli/", {"device_id": device, "command": command})

    def frames(self) -> list[dict]:
        trace = self.lab("get", f"{self.session}/trace/?since=0")["trace"]
        return [e for e in trace if e["type"] in ("FrameTransmit", "FrameDropped")]

    def save(self, seqs, expect=201, user=None, name="Ping to the server"):
        return self.lab("post", f"{self.session}/capture/save/", {"name": name, "seqs": seqs}, expect, user)

    def test_packets_are_kept_as_the_lab_decoded_them(self):
        self.cli("pc1", "ping 192.168.1.100")
        pings = [e for e in self.frames() if e["protocol"] == "ICMP"]
        saved = self.save([e["seq"] for e in pings])
        self.assertEqual((saved["packets"], saved["missing"]), (len(pings), 0))
        # The lab can go: the question doesn't need it.
        adapter.delete_session(self.session)
        rows = self.call(self.teacher, "get", f"captures/{saved['id']}/")["packets"]
        self.assertEqual([r["no"] for r in rows], list(range(1, len(pings) + 1)))
        self.assertEqual(rows[0]["time"], 0)
        self.assertEqual(sorted(r["time"] for r in rows), [r["time"] for r in rows])
        first = rows[0]
        self.assertEqual((first["src"], first["dst"], first["protocol"], first["where"]),
                         ("192.168.1.10", "192.168.1.100", "ICMP", "PC1 eth0"))
        self.assertEqual(first["fields"]["icmp.type"], [8])
        self.assertEqual(first["layers"][0]["title"].split(",")[0], "Ethernet II")
        self.assertEqual((first["length"], first["info"]), (pings[0]["length"], pings[0]["summary"]))

    def test_the_browser_cannot_make_up_packets(self):
        self.cli("pc1", "ping 192.168.1.100")
        seq = self.frames()[0]["seq"]
        saved = self.lab("post", f"{self.session}/capture/save/", {
            "name": "x", "seqs": [seq, 99_999_999],
            "packets": [{"no": 1, "info": "made up"}]}, 201)
        self.assertEqual((saved["packets"], saved["missing"]), (1, 1))
        self.assertNotIn("made up", json.dumps(PacketCapture.objects.get().packets))
        self.save([99_999_999], 400)
        self.save([], 400)
        self.save(list(range(201)), 400)
        self.save([seq], 400, name=" ")

    def test_only_instructors_and_only_their_own_lab(self):
        self.cli("pc1", "ping 192.168.1.100")
        seqs = [self.frames()[0]["seq"]]
        self.save(seqs, 404, user=self.other_teacher)
        self.save(seqs, 403, user=self.sam)
        self.assertFalse(PacketCapture.objects.exists())

    def test_no_password_is_ever_kept(self):
        self.cli("sw1", "enable", "configure terminal", "interface vlan 1", "ip address 192.168.1.2 255.255.255.0",
                 "no shutdown", "exit", "line vty 0 4", f"password {VTY_PASSWORD}", "login",
                 "transport input telnet", "end")
        self.cli("pc1", "telnet 192.168.1.2", VTY_PASSWORD, "exit")
        telnet = [e["seq"] for e in self.frames() if 23 in e["fields"].get("tcp.port", [])]
        self.assertTrue(telnet)
        self.save(telnet[:200])
        self.assertNotIn(VTY_PASSWORD, json.dumps(PacketCapture.objects.get().packets))


class CaptureQuestionTests(ExamTestCase):
    """A capture in a question.  Made directly: the lab part is tested above."""

    def capture(self, owner=None, name="SECRET wrong VLAN", info="Echo request") -> PacketCapture:
        packets = [{"no": 1, "time": 0, "where": "PC1 eth0", "src": "10.0.0.1", "dst": "10.0.0.2",
                    "protocol": "ICMP", "length": 74, "info": info, "fields": {"icmp": []}, "layers": []}]
        return PacketCapture.objects.create(
            owner=owner or self.teacher, name=name, packets=packets, packet_count=1)

    def asking(self, capture, **extra):
        return single(capture_id=str(capture.pk), **extra)

    def packets(self, user, attempt, position=1, expect=200):
        return self.call(user, "get", f"attempts/{attempt['id']}/items/{position}/capture/", expect=expect)

    def test_it_belongs_to_the_version_and_can_be_removed(self):
        one, two = self.capture(), self.capture(name="Other")
        question = self.question(**self.asking(one))
        self.assertEqual(question["capture"], {"id": str(one.pk), "name": one.name, "packets": 1})
        path = f"questions/{question['id']}/"
        patch = lambda **data: self.call(self.teacher, "patch", path, data)  # noqa: E731
        self.assertEqual(patch(capture_id=str(one.pk))["version"], 1)
        changed = patch(prompt="Other?")
        self.assertEqual((changed["version"], changed["capture"]["id"]), (2, str(one.pk)))
        self.assertEqual(patch(capture_id=str(two.pk))["capture"]["name"], "Other")
        copy = self.call(self.teacher, "post", f"{path}duplicate/", expect=201)
        self.assertEqual(copy["capture"]["id"], str(two.pk))
        self.assertIsNone(patch(capture_id=None)["capture"])
        self.assertNotIn("Echo request", json.dumps(self.call(self.teacher, "get", "questions/"), default=str))

    def test_only_your_own_captures(self):
        theirs = self.capture(self.other_teacher)
        self.call(self.teacher, "post", "questions/", self.asking(theirs), 400)
        self.call(self.teacher, "get", f"captures/{theirs.pk}/", expect=404)
        self.assertEqual(self.call(self.teacher, "get", "captures/"), [])
        self.assertEqual(len(self.call(self.other_teacher, "get", "captures/")), 1)
        self.call(self.sam, "get", "captures/", expect=403)
        self.call(self.sam, "get", f"captures/{theirs.pk}/", expect=403)
        self.call(self.teacher, "delete", f"captures/{theirs.pk}/", expect=404)

    def test_a_copied_question_keeps_the_capture_of_its_author(self):
        shared = self.question(**self.asking(self.capture(), shared=True))
        copy = self.call(self.other_teacher, "post", f"questions/{shared['id']}/duplicate/", expect=201)
        self.call(self.other_teacher, "patch", f"questions/{copy['id']}/",
                  {"prompt": "Mine now?", "capture_id": copy["capture"]["id"]})
        self.call(self.other_teacher, "get", f"captures/{copy['capture']['id']}/")

    def test_a_course_teacher_can_open_it(self):
        capture = self.capture()
        self.exam([self.asking(capture)])
        self.call(self.other_teacher, "get", f"captures/{capture.pk}/", expect=404)
        CoInstructor.objects.create(course=self.course, user=self.other_teacher)
        self.call(self.other_teacher, "get", f"captures/{capture.pk}/")

    def test_deleting(self):
        used, unused = self.capture(), self.capture()
        question = self.question(**self.asking(used))
        for c in (used, unused):
            self.call(self.teacher, "delete", f"captures/{c.pk}/", expect=204)
        self.assertEqual(self.call(self.teacher, "get", "captures/"), [])
        self.assertEqual(list(PacketCapture.objects.all()), [used])     # its question still shows it
        self.call(self.teacher, "get", f"captures/{used.pk}/")
        self.call(self.teacher, "patch", f"questions/{question['id']}/",
                  {"prompt": "Still there?", "capture_id": str(used.pk)})
        self.call(self.teacher, "delete", f"questions/{question['id']}/", expect=204)
        self.assertFalse(PacketCapture.objects.exists())
        self.assertFalse(QuestionVersion.objects.exists())

    def test_the_student_gets_the_packets_but_not_the_name(self):
        capture = self.capture()
        attempt = self.start(self.exam([self.asking(capture), multiple()], shuffle_questions=False))
        self.assertEqual([i["capture"] for i in attempt["items"]], [True, False])
        packets = self.packets(self.sam, attempt)
        self.assertEqual(packets["packets"][0]["info"], "Echo request")
        for sent in (attempt, packets):
            text = json.dumps(sent, default=str)
            self.assertNotIn("SECRET", text)
            self.assertNotIn(str(capture.pk), text)
        self.packets(self.sam, attempt, position=2, expect=404)
        self.packets(self.kit, attempt, expect=404)
        self.packets(self.outsider, attempt, expect=404)
        self.packets(self.teacher, attempt, expect=400)     # still being taken

    def test_one_way_exams_only_give_the_question_the_student_is_at(self):
        attempt = self.start(self.exam(
            [self.asking(self.capture(info="First")), self.asking(self.capture(info="Second"), prompt="Second?")],
            one_way=True, shuffle_questions=False))
        self.assertEqual(self.packets(self.sam, attempt)["packets"][0]["info"], "First")
        self.packets(self.sam, attempt, position=2, expect=400)
        self.call(self.sam, "post", f"attempts/{attempt['id']}/next/", {"position": 1, "answer": []})
        self.assertEqual(self.packets(self.sam, attempt, position=2)["packets"][0]["info"], "Second")
        self.packets(self.sam, attempt, expect=400)

    def test_afterwards_it_follows_the_answers(self):
        for feedback, expect in (("submit", 200), ("score", 403)):
            attempt = self.start(self.exam([self.asking(self.capture(), prompt=f"{feedback}?")], feedback=feedback))
            self.call(self.sam, "post", f"attempts/{attempt['id']}/submit/")
            self.packets(self.sam, attempt, expect=expect)
            self.packets(self.teacher, attempt)

    def test_an_attempt_past_its_deadline_is_closed_first(self):
        attempt = self.start(self.exam([self.asking(self.capture())], time_limit=10, feedback="score"))
        ExamAttempt.objects.update(deadline=timezone.now() - timedelta(hours=1))
        self.packets(self.sam, attempt, expect=403)

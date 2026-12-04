"""
apps.courses.tests.test_checks
------------------------------
Automatic checks on lab assignments: set by the instructor, run on the
student's saved lab ("Check my work", on turn-in, and again by the
instructor), suggesting a grade.
"""

from __future__ import annotations

import copy

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.courses import checks as lab_checks
from apps.courses.models import Assignment, Course, Enrollment, Submission
from apps.labs.models import Lab


def _node(node_id, catalog, model, hostname, **data):
    return {"id": node_id, "type": catalog, "position": {"x": 0, "y": 0},
            "data": {"hostname": hostname, "model": model, "catalogId": catalog, **data}}


def _edge(edge_id, source, port_a, target, port_b):
    return {"id": edge_id, "source": source, "target": target, "type": "lab",
            "data": {"ifaceA": port_a, "ifaceB": port_b}}


# Two PCs on one switch.  PC2 has no address yet: that's the student's job.
STARTER = {
    "nodes": [
        _node("pc1", "cisco-pc", "host", "PC1", ip="10.0.0.1/24"),
        _node("pc2", "cisco-pc", "host", "PC2"),
        _node("sw1", "cisco-2960", "switch", "SW1"),
    ],
    "edges": [_edge("e1", "pc1", "eth0", "sw1", "Fa0/1"),
              _edge("e2", "pc2", "eth0", "sw1", "Fa0/2")],
}

CHECKS = [
    {"kind": "ping", "device": "pc1", "target": "10.0.0.2", "points": 4,
     "label": "PC1 reaches PC2"},
    {"kind": "address", "device": "pc2", "address": "10.0.0.2/24", "points": 2},
    {"kind": "config", "device": "sw1", "line": "hostname CORE", "points": 2},
    {"kind": "show", "device": "sw1", "command": "show vlan brief", "text": "default",
     "points": 2},
]


def finished(canvas):
    """The student's work: PC2 addressed, the switch renamed and saved."""
    canvas = copy.deepcopy(canvas)
    for node in canvas["nodes"]:
        if node["id"] == "pc2":
            node["data"]["ip"] = "10.0.0.2/24"
        if node["id"] == "sw1":
            node["data"]["config"] = {"startup_config": "hostname CORE\n!\nend\n"}
    return canvas


class CheckEngineTests(TestCase):
    def test_validation_messages(self):
        bad = [
            ({"kind": "ping", "device": "nope", "target": "1.1.1.1"}, "device from the starting lab"),
            ({"kind": "show", "device": "pc1", "command": "show ip route", "text": "x"}, "router or switch"),
            ({"kind": "show", "device": "sw1", "command": "configure terminal", "text": "x"}, '"show" command'),
            ({"kind": "address", "device": "sw1", "address": "10.0.0.1/24"}, "PC or server"),
            ({"kind": "address", "device": "pc1", "address": "10.0.0.1"}, "with its prefix"),
            ({"kind": "ping", "device": "pc1", "target": "1.1.1.1; rm"}, "IPv4 address or a host name"),
            ({"kind": "ping", "device": "pc1", "target": "1.1.1.1", "points": 0}, "between 1 and 100"),
        ]
        for raw, message in bad:
            with self.subTest(raw=raw):
                with self.assertRaisesMessage(Exception, message):
                    lab_checks.clean_checks([raw], STARTER)

    def test_cleaned_checks_get_ids_and_defaults(self):
        cleaned = lab_checks.clean_checks(CHECKS, STARTER)
        self.assertTrue(all(c["id"] for c in cleaned))
        self.assertEqual(cleaned[0]["expect"], "reach")
        self.assertEqual(cleaned[2]["expect"], "present")

    def test_unfinished_lab_fails_and_finished_lab_passes(self):
        cleaned = lab_checks.clean_checks(CHECKS, STARTER)
        before = lab_checks.run_checks(cleaned, STARTER)
        self.assertEqual([r["passed"] for r in before["results"]], [False, False, False, True])
        self.assertEqual(before["results"][1]["detail"], "Address not set")
        self.assertEqual((before["score"], before["total"]), (2, 10))

        after = lab_checks.run_checks(cleaned, finished(STARTER))
        self.assertEqual([r["passed"] for r in after["results"]], [True] * 4, after)
        self.assertEqual(after["score"], 10)
        self.assertIn("replies", after["results"][0]["detail"])

    def test_negative_expectations(self):
        cleaned = lab_checks.clean_checks([
            {"kind": "ping", "device": "pc1", "target": "10.0.0.99", "expect": "fail"},
            {"kind": "config", "device": "sw1", "line": "hostname CORE", "expect": "absent"},
        ], STARTER)
        run = lab_checks.run_checks(cleaned, STARTER)
        self.assertEqual([r["passed"] for r in run["results"]], [True, True])

    def test_lab_that_cannot_start_fails_every_check(self):
        canvas = copy.deepcopy(STARTER)
        canvas["edges"][0]["data"] = {}
        cleaned = lab_checks.clean_checks(CHECKS, STARTER)
        run = lab_checks.run_checks(cleaned, canvas)
        self.assertIn("has no ports", run["error"])
        self.assertFalse(any(r["passed"] for r in run["results"]))

    def test_deleted_device_fails_its_check(self):
        canvas = copy.deepcopy(STARTER)
        canvas["nodes"] = [n for n in canvas["nodes"] if n["id"] != "pc2"]
        canvas["edges"] = [e for e in canvas["edges"] if e["source"] != "pc2"]
        cleaned = lab_checks.clean_checks(CHECKS[1:2], STARTER)
        run = lab_checks.run_checks(cleaned, canvas, STARTER)
        self.assertEqual(run["results"][0]["detail"], "PC2 is not in the lab.")


def url(assignment, action=""):
    return f"/api/v1/courses/assignments/{assignment.pk}/{action + '/' if action else ''}"


class CheckApiTests(TestCase):
    def setUp(self):
        mk = User.objects.create_user
        self.instructor = mk(email="teach@example.com", password="x", role=Role.INSTRUCTOR)
        self.student = mk(email="stu@example.com", password="x", role=Role.STUDENT)
        self.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.instructor)
        Enrollment.objects.create(course=self.course, student=self.student)
        self.starter = Lab.objects.create(owner=self.instructor, name="Two PCs", topology=STARTER)

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def make(self, **extra) -> Assignment:
        res = self.client_for(self.instructor).post(
            f"/api/v1/courses/{self.course.pk}/assignments/",
            {"title": "Addressing", "starter_lab_id": str(self.starter.pk), "status": "published",
             "points": 50, "checks": CHECKS, **extra}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        return Assignment.objects.get(pk=res.data["id"])

    def start_and_finish(self, assignment):
        stu = self.client_for(self.student)
        self.assertEqual(stu.post(url(assignment, "start")).status_code, 201)
        sub = Submission.objects.get(assignment=assignment, student=self.student)
        sub.lab.topology = finished(sub.lab.topology)
        sub.lab.save()
        return stu, sub

    def test_instructor_sees_checks_and_devices_student_sees_labels_only(self):
        a = self.make()
        teach = self.client_for(self.instructor).get(url(a)).data
        self.assertEqual(teach["checks"][0]["target"], "10.0.0.2")
        self.assertEqual([d["hostname"] for d in teach["starter_devices"]], ["PC1", "PC2", "SW1"])
        mine = self.client_for(self.student).get(url(a)).data
        self.assertEqual(mine["starter_devices"], [])
        self.assertEqual(mine["checks"][0], {"id": a.checks[0]["id"], "label": "PC1 reaches PC2",
                                             "points": 4})
        self.assertEqual(mine["checks"][1]["label"], "PC2 has address 10.0.0.2/24")
        self.assertNotIn("target", mine["checks"][0])

    def test_bad_check_is_refused_with_its_number(self):
        res = self.client_for(self.instructor).post(
            f"/api/v1/courses/{self.course.pk}/assignments/",
            {"title": "X", "starter_lab_id": str(self.starter.pk),
             "checks": [CHECKS[0], {"kind": "show", "device": "pc1", "command": "show x", "text": "y"}]},
            format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("Check 2:", str(res.data))

    def test_changing_the_starter_must_keep_the_checked_devices(self):
        a = self.make()
        other = Lab.objects.create(owner=self.instructor, name="Empty",
                                   topology={"nodes": [], "edges": []})
        res = self.client_for(self.instructor).patch(
            url(a), {"starter_lab_id": str(other.pk)}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("starter_lab_id", res.data["error"]["detail"])

    def test_check_my_work_then_turn_in_suggests_a_grade(self):
        a = self.make()
        stu = self.client_for(self.student)
        stu.post(url(a, "start"))
        res = stu.post(url(a, "check"))
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual((res.data["check_score"], res.data["check_total"]), (2, 10))
        self.assertIsNone(res.data["suggested_grade"])     # never shown to students

        sub = Submission.objects.get(assignment=a, student=self.student)
        sub.lab.topology = finished(sub.lab.topology)
        sub.lab.save()
        res = stu.post(url(a, "submit"))
        self.assertEqual(res.data["check_score"], 10)
        self.assertTrue(all(r["passed"] for r in res.data["check_results"]))

        rows = self.client_for(self.instructor).get(url(a, "submissions")).data
        self.assertEqual(rows[0]["suggested_grade"], 50)

    def test_instructor_runs_checks_again(self):
        a = self.make()
        _, sub = self.start_and_finish(a)
        teach = self.client_for(self.instructor)
        res = teach.post(url(a, f"submissions/{self.student.pk}/check"))
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["suggested_grade"], 50)
        # Not the student's own endpoint, and not for someone who hasn't started.
        other = User.objects.create_user(email="o@example.com", password="x", role=Role.STUDENT)
        Enrollment.objects.create(course=self.course, student=other)
        self.assertEqual(teach.post(url(a, f"submissions/{other.pk}/check")).status_code, 400)
        self.assertEqual(self.client_for(self.student).post(
            url(a, f"submissions/{self.student.pk}/check")).status_code, 403)

    def test_hidden_checks_run_only_on_turn_in_and_show_after_return(self):
        a = self.make(checks_visible=False)
        stu, sub = self.start_and_finish(a)
        self.assertEqual(stu.post(url(a, "check")).status_code, 400)
        res = stu.post(url(a, "submit"))
        self.assertEqual(res.data["check_results"], [])
        sub.refresh_from_db()
        self.assertEqual(sub.check_score, 10)
        teach = self.client_for(self.instructor)
        teach.post(url(a, f"submissions/{self.student.pk}/return"), {"grade": 45}, format="json")
        mine = stu.get(url(a)).data["my_submission"]
        self.assertEqual(mine["check_score"], 10)
        self.assertEqual(len(mine["check_results"]), 4)

    def test_no_checks_means_nothing_runs(self):
        a = self.make(checks=[])
        stu, sub = self.start_and_finish(a)
        self.assertEqual(stu.post(url(a, "check")).status_code, 400)
        stu.post(url(a, "submit"))
        sub.refresh_from_db()
        self.assertIsNone(sub.checked_at)

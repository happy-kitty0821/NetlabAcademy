"""
apps.courses.tests.test_live_checks_reset
-----------------------------------------
Live checks on a student's running lab, stand-ins for devices the student
deleted and replaced, and resetting an assignment lab to the starting lab.
"""

from __future__ import annotations

import copy

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.courses import checks as lab_checks
from apps.courses.models import Assignment, CoInstructor, Course, Enrollment, Submission
from apps.labs.models import Lab
from apps.labs.services import simulation_adapter as adapter
from apps.notifications.models import Notification, NotificationKind
from simulator_core.cli import CLISession, CLIMode

from .test_checks import CHECKS, STARTER, finished, url


def _without(canvas, node_id):
    canvas = copy.deepcopy(canvas)
    canvas["nodes"] = [n for n in canvas["nodes"] if n["id"] != node_id]
    canvas["edges"] = [e for e in canvas["edges"] if node_id not in (e["source"], e["target"])]
    return canvas


def _replace_pc2(canvas, new_id="pc9", hostname="PC2"):
    """The student deleted PC2 and put a new PC, cabled the same way, in its place."""
    canvas = _without(canvas, "pc2")
    canvas["nodes"].append({"id": new_id, "type": "cisco-pc", "position": {"x": 0, "y": 0},
                            "data": {"hostname": hostname, "model": "host", "catalogId": "cisco-pc",
                                     "ip": "10.0.0.2/24"}})
    canvas["edges"].append({"id": f"e-{new_id}", "source": new_id, "target": "sw1", "type": "lab",
                            "data": {"ifaceA": "eth0", "ifaceB": "Fa0/2"}})
    return canvas


def _check(kind, **fields):
    return lab_checks.clean_check({"kind": kind, "points": 1, **fields},
                                  {d["id"]: d for d in lab_checks.canvas_devices(STARTER)})


class StandInTests(TestCase):
    """A deleted device's checks use a new device with the same name and kind."""

    def test_a_replacement_with_the_same_name_takes_the_deleted_devices_checks(self):
        checks = [_check("address", device="pc2", address="10.0.0.2/24"),
                  _check("ping", device="pc1", target="10.0.0.2")]
        run = lab_checks.run_checks(checks, _replace_pc2(finished(STARTER)), STARTER)
        self.assertEqual([r["passed"] for r in run["results"]], [True, True], run)

    def test_the_name_match_ignores_case(self):
        checks = [_check("address", device="pc2", address="10.0.0.2/24")]
        run = lab_checks.run_checks(checks, _replace_pc2(finished(STARTER), hostname="pc2"), STARTER)
        self.assertTrue(run["results"][0]["passed"], run)

    def test_a_device_with_another_name_or_kind_doesnt_count(self):
        checks = [_check("address", device="pc2", address="10.0.0.2/24")]
        run = lab_checks.run_checks(checks, _replace_pc2(finished(STARTER), hostname="LAPTOP"), STARTER)
        self.assertEqual(run["results"][0]["detail"], "PC2 is not in the lab.")

    def test_two_possible_stand_ins_are_ambiguous(self):
        canvas = _replace_pc2(finished(STARTER))
        canvas["nodes"].append({"id": "pc10", "type": "cisco-pc", "position": {"x": 0, "y": 0},
                                "data": {"hostname": "PC2", "model": "host", "catalogId": "cisco-pc"}})
        checks = [_check("address", device="pc2", address="10.0.0.2/24")]
        run = lab_checks.run_checks(checks, canvas, STARTER)
        self.assertEqual(run["results"][0]["detail"], "PC2 is not in the lab.")

    def test_a_device_still_there_is_never_swapped(self):
        # PC2 is still there (unaddressed); a new "PC2" doesn't replace it.
        canvas = copy.deepcopy(STARTER)
        canvas["nodes"].append({"id": "pc9", "type": "cisco-pc", "position": {"x": 0, "y": 0},
                                "data": {"hostname": "PC2", "model": "host", "catalogId": "cisco-pc",
                                         "ip": "10.0.0.2/24"}})
        checks = [_check("address", device="pc2", address="10.0.0.2/24")]
        self.assertFalse(lab_checks.run_checks(checks, canvas, STARTER)["results"][0]["passed"])


class LiveAndResetBase(TestCase):
    def setUp(self):
        mk = User.objects.create_user
        self.instructor = mk(email="teach@example.com", password="x", role=Role.INSTRUCTOR)
        self.co = mk(email="co@example.com", password="x", role=Role.INSTRUCTOR)
        self.admin = mk(email="admin@example.com", password="x", role=Role.ADMIN)
        self.student = mk(email="stu@example.com", password="x", role=Role.STUDENT)
        self.other = mk(email="other@example.com", password="x", role=Role.STUDENT)
        self.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.instructor)
        CoInstructor.objects.create(course=self.course, user=self.co)
        Enrollment.objects.create(course=self.course, student=self.student)
        Enrollment.objects.create(course=self.course, student=self.other)
        self.starter = Lab.objects.create(owner=self.instructor, name="Two PCs", topology=STARTER)
        self.sessions = []

    def tearDown(self):
        for sid in self.sessions:
            adapter.end_session(sid, adapter.ENDED_BY_ADMIN)

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def make(self, **extra) -> Assignment:
        res = self.client_for(self.instructor).post(
            f"/api/v1/courses/{self.course.pk}/assignments/",
            {"title": "Addressing", "starter_lab_id": str(self.starter.pk), "status": "published",
             "points": 50, "checks": CHECKS, "checks_visible": True, **extra}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        return Assignment.objects.get(pk=res.data["id"])

    def start(self, assignment, user=None) -> Submission:
        user = user or self.student
        self.assertEqual(self.client_for(user).post(url(assignment, "start")).status_code, 201)
        return Submission.objects.get(assignment=assignment, student=user)

    def run_lab(self, lab, user=None, canvas=None):
        """Start a saved lab the way the workspace does; returns the session."""
        doc = lab_checks.lab_document(canvas or lab.topology)
        res = self.client_for(user or self.student).post(
            "/api/v1/labs/simulations/", {**doc, "lab_id": str(lab.pk)}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        sid = res.json()["id"]
        self.sessions.append(sid)
        return adapter._sessions[sid]


class LiveCheckTests(LiveAndResetBase):
    def live(self, session, assignment, user=None):
        return self.client_for(user or self.student).get(
            f"/api/v1/labs/simulations/{session.id}/assignment-checks/", {"assignment": str(assignment.pk)})

    def test_waits_for_a_minute_of_lab_time_then_checks_the_running_lab(self):
        a = self.make()
        sub = self.start(a)
        session = self.run_lab(sub.lab, canvas=finished(sub.lab.topology))
        res = self.live(session, a)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertFalse(res.data["ready"])
        self.assertGreater(res.data["starts_in"], 0)

        session.simulation.advance_time(61)
        trace_before = session.simulation.trace_total
        res = self.live(session, a)
        self.assertTrue(res.data["ready"], res.data)
        # PC2 addressed and the switch renamed in the running lab: all pass
        # but the "show" check passes regardless.
        self.assertEqual((res.data["score"], res.data["total"]), (10, 10), res.data)
        # The checks ran on a copy: the student's lab saw none of it.
        self.assertEqual(session.simulation.trace_total, trace_before)
        # Nothing is kept on the submission.
        self.assertIsNone(Submission.objects.get(pk=sub.pk).checked_at)

    def test_lists_routers_and_switches_whose_config_isnt_saved(self):
        a = self.make()
        sub = self.start(a)
        session = self.run_lab(sub.lab)
        session.simulation.advance_time(61)
        self.assertEqual(self.live(session, a).data["unsaved"], [])

        cli = CLISession(device_id="sw1", simulation=session.simulation)
        cli._session_started = True
        cli.mode = CLIMode.PRIV_EXEC
        for command in ("configure terminal", "hostname CORE", "end"):
            cli.execute(command)
        res = self.live(session, a)
        self.assertEqual(res.data["unsaved"], [{"id": "sw1", "hostname": "CORE", "reason": "never_saved"}])
        # Passing live (the config check reads the running config)…
        passed = {r["id"]: r["passed"] for r in res.data["results"]}
        self.assertTrue(passed[a.checks[2]["id"]])

        cli.execute("write memory")
        self.assertEqual(self.live(session, a).data["unsaved"], [])
        cli.execute("configure terminal")
        cli.execute("hostname EDGE")
        cli.execute("end")
        self.assertEqual(self.live(session, a).data["unsaved"],
                         [{"id": "sw1", "hostname": "EDGE", "reason": "changed"}])

    def test_only_when_students_may_run_the_checks(self):
        a = self.make(checks_visible=False)
        sub = self.start(a)
        session = self.run_lab(sub.lab)
        self.assertEqual(self.live(session, a).status_code, 403)

    def test_only_the_students_own_assignment_lab(self):
        a = self.make()
        sub = self.start(a)
        # Someone else's running lab is not found.
        session = self.run_lab(sub.lab)
        self.assertEqual(self.live(session, a, user=self.other).status_code, 404)
        # A running lab that isn't the assignment's lab is refused.
        own = Lab.objects.create(owner=self.student, name="Scratch", topology=STARTER)
        scratch = self.run_lab(own)
        res = self.live(scratch, a)
        self.assertEqual(res.status_code, 400)
        self.assertIn("isn't your work", str(res.data))

    def test_needs_an_assignment(self):
        a = self.make()
        sub = self.start(a)
        session = self.run_lab(sub.lab)
        res = self.client_for(self.student).get(f"/api/v1/labs/simulations/{session.id}/assignment-checks/")
        self.assertEqual(res.status_code, 400)


class ResetTests(LiveAndResetBase):
    def test_a_student_resets_their_own_lab(self):
        a = self.make()
        sub = self.start(a)
        old = sub.lab
        old.topology = finished(old.topology)
        old.save()
        self.client_for(self.student).post(url(a, "check"))
        session = self.run_lab(old)

        res = self.client_for(self.student).post(url(a, "reset"))
        self.assertEqual(res.status_code, 200, res.data)
        sub.refresh_from_db()
        old.refresh_from_db()
        self.assertNotEqual(sub.lab_id, old.pk)
        self.assertEqual(sub.lab.topology, STARTER)
        self.assertEqual(sub.lab.owner, self.student)
        self.assertTrue(old.name.endswith(" (before reset)"))
        self.assertEqual(old.owner, self.student)                     # nothing lost
        self.assertIsNone(sub.checked_at)
        self.assertEqual(sub.check_results, [])
        # The running copy of the old lab was stopped, saying why.
        self.assertNotIn(session.id, adapter._sessions)
        self.assertEqual(adapter._ended.get(session.id), adapter.ENDED_RESET)
        gone = self.client_for(self.student).get(f"/api/v1/labs/simulations/{session.id}/")
        self.assertIn("reset", str(gone.data))
        # No notice when students reset their own lab.
        self.assertFalse(Notification.objects.filter(kind=NotificationKind.LAB_RESET).exists())

    def test_resetting_twice_doesnt_stack_the_suffix(self):
        a = self.make()
        self.start(a)
        stu = self.client_for(self.student)
        stu.post(url(a, "reset"))
        stu.post(url(a, "reset"))
        names = list(Lab.objects.filter(owner=self.student).values_list("name", flat=True))
        self.assertEqual(len(names), 3)
        self.assertFalse(any(n.endswith(" (before reset) (before reset)") for n in names))

    def test_turned_in_work_cant_be_reset(self):
        a = self.make()
        self.start(a)
        stu = self.client_for(self.student)
        stu.post(url(a, "submit"))
        res = stu.post(url(a, "reset"))
        self.assertEqual(res.status_code, 400)
        self.assertIn("turned in", str(res.data))
        res = self.client_for(self.instructor).post(url(a, f"submissions/{self.student.pk}/reset"))
        self.assertEqual(res.status_code, 400)

    def test_nothing_to_reset_before_starting(self):
        a = self.make()
        self.assertEqual(self.client_for(self.student).post(url(a, "reset")).status_code, 400)
        res = self.client_for(self.instructor).post(url(a, f"submissions/{self.student.pk}/reset"))
        self.assertEqual(res.status_code, 400)

    def test_teachers_and_admins_reset_a_students_lab_and_the_student_is_told(self):
        a = self.make()
        for who in (self.instructor, self.co, self.admin):
            sub = self.start(a) if who is self.instructor else Submission.objects.get(assignment=a, student=self.student)
            before = sub.lab_id
            res = self.client_for(who).post(url(a, f"submissions/{self.student.pk}/reset"))
            self.assertEqual(res.status_code, 200, (who.email, res.data))
            sub.refresh_from_db()
            self.assertNotEqual(sub.lab_id, before)
        notes = Notification.objects.filter(recipient=self.student, kind=NotificationKind.LAB_RESET)
        self.assertTrue(notes.exists())
        self.assertIn("was reset", notes.first().title)

    def test_students_cant_reset_someone_elses_lab(self):
        a = self.make()
        self.start(a)
        res = self.client_for(self.other).post(url(a, f"submissions/{self.student.pk}/reset"))
        self.assertEqual(res.status_code, 403)

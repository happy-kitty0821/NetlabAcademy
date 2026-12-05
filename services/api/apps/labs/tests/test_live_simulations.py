"""
apps.labs.tests.test_live_simulations
-------------------------------------
Running labs belong to whoever started them, end when left idle, are
limited per person, and administrators can list and end them.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.courses.models import Assignment, AssignmentStatus, Course, Enrollment, Submission
from apps.labs.models import Lab
from apps.labs.services import simulation_adapter as adapter

TOPOLOGY = {
    "nodes": [
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "10.0.0.1/24"}]},
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []},
    ],
    "links": [
        {"id": "l1", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/1"},
    ],
}
SIMS = "/api/v1/labs/simulations/"
LIVE = "/api/v1/labs/live-simulations/"


class Base(TestCase):
    def setUp(self):
        adapter._sessions.clear()
        mk = User.objects.create_user
        self.ann = mk(email="ann@example.com", password="x", role=Role.STUDENT,
                      first_name="Ann", last_name="Lee")
        self.bob = mk(email="bob@example.com", password="x", role=Role.STUDENT)
        self.teacher = mk(email="teach@example.com", password="x", role=Role.INSTRUCTOR)
        self.admin = mk(email="admin@example.com", password="x", role=Role.ADMIN)

    def tearDown(self):
        adapter._sessions.clear()

    def as_user(self, user) -> APIClient:
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def start(self, user, **extra) -> str:
        res = self.as_user(user).post(SIMS, {**TOPOLOGY, **extra}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        return res.json()["id"]

    def idle(self, sid: str, seconds: float) -> None:
        adapter._sessions[sid].last_wall -= seconds


class OwnershipTests(Base):
    def test_only_the_owner_reaches_a_lab(self):
        sid = self.start(self.ann)
        self.assertEqual(self.as_user(self.ann).get(f"{SIMS}{sid}/live/").status_code, 200)
        for path in ("", "live/", "trace/", "configs/"):
            self.assertEqual(self.as_user(self.bob).get(f"{SIMS}{sid}/{path}").status_code, 404, path)
        res = self.as_user(self.bob).post(f"{SIMS}{sid}/cli/", {"device_id": "sw1", "command": "show version"},
                                          format="json")
        self.assertEqual(res.status_code, 404)

    def test_someone_else_cannot_stop_a_lab(self):
        sid = self.start(self.ann)
        self.assertEqual(self.as_user(self.bob).delete(f"{SIMS}{sid}/").status_code, 204)
        self.assertIn(sid, adapter._sessions)
        self.assertEqual(self.as_user(self.ann).delete(f"{SIMS}{sid}/").status_code, 204)
        self.assertNotIn(sid, adapter._sessions)
        # Stopped by its owner: no reason to give.
        res = self.as_user(self.ann).get(f"{SIMS}{sid}/live/")
        self.assertEqual(res.status_code, 404)
        self.assertIsNone(res.json()["error"]["detail"]["ended"])

    def test_saved_lab_is_recorded_when_the_caller_may_open_it(self):
        mine = Lab.objects.create(owner=self.ann, name="Mine", topology={})
        theirs = Lab.objects.create(owner=self.bob, name="Private", topology={})
        self.assertEqual(adapter._sessions[self.start(self.ann, lab_id=str(mine.id))].lab_id, str(mine.id))
        self.assertIsNone(adapter._sessions[self.start(self.ann, lab_id=str(theirs.id))].lab_id)
        self.assertIsNone(adapter._sessions[self.start(self.ann, lab_id="not-a-uuid")].lab_id)


class LifetimeTests(Base):
    def test_idle_lab_ends_and_says_why(self):
        old = self.start(self.ann)
        self.idle(old, adapter.IDLE_LIMIT_SECONDS + 5)
        recent = self.start(self.bob)          # starting any lab sweeps idle ones
        self.assertNotIn(old, adapter._sessions)
        self.assertIn(recent, adapter._sessions)
        res = self.as_user(self.ann).get(f"{SIMS}{old}/live/")
        self.assertEqual(res.status_code, 404)
        err = res.json()["error"]
        self.assertEqual(err["detail"]["ended"], "idle")
        self.assertIn("30 minutes without use", err["message"])

    def test_a_lab_in_use_is_not_idle(self):
        sid = self.start(self.ann)
        self.idle(sid, adapter.IDLE_LIMIT_SECONDS - 60)
        self.as_user(self.ann).get(f"{SIMS}{sid}/live/")      # the workspace polling
        self.idle(sid, 120)
        self.start(self.bob)
        self.assertIn(sid, adapter._sessions)

    def test_starting_one_too_many_ends_the_least_recently_used(self):
        first, second, third = (self.start(self.ann) for _ in range(3))
        self.idle(second, 600)
        self.idle(first, 60)
        fourth = self.start(self.ann)
        self.assertEqual(set(adapter._sessions), {first, third, fourth})
        res = self.as_user(self.ann).get(f"{SIMS}{second}/")
        self.assertEqual(res.json()["error"]["detail"]["ended"], "replaced")
        # Someone else's labs don't count.
        self.start(self.bob)
        self.assertEqual(len(adapter._sessions), 4)


class AdminTests(Base):
    def test_only_admins_see_running_labs(self):
        for user in (self.ann, self.teacher):
            self.assertEqual(self.as_user(user).get(LIVE).status_code, 403)
        self.assertEqual(APIClient().get(LIVE).status_code, 401)

    def test_list_shows_who_runs_what(self):
        course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.teacher)
        Enrollment.objects.create(course=course, student=self.ann)
        assignment = Assignment.objects.create(course=course, title="Lab 1", points=10,
                                               status=AssignmentStatus.PUBLISHED)
        lab = Lab.objects.create(owner=self.ann, name="Ann's lab 1", topology={})
        Submission.objects.create(assignment=assignment, student=self.ann, lab=lab)
        ann_sid = self.start(self.ann, lab_id=str(lab.id))
        bob_sid = self.start(self.bob)
        self.idle(bob_sid, 125)

        res = self.as_user(self.admin).get(LIVE)
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(body["idle_limit_minutes"], 30)
        self.assertEqual(body["per_user_limit"], 3)
        rows = {r["id"]: r for r in body["results"]}
        self.assertEqual(set(rows), {ann_sid, bob_sid})
        ann = rows[ann_sid]
        self.assertEqual(ann["owner"]["email"], "ann@example.com")
        self.assertEqual(ann["owner"]["full_name"], "Ann Lee")
        self.assertEqual(ann["lab"], {"id": str(lab.id), "name": "Ann's lab 1"})
        self.assertEqual(ann["assignment"]["title"], "Lab 1")
        self.assertEqual(ann["assignment"]["course"], "NET101")
        self.assertEqual((ann["device_count"], ann["link_count"]), (2, 1))
        self.assertIsNone(rows[bob_sid]["lab"])
        self.assertGreaterEqual(rows[bob_sid]["idle_seconds"], 125)

    def test_admin_ends_a_lab(self):
        sid = self.start(self.ann)
        self.assertEqual(self.as_user(self.teacher).delete(f"{LIVE}{sid}/").status_code, 403)
        self.assertEqual(self.as_user(self.admin).delete(f"{LIVE}{sid}/").status_code, 204)
        self.assertEqual(self.as_user(self.admin).delete(f"{LIVE}{sid}/").status_code, 404)
        res = self.as_user(self.ann).get(f"{SIMS}{sid}/live/")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json()["error"]["detail"]["ended"], "admin")
        self.assertIn("An administrator stopped this lab", res.json()["error"]["message"])

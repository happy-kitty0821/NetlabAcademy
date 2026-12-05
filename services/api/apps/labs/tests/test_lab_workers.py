"""
apps.labs.tests.test_lab_workers
--------------------------------
The main API with LAB_WORKERS = 2: labs start on the least busy worker, the
per-person limit spans workers, the admin list gathers every worker's labs,
and requests for a worker's lab reaching the main API are passed on.

The workers are played in-process: ``forward`` (the one place the main API
talks HTTP to a worker) is replaced by a test client request made with the
worker's settings and id prefix.  Each "worker" only sees labs carrying
its own prefix, as a real one would.
"""

from __future__ import annotations

from contextlib import contextmanager
from unittest import mock

from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import Role, User
from apps.labs.services import lab_workers
from apps.labs.services import simulation_adapter as adapter

TOPOLOGY = {
    "nodes": [{"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []}],
    "links": [],
}
SIMS = "/api/v1/labs/simulations/"


@contextmanager
def as_worker(i: int):
    old = adapter.SESSION_ID_PREFIX
    adapter.SESSION_ID_PREFIX = f"w{i}-"
    try:
        with override_settings(LAB_WORKER_INDEX=i):
            yield
    finally:
        adapter.SESSION_ID_PREFIX = old


class FakeWorkers:
    """Stands in for lab_workers.forward; records which worker got what."""

    def __init__(self, down=()):
        self.down = set(down)
        self.calls: list[tuple[int, str, str]] = []

    def __call__(self, i, method, path, headers, body=None, timeout=30):
        self.calls.append((i, method, path))
        if i in self.down:
            return None, "", b""
        extra = {f"HTTP_{k.upper().replace('-', '_')}": v for k, v in headers.items()
                 if k.lower() != "content-type"}
        with as_worker(i):
            res = APIClient().generic(method, path, data=body or b"",
                                      content_type=headers.get("Content-Type", "application/json"), **extra)
        return res.status_code, res.get("Content-Type", ""), res.content


@override_settings(LAB_WORKERS=2, LAB_WORKER_INDEX=None)
class MainAPITests(TestCase):
    def setUp(self):
        adapter._sessions.clear()
        mk = User.objects.create_user
        self.ann = mk(email="ann@example.com", password="x", role=Role.STUDENT)
        self.bob = mk(email="bob@example.com", password="x", role=Role.STUDENT)
        self.admin = mk(email="admin@example.com", password="x", role=Role.ADMIN)
        self.workers = FakeWorkers()
        patcher = mock.patch.object(lab_workers, "forward", self.workers)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        adapter._sessions.clear()

    def client_for(self, user) -> APIClient:
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")
        return client

    def start(self, user) -> str:
        res = self.client_for(user).post(SIMS, TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        return res.json()["id"]

    def test_labs_spread_over_workers(self):
        ids = [self.start(self.ann), self.start(self.bob), self.start(self.bob)]
        self.assertEqual([lab_workers.worker_of(i) for i in ids], [0, 1, 0])

    def test_requests_for_a_workers_lab_are_passed_on(self):
        sid = self.start(self.ann)
        self.workers.calls.clear()
        res = self.client_for(self.ann).get(f"{SIMS}{sid}/live/")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIn("devices", res.json())
        self.assertEqual(self.workers.calls, [(0, "GET", f"{SIMS}{sid}/live/")])
        # Still only the owner's.
        self.assertEqual(self.client_for(self.bob).get(f"{SIMS}{sid}/live/").status_code, 404)
        res = self.client_for(self.ann).post(f"{SIMS}{sid}/cli/", {"device_id": "sw1", "command": "enable"},
                                             format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["prompt"], "SW1#")

    def test_limit_counts_every_workers_labs(self):
        first = self.start(self.ann)            # worker 0
        self.start(self.bob)                    # worker 1
        second = self.start(self.ann)           # worker 0
        third = self.start(self.ann)            # worker 1
        adapter._sessions[first].last_wall -= 600
        fourth = self.start(self.ann)
        self.assertNotIn(first, adapter._sessions)
        self.assertTrue({second, third, fourth} <= set(adapter._sessions))
        res = self.client_for(self.ann).get(f"{SIMS}{first}/live/")
        self.assertEqual(res.json()["error"]["detail"]["ended"], "replaced")

    def test_admin_sees_and_ends_every_workers_labs(self):
        a, b = self.start(self.ann), self.start(self.bob)
        admin = self.client_for(self.admin)
        body = admin.get("/api/v1/labs/live-simulations/").json()
        self.assertEqual({r["id"] for r in body["results"]}, {a, b})
        self.assertEqual((body["workers"], body["workers_down"]), (2, []))
        self.assertEqual({r["owner"]["email"] for r in body["results"]}, {"ann@example.com", "bob@example.com"})

        self.assertEqual(admin.delete(f"/api/v1/labs/live-simulations/{b}/").status_code, 204)
        self.assertEqual(admin.delete(f"/api/v1/labs/live-simulations/{b}/").status_code, 404)
        res = self.client_for(self.bob).get(f"{SIMS}{b}/live/")
        self.assertEqual(res.json()["error"]["detail"]["ended"], "admin")

    def test_a_worker_down(self):
        self.workers.down = {0}
        sid = self.start(self.ann)
        self.assertEqual(lab_workers.worker_of(sid), 1)
        body = self.client_for(self.admin).get("/api/v1/labs/live-simulations/").json()
        self.assertEqual(body["workers_down"], [0])
        self.workers.down = {0, 1}
        res = self.client_for(self.ann).post(SIMS, TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 503)
        self.assertEqual(self.client_for(self.ann).get(f"{SIMS}{sid}/live/").status_code, 503)


class InternalEndpointTests(TestCase):
    def test_need_the_shared_key(self):
        for method in ("get", "delete"):
            path = "/api/v1/labs/internal/labs/" + ("x/" if method == "delete" else "")
            self.assertIn(getattr(APIClient(), method)(path).status_code, (401, 403))
            res = getattr(APIClient(), method)(path, HTTP_X_LAB_WORKER_KEY="wrong")
            self.assertIn(res.status_code, (401, 403))
        ok = APIClient().get("/api/v1/labs/internal/labs/", HTTP_X_LAB_WORKER_KEY=lab_workers.internal_key())
        self.assertEqual(ok.status_code, 200)

    def test_worker_ids_carry_its_number(self):
        with as_worker(3):
            user = User.objects.create_user(email="w@example.com", password="x")
            client = APIClient()
            client.force_authenticate(user=user)
            res = client.post(SIMS, TOPOLOGY, format="json")
        sid = res.json()["id"]
        self.assertTrue(sid.startswith("w3-"), sid)
        adapter.delete_session(sid)

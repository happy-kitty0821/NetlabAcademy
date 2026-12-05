"""
apps.labs.tests.test_lab_usage
------------------------------
Server usage for the administrators' Live labs page: the reading now, the
samples saved for history, and the history in buckets.
"""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.labs.models import UsageSample
from apps.labs.services import lab_workers
from apps.labs.services import simulation_adapter as adapter
from apps.labs.services import system_usage

TOPOLOGY = {
    "nodes": [{"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []}],
    "links": [],
}
USAGE = "/api/v1/labs/live-simulations/usage/"
HISTORY = USAGE + "history/"


class UsageTestCase(TestCase):
    def setUp(self):
        mk = User.objects.create_user
        self.student = mk(email="ann@example.com", password="x", role=Role.STUDENT)
        self.admin = mk(email="admin@example.com", password="x", role=Role.ADMIN)
        self.as_admin = APIClient()
        self.as_admin.force_authenticate(self.admin)
        self.started: list[str] = []
        # Count only this test's labs (other test modules leave some
        # running); theirs are put back afterwards.
        patcher = mock.patch.dict(adapter._sessions, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        for sid in self.started:
            adapter.delete_session(sid)

    def start_lab(self, user) -> str:
        client = APIClient()
        client.force_authenticate(user)
        res = client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.started.append(res.json()["id"])
        return res.json()["id"]


class UsageNowTests(UsageTestCase):
    def test_only_administrators(self):
        self.assertEqual(APIClient().get(USAGE).status_code, 401)
        client = APIClient()
        client.force_authenticate(self.student)
        self.assertEqual(client.get(USAGE).status_code, 403)
        self.assertEqual(client.get(HISTORY).status_code, 403)

    def test_machine_process_and_labs(self):
        self.start_lab(self.student)
        self.start_lab(self.student)
        body = self.as_admin.get(USAGE).json()
        self.assertEqual((body["labs"], body["people"], body["idle_labs"]), (2, 1, 0))
        self.assertEqual(body["devices"], 2)
        server = body["server"]
        self.assertGreater(server["memory_total"], server["memory_used"] > 0)
        self.assertTrue(0 <= server["cpu_percent"] <= 100)
        self.assertGreaterEqual(server["cpu_count"], 1)
        [api] = body["processes"]
        self.assertEqual((api["role"], api["up"], api["labs"]), ("api", True, 2))
        self.assertGreater(api["memory"], 0)
        self.assertEqual(body["workers_down"], [])


@override_settings(LAB_WORKERS=2, LAB_WORKER_INDEX=None)
class UsageWithWorkersTests(UsageTestCase):
    def test_each_worker_and_one_that_is_down(self):
        labs = [{"id": "w0-a", "owner_id": "1", "idle_seconds": 0, "device_count": 3, "worker": 0},
                {"id": "w0-b", "owner_id": "2", "idle_seconds": 900, "device_count": 4, "worker": 0}]

        def call(i, method, path, **kw):
            self.assertTrue(path.startswith(system_usage.INTERNAL_USAGE))
            self.assertTrue(kw.get("internal"))
            return 200, {"pid": 4000 + i, "cpu_percent": 12.5, "memory": 50_000_000}

        with mock.patch.object(lab_workers, "all_labs", return_value=(labs, [1])), \
                mock.patch.object(lab_workers, "call", side_effect=call) as called:
            body = self.as_admin.get(USAGE).json()
        self.assertEqual(called.call_count, 1, "worker 1 is down: not asked")
        self.assertEqual((body["labs"], body["people"], body["idle_labs"], body["devices"]), (2, 2, 1, 7))
        api, w0, w1 = body["processes"]
        self.assertEqual((api["role"], api["labs"]), ("api", None))
        self.assertEqual((w0["role"], w0["index"], w0["up"], w0["labs"], w0["cpu_percent"]),
                         ("worker", 0, True, 2, 12.5))
        self.assertEqual((w1["index"], w1["up"], w1["cpu_percent"], w1["memory"]), (1, False, None, None))
        self.assertEqual(body["workers_down"], [1])

    def test_a_workers_own_usage_needs_the_key(self):
        url = "/api/v1/labs/internal/usage/?key=live"
        self.assertEqual(APIClient().get(url).status_code, 403)
        res = APIClient().get(url, HTTP_X_LAB_WORKER_KEY=lab_workers.internal_key())
        self.assertEqual(res.status_code, 200)
        self.assertEqual(set(res.json()), {"pid", "cpu_percent", "memory"})


@override_settings(USAGE_SAMPLE_SECONDS=60, USAGE_KEEP_DAYS=90)
# As if a sampler were already running: requests made here mustn't start a
# real one (it would write to the test database a minute later).
@mock.patch.object(system_usage, "_sampler_started", True)
class SamplesTests(UsageTestCase):
    def test_record_saves_one_and_skips_a_second_too_soon(self):
        self.start_lab(self.student)
        sample = system_usage.record()
        self.assertIsNotNone(sample)
        self.assertEqual((sample.labs, sample.people), (1, 1))
        self.assertGreater(sample.memory_total, 0)
        self.assertEqual(sample.processes[0]["role"], "api")
        # Another API process (or a quick second call) doesn't save a duplicate.
        self.assertIsNone(system_usage.record())
        self.assertEqual(UsageSample.objects.count(), 1)

    def test_old_samples_are_deleted(self):
        old = UsageSample.objects.create(at=timezone.now() - timedelta(days=91))
        kept = UsageSample.objects.create(at=timezone.now() - timedelta(days=89))
        system_usage.record()
        ids = set(UsageSample.objects.values_list("id", flat=True))
        self.assertNotIn(old.id, ids)
        self.assertIn(kept.id, ids)



@mock.patch.object(system_usage, "_sampler_started", False)
class SamplerStartTests(TestCase):
    def test_off_in_lab_workers_and_when_zero(self):
        with mock.patch.object(system_usage.threading, "Thread") as thread:
            with override_settings(LAB_WORKER_INDEX=0, USAGE_SAMPLE_SECONDS=60):
                system_usage.start_sampler()
            with override_settings(LAB_WORKER_INDEX=None, USAGE_SAMPLE_SECONDS=0):
                system_usage.start_sampler()
        thread.assert_not_called()

    def test_starts_once_in_the_main_api(self):
        with mock.patch.object(system_usage.threading, "Thread") as thread, \
                override_settings(LAB_WORKER_INDEX=None, USAGE_SAMPLE_SECONDS=60):
            system_usage.start_sampler()
            system_usage.start_sampler()
        thread.assert_called_once()
        self.assertEqual(thread.call_args.kwargs["name"], "usage-sampler")


class HistoryTests(UsageTestCase):
    def sample(self, minutes_ago, labs, cpu, people=1, mem=40.0):
        UsageSample.objects.create(at=timezone.now() - timedelta(minutes=minutes_ago),
                                   labs=labs, people=people, cpu_percent=cpu, memory_percent=mem)

    def test_buckets_peaks_and_gaps(self):
        self.sample(30, labs=4, cpu=20)
        self.sample(30.2, labs=6, cpu=40, people=3)     # same minute bucket as the one above, mostly
        self.sample(5, labs=2, cpu=10)
        body = self.as_admin.get(HISTORY + "?range=1h").json()
        self.assertEqual(body["bucket_seconds"], 60)
        points = body["points"]
        self.assertIn(len(points), (61, 62))
        filled = [p for p in points if p["labs"] is not None]
        self.assertGreaterEqual(len(filled), 2)
        self.assertTrue(any(p["labs"] is None for p in points), "gaps stay empty")
        self.assertEqual(body["peak"]["labs"], 6)
        self.assertEqual(body["peak"]["people"], 3)
        top = max(filled, key=lambda p: p["labs"])
        self.assertLessEqual(top["cpu_percent"], top["cpu_max"])
        self.assertEqual(max(p["cpu_max"] for p in filled), 40)

    def test_ranges_and_old_samples_out_of_range(self):
        self.sample(60 * 30, labs=9, cpu=50)            # 30 hours ago
        day = self.as_admin.get(HISTORY + "?range=24h").json()
        self.assertIsNone(day["peak"])
        week = self.as_admin.get(HISTORY + "?range=7d").json()
        self.assertEqual(week["peak"]["labs"], 9)
        self.assertEqual(week["bucket_seconds"], 3600)
        for r in ("30d", "90d"):
            self.assertEqual(self.as_admin.get(HISTORY + f"?range={r}").status_code, 200)

    def test_unknown_range(self):
        res = self.as_admin.get(HISTORY + "?range=1y")
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["error"]["code"], "invalid")

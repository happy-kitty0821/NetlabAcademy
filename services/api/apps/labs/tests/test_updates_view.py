"""
apps.labs.tests.test_updates_view
---------------------------------
/updates/: the workspace's live state, lab log and packet trace in one
request, each read from where the workspace got to last time.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.labs.services import simulation_adapter as adapter

TOPOLOGY = {
    "nodes": [
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "10.0.0.1/24"}]},
        {"id": "pc2", "model": "host", "hostname": "PC2", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "10.0.0.2/24"}]},
    ],
    "links": [
        {"id": "l1", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l2", "device_a": "pc2", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/2"},
    ],
}


class UpdatesViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="sam@example.com", password="x")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.sid = res.json()["id"]
        self.base = f"/api/v1/labs/simulations/{self.sid}"

    def tearDown(self):
        adapter.delete_session(self.sid)

    def updates(self, syslog_since=0, trace_since=0, client=None) -> dict:
        res = (client or self.client).get(
            f"{self.base}/updates/?syslog_since={syslog_since}&trace_since={trace_since}")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def cli(self, device, *commands):
        for command in commands:
            res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command},
                                   format="json")
            self.assertEqual(res.status_code, 200, res.content)

    def test_same_shapes_as_the_separate_endpoints(self):
        body = self.updates()
        live = self.client.get(f"{self.base}/live/").json()
        self.assertEqual(set(body["live"]), set(live))
        self.assertEqual(body["live"]["devices"]["sw1"]["hostname"], "SW1")
        self.assertEqual(set(body["syslog"]), {"entries", "last_seq"})
        self.assertEqual(set(body["trace"]), {"trace", "next", "start"})

    def test_reads_on_from_the_cursors(self):
        first = self.updates()
        seq, nxt = first["syslog"]["last_seq"], first["trace"]["next"]

        self.cli("pc1", "ping 10.0.0.2")
        self.cli("sw1", "enable", "configure terminal", "interface Fa0/2", "shutdown", "end")

        second = self.updates(seq, nxt)
        self.assertTrue(second["trace"]["trace"], "the ping's frames")
        self.assertEqual(second["trace"]["start"], nxt)
        self.assertTrue(any("Fa0/2" in e["message"] or "FastEthernet0/2" in e["message"]
                            for e in second["syslog"]["entries"]), second["syslog"]["entries"])
        self.assertEqual(second["live"]["links"]["l2"]["state"], "admin-down")

        # Nothing new since: nothing returned again.
        third = self.updates(second["syslog"]["last_seq"], second["trace"]["next"])
        self.assertEqual(third["syslog"]["entries"], [])
        self.assertEqual(third["trace"]["trace"], [])

    def test_bad_cursor_is_a_400(self):
        res = self.client.get(f"{self.base}/updates/?trace_since=abc")
        self.assertEqual(res.status_code, 400)

    def test_someone_elses_lab_is_a_404(self):
        other = APIClient()
        other.force_authenticate(user=User.objects.create_user(email="eve@example.com", password="x"))
        self.assertEqual(other.get(f"{self.base}/updates/").status_code, 404)

    def test_ended_lab_says_why(self):
        adapter.end_session(self.sid, adapter.ENDED_BY_ADMIN)
        res = self.client.get(f"{self.base}/updates/")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json()["error"]["detail"]["ended"], "admin")

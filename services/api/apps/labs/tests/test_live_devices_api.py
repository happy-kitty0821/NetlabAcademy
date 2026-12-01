"""
apps.labs.tests.test_live_devices_api
-------------------------------------
Adding a device to a running lab (POST devices/) and taking one out
(DELETE devices/<id>/), as the canvas does when a device is dropped or
deleted while the lab runs.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User


TOPOLOGY = {
    "nodes": [
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.1/24"}]},
    ],
    "links": [
        {"id": "l1", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/1"},
    ],
}

PC2 = {"id": "pc2", "model": "host", "hostname": "PC2", "catalogId": "cisco-pc",
       "interfaces": [{"name": "eth0", "ip": "192.168.1.2/24"}]}


class LiveDevicesTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(
            email="student@example.com", password="secret123",
            first_name="Sam", last_name="Student",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.session_id = res.json()["id"]
        self.base = f"/api/v1/labs/simulations/{self.session_id}"

    def ping(self) -> str:
        return self.client.post(f"{self.base}/cli/", {"device_id": "pc1", "command": "ping 192.168.1.2"},
                                format="json").json()["output"]

    def test_add_cable_and_remove_a_device(self):
        res = self.client.post(f"{self.base}/devices/", PC2, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json(), {"id": "pc2", "config_errors": []})
        res = self.client.post(f"{self.base}/links/", {
            "id": "l2", "device_a": "pc2", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/2",
        }, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        # SW1's new port goes through spanning-tree listening / learning first.
        from apps.labs.services import simulation_adapter as adapter
        adapter.get_session(self.session_id).simulation.advance_time(30)
        self.assertIn("Success rate is 100 percent", self.ping())
        self.assertIn("pc2", self.client.get(f"{self.base}/live/").json()["devices"])

        self.assertEqual(self.client.delete(f"{self.base}/devices/pc2/").status_code, 204)
        live = self.client.get(f"{self.base}/live/").json()
        self.assertNotIn("pc2", live["devices"])
        self.assertNotIn("l2", live["links"])
        self.assertIn("Success rate is 0 percent", self.ping())

    def test_a_new_switch_starts_unconfigured(self):
        sw2 = {"id": "sw2", "model": "switch", "hostname": "SW2", "catalogId": "cisco-2960", "interfaces": []}
        self.assertEqual(self.client.post(f"{self.base}/devices/", sw2, format="json").status_code, 201)
        out = self.client.post(f"{self.base}/cli/", {"device_id": "sw2", "command": "show vlan brief"},
                               format="json").json()["output"]
        self.assertIn("Fa0/1", out)

    def test_bad_requests(self):
        self.assertEqual(self.client.post(f"{self.base}/devices/", {**PC2, "id": "pc1"},
                                          format="json").status_code, 400)       # id taken
        self.assertEqual(self.client.post(f"{self.base}/devices/", {"id": "x"},
                                          format="json").status_code, 400)       # not a node
        self.assertEqual(self.client.delete(f"{self.base}/devices/nope/").status_code, 404)

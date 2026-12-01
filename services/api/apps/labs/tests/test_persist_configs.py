"""
apps.labs.tests.test_persist_configs
------------------------------------
Device configurations survive Stop / Start: the workspace reads
``configs/`` when the lab stops and sends each device's state back as the
node's ``config`` when it starts again.  Routers and switches keep what
``write memory`` saved; VLANs, server services and PC addressing are kept
as they are.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User


def topology(configs: dict | None = None, dhcp_pc: bool = False) -> dict:
    configs = configs or {}
    nodes = [
        {"id": "r1", "model": "router", "hostname": "R1", "catalogId": "cisco-2911", "interfaces": []},
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc", "interfaces": []},
    ]
    for node in nodes:
        if node["id"] in configs:
            node["config"] = configs[node["id"]]
    if dhcp_pc:
        nodes[2]["dhcp"] = True
    return {"nodes": nodes, "links": [
        {"id": "l1", "device_a": "r1", "interface_a": "Gi0/0", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l2", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/2"},
    ]}


class PersistConfigsTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(
            email="student@example.com", password="secret123",
            first_name="Sam", last_name="Student",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=user)

    def start(self, doc: dict) -> str:
        res = self.client.post("/api/v1/labs/simulations/", doc, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.created = res.json()
        return f"/api/v1/labs/simulations/{self.created['id']}"

    def cli(self, base: str, device: str, *commands: str) -> str:
        out = ""
        for command in commands:
            res = self.client.post(f"{base}/cli/", {"device_id": device, "command": command},
                                   format="json")
            self.assertEqual(res.status_code, 200, res.content)
            out = res.json()["output"]
        return out

    def configs(self, base: str) -> dict:
        res = self.client.get(f"{base}/configs/")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["devices"]

    def test_saved_config_survives_stop_and_start(self):
        base = self.start(topology())
        self.cli(base, "r1", "", "enable", "configure terminal", "hostname EDGE",
                 "interface g0/0", "ip address 192.168.10.1 255.255.255.0", "no shutdown",
                 "ip dhcp pool LAN", "network 192.168.10.0 255.255.255.0",
                 "default-router 192.168.10.1", "end", "write memory")
        self.cli(base, "r1", "configure terminal", "hostname UNSAVED", "end")
        self.cli(base, "sw1", "", "enable", "configure terminal", "vlan 10", "name USERS", "end")
        self.cli(base, "pc1", "", "ipconfig /renew")
        saved = self.configs(base)
        self.assertIn("hostname EDGE", saved["r1"]["startup_config"])
        self.assertIsNone(saved["sw1"]["startup_config"])          # never saved
        self.assertIn({"id": 10, "name": "USERS", "shutdown": False, "suspended": False},
                      saved["sw1"]["vlans"])                         # vlan.dat: kept anyway
        self.assertTrue(saved["pc1"]["dhcp"])

        # Stop, then Start with what the devices kept
        base = self.start(topology(saved, dhcp_pc=True))
        self.assertEqual(self.created["config_errors"], {})
        run = self.cli(base, "r1", "", "enable", "show running-config")
        self.assertIn("hostname EDGE", run)
        self.assertNotIn("UNSAVED", run)
        self.assertIn("USERS", self.cli(base, "sw1", "", "enable", "show vlan brief"))
        # PC1 asked R1's pool for an address again
        self.assertIn("192.168.10.", self.cli(base, "pc1", "", "ipconfig"))

    def test_bad_saved_lines_are_reported(self):
        base = self.start(topology({"r1": {"startup_config": "hostname OK\nfrobnicate\n"}}))
        self.assertEqual(list(self.created["config_errors"]), ["r1"])
        self.assertIn("frobnicate", self.created["config_errors"]["r1"][0])
        self.assertIn("hostname OK", self.cli(base, "r1", "", "enable", "show running-config"))

    def test_config_must_be_an_object_of_bounded_text(self):
        for bad in ("text", {"startup_config": 5}, {"startup_config": "x" * (256 * 1024 + 1)}):
            res = self.client.post("/api/v1/labs/simulations/", topology({"r1": bad}), format="json")
            self.assertEqual(res.status_code, 400, bad if isinstance(bad, str) else str(bad)[:40])

    def test_unknown_session(self):
        self.assertEqual(self.client.get("/api/v1/labs/simulations/nope/configs/").status_code, 404)

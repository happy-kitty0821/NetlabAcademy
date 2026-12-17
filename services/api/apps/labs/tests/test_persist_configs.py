"""
apps.labs.tests.test_persist_configs
------------------------------------
Device configurations survive Stop / Start: the workspace reads
``configs/`` when the lab stops and sends each device's state back as the
node's ``config`` when it starts again.  Routers and switches keep what
``write memory`` saved and their flash files; VLANs, server services and PC addressing are kept
as they are.
"""

from __future__ import annotations

import json

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.labs.services import simulation_adapter as adapter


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

    def test_ssh_key_and_flash_files_survive_stop_and_start(self):
        base = self.start(topology())
        self.cli(base, "r1", "", "enable", "configure terminal", "hostname EDGE", "ip domain-name lab.local",
                 "crypto key generate rsa modulus 1024", "end", "write memory",
                 "copy running-config flash:backup.cfg", "")
        saved = self.configs(base)["r1"]
        self.assertEqual(saved["rsa"], {"modulus": 1024})
        self.assertEqual(saved["flash"][0]["name"], "backup.cfg")

        base = self.start(topology({"r1": saved}))
        self.assertEqual(self.created["config_errors"], {})
        self.assertIn("EDGE.lab.local", self.cli(base, "r1", "", "enable", "show crypto key mypubkey rsa"))
        self.assertIn("backup.cfg", self.cli(base, "r1", "dir flash:"))
        # ... and are there to keep again at the next Stop.
        self.assertEqual(self.configs(base)["r1"]["rsa"], {"modulus": 1024})

    def snmp_lab(self) -> dict:
        """A router and the Server, each with an SNMPv3 user; what they keep."""
        doc = topology()
        doc["nodes"].append({"id": "srv1", "model": "host", "hostname": "SRV1", "catalogId": "cisco-server",
                             "interfaces": []})
        base = self.start(doc)
        self.cli(base, "r1", "", "enable", "configure terminal", "snmp-server group OPS v3 priv",
                 "snmp-server user mon OPS v3 auth sha Auth-Pass-1 priv aes 128 Priv-Pass-1",
                 "snmp-server user plain OPS v3", "end", "write memory")
        res = self.client.put(f"{base}/devices/srv1/services/", {"snmp": {"enabled": True, "users": [
            {"name": "mon", "auth": "sha", "auth_password": "Auth-Pass-1",
             "priv": "aes128", "priv_password": "Priv-Pass-1"}]}}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.base = base
        return self.configs(base)

    def users(self, base: str) -> tuple[dict, dict]:
        sim = adapter.get_session(base.rsplit("/", 1)[1]).simulation
        return (sim.topology.devices["r1"].config.snmp.users, sim.get_host("srv1").services.snmp.users)

    def restart(self, saved: dict) -> str:
        doc = topology(saved)
        doc["nodes"].append({"id": "srv1", "model": "host", "hostname": "SRV1", "catalogId": "cisco-server",
                             "interfaces": [], "config": saved["srv1"]})
        return self.start(doc)

    def test_snmp_v3_users_survive_with_their_keys_encrypted(self):
        from simulator_core.l3.snmp import key_hash
        saved = self.snmp_lab()
        text = json.dumps(saved)
        secrets = [key_hash("sha", "Auth-Pass-1"), key_hash("aes128", "Priv-Pass-1"), "Auth-Pass-1", "_hash\": \""]
        self.assertFalse(any(s in text for s in secrets), "a key is readable in the API's answer")
        # Unchanged users give the same text, so the lab doesn't look changed.
        self.assertTrue(self.configs(self.base) == saved)
        before = self.users(self.base)
        self.assertEqual(before[0]["mon"].auth_hash, secrets[0])

        base = self.restart(saved)
        self.assertEqual(self.created["config_errors"], {})
        self.assertFalse(any(s in self.client.get(f"{base}/configs/").content.decode() for s in secrets))
        self.assertTrue(self.users(base) == before)

    def test_labs_saved_with_bare_hashes_still_load(self):
        saved = self.snmp_lab()
        for users in (saved["r1"]["snmp_users"], saved["srv1"]["services"]["snmp"]["users"]):
            users[0].pop("key")
            users[0].update(auth_hash="a" * 32, priv_hash="b" * 32)
        base = self.restart(saved)
        self.assertEqual(self.created["config_errors"], {})
        self.assertEqual([u["mon"].auth_hash for u in self.users(base)], ["a" * 32] * 2)
        self.assertNotIn("a" * 32, self.client.get(f"{base}/configs/").content.decode())

    def test_unreadable_keys_lose_the_user_and_nothing_else(self):
        saved = self.snmp_lab()
        with self.settings(SECRET_KEY="another-key"):
            base = self.restart(saved)
        for device in ("r1", "srv1"):
            self.assertIn("snmp user mon: its saved key can't be read", self.created["config_errors"][device][0])
        router, server = self.users(base)
        self.assertEqual((list(router), list(server)), (["plain"], []))
        self.assertTrue(self.client.get(f"{base}/devices/srv1/services/").json()["snmp"]["enabled"])
        # A key moved to another user's name, or damaged, is refused too.
        for change in ({"name": "other"}, {"key": "x"}, {"key": 5}):
            moved = json.loads(json.dumps(saved))
            moved["r1"]["snmp_users"][0].update(change)
            self.restart(moved)
            self.assertIn("can't be read", self.created["config_errors"]["r1"][0])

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

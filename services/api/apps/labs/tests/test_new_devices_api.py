"""
apps.labs.tests.test_new_devices_api
------------------------------------
The Catalyst 9300-48P, ISR 4331 and ASR 1001-X from the device catalog:
their ports, capabilities and platform, and a running lab across them.

    PC1 ── Gi1/0/1 9300 Te1/1/1 ── Te0/0/0 ASR Gi0/0/5 ── Gi0/0/2 ISR Gi0/0/1 ── PC2
"""

from __future__ import annotations

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.labs.services import simulation_adapter as adapter


def _node(node_id, model, catalog_id):
    return {"id": node_id, "model": model, "hostname": node_id.upper(), "catalogId": catalog_id,
            "interfaces": []}


class CatalogTests(SimpleTestCase):
    def test_catalyst_9300_48p(self):
        device = adapter.build_device(_node("sw", "switch", "cisco-9300"))
        names = list(device.interfaces)
        self.assertEqual([n for n in names if n.startswith("Gi")], [f"Gi1/0/{i}" for i in range(1, 49)])
        self.assertEqual([n for n in names if n.startswith("Te")], [f"Te1/1/{i}" for i in range(1, 9)])
        self.assertEqual(device.interfaces["Gi1/0/48"].speed_kbps, 1_000_000)
        self.assertEqual(device.interfaces["Te1/1/8"].speed_kbps, 10_000_000)
        self.assertTrue(device.supports_svi and device.supports_l3_routing)
        self.assertEqual((device.platform, device.stp_mode), ("C9300", "rapid-pvst"))

    def test_isr_4331(self):
        device = adapter.build_device(_node("r", "router", "cisco-isr4331"))
        self.assertEqual(list(device.interfaces), ["Gi0/0/0", "Gi0/0/1", "Gi0/0/2"])
        self.assertEqual(device.platform, "ISR4331")

    def test_asr_1001x(self):
        device = adapter.build_device(_node("r", "router", "cisco-asr1001x"))
        self.assertEqual(list(device.interfaces),
                         [f"Gi0/0/{i}" for i in range(6)] + ["Te0/0/0", "Te0/0/1"])
        self.assertEqual(device.interfaces["Te0/0/1"].speed_kbps, 10_000_000)
        self.assertEqual(device.platform, "ASR1001X")


TOPOLOGY = {
    "nodes": [
        _node("sw", "switch", "cisco-9300"),
        _node("asr", "router", "cisco-asr1001x"),
        _node("isr", "router", "cisco-isr4331"),
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "10.0.10.10/24", "gateway": "10.0.10.1"}]},
        {"id": "pc2", "model": "host", "hostname": "PC2", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.10/24", "gateway": "192.168.1.1"}]},
    ],
    "links": [
        {"id": "l1", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw", "interface_b": "Gi1/0/1"},
        {"id": "l2", "device_a": "sw", "interface_a": "Te1/1/1", "device_b": "asr", "interface_b": "Te0/0/0"},
        {"id": "l3", "device_a": "asr", "interface_a": "Gi0/0/5", "device_b": "isr", "interface_b": "Gi0/0/2"},
        {"id": "l4", "device_a": "isr", "interface_a": "Gi0/0/1", "device_b": "pc2", "interface_b": "eth0"},
    ],
}

CONFIG = {
    "sw": ["ip routing", "vlan 10", "vlan 99", "exit",
           "interface gi1/0/1", "switchport mode access", "switchport access vlan 10",
           "interface te1/1/1", "switchport mode access", "switchport access vlan 99", "exit",
           "interface vlan 10", "ip address 10.0.10.1 255.255.255.0", "no shutdown",
           "interface vlan 99", "ip address 10.0.99.1 255.255.255.0", "no shutdown", "exit",
           "ip route 0.0.0.0 0.0.0.0 10.0.99.2"],
    "asr": ["interface te0/0/0", "ip address 10.0.99.2 255.255.255.0", "no shutdown",
            "interface gi0/0/5", "ip address 172.16.0.1 255.255.255.252", "no shutdown", "exit",
            "ip route 10.0.0.0 255.255.0.0 10.0.99.1",
            "ip route 192.168.1.0 255.255.255.0 172.16.0.2"],
    "isr": ["interface gi0/0/2", "ip address 172.16.0.2 255.255.255.252", "no shutdown",
            "interface gi0/0/1", "ip address 192.168.1.1 255.255.255.0", "no shutdown", "exit",
            "ip route 0.0.0.0 0.0.0.0 172.16.0.1"],
}


class RunningLabTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(email="devices@example.com", password="Str0ng-Lab-Passw0rd!")
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.sid = res.json()["id"]
        self.addCleanup(adapter.delete_session, self.sid)
        self.base = f"/api/v1/labs/simulations/{self.sid}"
        for device, lines in CONFIG.items():
            for command in ["", "enable", "configure terminal", *lines, "end"]:
                self.assertNotIn("%", self.cli(device, command), (device, command))
        adapter._sessions[self.sid].last_wall -= 60      # a minute passes

    def cli(self, device, command):
        res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["output"]

    def test_ping_across_the_new_devices(self):
        for command in ["", "enable"]:
            self.cli("pc1", command)
        self.assertIn("!!!!!", self.cli("pc1", "ping 192.168.1.10"))

    def test_each_says_what_it_is(self):
        self.assertIn("cisco C9300-48P", self.cli("sw", "show version"))
        self.assertIn("cisco ASR1001-X", self.cli("asr", "show version"))
        self.assertIn("cisco ISR4331/K9", self.cli("isr", "show version"))

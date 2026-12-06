"""
apps.labs.tests.test_ip_phone_api
---------------------------------
An IP phone in a running lab: built from the "ip-phone" catalog entry with
its SW and PC ports, given its voice VLAN over CDP as lab time passes, and
shown in the live state; its address is not edited (DHCP only).

    R1 Gi0/0 (10.150.0.1, DHCP) ── Fa0/3 SW1 Fa0/1 ── SW PHONE1 PC ── PC1
                                  (VLAN 150)  (access 10, voice 150)
"""

from __future__ import annotations

from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.labs.services import simulation_adapter as adapter

TOPOLOGY = {
    "nodes": [
        {"id": "r1", "model": "router", "hostname": "R1", "catalogId": "cisco-2911",
         "interfaces": [{"name": "Gi0/0", "ip": "10.150.0.1/24"}]},
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []},
        {"id": "ph1", "model": "host", "hostname": "PHONE1", "catalogId": "ip-phone",
         "interfaces": [], "dhcp": True},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc", "interfaces": []},
    ],
    "links": [
        {"id": "l1", "device_a": "r1", "interface_a": "Gi0/0", "device_b": "sw1", "interface_b": "Fa0/3"},
        {"id": "l2", "device_a": "ph1", "interface_a": "SW", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l3", "device_a": "pc1", "interface_a": "eth0", "device_b": "ph1", "interface_b": "PC"},
    ],
}


class PhoneCatalogTests(SimpleTestCase):
    def test_two_named_gigabit_ports(self):
        device = adapter.build_device(TOPOLOGY["nodes"][2])
        self.assertTrue(device.is_phone)
        self.assertEqual(list(device.interfaces), ["SW", "PC"])
        self.assertTrue(all(i.speed_kbps == 1_000_000 for i in device.interfaces.values()))


class PhoneInLabTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(email="phone@example.com", password="Str0ng-Lab-Passw0rd!")
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.sid = res.json()["id"]
        self.base = f"/api/v1/labs/simulations/{self.sid}"
        self.addCleanup(adapter.delete_session, self.sid)
        for device, lines in (
            ("sw1", ["vlan 10", "vlan 150", "interface fa0/1", "switchport mode access",
                     "switchport access vlan 10", "switchport voice vlan 150",
                     "interface fa0/3", "switchport mode access", "switchport access vlan 150"]),
            ("r1", ["ip dhcp pool VOICE", "network 10.150.0.0 255.255.255.0",
                    "default-router 10.150.0.1"]),
        ):
            for command in ["", "enable", "configure terminal", *lines, "end"]:
                self.cli(device, command)

    def cli(self, device, command):
        res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["output"]

    def let_time_pass(self, seconds):
        adapter._sessions[self.sid].last_wall -= seconds

    def test_voice_vlan_and_address_in_the_live_state(self):
        # The phone moved to VLAN 150 as soon as the switch port got it, and
        # asked there before R1 had its pool; its next try finds the pool.
        self.let_time_pass(40)
        phone = self.client.get(f"{self.base}/live/").json()["devices"]["ph1"]
        self.assertEqual(phone["phone"]["voice_vlan"], 150)
        self.assertEqual(phone["phone"]["dhcp"], "bound")
        self.assertEqual(phone["phone"]["registration"], "no tftp")
        self.assertEqual(phone["ip"], "10.150.0.2/24")
        self.assertIn("SEP", self.cli("sw1", "show cdp neighbors"))
        status = self.cli("ph1", "status")
        self.assertIn("150 (from CDP: SW1 FastEthernet0/1)", status)

    def test_addressing_is_dhcp_only(self):
        res = self.client.patch(f"{self.base}/devices/ph1/",
                                {"addressing": {"mode": "static", "ip": "10.150.0.9/24"}}, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn("DHCP", res.json()["error"]["message"])
        res = self.client.patch(f"{self.base}/devices/ph1/", {"hostname": "DESK-1"}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["hostname"], "DESK-1")

    def test_stopping_keeps_nothing(self):
        self.let_time_pass(2)
        configs = self.client.get(f"{self.base}/configs/").json()["devices"]
        self.assertEqual(configs["ph1"], {"ip": None, "gateway": None, "dns": None, "dhcp": True})

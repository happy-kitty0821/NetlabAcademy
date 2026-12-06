"""
apps.labs.tests.test_call_server_api
------------------------------------
Two IP phones and a call server (telephony-service on R1) in a running lab:
they register as lab time passes, the live state shows each phone's screen,
and the phone panel's keys (POST .../devices/<id>/phone/) make a call.

    R1 Gi0/0 (10.150.0.1: DHCP, option 150, CME) ── Fa0/3 SW1 Fa0/1 ── PHONE1
                                                              Fa0/2 ── PHONE2
"""

from __future__ import annotations

from django.test import TestCase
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
        {"id": "ph2", "model": "host", "hostname": "PHONE2", "catalogId": "ip-phone",
         "interfaces": [], "dhcp": True},
    ],
    "links": [
        {"id": "l1", "device_a": "r1", "interface_a": "Gi0/0", "device_b": "sw1", "interface_b": "Fa0/3"},
        {"id": "l2", "device_a": "ph1", "interface_a": "SW", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l3", "device_a": "ph2", "interface_a": "SW", "device_b": "sw1", "interface_b": "Fa0/2"},
    ],
}

SWITCH = ["vlan 10", "vlan 150", "interface range fa0/1 - 2", "switchport mode access",
          "switchport access vlan 10", "switchport voice vlan 150", "spanning-tree portfast",
          "interface fa0/3", "switchport mode access", "switchport access vlan 150",
          "spanning-tree portfast"]
ROUTER = ["ip dhcp excluded-address 10.150.0.1", "ip dhcp pool VOICE",
          "network 10.150.0.0 255.255.255.0", "default-router 10.150.0.1",
          "option 150 ip 10.150.0.1", "exit",
          "telephony-service", "max-ephones 2", "max-dn 2",
          "ip source-address 10.150.0.1 port 2000", "auto assign 1 to 2", "exit",
          "ephone-dn 1", "number 1001", "exit", "ephone-dn 2", "number 1002", "exit"]


class CallServerInLabTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(email="voice@example.com", password="Str0ng-Lab-Passw0rd!")
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.sid = res.json()["id"]
        self.base = f"/api/v1/labs/simulations/{self.sid}"
        self.addCleanup(adapter.delete_session, self.sid)
        for device, lines in (("sw1", SWITCH), ("r1", ROUTER)):
            for command in ["", "enable", "configure terminal", *lines, "end"]:
                self.cli(device, command)
        adapter._sessions[self.sid].last_wall -= 45

    def cli(self, device, command):
        res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["output"]

    def live(self, device):
        return self.client.get(f"{self.base}/live/").json()["devices"][device]["phone"]

    def press(self, device, **body):
        return self.client.post(f"{self.base}/devices/{device}/phone/", body, format="json")

    def test_phones_register_and_show_their_lines(self):
        p1, p2 = self.live("ph1"), self.live("ph2")
        self.assertEqual(p1["registration"], "registered", p1["registration_text"])
        self.assertEqual(p2["registration"], "registered")
        self.assertEqual(p1["call_server"], "10.150.0.1")
        self.assertEqual(sorted([p1["lines"][0]["number"], p2["lines"][0]["number"]]),
                         ["1001", "1002"])
        self.assertNotIn("connected_for", p1)
        self.assertIn("REGISTERED", self.cli("r1", "show ephone registered"))

    def test_keys_make_a_call(self):
        other = self.live("ph2")["lines"][0]["number"]
        res = self.press("ph1", action="dial", number=other)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["phone"]["state"], "ringback")
        self.assertEqual(self.live("ph2")["state"], "ringing")
        res = self.press("ph2", action="answer")
        self.assertEqual(res.json()["phone"]["state"], "connected")
        self.assertEqual(res.json()["phone"]["connected_for"], 0)
        p1 = self.live("ph1")
        self.assertEqual(p1["state"], "connected")
        self.assertGreater(p1["rtp_received"], 0)
        self.assertEqual(self.press("ph1", action="onhook").json()["phone"]["state"], "onhook")
        self.assertEqual(self.live("ph2")["notice"], "Call ended")

    def test_keypad_one_key_at_a_time(self):
        other = self.live("ph2")["lines"][0]["number"]
        for key in other:
            self.assertEqual(self.press("ph1", action="press", key=key).status_code, 200)
        self.assertEqual(self.live("ph2")["state"], "ringing")

    def test_bad_requests(self):
        self.assertEqual(self.press("ph1", action="fly").status_code, 400)
        self.assertEqual(self.press("ph1", action="press", key="x").status_code, 400)
        self.assertEqual(self.press("sw1", action="offhook").status_code, 404)
        self.assertEqual(self.press("nope", action="offhook").status_code, 404)

"""
apps.labs.tests.test_cucm_api
-----------------------------
The CUCM appliance in a running lab: the CUCM Administration endpoint
(GET / PUT / POST .../devices/<id>/cucm/), phones registering with it and
calling each other, its live summary, and its configuration kept when the
lab stops.

    R1 Gi0/0 (10.150.0.1: DHCP, option 150 → CUCM) ── Fa0/3 SW1 Fa0/1 ── PHONE1
    CUCM 10.150.0.10 ─────────────────────────────── Fa0/4     Fa0/2 ── PHONE2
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
        {"id": "cucm", "model": "host", "hostname": "CUCM", "catalogId": "cisco-cucm",
         "interfaces": [{"name": "eth0", "ip": "10.150.0.10/24", "gateway": "10.150.0.1"}]},
        {"id": "ph1", "model": "host", "hostname": "PHONE1", "catalogId": "ip-phone",
         "interfaces": [], "dhcp": True},
        {"id": "ph2", "model": "host", "hostname": "PHONE2", "catalogId": "ip-phone",
         "interfaces": [], "dhcp": True},
    ],
    "links": [
        {"id": "l1", "device_a": "r1", "interface_a": "Gi0/0", "device_b": "sw1", "interface_b": "Fa0/3"},
        {"id": "l2", "device_a": "ph1", "interface_a": "SW", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l3", "device_a": "ph2", "interface_a": "SW", "device_b": "sw1", "interface_b": "Fa0/2"},
        {"id": "l4", "device_a": "cucm", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/4"},
    ],
}

SWITCH = ["vlan 10", "vlan 150", "interface range fa0/1 - 2", "switchport mode access",
          "switchport access vlan 10", "switchport voice vlan 150", "spanning-tree portfast",
          "interface range fa0/3 - 4", "switchport mode access", "switchport access vlan 150",
          "spanning-tree portfast"]
ROUTER = ["ip dhcp excluded-address 10.150.0.1 10.150.0.19", "ip dhcp pool VOICE",
          "network 10.150.0.0 255.255.255.0", "default-router 10.150.0.1",
          "option 150 ip 10.150.0.10", "exit"]

CONFIG = {
    "auto_registration": {"enabled": True, "start": "1000", "end": "1099"},
    "directory_numbers": [{"number": "1001", "name": "Alice"}, {"number": "1002", "name": "Bob"}],
    "phones": [],
    "sip_trunks": [{"name": "BRANCH", "destination": "10.0.0.2", "route_patterns": ["2XXX"]}],
}


class CucmInLabTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(email="cucm@example.com", password="Str0ng-Lab-Passw0rd!")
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

    def cli(self, device, command):
        res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["output"]

    def url(self, device="cucm"):
        return f"{self.base}/devices/{device}/cucm/"

    def settle(self, seconds=45):
        adapter._sessions[self.sid].last_wall -= seconds

    def test_a_new_cucm_auto_registers_phones(self):
        res = self.client.get(self.url())
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(body["auto_registration"], {"enabled": True, "start": "1000", "end": "1099"})
        self.assertEqual(body["server"]["address"], "10.150.0.10")
        self.settle()
        body = self.client.get(self.url()).json()
        self.assertEqual(body["server"]["registered"], 2)
        self.assertEqual(sorted(p["number"] for p in body["phones"]), ["1000", "1001"])
        self.assertTrue(all(p["status"] == "registered" for p in body["phones"]))
        live = self.client.get(f"{self.base}/live/").json()["devices"]
        self.assertEqual(live["cucm"]["cucm"], {"registered": 2, "phones": 2, "calls": 0})
        self.assertEqual(live["ph1"]["phone"]["call_server"], "10.150.0.10")

    def test_configure_then_call(self):
        res = self.client.put(self.url(), CONFIG, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["sip_trunks"], CONFIG["sip_trunks"])
        self.settle()
        live = self.client.get(f"{self.base}/live/").json()["devices"]
        n1 = live["ph1"]["phone"]["lines"][0]["number"]
        n2 = live["ph2"]["phone"]["lines"][0]["number"]
        self.assertEqual({n1, n2}, {"1000", "1001"})       # the next free numbers
        res = self.client.post(f"{self.base}/devices/ph1/phone/",
                               {"action": "dial", "number": n2}, format="json")
        self.assertEqual(res.json()["phone"]["state"], "ringback")
        self.client.post(f"{self.base}/devices/ph2/phone/", {"action": "answer"}, format="json")
        calls = self.client.get(self.url()).json()["calls"]
        self.assertEqual([(c["calling"], c["called"], c["state"]) for c in calls],
                         [(n1, n2, "connected")])

    def test_bad_configuration_is_a_400(self):
        res = self.client.put(self.url(), {**CONFIG, "phones": [{"mac": "nope"}]}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("MAC address", res.json()["error"]["message"])

    def test_reset(self):
        self.settle()
        mac = self.client.get(self.url()).json()["phones"][0]["mac"]
        res = self.client.post(self.url(), {"action": "reset", "mac": mac}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.client.post(self.url(), {"action": "reset"}, format="json").status_code, 200)
        self.assertEqual(self.client.post(self.url(), {"action": "fly"}, format="json").status_code, 400)

    def test_not_a_cucm(self):
        self.assertEqual(self.client.get(self.url("ph1")).status_code, 404)
        self.assertEqual(self.client.get(self.url("r1")).status_code, 404)

    def test_configuration_is_kept_when_the_lab_stops(self):
        self.client.put(self.url(), CONFIG, format="json")
        configs = self.client.get(f"{self.base}/configs/").json()["devices"]
        self.assertEqual(configs["cucm"]["cucm"]["sip_trunks"], CONFIG["sip_trunks"])
        self.assertEqual(configs["cucm"]["ip"], "10.150.0.10/24")

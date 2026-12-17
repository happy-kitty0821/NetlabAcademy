"""
apps.labs.tests.test_live_device_edit
-------------------------------------
The Edit dialog applied to a running lab: PATCH devices/<id>/ changes a
hostname, and a PC's addressing (static, or DHCP: it asks for a lease now).

    R1 Gi0/0 (192.168.1.1, DHCP pool) ── Fa0/1 SW1 Fa0/2 ── PC1
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User


TOPOLOGY = {
    "nodes": [
        {"id": "r1", "model": "router", "hostname": "R1", "catalogId": "cisco-2911",
         "interfaces": [{"name": "Gi0/0", "ip": "192.168.1.1/24"}]},
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc", "interfaces": []},
    ],
    "links": [
        {"id": "l1", "device_a": "r1", "interface_a": "Gi0/0", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l2", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/2"},
    ],
}


class LiveDeviceEditTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(
            email="student@example.com", password="secret123",
            first_name="Sam", last_name="Student",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.base = f"/api/v1/labs/simulations/{res.json()['id']}"
        for command in ("", "enable", "configure terminal", "ip dhcp pool LAN",
                        "network 192.168.1.0 255.255.255.0", "default-router 192.168.1.1",
                        "dns-server 192.168.1.53", "end"):
            self.client.post(f"{self.base}/cli/", {"device_id": "r1", "command": command}, format="json")

    def patch(self, device: str, body: dict):
        return self.client.patch(f"{self.base}/devices/{device}/", body, format="json")

    def test_dhcp_asks_for_a_lease_now(self):
        res = self.patch("pc1", {"addressing": {"mode": "dhcp"}})
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertTrue(body["dhcp_bound"] and body["dhcp"])
        self.assertEqual(body["ip"], "192.168.1.2/24")
        self.assertEqual(body["gateway"], "192.168.1.1")
        out = self.client.post(f"{self.base}/cli/", {"device_id": "pc1", "command": "ipconfig /all"},
                               format="json").json()["output"]
        self.assertIn("DNS Servers.....................: 192.168.1.53", out)

    def test_no_dhcp_answer_gives_an_automatic_address(self):
        self.client.post(f"{self.base}/cli/", {"device_id": "r1", "command": "configure terminal"}, format="json")
        self.client.post(f"{self.base}/cli/", {"device_id": "r1", "command": "no service dhcp"}, format="json")
        self.patch("pc1", {"addressing": {"mode": "static", "ip": "10.9.9.9/24", "gateway": "10.9.9.1"}})
        body = self.patch("pc1", {"addressing": {"mode": "dhcp"}}).json()
        self.assertTrue(body["dhcp"] and body["autoconfigured"] and not body["dhcp_bound"])
        self.assertTrue(body["ip"].startswith("169.254.") and body["ip"].endswith("/16"))
        self.assertIsNone(body["gateway"])
        static = self.patch("pc1", {"addressing": {"mode": "static", "ip": "10.9.9.9/24"}}).json()
        self.assertEqual((static["ip"], static["autoconfigured"]), ("10.9.9.9/24", False))

    def test_static_addressing(self):
        self.patch("pc1", {"addressing": {"mode": "dhcp"}})
        res = self.patch("pc1", {"addressing": {"mode": "static", "ip": "192.168.1.50/24",
                                                "gateway": "192.168.1.1", "dns": "8.8.8.8"}})
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual((body["ip"], body["gateway"], body["dhcp"]),
                         ("192.168.1.50/24", "192.168.1.1", False))
        ping = self.client.post(f"{self.base}/cli/", {"device_id": "pc1", "command": "ping 192.168.1.1"},
                                format="json").json()["output"]
        self.assertIn("Success rate is", ping)
        cleared = self.patch("pc1", {"addressing": {"mode": "static", "ip": ""}}).json()
        self.assertIsNone(cleared["ip"])

    def test_bad_values_are_refused(self):
        for body, words in (
            ({"addressing": {"mode": "static", "ip": "192.168.1.999/24"}}, "not an address"),
            ({"addressing": {"mode": "static", "ip": "192.168.1.5"}}, "prefix length"),
            ({"addressing": {"mode": "static", "ip": "10.0.0.5/24", "gateway": "x"}}, "gateway"),
            ({"addressing": {"mode": "bootp"}}, "mode"),
            ({"hostname": "bad name"}, "Hostname"),
        ):
            res = self.patch("pc1", body)
            self.assertEqual(res.status_code, 400, body)
            self.assertIn(words, res.json()["error"]["message"])

    def test_routers_and_switches_take_no_addressing(self):
        res = self.patch("sw1", {"addressing": {"mode": "dhcp"}})
        self.assertEqual(res.status_code, 400)

    def test_hostname(self):
        res = self.patch("sw1", {"hostname": "CORE"})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["hostname"], "CORE")
        live = self.client.get(f"{self.base}/live/").json()
        self.assertEqual(live["devices"]["sw1"]["hostname"], "CORE")

    def test_unknown_device(self):
        self.assertEqual(self.patch("nope", {"hostname": "X"}).status_code, 404)


class LiveDeviceIpv6Tests(TestCase):
    """A PC's IPv6 settings (static or SLAAC) set from the Edit dialog."""

    def setUp(self):
        user = User.objects.create_user(
            email="student6@example.com", password="secret123",
            first_name="Sam", last_name="Student",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.base = f"/api/v1/labs/simulations/{res.json()['id']}"
        for command in ("", "enable", "configure terminal", "ipv6 unicast-routing", "interface gi0/0",
                        "ipv6 address 2001:db8:1::1/64", "end"):
            self.client.post(f"{self.base}/cli/", {"device_id": "r1", "command": command}, format="json")
        from apps.labs.services import simulation_adapter as adapter
        adapter.get_session(self.base.rsplit("/", 1)[1]).simulation.advance_time(40)   # STP forwarding

    def patch(self, body: dict):
        return self.client.patch(f"{self.base}/devices/pc1/", body, format="json")

    def cli(self, command: str) -> str:
        return self.client.post(f"{self.base}/cli/", {"device_id": "pc1", "command": command},
                                format="json").json()["output"]

    def test_static_then_automatic(self):
        res = self.patch({"ipv6": {"address": "2001:db8:1::50/64", "gateway": "2001:db8:1::1"}})
        self.assertEqual(res.status_code, 200, res.content)
        v6 = res.json()["ipv6"]
        self.assertEqual((v6["address"], v6["gateway"], v6["auto"]),
                         ("2001:DB8:1::50/64", "2001:DB8:1::1", False))
        self.assertIn("Success rate is 100 percent", self.cli("ping 2001:db8:1::1"))
        auto = self.patch({"ipv6": {"auto": True}}).json()["ipv6"]
        self.assertTrue(auto["auto"])
        self.assertTrue(auto["current"]["addresses"][0].startswith("2001:DB8:1:0:"))
        self.assertTrue(auto["current"]["gateway"].startswith("FE80::"))
        live = self.client.get(f"{self.base}/live/").json()["devices"]["pc1"]
        self.assertEqual(live["ipv6"]["current"], auto["current"])

    def test_clearing_and_bad_values(self):
        self.patch({"ipv6": {"address": "2001:db8:1::50/64"}})
        cleared = self.patch({"ipv6": {}}).json()
        self.assertNotIn("ipv6", cleared)
        for body, words in (
            ({"ipv6": {"address": "2001:db8::1"}}, "prefix length"),
            ({"ipv6": {"address": "fe80::5/64"}}, "host address"),
            ({"ipv6": {"address": "2001:db8::5/64", "gateway": "nope"}}, "gateway"),
        ):
            res = self.patch(body)
            self.assertEqual(res.status_code, 400, body)
            self.assertIn(words, res.json()["error"]["message"])
        self.assertEqual(self.client.patch(f"{self.base}/devices/r1/", {"ipv6": {"auto": True}},
                                           format="json").status_code, 400)

"""
apps.labs.tests.test_trace_feed
-------------------------------
The packet trace feed: ``trace/?since=n`` returns the events of everything
that happened since (console pings, DHCP, DNS, syslog, ARP), each naming
its device and saying what the frame carries.

    PC1 eth0 ── Fa0/1 SW1 Fa0/2 ── eth0 SRV1 (192.168.1.100, DHCP + DNS)
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User


TOPOLOGY = {
    "nodes": [
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc", "interfaces": []},
        {"id": "srv1", "model": "host", "hostname": "SRV1", "catalogId": "cisco-server",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.100/24"}]},
    ],
    "links": [
        {"id": "l1", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l2", "device_a": "srv1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/2"},
    ],
}

SERVICES = {
    "dhcp": {"enabled": True, "pools": [{
        "name": "LAN", "network": "192.168.1.0", "mask": "255.255.255.0",
        "default_router": "", "dns_server": "192.168.1.100", "domain_name": "",
        "start": "192.168.1.50", "max_users": None,
    }]},
    "dns": {"enabled": True, "records": [{"name": "www.lab.local", "address": "192.168.1.100"}]},
    "syslog": {"enabled": False},
}


class TraceFeedTests(TestCase):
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
        res = self.client.put(f"{self.base}/devices/srv1/services/", SERVICES, format="json")
        self.assertEqual(res.status_code, 200, res.content)

    def feed(self, since: int) -> dict:
        res = self.client.get(f"{self.base}/trace/", {"since": since})
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def cli(self, device: str, command: str) -> str:
        res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["output"]

    def summaries(self, events: list[dict], protocol: str) -> list[str]:
        return [e["summary"] for e in events
                if e.get("protocol") == protocol and e["type"] == "FrameTransmit"]

    def test_console_traffic_appears_in_the_feed(self):
        start = self.feed(0)["next"]
        self.cli("pc1", "ipconfig /renew")
        self.cli("pc1", "ping www.lab.local")
        body = self.feed(start)
        self.assertEqual(body["start"], start)
        events = body["trace"]
        self.assertGreater(body["next"], start)

        dhcp = self.summaries(events, "DHCP")
        # Each DHCP message is sent once by its owner and once by the switch
        # (to the one other cabled port): unplugged ports are left out.
        self.assertEqual(dhcp, [
            "DHCPDISCOVER 0.0.0.0 → 255.255.255.255", "DHCPDISCOVER 0.0.0.0 → 255.255.255.255",
            "DHCPOFFER (192.168.1.50) 192.168.1.100 → 255.255.255.255",
            "DHCPOFFER (192.168.1.50) 192.168.1.100 → 255.255.255.255",
            "DHCPREQUEST 0.0.0.0 → 255.255.255.255", "DHCPREQUEST 0.0.0.0 → 255.255.255.255",
            "DHCPACK (192.168.1.50) 192.168.1.100 → 255.255.255.255",
            "DHCPACK (192.168.1.50) 192.168.1.100 → 255.255.255.255",
        ])
        self.assertIn("DNS query A www.lab.local 192.168.1.50 → 192.168.1.100",
                      self.summaries(events, "DNS"))
        self.assertTrue(any(s.startswith("echo request 192.168.1.50 → 192.168.1.100")
                            for s in self.summaries(events, "ICMP")))
        self.assertIn("who-has 192.168.1.100 tell 192.168.1.50", self.summaries(events, "ARP"))
        # Nothing about the switch's unplugged ports (Fa0/3 - Gi0/2).
        cabled = {("PC1", "eth0"), ("SRV1", "eth0"), ("SW1", "Fa0/1"), ("SW1", "Fa0/2")}
        frame_ports = {(e.get("hostname"), e["interface_name"]) for e in events
                       if e["type"] in ("FrameTransmit", "FrameDropped")}
        self.assertTrue(frame_ports <= cabled, frame_ports - cabled)
        hostnames = {e.get("hostname") for e in events}
        self.assertTrue({"PC1", "SW1", "SRV1"} <= hostnames)

    def test_nothing_new(self):
        now = self.feed(0)["next"]
        body = self.feed(now)
        self.assertEqual((body["trace"], body["next"]), ([], now))

    def test_ping_response_only_has_that_pings_events(self):
        self.cli("pc1", "ipconfig 192.168.1.20 255.255.255.0")
        before = self.feed(0)["next"]
        res = self.client.post(f"{self.base}/ping/",
                               {"device_id": "pc1", "target_ip": "192.168.1.100", "count": 1},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        ping_events = res.json()["trace"]
        self.assertTrue(ping_events)
        self.assertEqual(len(ping_events), self.feed(0)["next"] - before)
        self.assertTrue(all(e["time"] >= ping_events[0]["time"] for e in ping_events))

    def test_bad_since(self):
        self.assertEqual(self.client.get(f"{self.base}/trace/", {"since": "x"}).status_code, 400)

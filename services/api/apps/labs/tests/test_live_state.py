"""
apps.labs.tests.test_live_state
-------------------------------
The live endpoint the canvas polls: current hostnames and host addresses,
devices that are booting, and each link's state at both ends.

    PC1 eth0 ── Fa0/1 SW1 Gi0/1 ── Gi0/1 SW2
                      SW1 Gi0/2 ── Gi0/2 SW2      (a loop: STP blocks one)
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User


TOPOLOGY = {
    "nodes": [
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []},
        {"id": "sw2", "model": "switch", "hostname": "SW2", "catalogId": "cisco-2960", "interfaces": []},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.10/24", "gateway": "192.168.1.1"}]},
    ],
    "links": [
        {"id": "l-pc", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l-1", "device_a": "sw1", "interface_a": "Gi0/1", "device_b": "sw2", "interface_b": "Gi0/1"},
        {"id": "l-2", "device_a": "sw1", "interface_a": "Gi0/2", "device_b": "sw2", "interface_b": "Gi0/2"},
    ],
}


class LiveStateTests(TestCase):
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

    def live(self) -> dict:
        res = self.client.get(f"{self.base}/live/")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def cli(self, device: str, *commands: str) -> None:
        for command in commands:
            res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command},
                                   format="json")
            self.assertEqual(res.status_code, 200, res.content)

    def test_devices_and_links_at_start(self):
        live = self.live()
        self.assertEqual(live["devices"]["sw1"], {"hostname": "SW1", "booting": False})
        pc = live["devices"]["pc1"]
        self.assertEqual((pc["ip"], pc["gateway"], pc["dhcp"]), ("192.168.1.10/24", "192.168.1.1", False))
        self.assertEqual(live["links"]["l-pc"], {"state": "up", "a": "up", "b": "up"})
        # The loop: spanning tree blocks exactly one end of one link.
        loop = [live["links"]["l-1"], live["links"]["l-2"]]
        self.assertEqual(sorted(l["state"] for l in loop), ["blocking", "up"])
        blocked = next(l for l in loop if l["state"] == "blocking")
        self.assertEqual(sorted((blocked["a"], blocked["b"])), ["blocking", "up"])

    def test_shutdown_and_hostname_changes(self):
        self.cli("sw1", "", "enable", "configure terminal", "hostname CORE",
                 "interface fa0/1", "shutdown", "end")
        live = self.live()
        self.assertEqual(live["devices"]["sw1"]["hostname"], "CORE")
        self.assertEqual(live["links"]["l-pc"], {"state": "admin-down", "a": "down", "b": "admin-down"})

    def test_span_destination_is_monitoring(self):
        self.cli("sw1", "", "enable", "configure terminal",
                 "monitor session 1 source interface gi0/1",
                 "monitor session 1 destination interface fa0/1", "end")
        self.assertEqual(self.live()["links"]["l-pc"],
                         {"state": "monitoring", "a": "up", "b": "monitoring"})
        self.cli("sw1", "configure terminal", "no monitor session 1", "end")
        self.assertEqual(self.live()["links"]["l-pc"]["b"], "up")

    def test_span_copy_in_trace_summary(self):
        from dataclasses import replace
        from apps.labs.services.simulation_adapter import _frame_summary
        from simulator_core.frames import EthernetFrame
        from simulator_core.addresses import MACAddress
        frame = EthernetFrame(src_mac=MACAddress("00:00:00:00:00:01"),
                              dst_mac=MACAddress("00:00:00:00:00:02"),
                              ethertype=EthernetFrame.ETHERTYPE_IPV4, frame_id="f")
        self.assertFalse(_frame_summary(frame)[1].endswith("(SPAN copy)"))
        self.assertTrue(_frame_summary(replace(frame, span_copy=True))[1].endswith("(SPAN copy)"))

    def test_traceroute_traffic_in_trace_summary(self):
        from ipaddress import IPv4Address
        from apps.labs.services.simulation_adapter import _frame_summary
        from simulator_core.addresses import MACAddress
        from simulator_core.frames import EthernetFrame, ICMPMessage
        from simulator_core.l3.traceroute import echo_probe, icmp_error, udp_probe

        def summary(pkt):
            return _frame_summary(EthernetFrame(
                src_mac=MACAddress("00:00:00:00:00:01"), dst_mac=MACAddress("00:00:00:00:00:02"),
                ethertype=EthernetFrame.ETHERTYPE_IPV4, frame_id="f", payload=pkt))

        a, b, r = IPv4Address("10.0.0.1"), IPv4Address("10.0.9.9"), IPv4Address("10.0.0.254")
        probe = udp_probe(a, b, 2, 33435)
        self.assertEqual(summary(probe),
                         ("UDP", "traceroute probe 10.0.0.1 → 10.0.9.9 port 33435 ttl=2"))
        self.assertEqual(summary(icmp_error(probe, ICMPMessage.TIME_EXCEEDED, 0, r)),
                         ("ICMP", "time exceeded 10.0.0.254 → 10.0.0.1 (TTL expired in transit)"))
        self.assertEqual(summary(icmp_error(probe, 3, ICMPMessage.PORT_UNREACHABLE, b)),
                         ("ICMP", "port unreachable 10.0.9.9 → 10.0.0.1"))
        self.assertEqual(summary(echo_probe(a, b, 1, 0)),
                         ("ICMP", "tracert probe 10.0.0.1 → 10.0.9.9 seq=0 ttl=1"))

    def test_host_address_changed_from_its_console(self):
        self.cli("pc1", "", "ipconfig 10.0.0.5 255.255.255.0 10.0.0.1")
        pc = self.live()["devices"]["pc1"]
        self.assertEqual((pc["ip"], pc["gateway"]), ("10.0.0.5/24", "10.0.0.1"))

    def test_power_cycled_switch_is_booting(self):
        res = self.client.post(f"{self.base}/cli/",
                               {"device_id": "sw2", "command": "", "action": "power_cycle"},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        live = self.live()
        self.assertTrue(live["devices"]["sw2"]["booting"])
        self.assertEqual(live["links"]["l-1"]["b"], "down")
        self.assertEqual(live["links"]["l-1"]["state"], "down")

    def test_unknown_session(self):
        self.assertEqual(self.client.get("/api/v1/labs/simulations/nope/live/").status_code, 404)


class SpanningTreeTimerTests(TestCase):
    """App labs run spanning tree on lab time: a port that comes up waits."""

    def setUp(self):
        user = User.objects.create_user(
            email="student2@example.com", password="secret123",
            first_name="Sam", last_name="Student",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.session_id = res.json()["id"]
        self.base = f"/api/v1/labs/simulations/{self.session_id}"

    def cli(self, device: str, *commands: str) -> None:
        for command in commands:
            self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command},
                             format="json")

    def test_port_brought_up_learns_before_forwarding(self):
        from apps.labs.services import simulation_adapter as adapter
        self.assertEqual(self.client.get(f"{self.base}/live/").json()["links"]["l-pc"]["state"], "up")
        self.cli("sw1", "", "enable", "configure terminal", "interface fa0/1", "shutdown",
                 "no shutdown", "end")
        link = self.client.get(f"{self.base}/live/").json()["links"]["l-pc"]
        self.assertEqual((link["state"], link["b"]), ("learning", "learning"))
        adapter.get_session(self.session_id).simulation.advance_time(30)
        self.assertEqual(self.client.get(f"{self.base}/live/").json()["links"]["l-pc"]["state"], "up")

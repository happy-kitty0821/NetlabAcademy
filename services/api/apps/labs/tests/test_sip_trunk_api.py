"""
apps.labs.tests.test_sip_trunk_api
----------------------------------
Two call servers joined by a SIP trunk in a running lab: a phone on R1
calls a phone on R2 with the phone panel's keys.

    PHONE1 ── SW1 ── Gi0/0 R1 Gi0/1 ── Gi0/1 R2 Gi0/0 ── SW2 ── PHONE2
           10.150.0.1/24  10.0.0.1/30   10.0.0.2/30  10.160.0.1/24
"""

from __future__ import annotations

from ipaddress import IPv4Address

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.labs.services import simulation_adapter as adapter


def _site(n, lan):
    return [
        {"id": f"r{n}", "model": "router", "hostname": f"R{n}", "catalogId": "cisco-2911",
         "interfaces": [{"name": "Gi0/0", "ip": f"{lan}.1/24"},
                        {"name": "Gi0/1", "ip": f"10.0.0.{n}/30"}]},
        {"id": f"sw{n}", "model": "switch", "hostname": f"SW{n}", "catalogId": "cisco-2960",
         "interfaces": []},
        {"id": f"ph{n}", "model": "host", "hostname": f"PHONE{n}", "catalogId": "ip-phone",
         "interfaces": [], "dhcp": True},
    ]


TOPOLOGY = {
    "nodes": _site(1, "10.150.0") + _site(2, "10.160.0"),
    "links": [
        {"id": "wan", "device_a": "r1", "interface_a": "Gi0/1", "device_b": "r2", "interface_b": "Gi0/1"},
        *({"id": f"r{n}", "device_a": f"r{n}", "interface_a": "Gi0/0",
           "device_b": f"sw{n}", "interface_b": "Fa0/3"} for n in (1, 2)),
        *({"id": f"p{n}", "device_a": f"ph{n}", "interface_a": "SW",
           "device_b": f"sw{n}", "interface_b": "Fa0/1"} for n in (1, 2)),
    ],
}

SWITCH = ["vlan 10", "vlan 150", "interface fa0/1", "switchport mode access",
          "switchport access vlan 10", "switchport voice vlan 150", "spanning-tree portfast",
          "interface fa0/3", "switchport mode access", "switchport access vlan 150",
          "spanning-tree portfast"]


def _router(lan, far_lan, far_wan, number, name, pattern, target):
    return [f"ip route {far_lan}.0 255.255.255.0 {far_wan}",
            f"ip dhcp excluded-address {lan}.1", "ip dhcp pool VOICE",
            f"network {lan}.0 255.255.255.0", f"default-router {lan}.1",
            f"option 150 ip {lan}.1", "exit",
            "telephony-service", "max-ephones 1", "max-dn 1",
            f"ip source-address {lan}.1 port 2000", "auto assign 1 to 1", "exit",
            "ephone-dn 1", f"number {number}", f"name {name}", "exit",
            "dial-peer voice 1 voip", f"destination-pattern {pattern}",
            "session protocol sipv2", f"session target ipv4:{target}", "exit"]


class SipTrunkInLabTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(email="trunk@example.com", password="Str0ng-Lab-Passw0rd!")
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.sid = res.json()["id"]
        self.base = f"/api/v1/labs/simulations/{self.sid}"
        self.addCleanup(adapter.delete_session, self.sid)
        configs = {
            "sw1": SWITCH, "sw2": SWITCH,
            "r1": _router("10.150.0", "10.160.0", "10.0.0.2", "1001", "Alice", "2...", "10.0.0.2"),
            "r2": _router("10.160.0", "10.150.0", "10.0.0.1", "2001", "Carol", "1...", "10.0.0.1"),
        }
        for device, lines in configs.items():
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
        res = self.client.post(f"{self.base}/devices/{device}/phone/", body, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["phone"]

    def test_call_across_the_trunk(self):
        self.assertEqual(self.live("ph1")["registration"], "registered")
        self.assertEqual(self.live("ph2")["registration"], "registered")
        self.assertEqual(self.press("ph1", action="dial", number="2001")["state"], "ringback")
        ringing = self.live("ph2")
        self.assertEqual(ringing["state"], "ringing")
        self.assertEqual(ringing["remote_number"], "1001")
        self.assertEqual(self.press("ph2", action="answer")["state"], "connected")
        self.assertGreater(self.live("ph1")["rtp_received"], 0)
        self.assertIn("STATE_ACTIVE", self.cli("r1", "show sip-ua calls"))
        self.assertIn("2...", self.cli("r1", "show dial-peer voice summary"))
        self.press("ph2", action="onhook")
        self.assertEqual(self.live("ph1")["notice"], "Call ended")

    def test_sip_in_the_packet_trace(self):
        from apps.labs.services.simulation_adapter import _frame_summary
        from simulator_core.addresses import MACAddress
        from simulator_core.frames import EthernetFrame, IPv4Packet, SipMessage

        pkt = IPv4Packet(src=IPv4Address("10.0.0.1"), dst=IPv4Address("10.0.0.2"),
                         protocol=IPv4Packet.PROTOCOL_UDP, ttl=255,
                         payload=SipMessage(method="INVITE", call_id="1@10.0.0.1",
                                            from_number="1001", from_name="Alice",
                                            to_number="2001", media=IPv4Address("10.150.0.10")))
        frame = EthernetFrame(src_mac=MACAddress("00:00:00:00:00:01"),
                              dst_mac=MACAddress("00:00:00:00:00:02"),
                              ethertype=EthernetFrame.ETHERTYPE_IPV4, frame_id="f", payload=pkt)
        protocol, text = _frame_summary(frame)
        self.assertEqual(protocol, "SIP")
        self.assertTrue(text.startswith(
            "INVITE sip:2001 from Alice <1001> (voice at 10.150.0.10) 10.0.0.1 → 10.0.0.2"), text)

"""
apps.labs.tests.test_capture_api
--------------------------------
The packet capture view's API: frame events in the trace carry source,
destination, length, lab time and the Wireshark field map; one packet can
be read decoded layer by layer; the shown packets export as plain text.
Someone else's lab is a 404, and no password ever appears.

    PC1 eth0 ── Fa0/1 SW1 Fa0/2 ── eth0 SRV1 (192.168.1.100)
                      SW1 Vlan1 192.168.1.2 (Telnet)
"""

from __future__ import annotations

import json

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.labs.services import simulation_adapter as adapter

TOPOLOGY = {
    "nodes": [
        {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "cisco-2960", "interfaces": []},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.10/24"}]},
        {"id": "srv1", "model": "host", "hostname": "SRV1", "catalogId": "cisco-server",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.100/24"}]},
    ],
    "links": [
        {"id": "l1", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/1"},
        {"id": "l2", "device_a": "srv1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "Fa0/2"},
    ],
}

VTY_PASSWORD = "Vty-Pass-4417"


class CaptureApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="capture-student@example.com", password=None, first_name="Cap", last_name="Student")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.session_id = res.json()["id"]
        self.base = f"/api/v1/labs/simulations/{self.session_id}"

    def tearDown(self):
        adapter.delete_session(self.session_id)

    def cli(self, device: str, command: str) -> str:
        res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["output"]

    def frames(self, since: int = 0) -> list[dict]:
        res = self.client.get(f"{self.base}/trace/", {"since": since})
        self.assertEqual(res.status_code, 200, res.content)
        return [e for e in res.json()["trace"] if "frame" not in e and e.get("protocol")]

    def ping(self) -> list[dict]:
        start = self.client.get(f"{self.base}/trace/", {"since": 0}).json()["next"]
        self.cli("pc1", "ping 192.168.1.100")
        return self.frames(start)

    def echo_request(self, frames: list[dict]) -> dict:
        return next(e for e in frames if e["type"] == "FrameTransmit" and e["device_id"] == "pc1"
                    and e["protocol"] == "ICMP" and e["fields"]["icmp.type"] == [8])

    # -- the trace feed ------------------------------------------------------

    def test_frame_events_carry_the_capture_columns(self):
        echo = self.echo_request(self.ping())
        self.assertEqual((echo["src"], echo["dst"], echo["length"]), ("192.168.1.10", "192.168.1.100", 74))
        self.assertEqual(echo["fields"]["ip.addr"], ["192.168.1.10", "192.168.1.100"])
        self.assertIn("icmp", echo["fields"])
        self.assertIsInstance(echo["lab_time"], float)
        self.assertTrue(echo["summary"].startswith("echo request"), "the existing keys stay")

    def test_device_events_carry_their_lab_time_too(self):
        start = self.client.get(f"{self.base}/trace/", {"since": 0}).json()["next"]
        self.cli("pc1", "ping 192.168.1.100")
        events = self.client.get(f"{self.base}/trace/", {"since": start}).json()["trace"]
        learned = [e for e in events if e["type"] == "MACTableLearned"]
        self.assertTrue(learned)
        self.assertTrue(all(isinstance(e["lab_time"], float) for e in learned))
        self.assertTrue(all("fields" not in e for e in learned), "only frames are decoded")

    # -- one packet ----------------------------------------------------------

    def test_a_packet_reads_layer_by_layer(self):
        echo = self.echo_request(self.ping())
        res = self.client.get(f"{self.base}/capture/{echo['seq']}/")
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual([L["field"] for L in body["layers"]], ["eth", "ip", "icmp"])
        self.assertEqual(body["where"], "PC1 eth0")
        self.assertNotIn("dropped", body)
        ip = body["layers"][1]["fields"]
        self.assertIn({"label": "Time to Live", "value": "64", "field": "ip.ttl", "filter": "64"}, ip)

    def test_an_unknown_packet_is_a_404(self):
        res = self.client.get(f"{self.base}/capture/987654321/")
        self.assertEqual(res.status_code, 404)
        self.assertIn("no longer in the lab's capture buffer", res.json()["error"]["message"])

    def test_someone_elses_lab_is_a_404(self):
        echo = self.echo_request(self.ping())
        other = User.objects.create_user(email="capture-other@example.com", password=None,
                                         first_name="O", last_name="Ther")
        client = APIClient()
        client.force_authenticate(user=other)
        self.assertEqual(client.get(f"{self.base}/capture/{echo['seq']}/").status_code, 404)
        res = client.post(f"{self.base}/capture/export/",
                          {"packets": [{"seq": echo["seq"], "no": 1, "time": 0}]}, format="json")
        self.assertEqual(res.status_code, 404)

    # -- the text export -----------------------------------------------------

    def test_export_as_text(self):
        frames = [e for e in self.ping() if e["type"] == "FrameTransmit"]
        packets = [{"seq": e["seq"], "no": n, "time": n / 10} for n, e in enumerate(frames, start=1)]
        packets.append({"seq": 987654321, "no": len(packets) + 1, "time": 9.0})
        res = self.client.post(f"{self.base}/capture/export/", {"title": "My lab capture", "packets": packets},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res["Content-Type"].startswith("text/plain"))
        self.assertIn("attachment", res["Content-Disposition"])
        text = res.content.decode()
        lines = text.splitlines()
        self.assertEqual(lines[0], "My lab capture")
        self.assertIn("Internet Control Message Protocol", lines)
        self.assertIn("        Captured at PC1 eth0", lines)
        self.assertIn("    (no longer in the lab's capture buffer)", lines)
        self.assertEqual(text.count("No.  "), len(packets))

    def test_export_checks_its_body(self):
        for body in ({}, {"packets": []}, {"packets": [{"seq": "x", "no": 1, "time": 0}]},
                     {"packets": [{"seq": 1, "no": 1, "time": True}]},
                     {"packets": [{"seq": 1, "no": 1, "time": 0}], "title": 5}):
            res = self.client.post(f"{self.base}/capture/export/", body, format="json")
            self.assertEqual(res.status_code, 400, body)
        too_many = [{"seq": 1, "no": n, "time": 0} for n in range(adapter.MAX_CAPTURE_EXPORT + 1)]
        res = self.client.post(f"{self.base}/capture/export/", {"packets": too_many}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("at most", res.json()["error"]["message"])

    # -- secrets -------------------------------------------------------------

    def test_a_telnet_password_appears_nowhere(self):
        for line in ("enable", "configure terminal", "interface vlan 1", "ip address 192.168.1.2 255.255.255.0",
                     "no shutdown", "line vty 0 4", f"password {VTY_PASSWORD}", "login", "end"):
            self.cli("sw1", line)
        start = self.client.get(f"{self.base}/trace/", {"since": 0}).json()["next"]
        self.cli("pc1", "telnet 192.168.1.2")
        self.cli("pc1", VTY_PASSWORD)
        frames = self.frames(start)
        telnet = [e for e in frames if "telnet" in e["fields"]]
        self.assertTrue(telnet, "the login travelled as Telnet data")
        dumps = [json.dumps(frames)]
        for e in frames:
            dumps.append(self.client.get(f"{self.base}/capture/{e['seq']}/").content.decode())
        packets = [{"seq": e["seq"], "no": n, "time": 0} for n, e in enumerate(frames, start=1)]
        dumps.append(self.client.post(f"{self.base}/capture/export/", {"packets": packets},
                                      format="json").content.decode())
        everything = "\n".join(dumps)
        self.assertIn("clear text", everything)
        self.assertNotIn(VTY_PASSWORD, everything)

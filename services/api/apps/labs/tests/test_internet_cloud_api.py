"""
apps.labs.tests.test_internet_cloud_api
---------------------------------------
The Internet cloud in a running lab: a PC behind a NAT router reaches the
Internet hosts and names, the live state lists the cloud's ISP ports and
hosts, and the cloud has no console and no editable addressing.

    PC1 192.168.1.10 ── Gi0/0 R1 Gi0/1 203.0.113.2 ── eth0 INTERNET
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.labs.services import simulation_adapter as adapter

TOPOLOGY = {
    "nodes": [
        {"id": "r1", "model": "router", "hostname": "R1", "catalogId": "cisco-2911",
         "interfaces": [{"name": "Gi0/0", "ip": "192.168.1.1/24"}, {"name": "Gi0/1", "ip": "203.0.113.2/24"}]},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "192.168.1.10/24", "gateway": "192.168.1.1",
                         "dns": "8.8.8.8"}]},
        {"id": "inet", "model": "host", "hostname": "Internet", "catalogId": "internet-cloud",
         "interfaces": []},
    ],
    "links": [
        {"id": "l1", "device_a": "pc1", "interface_a": "eth0", "device_b": "r1", "interface_b": "Gi0/0"},
        {"id": "l2", "device_a": "r1", "interface_a": "Gi0/1", "device_b": "inet", "interface_b": "eth0"},
    ],
}

ROUTER = ["interface gi0/0", "no shutdown", "ip nat inside", "interface gi0/1", "no shutdown",
          "ip nat outside", "exit", "ip route 0.0.0.0 0.0.0.0 203.0.113.1",
          "access-list 1 permit 192.168.1.0 0.0.0.255",
          "ip nat inside source list 1 interface gi0/1 overload"]


class InternetCloudInLabTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(email="cloud@example.com", password="Str0ng-Lab-Passw0rd!")
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.sid = res.json()["id"]
        self.base = f"/api/v1/labs/simulations/{self.sid}"
        self.addCleanup(adapter.delete_session, self.sid)

    def cli(self, device, command):
        res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["output"]

    def configure(self):
        for command in ["", "enable", "configure terminal", *ROUTER, "end"]:
            self.cli("r1", command)

    def test_a_pc_behind_nat_reaches_the_internet(self):
        self.assertIn("(0/", self.cli("pc1", "ping 8.8.8.8"))
        self.configure()
        self.assertIn("!!!!", self.cli("pc1", "ping 8.8.8.8"))
        self.assertIn("72.163.4.185", self.cli("pc1", "nslookup www.cisco.com"))
        self.assertIn("icmp 203.0.113.2:", self.cli("r1", "show ip nat translations"))

    def test_live_state_lists_ports_and_hosts(self):
        live = self.client.get(f"{self.base}/live/").json()["devices"]["inet"]
        ports = {p["port"]: p["address"] for p in live["cloud"]["ports"]}
        self.assertEqual(ports["eth0"], "203.0.113.1/24")
        self.assertIn({"address": "8.8.8.8", "name": "dns.google"}, live["cloud"]["hosts"])

    def test_no_console(self):
        self.assertIn("has no console", self.cli("inet", "ipconfig"))

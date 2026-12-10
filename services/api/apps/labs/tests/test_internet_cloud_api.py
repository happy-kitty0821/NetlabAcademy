"""
apps.labs.tests.test_internet_cloud_api
---------------------------------------
The Internet cloud in a running lab: a PC behind a NAT router reaches the
Internet hosts and names, the live state lists the cloud's ISP ports and
hosts, its panel sets both (kept when the lab stops), and it has no console.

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

    def test_live_state_lists_the_isp_ports(self):
        live = self.client.get(f"{self.base}/live/").json()["devices"]["inet"]
        ports = {p["port"]: p["address"] for p in live["cloud"]["ports"]}
        self.assertEqual(ports["eth0"], "203.0.113.1/24")

    def test_no_console(self):
        self.assertIn("has no console", self.cli("inet", "ipconfig"))

    def test_the_panel_sets_ports_and_hosts_and_the_lab_keeps_them(self):
        url = f"{self.base}/devices/inet/cloud/"
        body = self.client.get(url).json()
        self.assertIn({"address": "8.8.8.8", "name": "dns.google", "dns": True}, body["hosts"])
        body["ports"][0]["address"] = "100.20.30.1/30"
        body["hosts"] = [{"address": "198.18.5.10", "name": "www.mycompany.com", "dns": True}]
        res = self.client.put(url, body, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json(), body)
        live = self.client.get(f"{self.base}/live/").json()["devices"]["inet"]
        self.assertEqual(live["cloud"]["ports"], body["ports"])

        kept = self.client.get(f"{self.base}/configs/").json()["devices"]["inet"]
        self.assertEqual(kept["cloud"], body)
        nodes = [n | {"config": {"cloud": kept["cloud"]}} if n["id"] == "inet" else n
                 for n in TOPOLOGY["nodes"]]
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY | {"nodes": nodes}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        sid = res.json()["id"]
        self.addCleanup(adapter.delete_session, sid)
        again = self.client.get(f"/api/v1/labs/simulations/{sid}/devices/inet/cloud/").json()
        self.assertEqual(again, body)

    def test_the_panel_refuses_bad_values_and_other_devices(self):
        url = f"{self.base}/devices/inet/cloud/"
        res = self.client.put(url, {"hosts": [{"address": "10.0.0.1", "name": "x"}]}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("private", res.json()["error"]["message"])
        self.assertEqual(self.client.put(url, [1], format="json").status_code, 400)
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 405)
        self.assertEqual(self.client.get(f"{self.base}/devices/pc1/cloud/").status_code, 404)
        self.assertEqual(self.client.get(f"{self.base}/devices/r1/cloud/").status_code, 404)

    def test_someone_else_cannot_read_or_change_it(self):
        other = APIClient()
        other.force_authenticate(user=User.objects.create_user(
            email="other-cloud@example.com", password="Str0ng-Lab-Passw0rd!"))
        url = f"{self.base}/devices/inet/cloud/"
        self.assertEqual(other.get(url).status_code, 404)
        self.assertEqual(other.put(url, {"hosts": []}, format="json").status_code, 404)

    def test_the_router_gets_its_address_from_the_isp_and_follows_a_31(self):
        for command in ["", "enable", "configure terminal", "interface gi0/1", "ip address dhcp",
                        "no shutdown", "end"]:
            self.cli("r1", command)
        session = adapter.get_session(self.sid)
        session.simulation.advance_time(1)
        self.assertIn("203.0.113.2     YES DHCP", self.cli("r1", "show ip interface brief"))
        self.assertIn("!!!!", self.cli("r1", "ping www.cisco.com"))
        self.assertIn("Name servers are 8.8.8.8", self.cli("r1", "show hosts"))
        body = self.client.get(f"{self.base}/devices/inet/cloud/").json()
        body["ports"][0]["address"] = "100.20.30.0/31"
        res = self.client.put(f"{self.base}/devices/inet/cloud/", body, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        session.simulation.advance_time(1)
        self.assertIn("100.20.30.1", self.cli("r1", "show ip interface brief"))
        self.assertIn("!", self.cli("r1", "ping 8.8.8.8"))

"""
apps.labs.tests.test_multilayer_api
-----------------------------------
The Catalyst 9500 in a running lab: its 10G ports come from the catalog,
it routes between VLANs once "ip routing" is on, and keeps that in its
saved configuration.

    PC1 10.0.10.10 ── Te1/0/1 (VLAN 10)  MLS1  Te1/0/2 (VLAN 20) ── PC2 10.0.20.10
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.labs.services import simulation_adapter as adapter

TOPOLOGY = {
    "nodes": [
        {"id": "mls", "model": "switch", "hostname": "MLS1", "catalogId": "cisco-9500", "interfaces": []},
        {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "10.0.10.10/24", "gateway": "10.0.10.1"}]},
        {"id": "pc2", "model": "host", "hostname": "PC2", "catalogId": "cisco-pc",
         "interfaces": [{"name": "eth0", "ip": "10.0.20.10/24", "gateway": "10.0.20.1"}]},
    ],
    "links": [
        {"id": "l1", "device_a": "pc1", "interface_a": "eth0", "device_b": "mls", "interface_b": "Te1/0/1"},
        {"id": "l2", "device_a": "pc2", "interface_a": "eth0", "device_b": "mls", "interface_b": "Te1/1/8"},
    ],
}

CONFIG = ["vlan 10", "vlan 20", "exit",
          "interface te1/0/1", "switchport access vlan 10",
          "interface te1/1/8", "switchport access vlan 20", "exit",
          "interface vlan 10", "ip address 10.0.10.1 255.255.255.0", "no shutdown",
          "interface vlan 20", "ip address 10.0.20.1 255.255.255.0", "no shutdown", "exit"]


class MultilayerSwitchTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(email="mls@example.com", password="Str0ng-Lab-Passw0rd!")
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.sid = res.json()["id"]
        self.base = f"/api/v1/labs/simulations/{self.sid}"
        self.addCleanup(adapter.delete_session, self.sid)
        for command in ["", "enable", "configure terminal", *CONFIG, "end"]:
            self.assertNotIn("%", self.cli("mls", command), command)
        adapter._sessions[self.sid].last_wall -= 45

    def cli(self, device, command):
        res = self.client.post(f"{self.base}/cli/", {"device_id": device, "command": command},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["output"]

    def test_catalog_ports(self):
        device = adapter._sessions[self.sid].simulation.topology.devices["mls"]
        ports = [n for n in device.interfaces if n.startswith("Te")]
        self.assertEqual(len(ports), 24)
        self.assertIn("Te1/0/16", ports)
        self.assertIn("Te1/1/8", ports)
        self.assertTrue(device.supports_l3_routing)
        self.assertEqual(device.platform, "C9500")

    def test_routes_between_vlans_with_ip_routing(self):
        for command in ["", "enable"]:
            self.cli("pc1", command)
        self.assertIn("0 percent", self.cli("pc1", "ping 10.0.20.10"))
        for command in ["configure terminal", "ip routing", "end"]:
            self.cli("mls", command)
        self.assertIn("100 percent", self.cli("pc1", "ping 10.0.20.10"))
        self.assertIn("C        10.0.20.0/24 is directly connected, Vlan20",
                      self.cli("mls", "show ip route"))

    def test_ip_routing_is_kept(self):
        for command in ["configure terminal", "ip routing", "end", "write memory"]:
            self.cli("mls", command)
        configs = self.client.get(f"{self.base}/configs/").json()["devices"]
        self.assertIn("\nip routing\n", configs["mls"]["startup_config"])

    def test_routed_port_and_relay_survive_stop_and_start(self):
        for command in ["configure terminal", "ip routing", "interface te1/0/16", "no switchport",
                        "ip address 10.0.99.1 255.255.255.252", "interface vlan 10",
                        "ip helper-address 10.0.99.2", "end", "write memory"]:
            self.assertNotIn("%", self.cli("mls", command), command)
        saved = self.client.get(f"{self.base}/configs/").json()["devices"]["mls"]
        self.assertIn("interface TenGigabitEthernet1/0/16\n no switchport\n ip address 10.0.99.1",
                      saved["startup_config"])
        # Start the lab again from what was saved.
        doc = {**TOPOLOGY, "nodes": [{**n, "config": saved} if n["id"] == "mls" else n
                                     for n in TOPOLOGY["nodes"]]}
        res = self.client.post("/api/v1/labs/simulations/", doc, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        sid = res.json()["id"]
        self.addCleanup(adapter.delete_session, sid)
        device = adapter._sessions[sid].simulation.topology.devices["mls"]
        port = device.interfaces["Te1/0/16"]
        self.assertTrue(port.is_routed_port)
        self.assertEqual(str(port.ip_config.address), "10.0.99.1")
        self.assertEqual(device.interfaces["Vlan10"].helper_addresses, ["10.0.99.2"])

    def test_dhcp_pool_serves_and_survives_stop_and_start(self):
        for command in ["configure terminal", "ip dhcp excluded-address 10.0.10.1 10.0.10.99",
                        "ip dhcp pool PCS", "network 10.0.10.0 255.255.255.0",
                        "default-router 10.0.10.1", "end", "write memory"]:
            self.assertNotIn("%", self.cli("mls", command), command)
        self.assertIn("10.0.10.100", self.cli("pc1", "ipconfig /renew"))
        self.assertIn("10.0.10.100", self.cli("mls", "show ip dhcp binding"))
        saved = self.client.get(f"{self.base}/configs/").json()["devices"]["mls"]
        self.assertIn("ip dhcp pool PCS\n network 10.0.10.0 255.255.255.0", saved["startup_config"])
        doc = {**TOPOLOGY, "nodes": [{**n, "config": saved} if n["id"] == "mls" else n
                                     for n in TOPOLOGY["nodes"]]}
        res = self.client.post("/api/v1/labs/simulations/", doc, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        sid = res.json()["id"]
        self.addCleanup(adapter.delete_session, sid)
        switch = adapter._sessions[sid].simulation.get_switch("mls")
        self.assertIn("PCS", switch.dhcp.pools)

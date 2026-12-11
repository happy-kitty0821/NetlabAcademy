"""
apps.labs.tests.test_generic_devices_api
----------------------------------------
The generic switch and router (configured from a panel, not a console) and
the hub in a running lab:

    PC1 ── ethernet1 SW1 ethernet24 ── ethernet1 R1 ethernet2 ── ethernet1 HUB ethernet2 ── PC2

The panel's settings apply at once and are kept when the lab stops; the
devices have no console; automatic checks can still read them.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.labs.services import simulation_adapter as adapter


def topology(hub_ports=4, config=None):
    sw1 = {"id": "sw1", "model": "switch", "hostname": "SW1", "catalogId": "generic-switch",
           "interfaces": []}
    if config:
        sw1["config"] = config
    return {
        "nodes": [
            sw1,
            {"id": "r1", "model": "router", "hostname": "R1", "catalogId": "generic-router",
             "interfaces": []},
            {"id": "hub", "model": "host", "hostname": "HUB", "catalogId": "generic-hub",
             "ports": hub_ports, "interfaces": []},
            {"id": "pc1", "model": "host", "hostname": "PC1", "catalogId": "cisco-pc",
             "interfaces": [{"name": "eth0", "ip": "10.0.1.10/24", "gateway": "10.0.1.1"}]},
            {"id": "pc2", "model": "host", "hostname": "PC2", "catalogId": "cisco-pc",
             "interfaces": [{"name": "eth0", "ip": "10.0.2.10/24", "gateway": "10.0.2.1"}]},
        ],
        "links": [
            {"id": "l1", "device_a": "pc1", "interface_a": "eth0", "device_b": "sw1", "interface_b": "ethernet1"},
            {"id": "l2", "device_a": "sw1", "interface_a": "ethernet24", "device_b": "r1", "interface_b": "ethernet1"},
            {"id": "l3", "device_a": "r1", "interface_a": "ethernet2", "device_b": "hub", "interface_b": "ethernet1"},
            {"id": "l4", "device_a": "pc2", "interface_a": "eth0", "device_b": "hub", "interface_b": "ethernet2"},
        ],
    }


ROUTER = {"interfaces": [
    {"name": "ethernet1", "mode": "static", "address": "10.0.1.1/24"},
    {"name": "ethernet2", "mode": "static", "address": "10.0.2.1/24"}]}


class GenericDevicesInLabTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(email="generic@example.com", password="Str0ng-Lab-Passw0rd!")
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        self.sid = self.start(topology())

    def start(self, topo) -> str:
        res = self.client.post("/api/v1/labs/simulations/", topo, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        sid = res.json()["id"]
        self.addCleanup(adapter.delete_session, sid)
        return sid

    def url(self, device, sid=None):
        return f"/api/v1/labs/simulations/{sid or self.sid}/devices/{device}/generic/"

    def cli(self, device, command):
        return self.client.post(f"/api/v1/labs/simulations/{self.sid}/cli/",
                                {"device_id": device, "command": command}, format="json")

    def test_ports_are_named_ethernet_n(self):
        sw = self.client.get(self.url("sw1")).json()
        self.assertEqual(sw["kind"], "switch")
        self.assertEqual(sw["ports"], [f"ethernet{i}" for i in range(1, 25)])
        self.assertEqual(len(sw["settings"]["ports"]), 24)
        r = self.client.get(self.url("r1")).json()
        self.assertEqual(r["ports"], ["ethernet1", "ethernet2", "ethernet3"])
        hub = self.client.get(self.url("hub")).json()
        self.assertEqual((hub["kind"], hub["settings"], len(hub["ports"])), ("hub", None, 4))

    def test_the_router_panel_routes_between_the_switch_and_the_hub(self):
        ping = lambda: self.cli("pc1", "ping 10.0.2.10").json()["output"]
        self.assertNotIn("!!!!", ping())
        res = self.client.put(self.url("r1"), ROUTER, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["errors"], [])
        self.assertEqual(res.json()["settings"]["interfaces"][0]["address"], "10.0.1.1/24")
        self.assertIn("!!!!", ping())
        status = self.client.get(self.url("r1")).json()["status"]
        self.assertIn("10.0.2.0/24", {r["network"] for r in status["routes"]})
        hub = self.client.get(self.url("hub")).json()["status"]
        self.assertGreater(hub["repeated"], 0)

    def test_bad_settings_name_the_field(self):
        res = self.client.put(self.url("sw1"), {"vlans": [{"id": 5000}]}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("vlans[0].id", res.json()["error"]["message"])
        self.assertEqual(self.client.put(self.url("hub"), {}, format="json").status_code, 400)
        self.assertEqual(self.client.get(self.url("pc1")).status_code, 404)

    def test_no_console_but_checks_can_read_the_device(self):
        for device in ("sw1", "r1", "hub"):
            res = self.cli(device, "show version")
            self.assertEqual(res.status_code, 404, device)
            self.assertIn("no console", res.json()["error"]["message"])
        self.client.put(self.url("r1"), ROUTER, format="json")
        session = adapter.get_session(self.sid)
        self.assertIn("10.0.2.0/24", adapter.run_device_command(session, "r1", "show ip route"))

    def test_settings_are_kept_when_the_lab_stops(self):
        body = {"vlans": [{"id": 10, "name": "users"}], "ports": [{"name": "ethernet1", "vlan": 10}]}
        self.assertEqual(self.client.put(self.url("sw1"), body, format="json").status_code, 200)
        kept = self.client.get(f"/api/v1/labs/simulations/{self.sid}/configs/").json()["devices"]
        self.assertEqual(kept["sw1"]["generic"]["vlans"], [{"id": 10, "name": "users"}])
        self.assertIn("switchport access vlan 10", kept["sw1"]["startup_config"])
        self.assertEqual(kept["hub"], {"ip": None, "gateway": None, "dns": None, "dhcp": False})

        again = self.start(topology(config=kept["sw1"]))
        settings = self.client.get(self.url("sw1", again)).json()["settings"]
        self.assertEqual(settings["ports"][0]["vlan"], 10)

    def test_hub_port_count(self):
        sid = self.start(topology(hub_ports=16))
        self.assertEqual(len(self.client.get(self.url("hub", sid)).json()["ports"]), 16)
        res = self.client.post("/api/v1/labs/simulations/", topology(hub_ports=5), format="json")
        self.assertEqual(res.status_code, 400, res.content)

    def test_a_generic_device_dropped_into_a_running_lab_starts_with_factory_settings(self):
        node = {"id": "sw2", "model": "switch", "hostname": "SW2", "catalogId": "generic-switch",
                "interfaces": []}
        res = self.client.post(f"/api/v1/labs/simulations/{self.sid}/devices/", node, format="json")
        self.assertIn(res.status_code, (200, 201), res.content)
        sw2 = self.client.get(self.url("sw2")).json()
        self.assertTrue(sw2["settings"]["lldp"])
        session = adapter.get_session(self.sid)
        self.assertFalse(session.simulation.get_switch("sw2").cdp_manager.is_enabled)

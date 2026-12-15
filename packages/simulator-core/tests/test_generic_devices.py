"""
The hub, and the generic (vendor-neutral) switch and router configured
from settings instead of a console (simulator_core.generic).
"""

from __future__ import annotations

import random

import pytest

from simulator_core import generic
from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.startup import apply_lab_state, lab_state
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel

_seed = iter(range(41000, 99999))


def _mac() -> MACAddress:
    return MACAddress.generate(random.Random(next(_seed)))


def _switch(dev_id: str, ports: int = 8) -> Device:
    d = Device(id=dev_id, model=DeviceModel.SWITCH, hostname=dev_id.upper(), supports_svi=True,
               supports_l3_routing=True, stp_mode="rapid-pvst", platform=generic.SWITCH)
    for i in range(1, ports + 1):
        d.add_interface(Interface(name=f"ethernet{i}", mac=_mac()))
    return d


def _router(dev_id: str) -> Device:
    d = Device(id=dev_id, model=DeviceModel.ROUTER, hostname=dev_id.upper(), supports_svi=True,
               supports_l3_routing=True, platform=generic.ROUTER)
    for i in (1, 2, 3):
        d.add_interface(Interface(name=f"ethernet{i}", mac=_mac()))
    return d


def _hub(dev_id: str, ports: int = 4) -> Device:
    d = Device(id=dev_id, model=DeviceModel.HOST, hostname=dev_id.upper(), is_hub=True)
    for i in range(1, ports + 1):
        d.add_interface(Interface(name=f"ethernet{i}", mac=_mac()))
    return d


def _pc(dev_id: str, ip: str | None = None) -> Device:
    d = Device(id=dev_id, model=DeviceModel.HOST, hostname=dev_id.upper())
    d.add_interface(Interface(name="eth0", mac=_mac()))
    if ip:
        d.interfaces["eth0"].set_ip(ip)
    return d


def _lab(devices, links) -> Simulation:
    topo = Topology()
    for d in devices:
        topo.add_device(d)
    for n, (a, ia, b, ib) in enumerate(links):
        topo.add_link(Link(id=f"l{n}", endpoint_a=(a, ia), endpoint_b=(b, ib)))
    return Simulation(topo, seed=5)


def _settle(sim: Simulation, seconds: int = 40) -> None:
    for _ in range(seconds):
        sim.advance_time(1)


def _ping(sim: Simulation, src: str, dst: str) -> str:
    return CLISession(device_id=src, simulation=sim).execute(f"ping {dst}")


def _ok(out: str) -> bool:
    return "Success rate is 100 percent" in out or "(5/5)" in out


# ---------------------------------------------------------------------------
# Hub
# ---------------------------------------------------------------------------

class TestHub:
    @pytest.fixture()
    def lab(self):
        return _lab([_hub("hub"), _pc("pc1", "10.0.0.1/24"), _pc("pc2", "10.0.0.2/24"),
                     _pc("pc3", "10.0.0.3/24")],
                    [("pc1", "eth0", "hub", "ethernet1"), ("pc2", "eth0", "hub", "ethernet2"),
                     ("pc3", "eth0", "hub", "ethernet3")])

    def test_pcs_on_a_hub_reach_each_other(self, lab):
        assert _ok(_ping(lab, "pc1", "10.0.0.2"))

    def test_every_port_hears_unicast_frames(self, lab):
        _ping(lab, "pc1", "10.0.0.2")
        pc3 = lab.topology.devices["pc3"].interfaces["eth0"]
        # PC3 sees the echo requests and replies between PC1 and PC2 (not only the ARP broadcast).
        assert pc3.rx_frames >= 10
        assert lab.get_host("hub").repeated > 0

    def test_status_lists_ports_and_neighbours(self, lab):
        st = generic.status(lab, "hub")
        assert st["kind"] == "hub"
        assert [p["name"] for p in st["ports"]] == ["ethernet1", "ethernet2", "ethernet3", "ethernet4"]
        assert st["ports"][0]["connected"] == "PC1 eth0"
        assert st["ports"][3]["state"] == "down"

    def test_hub_sends_no_cdp_and_keeps_nothing(self, lab):
        assert lab.get_host("hub").cdp_manager.is_enabled is False
        assert lab_state(lab, "hub") == {"ip": None, "gateway": None, "dns": None, "dhcp": False}

    def test_a_loop_through_a_hub_breaks_traffic_without_hanging(self):
        # Spanning tree here works link by link and does not see through a
        # hub (see devices/hub.py): two switch ports on one hub is a loop
        # it can't block.  Traffic across it fails; the lab keeps running.
        sim = _lab([_switch("sw1"), _hub("hub"), _pc("pc1", "10.0.0.1/24"), _pc("pc2", "10.0.0.2/24")],
                   [("sw1", "ethernet1", "hub", "ethernet1"), ("sw1", "ethernet2", "hub", "ethernet2"),
                    ("pc1", "eth0", "hub", "ethernet3"), ("pc2", "eth0", "sw1", "ethernet3")])
        generic.apply(sim, "sw1", {})
        _settle(sim)
        assert not _ok(_ping(sim, "pc1", "10.0.0.2"))
        sim.remove_link("l1")
        _settle(sim, 5)
        assert _ok(_ping(sim, "pc1", "10.0.0.2"))

    def test_a_ring_of_hubs_is_a_broadcast_storm(self):
        # Three hubs cabled in a ring: on a real network a broadcast storm.
        # Every hub on the loop drops what reaches it, so traffic across
        # the segment fails and the lab keeps running (it used to repeat
        # frames forever: SimulationLimitError, a 500 in the API).  Taking
        # a cable out of the loop ends the storm.
        from simulator_core.devices.hub import STORM_REASON, hub_loop
        from simulator_core.events import FrameDropped
        sim = _lab([_hub("hub1"), _hub("hub2"), _hub("hub3"), _switch("sw1"),
                    _pc("pc1", "10.0.0.1/24"), _pc("pc2", "10.0.0.2/24")],
                   [("hub1", "ethernet1", "hub2", "ethernet1"), ("hub2", "ethernet2", "hub3", "ethernet1"),
                    ("hub3", "ethernet2", "hub1", "ethernet2"), ("sw1", "ethernet1", "hub1", "ethernet3"),
                    ("pc1", "eth0", "hub2", "ethernet3"), ("pc2", "eth0", "sw1", "ethernet2")])
        generic.apply(sim, "sw1", {})
        _settle(sim)
        assert hub_loop(sim, "hub2") == ["hub1", "hub2", "hub3"]
        for _ in range(3):
            assert not _ok(_ping(sim, "pc1", "10.0.0.2"))
            _settle(sim, 10)
        assert sim._scheduler.is_empty()
        assert any(isinstance(e, FrameDropped) and e.reason == STORM_REASON for e in sim.trace_since(0)[0])
        st = generic.status(sim, "hub2")
        assert st["storm"] == ["HUB1", "HUB2", "HUB3"] and st["storm_drops"] > 0
        sim.remove_link("l0")
        _settle(sim, 5)
        assert generic.status(sim, "hub2")["storm"] == []
        assert _ok(_ping(sim, "pc1", "10.0.0.2"))

    def test_two_hubs_joined_twice_are_a_storm(self):
        # Two cables between two hubs double every frame on each pass (it
        # used to fill the event queue: "queue depth limit 10000").
        from simulator_core.devices.hub import hub_loop
        sim = _lab([_hub("h1"), _hub("h2"), _hub("h3"), _pc("pc1", "10.0.0.1/24"), _pc("pc2", "10.0.0.2/24")],
                   [("h1", "ethernet1", "h2", "ethernet1"), ("h1", "ethernet2", "h2", "ethernet2"),
                    ("pc1", "eth0", "h1", "ethernet3"), ("pc2", "eth0", "h2", "ethernet3"),
                    ("h3", "ethernet1", "h2", "ethernet4")])
        _settle(sim, 20)
        assert not _ok(_ping(sim, "pc1", "10.0.0.2"))
        assert hub_loop(sim, "h3") == ["h1", "h2", "h3"]      # a hub hanging off the loop floods too
        sim.remove_link("l1")
        _settle(sim, 5)
        assert hub_loop(sim, "h1") == []
        assert _ok(_ping(sim, "pc1", "10.0.0.2"))

    def test_a_tree_of_hubs_is_no_loop(self):
        from simulator_core.devices.hub import hub_loop
        sim = _lab([_hub("h1"), _hub("h2"), _hub("h3"), _pc("pc1", "10.0.0.1/24"), _pc("pc2", "10.0.0.2/24")],
                   [("h1", "ethernet1", "h2", "ethernet1"), ("h2", "ethernet2", "h3", "ethernet1"),
                    ("pc1", "eth0", "h1", "ethernet3"), ("pc2", "eth0", "h3", "ethernet3")])
        assert hub_loop(sim, "h2") == []
        assert _ok(_ping(sim, "pc1", "10.0.0.2"))


# ---------------------------------------------------------------------------
# Checking settings
# ---------------------------------------------------------------------------

class TestSettings:
    def test_defaults_list_every_port(self):
        s = generic.defaults(_switch("sw"))
        assert [p["name"] for p in s["ports"]] == [f"ethernet{i}" for i in range(1, 9)]
        assert s["ports"][0]["mode"] == "access" and s["ports"][0]["vlan"] == 1
        assert s["stp"] == {"enabled": True, "priority": 32768} and s["lldp"] is True
        r = generic.defaults(_router("r"))
        assert [i["name"] for i in r["interfaces"]] == ["ethernet1", "ethernet2", "ethernet3"]

    @pytest.mark.parametrize("data, message", [
        ({"vlans": [{"id": 1002}]}, "reserved"),
        ({"vlans": [{"id": 10}, {"id": 10}]}, "listed twice"),
        ({"ports": [{"name": "ethernet1", "vlan": 20}]}, "not in the VLAN list"),
        ({"ports": [{"name": "ethernet9"}]}, "not a port"),
        ({"ports": [{"name": "ethernet1", "mode": "trunk", "security": {"max": 2}}]}, "access port"),
        ({"lags": [{"id": 1, "members": ["ethernet1"]}, {"id": 2, "members": ["ethernet1"]}]}, "already in group"),
        ({"stp": {"priority": 1000}}, "multiple of 4096"),
        ({"mirror": {"sources": ["ethernet1"], "destination": "ethernet1"}}, "can't also be a source"),
        ({"interfaces": [{"vlan": 1, "address": "10.0.0.2/24"}, {"vlan": 1, "address": "10.0.1.2/24"}]},
         "two addresses"),
        ({"vlans": [{"id": 10}], "interfaces": [{"vlan": 1, "address": "10.0.0.2/24"},
                                                {"vlan": 10, "address": "10.0.1.2/24"}]}, "one management"),
        ({"interfaces": [{"vlan": 1, "address": "10.0.0.0/24"}]}, "network or broadcast"),
        ({"ports": [{"name": "ethernet1", "description": "a!b"}]}, "punctuation"),
    ])
    def test_bad_switch_settings_name_the_field(self, data, message):
        with pytest.raises(ValueError, match=message):
            generic.normalise(_switch("sw"), data)

    @pytest.mark.parametrize("data, message", [
        ({"interfaces": [{"name": "ethernet1", "mode": "static", "address": "10.0.0.1"}]}, "10.0.0.1/24"),
        ({"interfaces": [{"name": "ethernet1", "mode": "static", "address": "10.0.0.1/24"},
                         {"name": "ethernet2", "mode": "static", "address": "10.0.0.2/24"}]}, "overlapping"),
        ({"dhcp": [{"interface": "ethernet1", "start": "10.0.0.10", "end": "10.0.0.20"}]}, "fixed address"),
        ({"interfaces": [{"name": "ethernet1", "mode": "static", "address": "10.0.0.1/24"}],
          "dhcp": [{"interface": "ethernet1", "start": "10.0.1.10", "end": "10.0.0.20"}]}, "not a host address"),
        ({"nat": {"masquerade": True}}, "outside"),
        ({"interfaces": [{"name": "ethernet1", "mode": "static", "address": "10.0.0.1/24", "nat": "inside"},
                         {"name": "ethernet2", "mode": "dhcp", "nat": "outside"}],
          "nat": {"forwards": [{"protocol": "tcp", "port": 80, "to": "10.0.0.5", "to_port": 80}]}},
         "fixed address on the outside"),
        ({"ospf": {"enabled": True, "interfaces": [{"name": "ethernet1"}]}}, "fixed address"),
        ({"firewall": [{"interface": "ethernet1", "rules": [{"action": "drop"}]}]}, "allow, deny"),
        ({"routes": [{"prefix": "10.0.0.1/24", "next_hop": "10.0.0.254"}]}, "network like"),
    ])
    def test_bad_router_settings_name_the_field(self, data, message):
        with pytest.raises(ValueError, match=message):
            generic.normalise(_router("r"), data)

    def test_configuration_uses_open_standards_only(self):
        sw = _switch("sw")
        text = generic.config_text(sw, generic.normalise(sw, {
            "lags": [{"id": 1, "members": ["ethernet7", "ethernet8"], "port_mode": "trunk"}],
            "ports": [{"name": "ethernet1", "mode": "trunk"}]}))
        assert "no cdp run" in text and "lldp run" in text
        assert "spanning-tree mode rapid-pvst" in text
        assert "channel-group 1 mode active" in text           # LACP, never PAgP
        assert "switchport nonegotiate" in text                # no DTP on trunks


# ---------------------------------------------------------------------------
# Generic switch
# ---------------------------------------------------------------------------

def _switch_settings(address: str, priority: int = 32768) -> dict:
    return {
        "vlans": [{"id": 10, "name": "users"}],
        "ports": [{"name": "ethernet1", "vlan": 10}, {"name": "ethernet2", "vlan": 10}],
        "lags": [{"id": 1, "mode": "lacp-active", "members": ["ethernet7", "ethernet8"],
                  "port_mode": "trunk"}],
        "stp": {"enabled": True, "priority": priority},
        "interfaces": [{"vlan": 10, "address": address}],
    }


class TestGenericSwitch:
    @pytest.fixture()
    def lab(self):
        sim = _lab([_switch("sw1"), _switch("sw2"), _pc("pc1", "10.0.10.1/24"), _pc("pc2", "10.0.10.2/24")],
                   [("sw1", "ethernet7", "sw2", "ethernet7"), ("sw1", "ethernet8", "sw2", "ethernet8"),
                    ("pc1", "eth0", "sw1", "ethernet1"), ("pc2", "eth0", "sw2", "ethernet1")])
        assert generic.apply(sim, "sw1", _switch_settings("10.0.10.251/24", priority=4096)) == []
        assert generic.apply(sim, "sw2", _switch_settings("10.0.10.252/24")) == []
        _settle(sim)
        return sim

    def test_lacp_bundles_the_two_links(self, lab):
        lag = generic.status(lab, "sw1")["lags"][0]
        assert lag["up"] is True and lag["protocol"] == "active"
        assert [m["state"] for m in lag["members"]] == ["P", "P"]

    def test_vlan_traffic_crosses_the_bundle(self, lab):
        assert _ok(_ping(lab, "pc1", "10.0.10.2"))
        assert _ok(_ping(lab, "pc1", "10.0.10.252"))          # SW2's management address

    def test_bridge_priority_makes_the_root(self, lab):
        assert all(t["is_root"] for t in generic.status(lab, "sw1")["stp"])
        assert not any(t["is_root"] for t in generic.status(lab, "sw2")["stp"])

    def test_lldp_shows_the_neighbour_and_cdp_is_off(self, lab):
        lldp = generic.status(lab, "sw1")["lldp"]
        assert {(r["port"], r["system"]) for r in lldp} >= {("ethernet7", "SW2"), ("ethernet8", "SW2")}
        assert "Generic managed Ethernet switch" in lldp[0]["description"]
        assert lab.get_switch("sw1").cdp_manager.is_enabled is False

    def test_status_ports_and_macs(self, lab):
        _ping(lab, "pc1", "10.0.10.2")
        st = generic.status(lab, "sw1")
        p1 = st["ports"][0]
        assert (p1["name"], p1["state"], p1["vlan"], p1["mode"]) == ("ethernet1", "up", 10, "access")
        assert st["ports"][6]["lag"] == 1
        assert any(m["port"] == "ethernet1" and m["vlan"] == 10 for m in st["macs"])

    def test_disabled_port_and_removed_vlan(self, lab):
        s = _switch_settings("10.0.10.251/24", priority=4096)
        s["ports"][0]["enabled"] = False
        assert generic.apply(lab, "sw1", s) == []
        assert generic.status(lab, "sw1")["ports"][0]["state"] == "disabled"
        assert not _ok(_ping(lab, "pc1", "10.0.10.2"))
        generic.apply(lab, "sw1", {})
        assert 10 not in lab.get_switch("sw1").vlans

    def test_spanning_tree_off(self, lab):
        s = _switch_settings("10.0.10.251/24")
        s["stp"]["enabled"] = False
        generic.apply(lab, "sw1", s)
        assert generic.status(lab, "sw1")["stp"] == []

    def test_mirror_and_port_security(self):
        sim = _lab([_switch("sw1"), _pc("pc1", "10.0.0.1/24"), _pc("pc2", "10.0.0.2/24"), _pc("mon")],
                   [("pc1", "eth0", "sw1", "ethernet1"), ("pc2", "eth0", "sw1", "ethernet2"),
                    ("mon", "eth0", "sw1", "ethernet8")])
        errors = generic.apply(sim, "sw1", {
            "ports": [{"name": "ethernet1", "security": {"max": 2, "violation": "restrict", "sticky": True}}],
            "mirror": {"sources": ["ethernet1"], "direction": "both", "destination": "ethernet8"}})
        assert errors == []
        _settle(sim, 5)
        before = sim.topology.devices["mon"].interfaces["eth0"].rx_frames
        assert _ok(_ping(sim, "pc1", "10.0.0.2"))
        assert sim.topology.devices["mon"].interfaces["eth0"].rx_frames > before
        iface = sim.topology.devices["sw1"].interfaces["ethernet1"]
        text = sim.topology.devices["sw1"].config.saved_configs["config.text"].text
        assert "switchport port-security maximum 2" in text and iface.err_disabled is None

    def test_routing_between_vlans(self):
        sim = _lab([_switch("sw1"), _pc("pc1", "10.0.10.1/24"), _pc("pc2", "10.0.20.1/24")],
                   [("pc1", "eth0", "sw1", "ethernet1"), ("pc2", "eth0", "sw1", "ethernet2")])
        for pc, gw in (("pc1", "10.0.10.254"), ("pc2", "10.0.20.254")):
            sim.topology.devices[pc].interfaces["eth0"].default_gateway = gw
        assert generic.apply(sim, "sw1", {
            "vlans": [{"id": 10}, {"id": 20}], "routing": True,
            "ports": [{"name": "ethernet1", "vlan": 10}, {"name": "ethernet2", "vlan": 20}],
            "interfaces": [{"vlan": 10, "address": "10.0.10.254/24"}, {"vlan": 20, "address": "10.0.20.254/24"}],
            "routes": [{"prefix": "0.0.0.0/0", "next_hop": "10.0.10.9"}]}) == []
        _settle(sim)
        assert _ok(_ping(sim, "pc1", "10.0.20.1"))
        nets = {r["network"] for r in generic.status(sim, "sw1")["routes"]}
        assert {"10.0.10.0/24", "10.0.20.0/24", "0.0.0.0/0"} <= nets

    def test_settings_survive_stopping_the_lab(self, lab):
        kept = lab_state(lab, "sw1")
        assert kept["generic"]["lags"][0]["members"] == ["ethernet7", "ethernet8"]
        sim = _lab([_switch("sw1"), _switch("sw2")], [("sw1", "ethernet7", "sw2", "ethernet7")])
        assert apply_lab_state(sim, "sw1", kept) == []
        assert generic.settings_of(sim.topology.devices["sw1"]) == kept["generic"]
        assert 10 in sim.get_switch("sw1").vlans

    def test_factory_boot_and_bad_saved_settings(self):
        sim = _lab([_switch("sw1")], [])
        assert apply_lab_state(sim, "sw1", {}) == []
        assert sim.get_switch("sw1").cdp_manager.is_enabled is False
        errors = apply_lab_state(sim, "sw1", {"generic": {"vlans": [{"id": 1003}]}})
        assert errors and errors[0].startswith("settings:")


# ---------------------------------------------------------------------------
# Generic router
# ---------------------------------------------------------------------------

class TestGenericRouter:
    @pytest.fixture()
    def lab(self):
        # PC1 ─ ethernet1 R1 ethernet2 ─ ethernet1 ISP ethernet2 ─ WEB
        sim = _lab([_router("r1"), _router("isp"), _pc("pc1"), _pc("web", "198.51.100.10/24")],
                   [("pc1", "eth0", "r1", "ethernet1"), ("r1", "ethernet2", "isp", "ethernet1"),
                    ("web", "eth0", "isp", "ethernet2")])
        sim.topology.devices["web"].interfaces["eth0"].default_gateway = "198.51.100.1"
        assert generic.apply(sim, "r1", {
            "interfaces": [
                {"name": "ethernet1", "mode": "static", "address": "192.168.1.1/24", "nat": "inside"},
                {"name": "ethernet2", "mode": "static", "address": "203.0.113.2/30", "nat": "outside"}],
            "routes": [{"prefix": "0.0.0.0/0", "next_hop": "203.0.113.1"}],
            "dhcp": [{"interface": "ethernet1", "start": "192.168.1.100", "end": "192.168.1.150",
                      "dns": "198.51.100.53"}],
            "nat": {"masquerade": True,
                    "forwards": [{"protocol": "tcp", "port": 8080, "to": "192.168.1.100", "to_port": 80}]},
        }) == []
        assert generic.apply(sim, "isp", {"interfaces": [
            {"name": "ethernet1", "mode": "static", "address": "203.0.113.1/30"},
            {"name": "ethernet2", "mode": "static", "address": "198.51.100.1/24"}]}) == []
        _settle(sim, 5)
        sim.get_host("pc1").dhcp_renew()
        sim.run()
        return sim

    def test_dhcp_hands_out_the_range(self, lab):
        pc = lab.topology.devices["pc1"].interfaces["eth0"]
        assert str(pc.ip_config) == "192.168.1.100/24" and pc.default_gateway == "192.168.1.1"
        lease = generic.status(lab, "r1")["leases"][0]
        assert lease["address"] == "192.168.1.100" and lease["pool"] == "LAN-ethernet1"

    def test_masquerade_lets_the_lan_out(self, lab):
        assert _ok(_ping(lab, "pc1", "198.51.100.10"))
        nat = generic.status(lab, "r1")["nat"]
        assert any(r["outside"].startswith("203.0.113.2") and not r["static"] for r in nat)
        assert any(r["static"] and r["outside"] == "203.0.113.2:8080" for r in nat)

    def test_firewall_rule_blocks_pings(self, lab):
        s = generic.settings_of(lab.topology.devices["r1"])
        s["firewall"] = [{"interface": "ethernet1", "direction": "in", "default": "allow",
                          "rules": [{"action": "deny", "protocol": "icmp", "source": "any",
                                     "destination": "198.51.100.10"}]}]
        assert generic.apply(lab, "r1", s) == []
        lab.get_host("pc1").dhcp_renew()
        lab.run()
        assert not _ok(_ping(lab, "pc1", "198.51.100.10"))
        assert _ok(_ping(lab, "pc1", "192.168.1.1"))

    def test_status_shows_interfaces_and_routes(self, lab):
        st = generic.status(lab, "r1")
        assert [(i["name"], i["state"], i["address"]) for i in st["interfaces"][:2]] == [
            ("ethernet1", "up", "192.168.1.1/24"), ("ethernet2", "up", "203.0.113.2/30")]
        assert st["interfaces"][2]["state"] == "down"              # enabled, no cable
        assert any(r["network"] == "0.0.0.0/0" and r["next_hop"] == "203.0.113.1" for r in st["routes"])
        assert {r["system"] for r in st["lldp"]} == {"ISP"}

    def test_dhcp_client_on_a_port(self):
        sim = _lab([_router("r1"), _router("isp")], [("r1", "ethernet2", "isp", "ethernet1")])
        generic.apply(sim, "isp", {
            "interfaces": [{"name": "ethernet1", "mode": "static", "address": "100.64.0.1/24"}],
            "dhcp": [{"interface": "ethernet1", "start": "100.64.0.10", "end": "100.64.0.20"}]})
        generic.apply(sim, "r1", {"interfaces": [{"name": "ethernet2", "mode": "dhcp"}]})
        _settle(sim, 10)
        port = generic.status(sim, "r1")["interfaces"][1]
        assert port["method"] == "dhcp" and port["address"] == "100.64.0.10/24"

    def test_ospf_neighbours(self):
        sim = _lab([_router("r1"), _router("r2"), _pc("pc", "10.2.0.10/24")],
                   [("r1", "ethernet1", "r2", "ethernet1"), ("pc", "eth0", "r2", "ethernet2")])
        for name, rid, a, lan in (("r1", "1.1.1.1", "10.0.12.1/30", "10.1.0.1/24"),
                                  ("r2", "2.2.2.2", "10.0.12.2/30", "10.2.0.1/24")):
            assert generic.apply(sim, name, {
                "interfaces": [{"name": "ethernet1", "mode": "static", "address": a},
                               {"name": "ethernet2", "mode": "static", "address": lan}],
                "ospf": {"enabled": True, "router_id": rid, "interfaces": [
                    {"name": "ethernet1", "area": 0}, {"name": "ethernet2", "area": 0, "passive": True}]},
            }) == []
        _settle(sim, 60)
        sim.run_ospf()
        nbrs = generic.status(sim, "r1")["ospf"]
        assert [(n["router_id"], n["interface"]) for n in nbrs] == [("2.2.2.2", "ethernet1")]
        assert nbrs[0]["state"].lower().startswith("full")
        assert any(r["network"] == "10.2.0.0/24" and r["source"] == "ospf"
                   for r in generic.status(sim, "r1")["routes"])


def test_applying_settings_does_not_drop_the_links():
    # A configuration change is not a reload: the switch port facing the
    # router stays forwarding (no 30 s of listening and learning).
    sim = _lab([_switch("sw1"), _router("r1"), _pc("pc1", "10.0.0.10/24")],
               [("pc1", "eth0", "sw1", "ethernet1"), ("sw1", "ethernet8", "r1", "ethernet1")])
    generic.apply(sim, "sw1", {})
    settings = {"interfaces": [{"name": "ethernet1", "mode": "static", "address": "10.0.0.1/24"}]}
    generic.apply(sim, "r1", settings)
    _settle(sim)
    assert _ok(_ping(sim, "pc1", "10.0.0.1"))
    settings["interfaces"][0]["description"] = "LAN"
    generic.apply(sim, "r1", settings)
    port = next(p for p in generic.status(sim, "sw1")["ports"] if p["name"] == "ethernet8")
    assert port["stp_state"] == "forwarding"
    assert _ok(_ping(sim, "pc1", "10.0.0.1"))

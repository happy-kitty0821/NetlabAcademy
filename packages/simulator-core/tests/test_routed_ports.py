"""
Catalyst 9500 routed ports (``no switchport``) and DHCP relay on its SVIs
and routed ports (``ip helper-address``).

    PC1 (DHCP) ── Te1/0/1 (VLAN 10, SVI 10.0.10.1, helper → R1)
    PC2 10.0.20.10 ── Te1/0/2 (VLAN 20, SVI 10.0.20.1)        CORE (C9500)
    R1 Gi0/0 10.0.99.2 ── Te1/0/3 routed 10.0.99.1/30
    PC4 (DHCP) ── Te1/0/4 routed 10.0.40.1/24, helper → R1
    R1 Gi0/1 192.168.1.1 ── PC3 192.168.1.10

R1 is the DHCP server, with pools for 10.0.10.0/24 and 10.0.40.0/24.
"""

from __future__ import annotations

import random

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel

CORE = ["vlan 10", "vlan 20", "exit",
        "interface te1/0/1", "switchport access vlan 10",
        "interface te1/0/2", "switchport access vlan 20",
        "interface te1/0/3", "no switchport", "ip address 10.0.99.1 255.255.255.252",
        "interface te1/0/4", "no switchport", "ip address 10.0.40.1 255.255.255.0",
        "ip helper-address 10.0.99.2", "exit",
        "interface vlan 10", "ip address 10.0.10.1 255.255.255.0",
        "ip helper-address 10.0.99.2", "no shutdown",
        "interface vlan 20", "ip address 10.0.20.1 255.255.255.0", "no shutdown", "exit",
        "ip routing", "ip route 0.0.0.0 0.0.0.0 10.0.99.2"]
R1 = ["interface gi0/0", "ip address 10.0.99.2 255.255.255.252", "no shutdown",
      "interface gi0/1", "ip address 192.168.1.1 255.255.255.0", "no shutdown", "exit",
      "ip route 10.0.0.0 255.255.0.0 10.0.99.1",
      "ip dhcp excluded-address 10.0.10.1 10.0.10.9",
      "ip dhcp excluded-address 10.0.40.1 10.0.40.9",
      "ip dhcp pool V10", "network 10.0.10.0 255.255.255.0", "default-router 10.0.10.1", "exit",
      "ip dhcp pool P40", "network 10.0.40.0 255.255.255.0", "default-router 10.0.40.1", "exit"]


def _host(topo, rng, name, ip=None, gw=None):
    pc = Device(id=name, model=DeviceModel.HOST, hostname=name.upper())
    eth = Interface(name="eth0", mac=MACAddress.generate(rng))
    if ip:
        eth.set_ip(ip)
        eth.set_gateway(gw)
    pc.add_interface(eth)
    topo.add_device(pc)


def build(core_lines=CORE) -> Simulation:
    rng = random.Random(11)
    topo = Topology()
    core = Device(id="core", model=DeviceModel.SWITCH, hostname="CORE")
    core.supports_svi = core.supports_l3_routing = True
    core.platform = "C9500"
    for n in range(1, 9):
        core.add_interface(Interface(name=f"Te1/0/{n}", mac=MACAddress.generate(rng)))
    topo.add_device(core)
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    r1.supports_svi = r1.supports_l3_routing = True
    for n in range(2):
        r1.add_interface(Interface(name=f"Gi0/{n}", mac=MACAddress.generate(rng)))
    topo.add_device(r1)
    _host(topo, rng, "pc1")
    _host(topo, rng, "pc2", "10.0.20.10/24", "10.0.20.1")
    _host(topo, rng, "pc3", "192.168.1.10/24", "192.168.1.1")
    _host(topo, rng, "pc4")
    for i, (a, b) in enumerate([(("pc1", "eth0"), ("core", "Te1/0/1")),
                                (("pc2", "eth0"), ("core", "Te1/0/2")),
                                (("r1", "Gi0/0"), ("core", "Te1/0/3")),
                                (("pc4", "eth0"), ("core", "Te1/0/4")),
                                (("pc3", "eth0"), ("r1", "Gi0/1"))]):
        topo.add_link(Link(id=f"l{i}", endpoint_a=a, endpoint_b=b))
    sim = Simulation(topo, seed=11)
    for device, lines in (("core", core_lines), ("r1", R1)):
        cli = CLISession(device_id=device, simulation=sim)
        for line in ["enable", "configure terminal", *lines, "end"]:
            out = cli.execute(line)
            assert "%" not in out, f"{device}: {line}: {out}"
    sim.advance_time(60)
    sim.run()
    return sim


def cli(sim: Simulation, device: str) -> CLISession:
    s = CLISession(device_id=device, simulation=sim)
    s.execute("enable")
    return s


def config(sim: Simulation, device: str, *lines: str) -> list[str]:
    s = cli(sim, device)
    outs = [s.execute(line) for line in ("configure terminal", *lines, "end")]
    sim.run()
    return outs


def ping(sim: Simulation, device: str, dst: str) -> str:
    return cli(sim, device).execute(f"ping {dst}").strip().splitlines()[-1]


@pytest.fixture
def sim() -> Simulation:
    return build()


# ---------------------------------------------------------------------------
# Routed ports
# ---------------------------------------------------------------------------

def test_routed_port_has_an_address_and_a_connected_route(sim):
    core = cli(sim, "core")
    brief = core.execute("show ip interface brief")
    row = next(l for l in brief.splitlines() if l.startswith("Te") and "1/0/3" in l.split()[0])
    assert "10.0.99.1" in row and row.split()[-2:] == ["up", "up"]
    route = core.execute("show ip route")
    assert "C        10.0.99.0/30 is directly connected, TenGigabitEthernet1/0/3" in route
    assert "L        10.0.99.1/32 is directly connected, TenGigabitEthernet1/0/3" in route


def test_routes_through_a_routed_port(sim):
    # The first echo is lost to ARP, as on IOS.
    assert "80 percent" in ping(sim, "core", "10.0.99.2")
    assert "100 percent" in ping(sim, "core", "10.0.99.2")
    assert "100 percent" in ping(sim, "pc2", "192.168.1.10")
    trace = cli(sim, "pc2").execute("tracert 192.168.1.10")
    hops = [l.split()[-1] for l in trace.splitlines() if l.strip()[:1].isdigit()]
    assert hops == ["10.0.20.1", "10.0.99.2", "192.168.1.10"]
    # R1 learns the switch port's MAC, as it would a router's.
    assert "10.0.99.1" in cli(sim, "r1").execute("show arp")


def test_routed_port_is_not_a_switch_port(sim):
    core = cli(sim, "core")
    assert "Te1/0/3" not in core.execute("show vlan brief")
    status = next(l for l in core.execute("show interfaces status").splitlines()
                  if l.startswith("Te1/0/3"))
    assert "connected" in status and "routed" in status
    assert "Switchport: Disabled" in core.execute("show interfaces te1/0/3 switchport")
    assert "Te1/0/3" not in core.execute("show spanning-tree")
    run = core.execute("show running-config interface te1/0/3").splitlines()
    assert run[run.index("interface TenGigabitEthernet1/0/3") + 1:][:2] == [
        " no switchport", " ip address 10.0.99.1 255.255.255.252"]


def test_switchport_commands_and_l2_addresses_are_refused(sim):
    outs = config(sim, "core", "interface te1/0/3", "switchport access vlan 10",
                  "interface te1/0/5", "ip address 10.0.50.1 255.255.255.0")
    assert "is a routed port" in outs[2]
    assert outs[4] == "% IP addresses may not be configured on L2 links."


def test_switchport_makes_it_a_switch_port_again(sim):
    config(sim, "core", "interface te1/0/3", "switchport")
    core = cli(sim, "core")
    assert "10.0.99.0/30" not in core.execute("show ip route")
    assert " no switchport" not in core.execute("show running-config interface te1/0/3")
    assert "Te1/0/3" in core.execute("show vlan brief")
    assert "0 percent" in ping(sim, "pc2", "192.168.1.10")


def test_routed_ports_get_internal_vlans(sim):
    switch = sim.get_switch("core")
    assert switch.internal_vlans() == [(1006, "Te1/0/3"), (1007, "Te1/0/4")]


def test_a_2960_has_no_routed_ports():
    sim = build(core_lines=[l for l in CORE if l not in ("ip routing",)])
    # Same lab, but the core is a 2960: no switchport stays an L2 reset.
    core = sim.topology.devices["core"]
    core.supports_l3_routing = False
    core.platform = "C2960"
    outs = config(sim, "core", "interface te1/0/6", "no switchport")
    assert outs[2] == ""
    assert not core.interfaces["Te1/0/6"].is_routed_port


# ---------------------------------------------------------------------------
# DHCP relay
# ---------------------------------------------------------------------------

def test_svi_relays_dhcp_to_a_remote_server(sim):
    out = cli(sim, "pc1").execute("ipconfig /renew")
    assert "10.0.10.10" in out
    assert "DHCP Server.....................: 10.0.99.2" in cli(sim, "pc1").execute("ipconfig /all")
    assert "10.0.10.10" in cli(sim, "r1").execute("show ip dhcp binding")
    assert "100 percent" in ping(sim, "pc1", "192.168.1.10")
    assert " ip helper-address 10.0.99.2" in cli(sim, "core").execute(
        "show running-config interface vlan 10")


def test_routed_port_relays_dhcp(sim):
    assert "10.0.40.10" in cli(sim, "pc4").execute("ipconfig /renew")
    assert "100 percent" in ping(sim, "pc4", "10.0.20.10")


def test_no_relay_without_helper_or_ip_routing(sim):
    config(sim, "core", "interface vlan 10", "no ip helper-address 10.0.99.2")
    assert cli(sim, "pc1").execute("ipconfig /renew") == "DHCP request failed. "
    config(sim, "core", "interface vlan 10", "ip helper-address 10.0.99.2", "exit",
           "no ip routing")
    assert cli(sim, "pc1").execute("ipconfig /renew") == "DHCP request failed. "


def test_helper_address_needs_an_l3_interface(sim):
    outs = config(sim, "core", "interface te1/0/5", "ip helper-address 10.0.99.2")
    assert outs[2] == "% IP addresses may not be configured on L2 links."


def test_show_vlan_internal_usage(sim):
    out = cli(sim, "core").execute("show vlan internal usage")
    assert "1006 TenGigabitEthernet1/0/3" in out and "1007 TenGigabitEthernet1/0/4" in out


def test_an_internal_vlan_cannot_be_created(sim):
    outs = config(sim, "core", "vlan 1006")
    assert outs[1] == "% Failed to create VLANs 1006\nVLAN(s) not available in Port Manager."
    assert 1006 not in sim.get_switch("core").vlans


def test_no_interface_vlan_deletes_the_svi():
    sim = build()
    assert ping(sim, "pc2", "10.0.20.1").startswith("Success rate is 100")
    s = cli(sim, "core")
    s.execute("configure terminal")
    s.execute("interface vlan 20")
    assert s.execute("no interface vlan 20") == ""
    assert s.prompt() == "CORE(config)#"
    s.execute("end")
    sim.run()
    core = sim.topology.devices["core"]
    assert "Vlan20" not in core.interfaces and "Vlan10" in core.interfaces
    assert "10.0.20.0/24" not in s.execute("show ip route")
    assert "interface Vlan20" not in s.execute("show running-config")
    assert ping(sim, "pc2", "10.0.20.1").startswith("Success rate is 0")
    assert config(sim, "core", "no interface vlan 99")[1] == ""     # not there: silent
    # Made again, it routes again.
    config(sim, "core", "interface vlan 20", "ip address 10.0.20.1 255.255.255.0", "no shutdown")
    assert ping(sim, "pc2", "10.0.20.1").startswith("Success rate is 100")

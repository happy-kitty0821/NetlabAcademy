"""
Catalyst 9500 multilayer switch: with ``ip routing`` it routes between its
SVIs and to static routes (l3/ml_switch.py); it says it is a 9500 in CDP,
LLDP, the boot text and flash.

    PC1 10.0.10.10 ── Te1/0/1 (VLAN 10)
    PC2 10.0.20.10 ── Te1/0/2 (VLAN 20)   C9500   SVIs .1 in each VLAN
    R1 Gi0/0 10.0.99.2 ── Te1/0/3 (VLAN 99)        default route → R1
    R1 Gi0/1 192.168.1.1 ── PC3 192.168.1.10
"""

from __future__ import annotations

import random

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel

CORE = ["vlan 10", "vlan 20", "vlan 99", "exit",
        "interface te1/0/1", "switchport access vlan 10",
        "interface te1/0/2", "switchport access vlan 20",
        "interface te1/0/3", "switchport access vlan 99", "exit",
        "interface vlan 10", "ip address 10.0.10.1 255.255.255.0", "no shutdown",
        "interface vlan 20", "ip address 10.0.20.1 255.255.255.0", "no shutdown",
        "interface vlan 99", "ip address 10.0.99.1 255.255.255.0", "no shutdown", "exit",
        "ip route 0.0.0.0 0.0.0.0 10.0.99.2"]
R1 = ["interface gi0/0", "ip address 10.0.99.2 255.255.255.0", "no shutdown",
      "interface gi0/1", "ip address 192.168.1.1 255.255.255.0", "no shutdown", "exit",
      "ip route 10.0.0.0 255.255.0.0 10.0.99.1"]


def _host(topo, rng, name, ip, gw):
    pc = Device(id=name, model=DeviceModel.HOST, hostname=name.upper())
    eth = Interface(name="eth0", mac=MACAddress.generate(rng))
    eth.set_ip(ip)
    eth.set_gateway(gw)
    pc.add_interface(eth)
    topo.add_device(pc)


def build(platform: str = "C9500") -> Simulation:
    rng = random.Random(9)
    topo = Topology()
    core = Device(id="core", model=DeviceModel.SWITCH, hostname="CORE")
    core.supports_svi = True
    core.supports_l3_routing = platform == "C9500"
    core.platform = platform
    for n in range(1, 9):
        core.add_interface(Interface(name=f"Te1/0/{n}", mac=MACAddress.generate(rng)))
    topo.add_device(core)
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    r1.supports_svi = r1.supports_l3_routing = True
    for n in range(2):
        r1.add_interface(Interface(name=f"Gi0/{n}", mac=MACAddress.generate(rng)))
    topo.add_device(r1)
    _host(topo, rng, "pc1", "10.0.10.10/24", "10.0.10.1")
    _host(topo, rng, "pc2", "10.0.20.10/24", "10.0.20.1")
    _host(topo, rng, "pc3", "192.168.1.10/24", "192.168.1.1")
    for i, (a, b) in enumerate([(("pc1", "eth0"), ("core", "Te1/0/1")),
                                (("pc2", "eth0"), ("core", "Te1/0/2")),
                                (("r1", "Gi0/0"), ("core", "Te1/0/3")),
                                (("pc3", "eth0"), ("r1", "Gi0/1"))]):
        topo.add_link(Link(id=f"l{i}", endpoint_a=a, endpoint_b=b))
    sim = Simulation(topo, seed=9)
    for device, lines in (("core", CORE), ("r1", R1)):
        cli = CLISession(device_id=device, simulation=sim)
        for line in ["enable", "configure terminal", *lines, "end"]:
            cli.execute(line)
    sim.advance_time(60)
    sim.run()
    return sim


def cli(sim: Simulation, device: str) -> CLISession:
    s = CLISession(device_id=device, simulation=sim)
    s.execute("enable")
    return s


def ip_routing(sim: Simulation, on: bool) -> None:
    s = cli(sim, "core")
    for line in ("configure terminal", "ip routing" if on else "no ip routing", "end"):
        assert "%" not in s.execute(line)
    sim.run()


def ping(sim: Simulation, device: str, dst: str) -> str:
    out = cli(sim, device).execute(f"ping {dst}")
    return out.strip().splitlines()[-1]


@pytest.fixture
def sim() -> Simulation:
    return build()


def test_no_routing_until_ip_routing(sim):
    assert "0 percent" in ping(sim, "pc1", "10.0.20.10")
    out = cli(sim, "core").execute("show ip route")
    assert out.startswith("Default gateway is not set")


def test_routes_between_vlans(sim):
    ip_routing(sim, True)
    assert "100 percent" in ping(sim, "pc1", "10.0.20.10")
    assert "100 percent" in ping(sim, "pc2", "10.0.10.10")
    # Any of the switch's SVI addresses answers, from any VLAN.
    assert "100 percent" in ping(sim, "pc1", "10.0.20.1")


def test_routing_table(sim):
    ip_routing(sim, True)
    out = cli(sim, "core").execute("show ip route")
    assert "Gateway of last resort is 10.0.99.2 to network 0.0.0.0" in out
    for line in ("C        10.0.10.0/24 is directly connected, Vlan10",
                 "L        10.0.20.1/32 is directly connected, Vlan20",
                 "S*    0.0.0.0/0 [1/0] via 10.0.99.2"):
        assert line in out


def test_static_route_to_a_router(sim):
    ip_routing(sim, True)
    assert "100 percent" in ping(sim, "pc1", "192.168.1.10")
    trace = cli(sim, "pc1").execute("tracert 192.168.1.10")
    hops = [l.split()[-1] for l in trace.splitlines() if l.strip()[:1].isdigit()]
    assert hops == ["10.0.10.1", "10.0.99.2", "192.168.1.10"]
    # The switch pings out of the SVI its route uses.
    assert "100 percent" in ping(sim, "core", "192.168.1.10")


def test_no_route_and_no_ip_routing(sim):
    ip_routing(sim, True)
    s = cli(sim, "core")
    for line in ("configure terminal", "no ip route 0.0.0.0 0.0.0.0", "end"):
        s.execute(line)
    assert "0 percent" in ping(sim, "pc1", "192.168.1.10")
    ip_routing(sim, False)
    assert "0 percent" in ping(sim, "pc1", "10.0.20.10")


def test_running_config_keeps_routing(sim):
    ip_routing(sim, True)
    run = cli(sim, "core").execute("show running-config").splitlines()
    assert "ip routing" in run
    assert "ip route 0.0.0.0 0.0.0.0 10.0.99.2" in run


def test_identifies_as_a_9500(sim):
    ip_routing(sim, True)
    sim.advance_time(65)
    sim.run()
    neighbors = cli(sim, "r1").execute("show cdp neighbors")
    row = next(l for l in neighbors.splitlines() if l.startswith("CORE"))
    assert "R S I" in row and "C9500-16X" in row
    core = cli(sim, "core")
    assert "cat9k_iosxe.17.06.04.SPA.bin" in core.execute("dir flash:")
    for line in ("configure terminal", "interface te1/0/5", "no switchport"):
        core.execute(line)
    assert sim.topology.devices["core"].interfaces["Te1/0/5"].is_routed_port


def test_a_2960_does_not_route():
    sim = build(platform="C2960")
    s = cli(sim, "core")
    s.execute("configure terminal")
    assert s.execute("ip routing") == "% IP routing is not supported on this switch."
    s.execute("end")
    assert "0 percent" in ping(sim, "pc1", "10.0.20.10")
    assert "c2960-lanbasek9" in s.execute("dir flash:")


def test_show_version_is_ios_xe(sim):
    out = cli(sim, "core").execute("show version")
    assert "Cisco IOS XE Software, Version 17.06.04" in out
    assert "CORE uptime is 1 minute" in out
    assert "cisco C9500-16X (X86) processor" in out
    assert "8 Ten Gigabit Ethernet interfaces" in out
    assert "*    1 8     C9500-16X" in out
    assert "Configuration register is 0x102" in out
    assert 'System image file is "flash:cat9k_iosxe.17.06.04.SPA.bin"' in out
    # The same serial number every time.
    assert out == cli(sim, "core").execute("show version")
    # A 2960 keeps the simulator's own banner.
    assert "NetLab Academy Educational Simulator" in cli(build("C2960"), "core").execute("show version")

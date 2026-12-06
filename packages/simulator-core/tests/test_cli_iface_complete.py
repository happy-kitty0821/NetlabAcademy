"""
Tab completion of interface names, as on IOS: after ``interface`` /
``interfaces`` (and in an ``interface range`` list) ``gi`` completes to
``GigabitEthernet`` (the number follows with no space), ``fa0/1`` to
``FastEthernet0/1``, ``r`` to ``range``.  Keywords complete as before.
"""

from __future__ import annotations

import random

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Topology
from simulator_core.types import DeviceModel


def _sim() -> Simulation:
    rng = random.Random(7)
    topo = Topology()
    sw = Device(id="sw", model=DeviceModel.SWITCH, hostname="SW1")
    for n in range(1, 4):
        sw.add_interface(Interface(name=f"Fa0/{n}", mac=MACAddress.generate(rng)))
    for n in (1, 2):
        sw.add_interface(Interface(name=f"Gi0/{n}", mac=MACAddress.generate(rng)))
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    for n in range(3):
        r1.add_interface(Interface(name=f"Gi0/{n}", mac=MACAddress.generate(rng)))
    pc = Device(id="pc", model=DeviceModel.HOST, hostname="PC")
    pc.add_interface(Interface(name="eth0", mac=MACAddress.generate(rng)))
    for d in (sw, r1, pc):
        topo.add_device(d)
    return Simulation(topo, seed=7)


@pytest.fixture
def sim() -> Simulation:
    return _sim()


def _config(sim: Simulation, device: str) -> CLISession:
    s = CLISession(device_id=device, simulation=sim)
    s.execute("enable")
    s.execute("configure terminal")
    return s


@pytest.mark.parametrize("typed, line, done", [
    ("int gi", "interface GigabitEthernet", False),
    ("int g", "interface GigabitEthernet", False),
    ("int fa", "interface FastEthernet", False),
    ("int f", "interface FastEthernet", False),
    ("int fa0/1", "interface FastEthernet0/1", True),
    ("interface gi0/2", "interface GigabitEthernet0/2", True),
    ("int r", "interface range", True),
    ("int po", "interface Port-channel", False),
    ("int lo", "interface Loopback", False),
])
def test_switch_interface_names(sim, typed, line, done):
    assert _config(sim, "sw").complete_line(typed) == (line, done)


def test_range_list(sim):
    s = _config(sim, "sw")
    assert s.complete_line("int range fa0/1") == ("int range FastEthernet0/1", True)
    assert s.complete_line("int range fa0/1 - 3 , gi") == (
        "int range fa0/1 - 3 , GigabitEthernet", False)


def test_router_has_no_fastethernet(sim):
    s = _config(sim, "r1")
    assert s.complete_line("int gi0/0") == ("interface GigabitEthernet0/0", True)
    assert s.complete_line("int fa") == ("interface fa", True)       # no FastEthernet ports
    assert s.complete_line("int po") == ("interface po", True)       # no Port-channel on a router


def test_show_commands(sim):
    s = CLISession(device_id="sw", simulation=sim)
    s.execute("enable")
    assert s.complete_line("sh int fa0/2") == ("show interfaces FastEthernet0/2", True)
    assert s.complete_line("sh int gi") == ("show interfaces GigabitEthernet", False)
    assert s.complete_line("sh int st") == ("show interfaces status", True)
    assert s.complete_line("sh ip int gi0/1") == ("show ip interface GigabitEthernet0/1", True)


def test_ambiguous_or_elsewhere_is_unchanged(sim):
    s = _config(sim, "sw")
    assert s.complete_line("int x") == ("interface x", True)
    assert s.complete_line("hostname gi") == ("hostname gi", True)
    assert s.complete("int") == "interface"
    assert s.complete("int fa0/1") == "interface FastEthernet0/1"


def test_host_is_not_ios(sim):
    s = CLISession(device_id="pc", simulation=sim)
    assert s.complete_line("ipconfig gi") == ("ipconfig gi", True)


@pytest.mark.parametrize("line", [
    "interface GigabitEthernet0/1", "interface FastEthernet0/1",
    "interface range FastEthernet0/1 - 3", "interface Port-channel1", "interface Loopback0",
])
def test_completed_names_run(sim, line):
    s = _config(sim, "sw")
    assert s.execute(line) == ""
    assert s.prompt().endswith("(config-if)#") or s.prompt().endswith("(config-if-range)#")

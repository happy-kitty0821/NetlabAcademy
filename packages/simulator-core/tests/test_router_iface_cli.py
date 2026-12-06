"""
A router's ports are routed: switchport, spanning-tree, EtherChannel and
storm-control are not interface commands there.  IOS rejects them (Enter),
does not list them (?) and does not complete them (Tab).  A switch keeps them.
"""

from __future__ import annotations

import random

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Topology
from simulator_core.types import DeviceModel

INVALID = "% Invalid input detected at '^' marker."
SWITCH_ONLY = ["switchport", "spanning-tree", "channel-group", "channel-protocol", "storm-control"]


@pytest.fixture
def sim() -> Simulation:
    rng = random.Random(3)
    topo = Topology()
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    r1.add_interface(Interface(name="Gi0/0", mac=MACAddress.generate(rng)))
    sw = Device(id="sw", model=DeviceModel.SWITCH, hostname="SW1")
    sw.add_interface(Interface(name="Fa0/1", mac=MACAddress.generate(rng)))
    topo.add_device(r1)
    topo.add_device(sw)
    return Simulation(topo, seed=3)


def _iface(sim: Simulation, device: str, iface: str) -> CLISession:
    s = CLISession(device_id=device, simulation=sim)
    for line in ("enable", "configure terminal", f"interface {iface}"):
        s.execute(line)
    return s


@pytest.mark.parametrize("line", [
    "switchport mode access", "switchport access vlan 10", "no switchport",
    "channel-group 1 mode active", "storm-control broadcast level 10",
])
def test_router_rejects_switch_port_commands(sim, line):
    s = _iface(sim, "r1", "gi0/0")
    assert INVALID in s.execute(line)
    assert s.prompt() == "R1(config-if)#"
    assert "switchport" not in s.execute("do show running-config")


def test_router_help_and_tab(sim):
    s = _iface(sim, "r1", "gi0/0")
    listed = s.execute("?")
    for word in SWITCH_ONLY:
        assert f"  {word} " not in listed
    assert "  ip " in listed and "  shutdown " in listed
    assert s.execute("switchport ?") == "% Unrecognized command"
    assert s.complete("switchp") == "switchp"
    assert "switchport" not in s.execute("no ?")


def test_router_routed_port_still_configures(sim):
    s = _iface(sim, "r1", "gi0/0")
    assert s.execute("ip address 10.0.0.1 255.255.255.0") == ""
    assert s.execute("no shutdown") == ""
    assert " ip address 10.0.0.1 255.255.255.0" in s.execute("do show running-config")


def test_switch_keeps_them(sim):
    s = _iface(sim, "sw", "fa0/1")
    listed = s.execute("?")
    for word in SWITCH_ONLY:
        assert f"  {word}" in listed
    assert s.execute("switchport mode access") == ""
    assert s.complete("switchp") == "switchport"

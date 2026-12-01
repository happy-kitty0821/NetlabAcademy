"""
Spanning-tree timers on lab time (Simulation(stp_timers=True), as the web
app runs labs).

    PC1 ── Fa0/1 SW1 Gi0/1 ── Gi0/1 SW2 Fa0/1 ── PC2

A port the election makes forwarding passes through listening and
learning (forward-delay, 15 s each) first, unless it is a PortFast edge
port, or a Rapid PVST+ port that forwards at once (root port, or a link to
another Rapid PVST+ switch).  A lab starts settled.
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.l2.stp import PortState
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def _lab(mode: str, timers: bool = True):
    topo = Topology()
    for i in (1, 2):
        sw = Device(id=f"sw{i}", model=DeviceModel.SWITCH, hostname=f"SW{i}")
        sw.stp_mode = mode
        sw.add_interface(Interface(name="FastEthernet0/1", mac=MACAddress(f"aa:00:00:00:0{i}:01")))
        sw.add_interface(Interface(name="GigabitEthernet0/1", mac=MACAddress(f"aa:00:00:00:0{i}:11")))
        topo.add_device(sw)
        pc = Device(id=f"pc{i}", model=DeviceModel.HOST, hostname=f"PC{i}")
        iface = Interface(name="eth0", mac=MACAddress(f"00:50:79:66:68:0{i}"))
        iface.set_ip(f"192.168.1.{i}/24")
        pc.add_interface(iface)
        topo.add_device(pc)
        topo.add_link(Link(id=f"pc{i}", endpoint_a=(f"pc{i}", "eth0"), endpoint_b=(f"sw{i}", "FastEthernet0/1")))
    topo.add_link(Link(id="trunk", endpoint_a=("sw1", "GigabitEthernet0/1"),
                       endpoint_b=("sw2", "GigabitEthernet0/1")))
    sim = Simulation(topo, seed=1, stp_timers=timers)
    sim.settle_stp()
    s = {d: CLISession(device_id=d, simulation=sim) for d in ("sw1", "sw2", "pc1")}
    s["sw1"].execute("enable")
    s["sw2"].execute("enable")
    return sim, s


def _cfg(session: CLISession, *lines: str) -> None:
    session.execute("configure terminal")
    for line in lines:
        session.execute(line)
    session.execute("end")


def _state(sim, sw: str, port: str) -> PortState:
    return sim.get_switch(sw).stp.get_port_state(port, 1)


def _pings(sim) -> int:
    result = sim.get_host("pc1").ping("192.168.1.2", count=2)
    sim.run()
    return result.received


def _bounce(s, sw: str, port: str) -> None:
    _cfg(s[sw], f"interface {port}", "shutdown")
    _cfg(s[sw], f"interface {port}", "no shutdown")


def test_lab_starts_settled():
    sim, s = _lab("pvst")
    assert _state(sim, "sw1", "FastEthernet0/1") == PortState.FORWARDING
    assert _pings(sim) == 2


def test_pvst_port_listens_then_learns_then_forwards():
    sim, s = _lab("pvst")
    _bounce(s, "sw1", "fa0/1")
    assert _state(sim, "sw1", "FastEthernet0/1") == PortState.LISTENING
    assert "LIS" in s["sw1"].execute("show spanning-tree")
    assert _pings(sim) == 0
    sim.advance_time(15)
    assert _state(sim, "sw1", "FastEthernet0/1") == PortState.LEARNING
    assert "LRN" in s["sw1"].execute("show spanning-tree")
    assert _pings(sim) == 0
    sim.advance_time(15)
    assert _state(sim, "sw1", "FastEthernet0/1") == PortState.FORWARDING
    assert _pings(sim) == 2


def test_pvst_link_between_switches_waits_too():
    sim, s = _lab("pvst")
    _bounce(s, "sw1", "gi0/1")
    states = {_state(sim, "sw1", "GigabitEthernet0/1"), _state(sim, "sw2", "GigabitEthernet0/1")}
    assert states <= {PortState.LISTENING, PortState.FORWARDING} and PortState.LISTENING in states
    sim.advance_time(30)
    assert _pings(sim) == 2


def test_portfast_forwards_at_once():
    sim, s = _lab("pvst")
    _cfg(s["sw1"], "interface fa0/1", "spanning-tree portfast")
    _bounce(s, "sw1", "fa0/1")
    assert _state(sim, "sw1", "FastEthernet0/1") == PortState.FORWARDING
    assert _pings(sim) == 2


def test_rapid_pvst_switch_link_agrees_at_once():
    sim, s = _lab("rapid-pvst")
    _bounce(s, "sw1", "gi0/1")
    assert _state(sim, "sw1", "GigabitEthernet0/1") == PortState.FORWARDING
    assert _state(sim, "sw2", "GigabitEthernet0/1") == PortState.FORWARDING
    assert _pings(sim) == 2


def test_rapid_pvst_edge_without_portfast_still_waits():
    sim, s = _lab("rapid-pvst")
    _bounce(s, "sw1", "fa0/1")
    assert _state(sim, "sw1", "FastEthernet0/1") == PortState.DISCARDING
    sim.advance_time(15)
    assert _state(sim, "sw1", "FastEthernet0/1") == PortState.LEARNING
    sim.advance_time(15)
    assert _state(sim, "sw1", "FastEthernet0/1") == PortState.FORWARDING


def test_new_vlan_on_a_port_goes_through_the_timers():
    sim, s = _lab("pvst")
    _cfg(s["sw1"], "vlan 10", "exit", "interface fa0/1", "switchport access vlan 10")
    assert sim.get_switch("sw1").stp.get_port_state("FastEthernet0/1", 10) == PortState.LISTENING


@pytest.mark.parametrize("mode", ["pvst", "rapid-pvst"])
def test_without_timers_ports_forward_at_once(mode):
    sim, s = _lab(mode, timers=False)
    _bounce(s, "sw1", "fa0/1")
    assert _state(sim, "sw1", "FastEthernet0/1") == PortState.FORWARDING

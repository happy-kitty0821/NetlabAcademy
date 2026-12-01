"""
Adding and removing devices while the lab runs.

    PC1 ── Fa0/1 SW1 Fa0/2 ── (SW2 and PC2 added live)
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.exceptions import TopologyError
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel, InterfaceState


def _switch(i: int) -> Device:
    sw = Device(id=f"sw{i}", model=DeviceModel.SWITCH, hostname=f"SW{i}")
    for n in (1, 2):
        sw.add_interface(Interface(name=f"FastEthernet0/{n}", mac=MACAddress(f"aa:00:00:00:0{i}:0{n}")))
    return sw


def _pc(i: int) -> Device:
    pc = Device(id=f"pc{i}", model=DeviceModel.HOST, hostname=f"PC{i}")
    iface = Interface(name="eth0", mac=MACAddress(f"00:50:79:66:68:0{i}"))
    iface.set_ip(f"192.168.1.{i}/24")
    pc.add_interface(iface)
    return pc


@pytest.fixture()
def sim():
    topo = Topology()
    topo.add_device(_switch(1))
    topo.add_device(_pc(1))
    topo.add_link(Link(id="l1", endpoint_a=("pc1", "eth0"), endpoint_b=("sw1", "FastEthernet0/1")))
    return Simulation(topo, seed=1)


def _ping(sim) -> int:
    result = sim.get_host("pc1").ping("192.168.1.2", count=3)
    sim.run()
    return result.received


def _grow(sim) -> None:
    """Add SW2 and PC2 to the running lab and cable them."""
    sim.add_device(_switch(2))
    sim.add_device(_pc(2))
    sim.add_link(Link(id="l2", endpoint_a=("sw1", "FastEthernet0/2"), endpoint_b=("sw2", "FastEthernet0/1")))
    sim.add_link(Link(id="l3", endpoint_a=("pc2", "eth0"), endpoint_b=("sw2", "FastEthernet0/2")))


def test_added_devices_work(sim):
    _grow(sim)
    assert sim.get_switch("sw2") is not None and sim.get_host("pc2") is not None
    assert sim.topology.devices["sw2"].interfaces["FastEthernet0/1"].oper_state == InterfaceState.UP
    assert _ping(sim) == 3


def test_a_duplicate_id_is_refused(sim):
    with pytest.raises(TopologyError):
        sim.add_device(_switch(1))


def test_removing_a_device_unplugs_it(sim):
    _grow(sim)
    sim.remove_device("sw2")
    assert "sw2" not in sim.topology.devices
    assert all("sw2" not in (l.endpoint_a[0], l.endpoint_b[0]) for l in sim.topology.links)
    with pytest.raises(KeyError):
        sim.get_switch("sw2")
    port = sim.topology.devices["sw1"].interfaces["FastEthernet0/2"]
    assert port.oper_state == InterfaceState.DOWN
    texts = [e.text for e in sim.syslog_since(0) if e.device_id == "sw1"]
    assert any("FastEthernet0/2, changed state to down" in t for t in texts)
    assert _ping(sim) == 0
    # the freed port takes a new cable
    sim.add_device(_switch(3))
    sim.add_link(Link(id="l4", endpoint_a=("sw1", "FastEthernet0/2"), endpoint_b=("sw3", "FastEthernet0/1")))
    assert port.oper_state == InterfaceState.UP


def test_removing_an_unknown_device(sim):
    with pytest.raises(KeyError):
        sim.remove_device("nope")


def test_added_devices_survive_a_reset(sim):
    _grow(sim)
    sim.reset()
    assert {"sw2", "pc2"} <= set(sim.topology.devices)
    assert _ping(sim) == 3
    sim.remove_device("pc2")
    sim.reset()
    assert "pc2" not in sim.topology.devices

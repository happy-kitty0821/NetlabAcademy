"""
The event trace: reading new events with trace_since, and the rolling
trace a long-running lab uses (the newest events are kept).

    PC1 ── Fa0/1 SW1 Fa0/2 ── PC2
"""

from __future__ import annotations

from simulator_core.addresses import MACAddress
from simulator_core.events import TraceLimitReached
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def _topology() -> Topology:
    topo = Topology()
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    for n in (1, 2):
        sw.add_interface(Interface(name=f"FastEthernet0/{n}", mac=MACAddress(f"aa:00:00:00:01:0{n}")))
    topo.add_device(sw)
    for n in (1, 2):
        pc = Device(id=f"pc{n}", model=DeviceModel.HOST, hostname=f"PC{n}")
        iface = Interface(name="eth0", mac=MACAddress(f"00:50:79:66:68:0{n}"))
        iface.set_ip(f"192.168.1.{n}/24")
        pc.add_interface(iface)
        topo.add_device(pc)
        topo.add_link(Link(id=f"l{n}", endpoint_a=(f"pc{n}", "eth0"), endpoint_b=("sw1", f"FastEthernet0/{n}")))
    return topo


def _ping(sim: Simulation) -> None:
    sim.get_host("pc1").ping("192.168.1.2", count=1)
    sim.run()


def test_trace_since_returns_only_new_events():
    sim = Simulation(_topology(), seed=1)
    _ping(sim)
    first = sim.trace_total
    assert first == len(sim.trace) > 0
    _ping(sim)
    events, start = sim.trace_since(first)
    assert start == first
    assert events == sim.trace[first:]
    assert sim.trace_since(sim.trace_total) == ([], sim.trace_total)


def test_default_trace_stops_at_its_limit():
    sim = Simulation(_topology(), seed=1, max_trace=20)
    for _ in range(5):
        _ping(sim)
    assert len(sim.trace) == 21
    assert isinstance(sim.trace[-1], TraceLimitReached)


def test_rolling_trace_keeps_the_newest_events():
    sim = Simulation(_topology(), seed=1, max_trace=20, rolling_trace=True)
    for _ in range(10):
        _ping(sim)
    assert len(sim.trace) <= 20
    assert not any(isinstance(e, TraceLimitReached) for e in sim.trace)
    total = sim.trace_total
    assert total > 20                      # events kept counting
    events, start = sim.trace_since(0)     # the oldest were dropped
    assert start == total - len(sim.trace) and events == sim.trace
    _ping(sim)
    new, new_start = sim.trace_since(total)
    assert new_start == total and new and new == sim.trace[-len(new):]


def test_reset_starts_the_count_again():
    sim = Simulation(_topology(), seed=1, max_trace=20, rolling_trace=True)
    for _ in range(5):
        _ping(sim)
    sim.reset()
    assert sim.trace_total == 0 and sim.trace_since(0) == ([], 0)

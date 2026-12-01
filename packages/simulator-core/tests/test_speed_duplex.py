"""
Speed and duplex: autonegotiation and the mismatches CCNA troubleshooting
is about.

    PC1 ── Fa0/2 SW1 Fa0/1 ── Fa0/1 SW2 Fa0/2 ── PC2
                 SW1 Gi0/1 ── Gi0/0 R1
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


@pytest.fixture()
def lab():
    topo = Topology()
    for i in (1, 2):
        sw = Device(id=f"sw{i}", model=DeviceModel.SWITCH, hostname=f"SW{i}")
        for n in (1, 2):
            sw.add_interface(Interface(name=f"FastEthernet0/{n}", mac=MACAddress(f"aa:00:00:00:0{i}:0{n}")))
        sw.add_interface(Interface(name="GigabitEthernet0/1", mac=MACAddress(f"aa:00:00:00:0{i}:11")))
        topo.add_device(sw)
        pc = Device(id=f"pc{i}", model=DeviceModel.HOST, hostname=f"PC{i}")
        iface = Interface(name="eth0", mac=MACAddress(f"00:50:79:66:68:0{i}"))
        iface.set_ip(f"192.168.1.{i}/24")
        pc.add_interface(iface)
        topo.add_device(pc)
        topo.add_link(Link(id=f"pc{i}", endpoint_a=(f"pc{i}", "eth0"), endpoint_b=(f"sw{i}", "FastEthernet0/2")))
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    r1.add_interface(Interface(name="GigabitEthernet0/0", mac=MACAddress("aa:bb:cc:00:01:00")))
    topo.add_device(r1)
    topo.add_link(Link(id="sw-sw", endpoint_a=("sw1", "FastEthernet0/1"), endpoint_b=("sw2", "FastEthernet0/1")))
    topo.add_link(Link(id="uplink", endpoint_a=("sw1", "GigabitEthernet0/1"), endpoint_b=("r1", "GigabitEthernet0/0")))
    sim = Simulation(topo, seed=1)
    s = {d: CLISession(device_id=d, simulation=sim) for d in ("sw1", "sw2", "r1")}
    for sess in s.values():
        sess.execute("enable")
    return sim, s


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _status(s, sw: str, port: str) -> list[str]:
    """A port's row of "show interfaces status" (port given short: Fa0/1)."""
    from simulator_core.naming import short_name
    rows = s[sw].execute("show interfaces status").splitlines()[1:]
    line = next(l for l in rows if short_name(l.split()[0]) == port)
    return line.split()[1:]


def _ping_rate(sim, count: int = 20) -> int:
    result = sim.get_host("pc1").ping("192.168.1.2", count=count)
    sim.run()
    return result.received


def test_defaults_negotiate_full_duplex_at_the_top_speed(lab):
    sim, s = lab
    assert _status(s, "sw1", "Fa0/1")[:4] == ["connected", "1", "a-full", "a-100"]
    assert _status(s, "sw1", "Gi0/1")[:4] == ["connected", "1", "a-full", "a-1000"]
    assert _status(s, "sw1", "Fa0/2")[:4] == ["connected", "1", "a-full", "a-100"]   # the PC
    assert "Full-duplex, 100Mb/s" in s["sw1"].execute("show interfaces fa0/1")
    assert "Full-duplex, 1000Mb/s" in s["r1"].execute("show interfaces g0/0")


def test_both_ends_hard_coded(lab):
    sim, s = lab
    for sw in ("sw1", "sw2"):
        _cfg(s[sw], "interface fa0/1", "speed 100", "duplex full")
    assert _status(s, "sw1", "Fa0/1")[:4] == ["connected", "1", "full", "100"]
    assert _ping_rate(sim, 10) == 10


def test_duplex_mismatch(lab):
    sim, s = lab
    # SW1 hard-coded; SW2 still negotiates, senses 100 Mb/s, defaults to half.
    _cfg(s["sw1"], "interface fa0/1", "speed 100", "duplex full")
    assert _status(s, "sw1", "Fa0/1")[2:4] == ["full", "100"]
    assert _status(s, "sw2", "Fa0/1")[2:4] == ["a-half", "a-100"]
    assert "Half-duplex, 100Mb/s" in s["sw2"].execute("show interfaces fa0/1")
    received = _ping_rate(sim)
    assert 0 < received < 20                      # the link works, badly
    half = s["sw2"].execute("show interfaces fa0/1")
    full = s["sw1"].execute("show interfaces fa0/1")
    assert "0 late collision" not in half and "late collision" in half
    assert "0 CRC" not in full and " CRC" in full
    # CDP reports it on both ends
    sim.advance_time(1)
    logs = [e.text for e in sim.syslog_since(0)]
    assert ("%CDP-4-DUPLEX_MISMATCH: duplex mismatch discovered on FastEthernet0/1 "
            "(not full duplex), with SW1 FastEthernet0/1 (full duplex).") in logs
    assert ("%CDP-4-DUPLEX_MISMATCH: duplex mismatch discovered on FastEthernet0/1 "
            "(not half duplex), with SW2 FastEthernet0/1 (half duplex).") in logs


def test_fixing_the_mismatch(lab):
    sim, s = lab
    _cfg(s["sw1"], "interface fa0/1", "speed 100", "duplex full")
    _cfg(s["sw2"], "interface fa0/1", "speed 100", "duplex full")
    assert _status(s, "sw2", "Fa0/1")[2:4] == ["full", "100"]
    assert _ping_rate(sim) == 20
    _cfg(s["sw1"], "interface fa0/1", "speed auto", "duplex auto")
    _cfg(s["sw2"], "interface fa0/1", "speed auto", "duplex auto")
    assert _status(s, "sw1", "Fa0/1")[2:4] == ["a-full", "a-100"]


def test_speed_mismatch_brings_the_link_down(lab):
    sim, s = lab
    _cfg(s["sw1"], "interface fa0/1", "speed 10", "duplex full")
    _cfg(s["sw2"], "interface fa0/1", "speed 100", "duplex full")
    assert _status(s, "sw1", "Fa0/1")[0] == "notconnect"
    assert _status(s, "sw1", "Fa0/1")[2:4] == ["full", "10"]
    assert "line protocol is down" in s["sw2"].execute("show interfaces fa0/1")
    assert _ping_rate(sim, 5) == 0


def test_speed_alone_still_negotiates(lab):
    sim, s = lab
    _cfg(s["sw1"], "interface fa0/1", "speed 10")
    assert _status(s, "sw1", "Fa0/1")[2:4] == ["a-full", "10"]
    assert _status(s, "sw2", "Fa0/1")[2:4] == ["a-full", "a-10"]


def test_speed_values_depend_on_the_port(lab):
    sim, s = lab
    out = _cfg(s["sw1"], "interface fa0/1", "speed 1000", "interface gi0/1", "speed 1000")
    assert out[1].endswith("% Invalid input detected at '^' marker.")
    assert out[3] == ""


def test_running_config_and_saved_config(lab):
    from simulator_core.startup import load_config_text
    sim, s = lab
    _cfg(s["sw1"], "interface fa0/1", "speed 100", "duplex half")
    run = s["sw1"].execute("show running-config")
    assert "interface FastEthernet0/1\n speed 100\n duplex half\n!" in run
    assert load_config_text(sim, "sw2", run) == []
    fa01 = sim.topology.devices["sw2"].interfaces["FastEthernet0/1"]
    assert (fa01.speed_config, fa01.duplex) == (100, "half")


def test_clear_counters(lab):
    sim, s = lab
    _cfg(s["sw1"], "interface fa0/1", "speed 100", "duplex full")
    _ping_rate(sim)
    s["sw2"].execute("clear counters")
    assert "0 late collision" in s["sw2"].execute("show interfaces fa0/1")

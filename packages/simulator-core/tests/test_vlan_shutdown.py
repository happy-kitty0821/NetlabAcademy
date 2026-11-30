"""
VLAN configuration mode: ``shutdown`` and ``state active | suspend``.

    PC1 ── Fa0/1 SW1 Fa0/2 ── PC2          both ports in VLAN 10

A VLAN that is shut down (act/lshut) or suspended stays in the VLAN
database but switches no traffic until it is turned back on.
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.cli.engine import CLIMode
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


@pytest.fixture()
def lab():
    topo = Topology()
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    for n in range(1, 5):
        sw.add_interface(Interface(name=f"FastEthernet0/{n}",
                                   mac=MACAddress(f"aa:00:00:00:01:{n:02x}")))
    topo.add_device(sw)
    for n in (1, 2):
        pc = Device(id=f"pc{n}", model=DeviceModel.HOST, hostname=f"PC{n}")
        pc.add_interface(Interface(name="FastEthernet0", mac=MACAddress(f"00:50:79:66:68:0{n}")))
        topo.add_device(pc)
        topo.add_link(Link(id=f"l{n}", endpoint_a=(f"pc{n}", "FastEthernet0"),
                           endpoint_b=("sw1", f"FastEthernet0/{n}")))
    sim = Simulation(topo, seed=1)
    s = {d: CLISession(device_id=d, simulation=sim) for d in ("sw1", "pc1", "pc2")}
    s["pc1"].execute("ipconfig 192.168.10.1 255.255.255.0")
    s["pc2"].execute("ipconfig 192.168.10.2 255.255.255.0")
    s["sw1"].execute("enable")
    _cfg(s["sw1"], "vlan 10", "name USERS", "exit",
         "interface range fa0/1 - 2", "switchport mode access", "switchport access vlan 10")
    return sim, s


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _pings(sim) -> int:
    result = sim.get_host("pc1").ping("192.168.10.2", count=2)
    sim.run()
    return result.received


def _status(s, vlan: int) -> str:
    row = next(l for l in s["sw1"].execute("show vlan brief").splitlines()
               if l.startswith(f"{vlan} "))
    return row.split()[2]


def test_vlan_mode_help_lists_shutdown_and_state(lab):
    sim, s = lab
    s["sw1"].execute("configure terminal")
    s["sw1"].execute("vlan 10")
    help_text = s["sw1"].execute("?")
    assert "shutdown" in help_text and "state" in help_text
    assert "active" in s["sw1"].execute("state ?") and "suspend" in s["sw1"].execute("state ?")


def test_shutdown_stops_switching_and_no_shut_restores_it(lab):
    sim, s = lab
    assert _pings(sim) == 2 and _status(s, 10) == "active"
    assert _cfg(s["sw1"], "vlan 10", "shutdown") == ["", ""]
    assert _status(s, 10) == "act/lshut"
    assert _pings(sim) == 0
    # the abbreviations from the bug report
    assert _cfg(s["sw1"], "vlan 10", "no sh") == ["", ""]
    assert _status(s, 10) == "active"
    assert _pings(sim) == 2
    _cfg(s["sw1"], "vlan 10", "shutdown", "no shut")
    assert _status(s, 10) == "active"


def test_state_suspend_and_active(lab):
    sim, s = lab
    _cfg(s["sw1"], "vlan 10", "state suspend")
    assert _status(s, 10) == "suspended"
    assert _pings(sim) == 0
    _cfg(s["sw1"], "vlan 10", "shutdown")
    assert _status(s, 10) == "sus/lshut"
    _cfg(s["sw1"], "vlan 10", "no shutdown", "state active")
    assert _status(s, 10) == "active"
    assert _pings(sim) == 2
    _cfg(s["sw1"], "vlan 10", "state suspend", "no state")
    assert _status(s, 10) == "active"


def test_vlan_1_cannot_be_shut_or_suspended(lab):
    sim, s = lab
    out = _cfg(s["sw1"], "vlan 1", "shutdown", "state suspend")
    assert out[1] == "%Default VLAN 1 may not be shut down."
    assert out[2] == "%Default VLAN 1 may not be suspended."
    assert _status(s, 1) == "active"


def test_other_vlans_keep_switching(lab):
    sim, s = lab
    _cfg(s["sw1"], "vlan 20", "shutdown", "exit",
         "interface range fa0/1 - 2", "switchport access vlan 1")
    assert _pings(sim) == 2


def test_recreated_vlan_starts_active(lab):
    sim, s = lab
    _cfg(s["sw1"], "vlan 10", "shutdown", "state suspend", "exit", "no vlan 10", "vlan 10")
    assert _status(s, 10) == "active"


def test_exit_returns_to_global_config(lab):
    sim, s = lab
    s["sw1"].execute("configure terminal")
    s["sw1"].execute("vlan 10")
    s["sw1"].execute("shutdown")
    s["sw1"].execute("exit")
    assert s["sw1"].mode == CLIMode.GLOBAL_CONFIG


def test_vlan_state_survives_reload(lab):
    """Like the VLANs themselves, their state lives in vlan.dat."""
    sim, s = lab
    _cfg(s["sw1"], "vlan 10", "shutdown")
    s["sw1"].execute("write memory")
    s["sw1"].power_cycle()
    s["sw1"].execute("")
    s["sw1"].execute("")
    s["sw1"].execute("enable")
    assert _status(s, 10) == "act/lshut"

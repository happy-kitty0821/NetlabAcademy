"""
VTP versions 1 and 2.

    SW1 Gi0/1 ── Gi0/1 SW2 Gi0/2 ── Gi0/1 SW3 Gi0/2 ── Gi0/1 SW4

All links are trunks.  Switches start as VTP servers with a NULL domain.
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.startup import apply_lab_state, lab_state
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def _topology() -> Topology:
    topo = Topology()
    for i in range(1, 5):
        sw = Device(id=f"sw{i}", model=DeviceModel.SWITCH, hostname=f"SW{i}")
        for n in (1, 2):
            sw.add_interface(Interface(name=f"GigabitEthernet0/{n}", mac=MACAddress(f"00:19:e8:6a:0{i}:0{n}")))
        topo.add_device(sw)
    for i in range(1, 4):
        a_port = "GigabitEthernet0/1" if i == 1 else "GigabitEthernet0/2"
        topo.add_link(Link(id=f"l{i}", endpoint_a=(f"sw{i}", a_port),
                           endpoint_b=(f"sw{i + 1}", "GigabitEthernet0/1")))
    return topo


@pytest.fixture()
def lab():
    sim = Simulation(_topology(), seed=1)
    s = {f"sw{i}": CLISession(device_id=f"sw{i}", simulation=sim) for i in range(1, 5)}
    for sess in s.values():
        sess.execute("enable")
        _cfg(sess, "interface range gi0/1 - 2", "switchport mode trunk")
    return sim, s


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _vtp(sim, sw: str):
    return sim.get_switch(sw).vtp


def _vlans(sim, sw: str) -> set[int]:
    return set(sim.get_switch(sw).vlans)


def test_defaults(lab):
    sim, s = lab
    status = s["sw1"].execute("show vtp status")
    assert "VTP Operating Mode                : Server" in status
    assert "VTP Domain Name                 : \n" in status
    assert "Configuration Revision            : 0" in status
    assert "VTP version running             : 1" in status


def test_server_revision_counts_vlan_changes(lab):
    sim, s = lab
    _cfg(s["sw1"], "vlan 10", "name USERS", "exit", "vlan 20")
    assert _vtp(sim, "sw1").revision == 3                # create, name, create
    _cfg(s["sw1"], "no vlan 20")
    assert _vtp(sim, "sw1").revision == 4
    assert 10 not in _vlans(sim, "sw2")                  # NULL domain: nothing sent


def test_clients_learn_the_domain_and_the_vlans(lab):
    sim, s = lab
    _cfg(s["sw1"], "vtp domain CCNA")
    for sw in ("sw2", "sw3", "sw4"):
        assert _cfg(s[sw], "vtp mode client") == ["Setting device to VTP Client mode for VLANS."]
    _cfg(s["sw1"], "vlan 10", "name USERS")
    for sw in ("sw2", "sw3", "sw4"):
        assert _vtp(sim, sw).domain == "CCNA"            # learnt from the trunk
        assert sim.get_switch(sw).vlans.get(10) == "USERS"
        assert _vtp(sim, sw).revision == 2
    assert "USERS" in s["sw4"].execute("show vlan brief")
    _cfg(s["sw1"], "no vlan 10")
    assert 10 not in _vlans(sim, "sw4")


def test_a_client_cannot_change_vlans(lab):
    sim, s = lab
    _cfg(s["sw1"], "vtp domain CCNA", "vlan 10")
    _cfg(s["sw2"], "vtp mode client")
    out = _cfg(s["sw2"], "vlan 30", "no vlan 10")
    assert out == ["VTP VLAN configuration not allowed when device is in CLIENT mode."] * 2
    assert _vlans(sim, "sw2") >= {10} and 30 not in _vlans(sim, "sw2")


def test_transparent_keeps_its_own_vlans_and_relays(lab):
    sim, s = lab
    _cfg(s["sw1"], "vtp domain CCNA")
    _cfg(s["sw2"], "vtp domain CCNA", "vtp mode transparent")
    _cfg(s["sw3"], "vtp mode client")
    _cfg(s["sw2"], "vlan 99")                             # local only
    assert _vtp(sim, "sw2").revision == 0
    _cfg(s["sw1"], "vlan 10")
    assert 10 not in _vlans(sim, "sw2")                   # not applied...
    assert 10 in _vlans(sim, "sw3") and 99 not in _vlans(sim, "sw3")   # ...but relayed
    run = s["sw2"].execute("show running-config")
    assert "vtp domain CCNA\nvtp mode transparent\n!" in run and "vlan 99\n!" in run


def test_v1_transparent_relays_only_its_own_domain(lab):
    sim, s = lab
    _cfg(s["sw1"], "vtp domain CCNA")
    _cfg(s["sw2"], "vtp domain OTHER", "vtp mode transparent")
    _cfg(s["sw3"], "vtp domain CCNA", "vtp mode client")
    _cfg(s["sw1"], "vlan 10")
    assert 10 not in _vlans(sim, "sw3")
    _cfg(s["sw2"], "vtp version 2")                       # version 2 relays any domain
    _cfg(s["sw1"], "vlan 11")
    assert {10, 11} <= _vlans(sim, "sw3")


def test_password_must_match(lab):
    sim, s = lab
    _cfg(s["sw1"], "vtp domain CCNA", "vtp password cisco")
    _cfg(s["sw2"], "vtp domain CCNA", "vtp mode client")
    _cfg(s["sw1"], "vlan 10")
    assert 10 not in _vlans(sim, "sw2")
    assert _cfg(s["sw2"], "vtp password cisco") == ["Setting device VTP password to cisco"]
    assert 10 in _vlans(sim, "sw2")
    assert s["sw2"].execute("show vtp password") == "VTP Password: cisco"
    assert s["sw3"].execute("show vtp password") == "The VTP password is not configured."


def test_a_higher_revision_switch_overwrites_the_domain(lab):
    sim, s = lab
    # SW4 is built elsewhere (cut off): same domain, three changes (revision 3)
    _cfg(s["sw3"], "interface gi0/2", "shutdown")
    _cfg(s["sw1"], "vtp domain CCNA", "vlan 10", "name USERS")   # revision 2
    _cfg(s["sw2"], "vtp mode client")
    assert 10 in _vlans(sim, "sw2")
    _cfg(s["sw4"], "vtp domain CCNA", "vlan 50", "exit", "vlan 60", "exit", "vlan 70")
    assert _vtp(sim, "sw4").revision == 3
    _cfg(s["sw3"], "vtp mode transparent", "vtp domain CCNA", "interface gi0/2", "no shutdown")
    # SW4's database wins everywhere in the domain: VLAN 10 is gone
    for sw in ("sw1", "sw2"):
        assert _vlans(sim, sw) == {1, 50, 60, 70}
        assert _vtp(sim, sw).revision == 3


def test_domain_and_transparent_reset_the_revision(lab):
    sim, s = lab
    _cfg(s["sw1"], "vlan 10", "vlan 11")
    assert _vtp(sim, "sw1").revision == 2
    assert _cfg(s["sw1"], "vtp domain LAB") == ["Changing VTP domain name from NULL to LAB"]
    assert _vtp(sim, "sw1").revision == 0
    _cfg(s["sw1"], "vlan 12", "exit", "vtp mode transparent")
    assert _vtp(sim, "sw1").revision == 0


def test_extended_vlans_need_transparent_mode(lab):
    sim, s = lab
    out = _cfg(s["sw1"], "vlan 2000")
    assert out[0].startswith("Failed to create VLANs 2000")
    assert 2000 not in _vlans(sim, "sw1")
    _cfg(s["sw1"], "vtp mode transparent", "vlan 2000")
    assert 2000 in _vlans(sim, "sw1")


def test_version_3_and_pruning(lab):
    sim, s = lab
    out = _cfg(s["sw1"], "vtp version 3", "vtp version 2", "vtp pruning")
    assert "not supported" in out[0] and out[1] == ""
    status = s["sw1"].execute("show vtp status")
    assert "VTP version running             : 2" in status and "Pruning Mode                : Enabled" in status
    assert "Summary advertisements transmitted" in s["sw1"].execute("show vtp counters")


def test_cdp_advertises_the_domain(lab):
    sim, s = lab
    _cfg(s["sw1"], "vtp domain CCNA")
    sim.advance_time(1)
    assert "VTP Management Domain: 'CCNA'" in s["sw2"].execute("show cdp neighbors detail")


def test_vtp_settings_survive_a_restart(lab):
    sim, s = lab
    _cfg(s["sw1"], "vtp domain CCNA", "vtp password cisco", "vtp version 2", "vlan 10")
    kept = lab_state(sim, "sw1")
    assert kept["vtp"] == {"mode": "server", "domain": "CCNA", "password": "cisco",
                           "version": 2, "pruning": False, "revision": 1}
    sim2 = Simulation(_topology(), seed=1)
    assert apply_lab_state(sim2, "sw1", kept) == []
    assert sim2.get_switch("sw1").vtp.revision == 1 and 10 in sim2.get_switch("sw1").vlans

"""
Turning spanning tree off and on: "[no] spanning-tree vlan <list>" and
"no spanning-tree mode".

Triangle (SW1 is the root):

    SW1 Fa0/1 ──── Fa0/1 SW2
    SW1 Fa0/2 ──── Fa0/1 SW3
    SW2 Fa0/2 ──── Fa0/2 SW3        SW3 Fa0/2 is the alternate (blocked) port
    PC1 on SW1 Fa0/10, PC3 on SW3 Fa0/10
"""

from __future__ import annotations

from simulator_core.l2.stp import PortRole, PortState, STPMode

from tests.test_stp_guards import _cfg, _logs, _ping, _port, lab  # noqa: F401  (fixture)

ALL = ("sw1", "sw2", "sw3")


def _stp(sim, dev: str):
    return sim.get_switch(dev).stp


def test_no_spanning_tree_vlan_on_every_switch_makes_a_loop(lab):
    sim, s = lab
    for dev in ALL:
        assert _cfg(s[dev], "no spanning-tree vlan 1") == [""]
    for dev in ALL:
        assert not _stp(sim, dev).runs_on(1)
        assert _stp(sim, dev).get_instance(1) is None
    # Nothing blocks any more: the redundant link forwards and frames loop.
    assert _stp(sim, "sw3").is_port_forwarding("Fa0/2")
    assert _ping(s) == "....."
    assert _logs(sim, "MACFLAP_NOTIF"), "a loop makes MAC addresses flap"


def test_show_spanning_tree_for_a_disabled_vlan(lab):
    sim, s = lab
    _cfg(s["sw2"], "no spanning-tree vlan 1")
    assert (s["sw2"].execute("show spanning-tree vlan 1")
            == "Spanning tree instance(s) for vlan 1 does not exist.")
    assert s["sw2"].execute("show spanning-tree") == "No spanning tree instance exists."
    assert "VLAN0001" not in s["sw2"].execute("show spanning-tree summary")


def test_spanning_tree_vlan_turns_it_back_on(lab):
    sim, s = lab
    for dev in ALL:
        _cfg(s[dev], "no spanning-tree vlan 1")
    for dev in ALL:
        _cfg(s[dev], "spanning-tree vlan 1")
    assert sim.get_switch("sw1").stp.get_instance(1).is_root
    assert _port(sim, "sw3", "Fa0/2").role == PortRole.ALTERNATE
    assert _ping(s) == "!!!!!"
    assert "VLAN0001" in s["sw2"].execute("show spanning-tree vlan 1")


def test_a_switch_without_stp_still_passes_bpdus(lab):
    # SW2 floods the BPDUs of SW1 and SW3 like ordinary multicast, so SW3
    # hears SW1 on both ports at the same cost.  The tie goes to the lower
    # sender port: SW1 Fa0/1 (128.1, through SW2) beats SW1 Fa0/2 (128.2),
    # so Fa0/2 becomes SW3's root port and Fa0/1 blocks -- still no loop.
    sim, s = lab
    _cfg(s["sw2"], "no spanning-tree vlan 1")
    assert _port(sim, "sw3", "Fa0/2").role == PortRole.ROOT
    assert _port(sim, "sw3", "Fa0/1").role == PortRole.ALTERNATE
    assert not _stp(sim, "sw3").is_port_forwarding("Fa0/1")
    assert _stp(sim, "sw2").is_port_forwarding("Fa0/1")
    assert _stp(sim, "sw2").is_port_forwarding("Fa0/2")
    assert _ping(s) == "!!!!!"
    assert not _logs(sim, "MACFLAP_NOTIF")


def test_disabling_one_vlan_leaves_the_others(lab):
    sim, s = lab
    for dev in ALL:
        _cfg(s[dev], "vlan 10", "exit")
    for dev in ("sw1", "sw2", "sw3"):
        _cfg(s[dev], "switchport mode trunk", iface="range FastEthernet0/1 - 2")
    _cfg(s["sw1"], "no spanning-tree vlan 10")
    stp = _stp(sim, "sw1")
    assert stp.runs_on(1) and not stp.runs_on(10)
    assert stp.get_instance(10) is None and stp.instance_settings(10) is not None
    out = s["sw1"].execute("show spanning-tree")
    assert "VLAN0001" in out and "VLAN0010" not in out


def test_running_config_lists_disabled_vlans(lab):
    sim, s = lab
    _cfg(s["sw1"], "no spanning-tree vlan 1-5,7")
    run = s["sw1"].execute("show running-config")
    assert "no spanning-tree vlan 1-5,7" in run
    _cfg(s["sw1"], "spanning-tree vlan 1-7")
    assert "no spanning-tree vlan" not in s["sw1"].execute("show running-config")


def test_port_settings_survive_disable(lab):
    sim, s = lab
    _cfg(s["sw1"], "spanning-tree portfast", iface="FastEthernet0/10")
    _cfg(s["sw1"], "no spanning-tree vlan 1", "spanning-tree vlan 1")
    assert _port(sim, "sw1", "Fa0/10").portfast
    assert _port(sim, "sw1", "Fa0/10").role == PortRole.EDGE
    assert " spanning-tree portfast" in s["sw1"].execute("show running-config")


def test_no_spanning_tree_mode_restores_the_default(lab):
    sim, s = lab
    _cfg(s["sw1"], "spanning-tree mode pvst")
    assert _stp(sim, "sw1").mode == STPMode.PVST
    assert _cfg(s["sw1"], "no spanning-tree mode pvst") == [""]
    assert _stp(sim, "sw1").mode == STPMode.RAPID_PVST
    _cfg(s["sw1"], "spanning-tree mode pvst")
    assert _cfg(s["sw1"], "no spanning-tree mode") == [""]
    assert _stp(sim, "sw1").mode == STPMode.RAPID_PVST
    # Spanning tree is still running: the mode is not an on/off switch.
    assert _stp(sim, "sw1").runs_on(1)
    assert _port(sim, "sw3", "Fa0/2").state != PortState.FORWARDING


def test_no_spanning_tree_help_lists_mode_and_vlan(lab):
    sim, s = lab
    s["sw1"].execute("configure terminal")
    out = s["sw1"].execute("no spanning-tree ?")
    assert "mode" in out and "vlan" in out

"""
Storm control: "storm-control <type> level ...", "storm-control action ...",
"show storm-control", and what a port does when traffic or a broadcast
storm goes over its level.

Triangle from test_stp_guards (SW1 is the root):

    SW1 Fa0/1 ──── Fa0/1 SW2
    SW1 Fa0/2 ──── Fa0/1 SW3
    SW2 Fa0/2 ──── Fa0/2 SW3        SW3 Fa0/2 blocks while spanning tree runs
    PC1 on SW1 Fa0/10, PC3 on SW3 Fa0/10
"""

from __future__ import annotations

from ipaddress import IPv4Address

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.events import FrameArrival, FrameDropped
from simulator_core.frames import ARPMessage, EthernetFrame
from simulator_core.l2.storm_control import format_rate, parse_rate, traffic_type

from tests.test_stp_guards import _cfg, _logs, _ping, lab  # noqa: F401  (fixture)

ALL = ("sw1", "sw2", "sw3")
PC1_MAC = MACAddress("00:50:79:66:68:aa")
_ids = iter(range(10**6))


def _show(s, dev: str, args: str = "") -> list[str]:
    return s[dev].execute(f"show storm-control {args}".strip()).splitlines()[2:]


def _row(s, dev: str, port: str, kind: str = "") -> list[str]:
    """Interface, state, upper, lower, current for one port."""
    line = _show(s, dev, f"{port} {kind}")[0]
    return [line[a:b].strip() for a, b in ((0, 11), (11, 26), (26, 37), (39, 50), (52, None))]


def _broadcasts(sim, count: int, dev: str = "sw1", port: "str" = "Fa0/10") -> None:
    """*count* ARP broadcasts from PC1 arriving on SW1 Fa0/10."""
    switch = sim.get_switch(dev)
    for _ in range(count):
        arp = ARPMessage(operation=ARPMessage.ARP_REQUEST, sender_mac=PC1_MAC,
                         sender_ip=IPv4Address("10.0.0.1"),
                         target_mac=MACAddress("00:00:00:00:00:00"),
                         target_ip=IPv4Address("10.0.0.77"))
        frame = EthernetFrame(src_mac=PC1_MAC, dst_mac=MACAddress("ff:ff:ff:ff:ff:ff"),
                              ethertype=EthernetFrame.ETHERTYPE_ARP, payload=arp,
                              frame_id=f"storm-test-{next(_ids)}")
        switch.handle_frame_arrival(FrameArrival(
            time=sim.clock, seq=sim.next_seq(), device_id=dev,
            interface_name=port, frame=frame))
    sim.run()


def _suppressed(sim) -> list[str]:
    return [e.reason for e in sim.trace if isinstance(e, FrameDropped)
            and e.reason.startswith("storm control")]


def _no_stp(s) -> None:
    for dev in ALL:
        _cfg(s[dev], "no spanning-tree vlan 1")


# ── Configuration ────────────────────────────────────────────────────────────

def test_configuration_and_running_config(lab):
    sim, s = lab
    assert _cfg(s["sw1"], "storm-control broadcast level 20",
                "storm-control multicast level pps 1k 500",
                "storm-control unicast level bps 10m",
                "storm-control action shutdown", "storm-control action trap",
                iface="fa0/10") == [""] * 5
    config = s["sw1"].execute("show running-config interface fa0/10")
    assert (" storm-control broadcast level 20.00\n"
            " storm-control multicast level pps 1k 500\n"
            " storm-control unicast level bps 10m\n"
            " storm-control action shutdown\n"
            " storm-control action trap\n") in config
    _cfg(s["sw1"], "no storm-control multicast level", "no storm-control action trap",
         iface="fa0/10")
    config = s["sw1"].execute("show running-config interface fa0/10")
    assert "multicast" not in config and "action trap" not in config
    assert " storm-control action shutdown" in config


def test_help_and_bad_input(lab):
    sim, s = lab
    help_text = _cfg(s["sw1"], "storm-control ?", iface="fa0/10")[0]
    for word in ("action", "broadcast", "multicast", "unicast"):
        assert word in help_text
    level_help = _cfg(s["sw1"], "storm-control broadcast level ?", iface="fa0/10")[0]
    assert "<0.00 - 100.00>" in level_help and "pps" in level_help and "bps" in level_help
    out = _cfg(s["sw1"], "storm-control broadcast level 120",
               "storm-control broadcast level 10 20",
               "storm-control broadcast level pps",
               "storm-control broadcast level pps lots",
               iface="fa0/10")
    assert "% Invalid input" in out[0]
    assert out[1] == "% Falling threshold must be less than or equal to the rising threshold"
    assert out[2] == "% Incomplete command."
    assert "% Invalid input" in out[3]
    assert not sim.topology.devices["sw1"].interfaces["Fa0/10"].storm_control


def test_show_storm_control(lab):
    sim, s = lab
    _cfg(s["sw1"], "storm-control broadcast level 20 10", iface="fa0/10")
    out = s["sw1"].execute("show storm-control").splitlines()
    assert out[:2] == ["Interface  Filter State   Upper        Lower        Current",
                       "---------  -------------  -----------  -----------  ----------"]
    assert _row(s, "sw1", "fa0/10") == ["Fa0/10", "Forwarding", "20.00%", "10.00%", "0.00%"]
    # Another type, and a port without storm control
    assert _show(s, "sw1", "multicast") == []
    assert _row(s, "sw1", "fa0/1") == ["Fa0/1", "Inactive", "100.00%", "100.00%", "N/A"]


@pytest.mark.parametrize("text, value", [("500", 500), ("1k", 1000), ("1.5m", 1_500_000),
                                         ("2g", 2_000_000_000), ("lots", None)])
def test_rates(text, value):
    assert parse_rate(text) == value
    if value is not None:
        assert parse_rate(format_rate(value)) == value


def test_traffic_types():
    def frame(dst):
        return EthernetFrame(src_mac=PC1_MAC, dst_mac=MACAddress(dst), ethertype=0x0800,
                             frame_id="x")
    assert traffic_type(frame("ff:ff:ff:ff:ff:ff")) == "broadcast"
    assert traffic_type(frame("01:00:5e:00:00:01")) == "multicast"
    assert traffic_type(frame("00:50:79:66:68:01")) == "unicast"


# ── Traffic over the level ───────────────────────────────────────────────────

def test_broadcasts_over_the_level_are_filtered(lab):
    sim, s = lab
    _cfg(s["sw1"], "storm-control broadcast level pps 3 1", iface="fa0/10")
    _broadcasts(sim, 5)
    # The fourth broadcast in the second goes over 3 pps: it and the next drop.
    assert len(_suppressed(sim)) == 2
    assert _row(s, "sw1", "fa0/10") == ["Fa0/10", "Blocking", "3 pps", "1 pps", "5 pps"]
    assert _logs(sim, "FILTERED") == [
        "A packet storm was detected on Fa0/10. "
        "A packet filter action has been applied on the interface."]
    # Still above the falling level when the second ends: keeps blocking.
    sim.advance_time(1)
    assert _row(s, "sw1", "fa0/10")[1] == "Blocking"
    # A quiet second: below the falling level, forwarding again.
    sim.advance_time(1)
    assert _row(s, "sw1", "fa0/10")[1] == "Forwarding"
    _broadcasts(sim, 2)
    assert len(_suppressed(sim)) == 2


def test_other_traffic_still_passes(lab):
    sim, s = lab
    assert _ping(s) == "!!!!!"          # PC1 learns PC3's address
    _cfg(s["sw1"], "storm-control broadcast level pps 1", iface="fa0/10")
    _broadcasts(sim, 3)
    assert _row(s, "sw1", "fa0/10")[1] == "Blocking"
    assert _ping(s) == "!!!!!"          # unicast is not limited


def test_action_shutdown_err_disables_the_port(lab):
    sim, s = lab
    _cfg(s["sw1"], "storm-control broadcast level pps 2", "storm-control action shutdown",
         iface="fa0/10")
    _broadcasts(sim, 3)
    iface = sim.topology.devices["sw1"].interfaces["Fa0/10"]
    assert iface.err_disabled == "storm-control"
    assert _logs(sim, "SHUTDOWN") == [
        "A packet storm was detected on Fa0/10. The interface has been disabled."]
    assert any("storm-control error detected on" in m for m in _logs(sim, "ERR_DISABLE"))
    assert _row(s, "sw1", "fa0/10")[1] == "Link Down"
    assert "err-disabled" in s["sw1"].execute("show interfaces status err-disabled")


def test_errdisable_recovery(lab):
    sim, s = lab
    _cfg(s["sw1"], "errdisable recovery cause storm-control",
         "errdisable recovery interval 30")
    _cfg(s["sw1"], "storm-control broadcast level pps 2", "storm-control action shutdown",
         iface="fa0/10")
    _broadcasts(sim, 3)
    sim.advance_time(31)
    iface = sim.topology.devices["sw1"].interfaces["Fa0/10"]
    assert iface.err_disabled is None
    assert _row(s, "sw1", "fa0/10")[1] == "Forwarding"
    assert _ping(s) == "!!!!!"


# ── Broadcast storms (switching loops) ───────────────────────────────────────

def test_a_loop_storm_is_filtered_until_the_loop_is_gone(lab):
    sim, s = lab
    _cfg(s["sw2"], "storm-control broadcast level 20 10", iface="fa0/1")
    _no_stp(s)
    assert _ping(s) == "....."
    # The broadcast keeps circling: SW2 Fa0/1 receives it at line rate.
    assert _row(s, "sw2", "fa0/1") == ["Fa0/1", "Blocking", "20.00%", "10.00%", "100.00%"]
    assert len(_logs(sim, "FILTERED")) == 1
    # The storm goes on as long as the loop does.
    sim.advance_time(5)
    assert _row(s, "sw2", "fa0/1")[1:] == ["Blocking", "20.00%", "10.00%", "100.00%"]
    # Spanning tree back on: the loop is broken and the storm dies down.
    for dev in ALL:
        _cfg(s[dev], "spanning-tree vlan 1")
    assert _row(s, "sw2", "fa0/1")[-1] == "0.00%"
    sim.advance_time(1)
    assert _row(s, "sw2", "fa0/1")[1] == "Forwarding"
    assert _ping(s) == "!!!!!"
    assert len(_logs(sim, "FILTERED")) == 1


def test_a_loop_storm_shuts_the_port_down(lab):
    sim, s = lab
    _cfg(s["sw2"], "storm-control broadcast level 50", "storm-control action shutdown",
         iface="fa0/1")
    _no_stp(s)
    _ping(s)
    assert sim.topology.devices["sw2"].interfaces["Fa0/1"].err_disabled == "storm-control"
    assert _logs(sim, "SHUTDOWN") == [
        "A packet storm was detected on Fa0/1. The interface has been disabled."]
    # With the port down the triangle is a line: no loop, no storm.  (The
    # MAC tables the loop scrambled stay wrong until entries age out or the
    # hosts send again, as on real switches without spanning tree.)
    assert not sim.storm_control._storms
    assert not sim.storm_control._storm_ports


def test_no_storm_without_a_loop(lab):
    sim, s = lab
    _cfg(s["sw2"], "storm-control broadcast level 1", iface="fa0/1")
    assert _ping(s) == "!!!!!"
    sim.advance_time(1)
    assert _row(s, "sw2", "fa0/1")[1] == "Forwarding"
    assert not _logs(sim, "FILTERED")


def test_a_storm_reaches_a_switch_hanging_off_the_loop(lab):
    # PC3's port faces away from the loop; SW1's ports in the loop get the
    # storm, a port that only sends towards an end device does not.
    sim, s = lab
    for port in ("fa0/1", "fa0/10"):
        _cfg(s["sw1"], "storm-control broadcast level 20", iface=port)
    _no_stp(s)
    _ping(s)
    assert _row(s, "sw1", "fa0/1")[1] == "Blocking"
    assert _row(s, "sw1", "fa0/10")[-1] == "0.00%"


def test_wipe_clears_storms(lab):
    sim, s = lab
    _cfg(s["sw2"], "storm-control broadcast level 20", iface="fa0/1")
    _no_stp(s)
    _ping(s)
    assert sim.storm_control._storms
    sim.reset()
    assert not sim.storm_control._storms


def test_saved_config_restores_storm_control(lab):
    from simulator_core.startup import load_config_text
    sim, s = lab
    _cfg(s["sw1"], "storm-control broadcast level pps 2k 1k", "storm-control action trap",
         iface="fa0/10")
    saved = s["sw1"].execute("show running-config")
    sim.reset()
    assert not sim.topology.devices["sw1"].interfaces["Fa0/10"].storm_control
    assert load_config_text(sim, "sw1", saved) == []
    restored = sim.topology.devices["sw1"].interfaces["Fa0/10"]
    assert restored.storm_control["broadcast"].rising == 2000
    assert restored.storm_action == {"trap"}

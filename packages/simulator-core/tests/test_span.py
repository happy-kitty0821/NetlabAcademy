"""
SPAN (local port mirroring): "monitor session ...", "show monitor", and the
copies a destination port sends to an analyzer.

    PC1 Fa0/10 ┐                  ┌ Fa0/10 PC3
    PC2 Fa0/11 ┤ SW1 Fa0/1 ── Fa0/1 SW2
    SNIFF Fa0/24 ┘

PC1 10.0.0.1, PC2 10.0.0.2, PC3 10.0.0.3, the analyzer PC 10.0.0.9.
"""

from __future__ import annotations

import pytest

from simulator_core.cli import CLISession
from simulator_core.events import FrameArrival, FrameDropped
from simulator_core.frames import EthernetFrame, ICMPMessage, IPv4Packet
from simulator_core.l2.span import format_ports, format_vlans, parse_vlan_list
from simulator_core.serialisation import _frame_from_dict, _frame_to_dict
from simulator_core.simulation import Simulation
from simulator_core.topology import Link, Topology

from tests.test_stp_guards import _cfg, _pc, _switch


@pytest.fixture()
def lab():
    topo = Topology()
    for d in (_switch("sw1"), _switch("sw2"), _pc("pc1", "10.0.0.1/24"),
              _pc("pc2", "10.0.0.2/24"), _pc("pc3", "10.0.0.3/24"),
              _pc("sniff", "10.0.0.9/24")):
        topo.add_device(d)
    for n, (a, ia, b, ib) in enumerate([("sw1", "Fa0/1", "sw2", "Fa0/1"),
                                        ("pc1", "eth0", "sw1", "Fa0/10"),
                                        ("pc2", "eth0", "sw1", "Fa0/11"),
                                        ("sniff", "eth0", "sw1", "Fa0/24"),
                                        ("pc3", "eth0", "sw2", "Fa0/10")]):
        topo.add_link(Link(id=f"l{n}", endpoint_a=(a, ia), endpoint_b=(b, ib)))
    sim = Simulation(topo, seed=5)
    s = {d: CLISession(device_id=d, simulation=sim)
         for d in ("sw1", "sw2", "pc1", "pc2", "sniff")}
    for x in ("sw1", "sw2"):
        s[x].execute("enable")
    return sim, s


def _ping(s, src: str = "pc1", dst: str = "10.0.0.3") -> str:
    out = s[src].execute(f"ping {dst}")
    return next(l for l in out.splitlines() if l and set(l) <= {"!", "."})


def _captured(sim, start: int, dev: str = "sniff") -> list[EthernetFrame]:
    """Frames that reached *dev* after trace position *start*."""
    return [e.frame for e in sim.trace[start:]
            if isinstance(e, FrameArrival) and e.device_id == dev]


def _icmp(frames) -> list[str]:
    kinds = []
    for f in frames:
        if isinstance(f.payload, IPv4Packet) and isinstance(f.payload.payload, ICMPMessage):
            kinds.append("request" if f.payload.payload.type == ICMPMessage.ECHO_REQUEST
                         else "reply")
    return kinds


def _mirror(s, *lines: str) -> list[str]:
    return _cfg(s["sw1"], *lines)


# ── Configuration ────────────────────────────────────────────────────────────

def test_configuration_running_config_and_show(lab):
    sim, s = lab
    assert _mirror(s, "monitor session 1 source interface fa0/10 - 11",
                   "monitor session 1 source interface Fa0/1 rx",
                   "monitor session 1 destination interface fa0/24 encapsulation replicate",
                   "monitor session 2 source vlan 10 , 20 - 22 tx") == [""] * 4
    config = s["sw1"].execute("show running-config")
    assert ("monitor session 1 source interface Fa0/10 - 11\n"
            "monitor session 1 source interface Fa0/1 rx\n"
            "monitor session 1 destination interface Fa0/24 encapsulation replicate\n"
            "monitor session 2 source vlan 10 , 20 - 22 tx\n") in config
    assert s["sw1"].execute("show monitor session 1") == (
        "Session 1\n"
        "---------\n"
        "Type                   : Local Session\n"
        "Source Ports           :\n"
        "    RX Only            : Fa0/1\n"
        "    Both               : Fa0/10-11\n"
        "Destination Ports      : Fa0/24\n"
        "    Encapsulation      : Replicate\n"
        "          Ingress      : Disabled")
    both = s["sw1"].execute("show monitor")
    assert "Session 2\n---------" in both and "Source VLANs           :" in both
    assert "    TX Only            : 10,20-22" in both
    assert s["sw1"].execute("show monitor session all") == both
    assert s["sw1"].execute("show monitor session 5") == ""


def test_help(lab):
    sim, s = lab
    s["sw1"].execute("configure terminal")
    assert "Configure a SPAN session" in s["sw1"].execute("monitor ?")
    assert "SPAN session number" in s["sw1"].execute("monitor session ?")
    out = s["sw1"].execute("monitor session 1 ?")
    assert "destination" in out and "source" in out
    out = s["sw1"].execute("monitor session 1 source ?")
    assert "interface" in out and "vlan" in out
    out = s["sw1"].execute("no monitor session ?")
    assert "all" in out and "local" in out


def test_errors(lab):
    sim, s = lab
    _mirror(s, "monitor session 1 source interface fa0/10",
            "monitor session 1 destination interface fa0/24")
    out = _mirror(s,
                  "monitor session 1 destination interface fa0/10",
                  "monitor session 2 source interface fa0/24",
                  "monitor session 1 source vlan 5",
                  "monitor session 2 destination interface fa0/24",
                  "monitor session 67 source interface fa0/2",
                  "monitor session 1 source interface fa0/2 sideways",
                  "monitor session 1 destination interface fa0/23 encapsulation dot1q",
                  "monitor session 1 source interface fa0/99",
                  "monitor session 1 source vlan 5000",
                  "monitor session 1 source interface")
    assert out[0] == "% Interface(s) Fa0/10 already configured as monitor sources"
    assert out[1] == "% Interface(s) Fa0/24 already configured as monitor destinations"
    assert out[2].startswith("% Cannot add VLAN sources to a session with interface sources")
    assert out[3] == "% Interface(s) Fa0/24 already configured as monitor destinations"
    for line in out[4:9]:
        assert "Invalid input" in line, line
    assert out[9] == "% Incomplete command."
    # Nothing changed.
    session = sim.get_switch("sw1").span_sessions[1]
    assert session.source_ports == {"Fa0/10": "both"}
    assert session.destinations == ["Fa0/24"]
    assert 2 not in sim.get_switch("sw1").span_sessions


def test_routers_and_hosts_have_no_span(lab):
    sim, s = lab
    assert "Invalid input" in s["pc1"].execute("show monitor") or \
        "only available on switch" in s["pc1"].execute("show monitor")


def test_no_forms(lab):
    sim, s = lab
    switch = sim.get_switch("sw1")
    _mirror(s, "monitor session 1 source interface fa0/10 - 11",
            "monitor session 1 destination interface fa0/24 encapsulation replicate")
    _mirror(s, "no monitor session 1 source interface fa0/10 rx")
    assert switch.span_sessions[1].source_ports == {"Fa0/10": "tx", "Fa0/11": "both"}
    _mirror(s, "no monitor session 1 source interface fa0/10 - 11")
    assert switch.span_sessions[1].source_ports == {}
    _mirror(s, "no monitor session 1 destination interface fa0/24")
    assert 1 not in switch.span_sessions                  # nothing left
    assert sim.topology.devices["sw1"].interfaces["Fa0/24"].span_destination is None
    _mirror(s, "monitor session 1 source vlan 1", "monitor session 1 destination interface fa0/24",
            "monitor session 2 source interface fa0/11", "monitor session 2 destination interface fa0/23")
    _mirror(s, "no monitor session 2")
    assert list(switch.span_sessions) == [1]
    _mirror(s, "no monitor session all")
    assert switch.span_sessions == {}
    assert "monitor session" not in s["sw1"].execute("show running-config")


def test_list_formatting():
    assert format_ports(["Fa0/1", "Fa0/2", "Fa0/3", "Fa0/5", "Gi0/1"]) == "Fa0/1-3,Fa0/5,Gi0/1"
    assert format_ports(["Fa0/1", "Fa0/2"], config=True) == "Fa0/1 - 2"
    assert format_vlans([22, 10, 20, 21]) == "10,20-22"
    assert format_vlans([10, 11], config=True) == "10 - 11"
    assert parse_vlan_list("10 , 20 - 22") == [10, 20, 21, 22]
    assert parse_vlan_list("0") is None and parse_vlan_list("ten") is None


# ── Mirroring ────────────────────────────────────────────────────────────────

def test_both_directions_mirrored_to_the_analyzer(lab):
    sim, s = lab
    _mirror(s, "monitor session 1 source interface fa0/10",
            "monitor session 1 destination interface fa0/24")
    start = len(sim.trace)
    assert _ping(s) == "!!!!!"
    copies = _captured(sim, start)
    assert _icmp(copies).count("request") == 5
    assert _icmp(copies).count("reply") == 5
    assert all(f.span_copy and f.vlan_tag is None for f in copies)
    # ARP: the request PC1 sent (rx) and the reply it received (tx).
    assert sum(1 for f in copies if f.ethertype == EthernetFrame.ETHERTYPE_ARP) == 2
    # The analyzer only captured: it answered nothing and learned nothing.
    assert not [e for e in sim.trace[start:]
                if getattr(e, "device_id", None) == "sniff" and type(e).__name__ == "FrameTransmit"]
    assert not sim.get_host("sniff").arp_cache


def test_rx_only_and_tx_only(lab):
    sim, s = lab
    _mirror(s, "monitor session 1 source interface fa0/10 rx",
            "monitor session 1 destination interface fa0/24")
    start = len(sim.trace)
    _ping(s)
    assert set(_icmp(_captured(sim, start))) == {"request"}
    _mirror(s, "no monitor session 1 source interface fa0/10",
            "monitor session 1 source interface fa0/10 tx")
    start = len(sim.trace)
    _ping(s)
    assert set(_icmp(_captured(sim, start))) == {"reply"}


def test_both_ends_monitored_gives_two_copies(lab):
    sim, s = lab
    # The echo request is received on Fa0/10 and sent on Fa0/1: one copy
    # for each, as on a Catalyst.
    _mirror(s, "monitor session 1 source interface fa0/10 rx",
            "monitor session 1 source interface fa0/1 tx",
            "monitor session 1 destination interface fa0/24")
    start = len(sim.trace)
    _ping(s)
    assert _icmp(_captured(sim, start)).count("request") == 10


def test_vlan_source(lab):
    sim, s = lab
    _mirror(s, "monitor session 1 source vlan 1 rx",
            "monitor session 1 destination interface fa0/24")
    start = len(sim.trace)
    _ping(s)
    kinds = _icmp(_captured(sim, start))
    assert kinds.count("request") == 5 and kinds.count("reply") == 5


def test_unwatched_traffic_is_not_copied(lab):
    sim, s = lab
    _mirror(s, "monitor session 1 source interface fa0/11 rx",
            "monitor session 1 destination interface fa0/24")
    start = len(sim.trace)
    _ping(s)
    # PC1 -> PC3 never arrives on Fa0/11, and the ARP broadcast is not
    # flooded out of the destination port.
    assert _captured(sim, start) == []
    # Sent out of Fa0/11, the flooded ARP request is mirrored (tx).
    _mirror(s, "monitor session 1 source interface fa0/11 tx")
    start = len(sim.trace)
    s["pc1"].execute("ping 10.0.0.77")
    copies = _captured(sim, start)
    assert copies and all(f.ethertype == EthernetFrame.ETHERTYPE_ARP for f in copies)


def test_session_without_destination_copies_nothing(lab):
    sim, s = lab
    _mirror(s, "monitor session 1 source interface fa0/10")
    start = len(sim.trace)
    assert _ping(s) == "!!!!!"
    assert not [f for f in _captured(sim, start) if f.span_copy]
    assert "Destination Ports" not in s["sw1"].execute("show monitor")


def test_replicate_keeps_the_vlan_tag(lab):
    sim, s = lab
    for sw in ("sw1", "sw2"):
        _cfg(s[sw], "vlan 10", "exit")
        _cfg(s[sw], "switchport mode trunk", iface="fa0/1")
        _cfg(s[sw], "switchport access vlan 10", iface="fa0/10")
    _mirror(s, "monitor session 1 source interface fa0/1 tx",
            "monitor session 1 destination interface fa0/24 encapsulation replicate")
    start = len(sim.trace)
    assert _ping(s) == "!!!!!"
    tags = {f.vlan_tag for f in _captured(sim, start)}
    assert tags == {10}
    _mirror(s, "monitor session 1 destination interface fa0/24")      # native again
    start = len(sim.trace)
    _ping(s)
    assert {f.vlan_tag for f in _captured(sim, start)} == {None}


# ── The destination port ────────────────────────────────────────────────────

def test_destination_port_status(lab):
    sim, s = lab
    _mirror(s, "monitor session 1 source interface fa0/10",
            "monitor session 1 destination interface fa0/24")
    status = next(l for l in s["sw1"].execute("show interfaces status").splitlines()
                  if l.startswith("Fa0/24"))
    assert "monitoring" in status
    assert ("FastEthernet0/24 is up, line protocol is down (monitoring)"
            in s["sw1"].execute("show interfaces fa0/24"))
    _mirror(s, "no monitor session 1")
    status = next(l for l in s["sw1"].execute("show interfaces status").splitlines()
                  if l.startswith("Fa0/24"))
    assert "connected" in status


def test_destination_port_takes_no_traffic(lab):
    sim, s = lab
    _ping(s, "sniff", "10.0.0.1")          # the analyzer is a normal PC first
    assert sim.get_switch("sw1").mac_lookup(
        sim.topology.devices["sniff"].interfaces["eth0"].mac.value, 1) == "Fa0/24"
    _mirror(s, "monitor session 1 source interface fa0/10",
            "monitor session 1 destination interface fa0/24")
    # Its address is forgotten, and what it sends is dropped at the port.
    assert sim.get_switch("sw1").mac_lookup(
        sim.topology.devices["sniff"].interfaces["eth0"].mac.value, 1) is None
    start = len(sim.trace)
    s["sniff"].execute("ping 10.0.0.2")
    drops = [e.reason for e in sim.trace[start:] if isinstance(e, FrameDropped)]
    assert any(r.startswith("SPAN destination port (monitor session 1)") for r in drops)
    assert _captured(sim, start, "pc2") == []


def test_destination_port_leaves_spanning_tree(lab):
    sim, s = lab
    assert "Fa0/24" in s["sw1"].execute("show spanning-tree vlan 1")
    _mirror(s, "monitor session 1 source interface fa0/10",
            "monitor session 1 destination interface fa0/24")
    assert "Fa0/24" not in s["sw1"].execute("show spanning-tree vlan 1")
    start = len(sim.trace)
    sim.run_stp()
    # No BPDUs or CDP go out of it.
    assert not [e for e in sim.trace[start:] if isinstance(e, FrameArrival)
                and e.device_id == "sniff" and not e.frame.span_copy]


def test_copy_into_a_switch_is_not_switched(lab):
    sim, s = lab
    # The destination port leads to SW2: the copies arrive there and stop.
    _cfg(s["sw1"], "monitor session 1 source interface fa0/10",
         "monitor session 1 destination interface fa0/1")
    start = len(sim.trace)
    s["pc1"].execute("ping 10.0.0.2")
    drops = [e.reason for e in sim.trace[start:]
             if isinstance(e, FrameDropped) and e.device_id == "sw2"]
    assert "SPAN copy: mirrored traffic is not switched" in drops
    assert _captured(sim, start, "pc3") == []


# ── Persistence ──────────────────────────────────────────────────────────────

def test_saved_config_restores_sessions(lab):
    from simulator_core.startup import load_config_text
    sim, s = lab
    _mirror(s, "monitor session 3 source interface fa0/10 - 11 rx",
            "monitor session 3 destination interface fa0/24 encapsulation replicate")
    saved = s["sw1"].execute("show running-config")
    sim.reset()
    assert sim.get_switch("sw1").span_sessions == {}
    assert sim.topology.devices["sw1"].interfaces["Fa0/24"].span_destination is None
    assert load_config_text(sim, "sw1", saved) == []
    session = sim.get_switch("sw1").span_sessions[3]
    assert session.source_ports == {"Fa0/10": "rx", "Fa0/11": "rx"}
    assert session.destinations == ["Fa0/24"] and session.encapsulation == "replicate"
    assert sim.topology.devices["sw1"].interfaces["Fa0/24"].span_destination == 3


def test_copies_survive_serialisation():
    from dataclasses import replace
    from ipaddress import IPv4Address
    from simulator_core.addresses import MACAddress
    from simulator_core.frames import ARPMessage
    arp = ARPMessage(operation=ARPMessage.ARP_REQUEST,
                     sender_mac=MACAddress("00:00:00:00:00:01"),
                     sender_ip=IPv4Address("10.0.0.1"),
                     target_mac=MACAddress("00:00:00:00:00:00"),
                     target_ip=IPv4Address("10.0.0.2"))
    frame = EthernetFrame(src_mac=MACAddress("00:00:00:00:00:01"),
                          dst_mac=MACAddress("ff:ff:ff:ff:ff:ff"),
                          ethertype=EthernetFrame.ETHERTYPE_ARP, frame_id="x", payload=arp)
    assert "span_copy" not in _frame_to_dict(frame)
    assert not _frame_from_dict(_frame_to_dict(frame)).span_copy
    copy = _frame_from_dict(_frame_to_dict(replace(frame, span_copy=True, vlan_tag=10)))
    assert copy.span_copy and copy.vlan_tag == 10

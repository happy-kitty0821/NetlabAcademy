"""
Voice VLAN: an access port that also carries a voice VLAN, tagged, for an
IP phone (the PC behind it stays untagged in the access VLAN).

    PHONE1 ── Fa0/1 SW1 Fa0/2 ── PHONE2      Fa0/1, Fa0/2: access 10, voice 150
    PC3    ── Fa0/3 SW1 Gi0/1 ── Gi0/1 SW2   Fa0/3: access 10; Gi0/1: trunk

The "phones" are hosts whose frames the tests send tagged with VLAN 150,
the way an IP phone tags its own traffic.
"""

from __future__ import annotations

import uuid

import pytest

from simulator_core.addresses import BROADCAST_MAC, MACAddress, ZERO_MAC
from simulator_core.cli import CLISession
from simulator_core.events import FrameArrival, FrameDropped, FrameTransmit
from simulator_core.frames import ARPMessage, EthernetFrame
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel
from ipaddress import IPv4Address


@pytest.fixture()
def lab():
    topo = Topology()
    for i in (1, 2):
        sw = Device(id=f"sw{i}", model=DeviceModel.SWITCH, hostname=f"SW{i}")
        for n in (1, 2, 3):
            sw.add_interface(Interface(name=f"FastEthernet0/{n}", mac=MACAddress(f"aa:00:00:00:0{i}:0{n}")))
        sw.add_interface(Interface(name="GigabitEthernet0/1", mac=MACAddress(f"aa:00:00:00:0{i}:11")))
        topo.add_device(sw)
    for n, name in ((1, "PHONE1"), (2, "PHONE2"), (3, "PC3")):
        host = Device(id=name.lower(), model=DeviceModel.HOST, hostname=name)
        host.add_interface(Interface(name="eth0", mac=MACAddress(f"00:50:79:66:68:0{n}")))
        topo.add_device(host)
        topo.add_link(Link(id=f"l{n}", endpoint_a=(name.lower(), "eth0"),
                           endpoint_b=("sw1", f"FastEthernet0/{n}")))
    topo.add_link(Link(id="trunk", endpoint_a=("sw1", "GigabitEthernet0/1"),
                       endpoint_b=("sw2", "GigabitEthernet0/1")))
    sim = Simulation(topo, seed=1)
    s = {d: CLISession(device_id=d, simulation=sim) for d in ("sw1", "sw2")}
    for sess in s.values():
        sess.execute("enable")
    out = _cfg(s["sw1"], "interface range fa0/1 - 2", "switchport mode access",
               "switchport access vlan 10", "switchport voice vlan 150",
               "interface fa0/3", "switchport mode access", "switchport access vlan 10",
               "interface gi0/1", "switchport mode trunk")
    _cfg(s["sw2"], "vlan 10", "vlan 150", "interface gi0/1", "switchport mode trunk")
    return sim, s, out


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _send(sim, host: str, tag):
    """A broadcast ARP from *host*, tagged with *tag* (None = untagged); the trace after."""
    first = sim.trace_total
    iface = sim.topology.devices[host].interfaces["eth0"]
    frame = EthernetFrame(
        src_mac=iface.mac, dst_mac=BROADCAST_MAC, ethertype=EthernetFrame.ETHERTYPE_ARP,
        payload=ARPMessage(operation=ARPMessage.ARP_REQUEST, sender_mac=iface.mac,
                           sender_ip=IPv4Address("10.150.0.1"), target_mac=ZERO_MAC,
                           target_ip=IPv4Address("10.150.0.2")),
        frame_id=str(uuid.uuid4()), vlan_tag=tag,
    )
    sim.schedule(FrameTransmit(time=sim.clock + 1, seq=sim.next_seq(), device_id=host,
                               interface_name="eth0", frame=frame))
    sim.run()
    return sim.trace_since(first)[0]


def _arrivals(events) -> dict:
    return {(e.device_id, e.interface_name): e.frame.vlan_tag
            for e in events if isinstance(e, FrameArrival)}


def test_configuring_creates_the_voice_vlan(lab):
    sim, s, out = lab
    assert "% Voice VLAN does not exist. Creating vlan 150" in out
    assert 150 in sim.get_switch("sw1").vlans


def test_voice_traffic_is_tagged_end_to_end(lab):
    sim, s, _ = lab
    arrivals = _arrivals(_send(sim, "phone1", 150))
    assert arrivals[("phone2", "eth0")] == 150      # the other phone, tagged
    assert arrivals[("sw2", "GigabitEthernet0/1")] == 150   # over the trunk, tagged
    assert ("pc3", "eth0") not in arrivals          # the PC is not in the voice VLAN


def test_the_pc_behind_the_phone_stays_untagged_in_the_access_vlan(lab):
    sim, s, _ = lab
    arrivals = _arrivals(_send(sim, "phone1", None))
    assert arrivals[("pc3", "eth0")] is None
    assert arrivals[("phone2", "eth0")] is None     # data VLAN 10, untagged
    assert arrivals[("sw2", "GigabitEthernet0/1")] == 10


def test_without_a_voice_vlan_tagged_frames_are_dropped(lab):
    sim, s, _ = lab
    _cfg(s["sw1"], "interface fa0/1", "no switchport voice vlan")
    events = _send(sim, "phone1", 150)
    assert any(isinstance(e, FrameDropped) and e.reason == "802.1Q-tagged frame received on access port"
               for e in events)
    assert ("phone2", "eth0") not in _arrivals(events)


def test_other_tags_are_dropped(lab):
    sim, s, _ = lab
    events = _send(sim, "phone1", 20)
    assert any(isinstance(e, FrameDropped) for e in events)


def test_show_commands(lab):
    sim, s, _ = lab
    sw = s["sw1"].execute("show interfaces fa0/1 switchport")
    assert "Access Mode VLAN: 10 (VLAN0010)" in sw and "Voice VLAN: 150 (VLAN0150)" in sw
    assert "Voice VLAN: none" in s["sw1"].execute("show interfaces fa0/3 switchport")
    brief = s["sw1"].execute("show vlan brief")
    row150 = next(l for l in brief.splitlines() if l.startswith("150 "))
    assert "Fa0/1" in row150 or "FastEthernet0/1" in row150
    row10 = next(l for l in brief.splitlines() if l.startswith("10 "))
    assert "0/1" in row10                                  # in both rows, as on IOS
    assert "FastEthernet0/1" in s["sw1"].execute("show spanning-tree vlan 150")


def test_running_config_and_other_values(lab):
    sim, s, _ = lab
    run = s["sw1"].execute("show running-config")
    assert " switchport access vlan 10\n switchport voice vlan 150\n switchport mode access" in run
    out = _cfg(s["sw1"], "interface fa0/3", "switchport voice vlan dot1p",
               "interface fa0/2", "switchport voice vlan none", "switchport voice vlan 5000")
    assert out[3] == "" and out[4].endswith("% Invalid input detected at '^' marker.")
    run = s["sw1"].execute("show running-config")
    assert " switchport voice vlan dot1p" in run
    assert "Voice VLAN: dot1p" in s["sw1"].execute("show interfaces fa0/3 switchport")
    assert "Voice VLAN: none" in s["sw1"].execute("show interfaces fa0/2 switchport")


def test_dot1p_priority_tagged_frames_use_the_access_vlan(lab):
    sim, s, _ = lab
    _cfg(s["sw1"], "interface fa0/1", "switchport voice vlan dot1p")
    arrivals = _arrivals(_send(sim, "phone1", 0))
    assert arrivals[("pc3", "eth0")] is None          # VLAN 10, untagged out

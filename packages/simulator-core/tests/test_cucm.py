"""
The CUCM appliance (l3/cucm.py): a call server on a server of its own,
configured like CUCM's web pages, and a SIP trunk to a branch router's CME.

    PHONE1 ─ Fa0/1 SW1 Fa0/8 ─ Gi0/0 R1 Gi0/1 ── Gi0/1 R2 Gi0/0 ─ Fa0/8 SW2 Fa0/1 ─ PHONE3
    PHONE2 ─ Fa0/2  Fa0/7      10.150.0.1/24  10.0.0.1/30   10.0.0.2/30  10.160.0.1/24
                      │                                        (CME, 2001 Carol)
                     CUCM 10.150.0.10/24

R1 hands phones an address with option 150 pointing at CUCM; R2 is a
branch with CME.  CUCM's SIP trunk BRANCH carries 2XXX to R2, and R2's
dial-peer carries 1... to CUCM.
"""

from __future__ import annotations

from ipaddress import IPv4Address

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.events import FrameTransmit
from simulator_core.frames import IPv4Packet
from simulator_core.l3.cucm import route_pattern_to_dial_peer
from simulator_core.simulation import Simulation
from simulator_core.startup import apply_lab_state, lab_state
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _build():
    topo = Topology()
    for n, phones in ((1, [1, 2]), (2, [3])):
        sw = Device(id=f"sw{n}", model=DeviceModel.SWITCH, hostname=f"SW{n}")
        for p in range(1, 9):
            sw.add_interface(Interface(name=f"FastEthernet0/{p}",
                                       mac=MACAddress(f"aa:00:00:00:0{n}:0{p}"), speed_kbps=100_000))
        topo.add_device(sw)
        r = Device(id=f"r{n}", model=DeviceModel.ROUTER, hostname=f"R{n}")
        r.supports_svi = r.supports_l3_routing = True
        for p in (0, 1):
            r.add_interface(Interface(name=f"GigabitEthernet0/{p}",
                                      mac=MACAddress(f"aa:bb:cc:00:0{n}:0{p}")))
        topo.add_device(r)
        for port, p in enumerate(phones, start=1):
            phone = Device(id=f"phone{p}", model=DeviceModel.HOST, hostname=f"PHONE{p}",
                           is_phone=True)
            phone.add_interface(Interface(name="SW", mac=MACAddress(f"00:1e:4a:00:00:{p}1"),
                                          speed_kbps=1_000_000))
            phone.add_interface(Interface(name="PC", mac=MACAddress(f"00:1e:4a:00:00:{p}2"),
                                          speed_kbps=1_000_000))
            topo.add_device(phone)
            topo.add_link(Link(id=f"p{p}", endpoint_a=(f"phone{p}", "SW"),
                               endpoint_b=(f"sw{n}", f"FastEthernet0/{port}")))
        topo.add_link(Link(id=f"r{n}", endpoint_a=(f"r{n}", "GigabitEthernet0/0"),
                           endpoint_b=(f"sw{n}", "FastEthernet0/8")))
    cucm = Device(id="cucm", model=DeviceModel.HOST, hostname="CUCM", is_cucm=True)
    cucm.add_interface(Interface(name="eth0", mac=MACAddress("00:50:56:00:00:10"),
                                 speed_kbps=1_000_000))
    topo.add_device(cucm)
    topo.add_link(Link(id="cucm", endpoint_a=("cucm", "eth0"), endpoint_b=("sw1", "FastEthernet0/7")))
    topo.add_link(Link(id="wan", endpoint_a=("r1", "GigabitEthernet0/1"),
                       endpoint_b=("r2", "GigabitEthernet0/1")))
    sim = Simulation(topo, seed=1)
    s = {d: CLISession(device_id=d, simulation=sim) for d in ("sw1", "sw2", "r1", "r2", "cucm")}
    for d, c in s.items():
        if d != "cucm":
            c.execute("enable")
    s["cucm"].execute("ipconfig 10.150.0.10 255.255.255.0 10.150.0.1")
    for sw in ("sw1", "sw2"):
        _cfg(s[sw], "vlan 10", "vlan 150",
             "interface range fa0/1 - 2", "switchport mode access", "switchport access vlan 10",
             "switchport voice vlan 150",
             "interface range fa0/7 - 8", "switchport mode access", "switchport access vlan 150")
    for r, lan, wan, far, far_wan, tftp in (
            ("r1", "10.150.0", "10.0.0.1", "10.160.0.0", "10.0.0.2", "10.150.0.10"),
            ("r2", "10.160.0", "10.0.0.2", "10.150.0.0", "10.0.0.1", "10.160.0.1")):
        _cfg(s[r], "interface g0/0", f"ip address {lan}.1 255.255.255.0", "no shutdown",
             "interface g0/1", f"ip address {wan} 255.255.255.252", "no shutdown", "exit",
             f"ip route {far} 255.255.255.0 {far_wan}",
             f"ip dhcp excluded-address {lan}.1 {lan}.19", "ip dhcp pool VOICE",
             f"network {lan}.0 255.255.255.0", f"default-router {lan}.1", f"option 150 ip {tftp}")
    _cfg(s["r2"], "telephony-service", "max-ephones 2", "max-dn 2",
         "ip source-address 10.160.0.1 port 2000", "auto assign 1 to 1", "exit",
         "ephone-dn 1", "number 2001", "name Carol", "exit",
         "dial-peer voice 100 voip", "destination-pattern 1...", "session protocol sipv2",
         "session target ipv4:10.150.0.10")
    return sim, s


CONFIG = {
    "auto_registration": {"enabled": True, "start": "1000", "end": "1099"},
    "directory_numbers": [{"number": "1001", "name": "Alice"}, {"number": "1002", "name": "Bob"}],
    "phones": [{"mac": "SEP001E4A000011", "description": "Alice's desk", "number": "1001"},
               {"mac": "001e.4a00.0021", "description": "Bob's desk", "number": "1002"}],
    "sip_trunks": [{"name": "BRANCH", "destination": "10.0.0.2", "route_patterns": ["2XXX"]}],
}


def _settle(sim, seconds: int = 15) -> None:
    for _ in range(seconds):
        sim.advance_time(1)


def _act(sim, ok: bool) -> bool:
    sim.run()
    return ok


@pytest.fixture()
def lab():
    sim, s = _build()
    cm = sim.get_host("cucm").call_manager
    cm.configure(CONFIG)
    _settle(sim)
    return sim, s, cm, sim.get_host("phone1"), sim.get_host("phone2"), sim.get_host("phone3")


def _status(sim, cm):
    return cm.status(sim.get_host("cucm")._own_ip())


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def test_phones_register_with_cucm(lab):
    sim, s, cm, p1, p2, p3 = lab
    assert p1.reg_state == p2.reg_state == "registered"
    assert p1.call_server == p2.call_server == IPv4Address("10.150.0.10")
    assert p1.lines == (("1001", "Alice"),) and p2.lines == (("1002", "Bob"),)
    st = _status(sim, cm)
    assert st["server"] == {"address": "10.150.0.10", "registered": 2, "phones": 2,
                            "max_phones": 42}
    by_mac = {p["mac"]: p for p in st["phones"]}
    assert by_mac["001E.4A00.0011"]["status"] == "registered"
    assert by_mac["001E.4A00.0011"]["ip"] == str(p1._own_ip())
    assert by_mac["001E.4A00.0011"]["line_state"] == "IDLE"
    assert by_mac["001E.4A00.0011"]["description"] == "Alice's desk"


def test_auto_registration_adds_unknown_phones():
    sim, s = _build()
    cm = sim.get_host("cucm").call_manager
    cm.configure({**CONFIG, "phones": [], "directory_numbers": []})
    _settle(sim)
    p1, p2 = sim.get_host("phone1"), sim.get_host("phone2")
    assert p1.reg_state == p2.reg_state == "registered"
    assert sorted([p1.lines[0][0], p2.lines[0][0]]) == ["1000", "1001"]
    cfg = cm.config()
    assert len(cfg["phones"]) == 2 and cfg["phones"][0]["description"].startswith("Auto ")
    assert [d["number"] for d in cfg["directory_numbers"]] == ["1000", "1001"]


def test_auto_registration_off_rejects_unknown_phones():
    sim, s = _build()
    cm = sim.get_host("cucm").call_manager
    cm.configure({**CONFIG, "auto_registration": {"enabled": False, "start": "1000", "end": "1099"},
                  "phones": CONFIG["phones"][:1]})
    _settle(sim)
    p1, p2 = sim.get_host("phone1"), sim.get_host("phone2")
    assert p1.reg_state == "registered"
    assert p2.reg_state == "rejected"
    assert "auto-registration is off" in p2.reg_reason


def test_auto_registration_range_full():
    sim, s = _build()
    cm = sim.get_host("cucm").call_manager
    cm.configure({**CONFIG, "auto_registration": {"enabled": True, "start": "1000", "end": "1000"},
                  "phones": [], "directory_numbers": []})
    _settle(sim)
    states = sorted([sim.get_host("phone1").reg_state, sim.get_host("phone2").reg_state])
    assert states == ["registered", "rejected"]


def test_line_change_reaches_the_phone_after_reset(lab):
    sim, s, cm, p1, p2, p3 = lab
    cfg = cm.config()
    cfg["directory_numbers"].append({"number": "1003", "name": "Dana"})
    cfg["phones"][0]["number"] = "1003"
    cm.configure(cfg)
    assert p1.lines[0][0] == "1001"           # not until it registers again
    cm.reset("SEP001E4A000011")
    sim.run()                                  # as the API does after an action
    _settle(sim, 3)
    assert p1.lines == (("1003", "Dana"),)


def test_removing_a_phone_resets_it(lab):
    sim, s, cm, p1, p2, p3 = lab
    cfg = cm.config()
    cfg["phones"] = cfg["phones"][1:]
    cfg["auto_registration"]["enabled"] = False
    cm.configure(cfg)
    sim.run()
    _settle(sim, 3)
    assert p1.reg_state == "rejected"


# ---------------------------------------------------------------------------
# Calls
# ---------------------------------------------------------------------------

def test_local_call_through_cucm(lab):
    sim, s, cm, p1, p2, p3 = lab
    _act(sim, p1.dial("1002"))
    assert p2.call_state == "ringing" and p2.remote_name == "Alice"
    _act(sim, p2.answer())
    assert p1.call_state == p2.call_state == "connected"
    assert p1.rtp_received > 0 and p2.rtp_received > 0
    calls = _status(sim, cm)["calls"]
    assert calls == [{"id": calls[0]["id"], "calling": "1001", "called": "1002",
                      "state": "connected", "trunk": None}]
    _act(sim, p1.onhook())
    assert p2.notice == "Call ended" and not _status(sim, cm)["calls"]


def test_call_over_the_sip_trunk_to_cme_and_back(lab):
    sim, s, cm, p1, p2, p3 = lab
    assert p3.reg_state == "registered" and p3.lines[0][0] == "2001"
    _act(sim, p1.dial("2001"))
    assert p3.call_state == "ringing" and p3.remote_name == "Alice"
    assert p1.call_state == "ringback" and p1.remote_name == "Carol"
    _act(sim, p3.answer())
    assert p1.call_state == p3.call_state == "connected"
    assert p1.rtp_received > 0 and p3.rtp_received > 0
    call = _status(sim, cm)["calls"][0]
    assert (call["calling"], call["called"], call["trunk"]) == ("1001", "2001", "BRANCH")
    _act(sim, p3.onhook())
    assert p1.notice == "Call ended"
    # The branch calls HQ through its dial-peer to CUCM.
    _act(sim, p3.dial("1002"))
    assert p2.call_state == "ringing" and p2.remote_name == "Carol"
    call = _status(sim, cm)["calls"][0]
    assert (call["calling"], call["called"], call["trunk"]) == ("2001", "1002", "BRANCH")
    _act(sim, p2.answer())
    assert p3.call_state == "connected"


def test_sip_comes_from_the_cucm_address(lab):
    sim, s, cm, p1, p2, p3 = lab
    mark = len(sim.trace)
    _act(sim, p1.dial("2001"))
    invite = next(e.frame.payload for e in sim.trace[mark:] if isinstance(e, FrameTransmit)
                  and isinstance(e.frame.payload, IPv4Packet) and e.frame.payload.sip
                  and e.frame.payload.sip.method == "INVITE")
    assert invite.src == IPv4Address("10.150.0.10")
    assert invite.sip.call_id.endswith("@10.150.0.10")


def test_number_with_no_route_pattern(lab):
    sim, s, cm, p1, p2, p3 = lab
    _act(sim, p1.dial("3001"))
    assert p1.call_state == "failed" and p1.notice == "Unknown number"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def test_route_patterns():
    assert route_pattern_to_dial_peer("2XXX") == "2..."
    assert route_pattern_to_dial_peer("[2-3]xxx") == "[2-3]..."
    assert route_pattern_to_dial_peer("9!") == "9T"


@pytest.mark.parametrize("change, message", [
    ({"auto_registration": {"enabled": True, "start": "10a0", "end": "1099"}}, "digits"),
    ({"auto_registration": {"enabled": True, "start": "1099", "end": "1000"}}, "after the start"),
    ({"directory_numbers": [{"number": "1001"}, {"number": "1001"}]}, "listed twice"),
    ({"phones": [{"mac": "zz", "number": ""}]}, "MAC address is not valid"),
    ({"phones": [{"mac": "001E.4A00.0011", "number": "5555"}]}, "not in the list"),
    ({"phones": [{"mac": "001E.4A00.0011", "number": "1001"},
                 {"mac": "001E.4A00.0021", "number": "1001"}]}, "on two phones"),
    ({"sip_trunks": [{"name": "A B", "destination": "10.0.0.2", "route_patterns": ["2XXX"]}]},
     "SIP trunk name"),
    ({"sip_trunks": [{"name": "A", "destination": "nope", "route_patterns": ["2XXX"]}]},
     "not an IPv4 address"),
    ({"sip_trunks": [{"name": "A", "destination": "10.0.0.2", "route_patterns": []}]},
     "at least one route pattern"),
    ({"sip_trunks": [{"name": "A", "destination": "10.0.0.2", "route_patterns": ["2Y"]}]},
     "not valid"),
])
def test_bad_configuration_is_refused_and_changes_nothing(lab, change, message):
    sim, s, cm, p1, p2, p3 = lab
    before = cm.config()
    with pytest.raises(ValueError, match=message):
        cm.configure({**before, **change})
    assert cm.config() == before


def test_lab_state_round_trip(lab):
    sim, s, cm, p1, p2, p3 = lab
    state = lab_state(sim, "cucm")
    assert state["ip"] == "10.150.0.10/24" and state["cucm"] == cm.config()
    fresh, fs = _build()
    assert apply_lab_state(fresh, "cucm", state) == []
    assert fresh.get_host("cucm").call_manager.config() == cm.config()


def test_other_hosts_have_no_call_manager(lab):
    sim, s, cm, p1, p2, p3 = lab
    assert p1.call_manager is None
    assert "cucm" not in lab_state(sim, "phone1")

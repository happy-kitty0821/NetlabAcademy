"""
SIP trunks between two call servers (l3/sip_trunk.py): a phone on R1 calls
a phone on R2 through dial-peers.

    PHONE1 ─ Fa0/1 SW1 Fa0/8 ─ Gi0/0 R1 Gi0/1 ── Gi0/1 R2 Gi0/0 ─ Fa0/8 SW2 Fa0/1 ─ PHONE3
    PHONE2 ─ Fa0/2           10.150.0.1/24  10.0.0.1/30   10.0.0.2/30  10.160.0.1/24

R1's phones get 1001 / 1002 (Alice, Bob); R2's phone gets 2001 (Carol).
R1's dial-peer 200 sends 2... to R2; R2's dial-peer 100 sends 1... to R1.
"""

from __future__ import annotations

from ipaddress import IPv4Address

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.events import FrameTransmit
from simulator_core.frames import IPv4Packet, SipMessage
from simulator_core.l3.sip_trunk import INVITE_TIMEOUT, match_pattern, pattern_tokens
from simulator_core.serialisation import trace_from_json, trace_to_json
from simulator_core.simulation import Simulation
from simulator_core.startup import load_config_text
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel

R1_CME = ["telephony-service", "max-ephones 4", "max-dn 4",
          "ip source-address 10.150.0.1 port 2000", "auto assign 1 to 2", "exit",
          "ephone-dn 1", "number 1001", "name Alice", "exit",
          "ephone-dn 2", "number 1002", "name Bob", "exit"]
R2_CME = ["telephony-service", "max-ephones 4", "max-dn 4",
          "ip source-address 10.160.0.1 port 2000", "auto assign 1 to 1", "exit",
          "ephone-dn 1", "number 2001", "name Carol", "exit",
          "ephone-dn 2", "number 2002", "name Dave", "exit"]       # no phone has 2002
R1_TRUNK = ["voice service voip", "allow-connections sip to sip", "exit",
            "dial-peer voice 200 voip", "description To R2", "destination-pattern 2...",
            "session protocol sipv2", "session target ipv4:10.0.0.2", "exit"]
R2_TRUNK = ["dial-peer voice 100 voip", "destination-pattern 1...",
            "session protocol sipv2", "session target ipv4:10.0.0.1", "exit"]


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _site(topo: Topology, n: int, phones: list[int]) -> None:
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


def _build(trunk: bool = True):
    topo = Topology()
    _site(topo, 1, [1, 2])
    _site(topo, 2, [3])
    topo.add_link(Link(id="wan", endpoint_a=("r1", "GigabitEthernet0/1"),
                       endpoint_b=("r2", "GigabitEthernet0/1")))
    sim = Simulation(topo, seed=1)
    s = {d: CLISession(device_id=d, simulation=sim) for d in ("sw1", "sw2", "r1", "r2")}
    for c in s.values():
        c.execute("enable")
    for sw in ("sw1", "sw2"):
        _cfg(s[sw], "vlan 10", "vlan 150",
             "interface range fa0/1 - 2", "switchport mode access", "switchport access vlan 10",
             "switchport voice vlan 150",
             "interface fa0/8", "switchport mode access", "switchport access vlan 150")
    for r, lan, wan, far, far_wan in (("r1", "10.150.0", "10.0.0.1", "10.160.0.0", "10.0.0.2"),
                                       ("r2", "10.160.0", "10.0.0.2", "10.150.0.0", "10.0.0.1")):
        _cfg(s[r], "interface g0/0", f"ip address {lan}.1 255.255.255.0", "no shutdown",
             "interface g0/1", f"ip address {wan} 255.255.255.252", "no shutdown", "exit",
             f"ip route {far} 255.255.255.0 {far_wan}",
             f"ip dhcp excluded-address {lan}.1 {lan}.9", "ip dhcp pool VOICE",
             f"network {lan}.0 255.255.255.0", f"default-router {lan}.1",
             f"option 150 ip {lan}.1")
    _cfg(s["r1"], *R1_CME)
    _cfg(s["r2"], *R2_CME)
    if trunk:
        _cfg(s["r1"], *R1_TRUNK)
        _cfg(s["r2"], *R2_TRUNK)
    return sim, s


def _settle(sim, seconds: int = 12) -> None:
    for _ in range(seconds):
        sim.advance_time(1)


def _act(sim, ok: bool) -> bool:
    sim.run()
    return ok


@pytest.fixture()
def lab():
    sim, s = _build()
    _settle(sim)
    p1, p3 = sim.get_host("phone1"), sim.get_host("phone3")
    assert p1.reg_state == p3.reg_state == "registered"
    assert p3.lines[0][0] == "2001"
    return sim, s, p1, p3


def _sip(sim, mark: int = 0) -> list[tuple[str, SipMessage]]:
    return [(e.device_id, e.frame.payload.sip) for e in sim.trace[mark:]
            if isinstance(e, FrameTransmit) and isinstance(e.frame.payload, IPv4Packet)
            and e.frame.payload.sip is not None]


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

def test_destination_patterns():
    assert match_pattern("2...", "2001") == "full"
    assert match_pattern("2...", "20") == "prefix"
    assert match_pattern("2...", "3001") is None
    assert match_pattern("2...", "20011") is None
    assert match_pattern("[1-3]00", "200") == "full"
    assert match_pattern("[159]0", "50") == "full"
    assert match_pattern("[159]0", "20") is None
    assert match_pattern("9T", "9555") == "prefix"
    assert match_pattern("9T", "9555#") == "full"
    assert match_pattern("9T", "9#") is None
    for bad in ("", "2.x", "[3-1]", "[]", "T", "9T1", "[12"):
        assert pattern_tokens(bad) is None, bad


# ---------------------------------------------------------------------------
# Calls across the trunk
# ---------------------------------------------------------------------------

def test_call_across_the_trunk_rings_connects_and_carries_voice(lab):
    sim, s, p1, p3 = lab
    n1 = p1.lines[0][0]
    mark = len(sim.trace)
    assert _act(sim, p1.dial("2001"))
    assert p1.call_state == "ringback"
    assert p1.remote_name == "Carol"
    assert p3.call_state == "ringing"
    assert p3.remote_number == n1
    sip = _sip(sim, mark)
    first = {}
    for dev, m in sip:
        first.setdefault(m.method or str(m.status), (dev, m))
    assert first["INVITE"][0] == "r1" and first["INVITE"][1].media == p1._own_ip()
    assert first["100"][0] == first["180"][0] == "r2"
    assert "STATE_RECD_PROCEEDING" in s["r1"].execute("show sip-ua calls")
    assert "STATE_SENT_ALERTING" in s["r2"].execute("show sip-ua calls")

    mark = len(sim.trace)
    assert _act(sim, p3.answer())
    assert p1.call_state == p3.call_state == "connected"
    assert p1.peer_ip == p3._own_ip() and p3.peer_ip == p1._own_ip()
    assert p1.rtp_received > 0 and p3.rtp_received > 0
    ok = [m for _, m in _sip(sim, mark) if m.status == 200]
    assert ok and ok[0].media == p3._own_ip()
    assert any(m.method == "ACK" for _, m in _sip(sim, mark))
    # Voice goes phone to phone, routed through both routers.
    rtp_hops = {e.device_id for e in sim.trace[mark:] if isinstance(e, FrameTransmit)
                and isinstance(e.frame.payload, IPv4Packet) and e.frame.payload.voice
                and e.frame.payload.voice.kind == "rtp" and e.frame.payload.src == p1._own_ip()}
    assert {"phone1", "r1", "r2"} <= rtp_hops
    calls = s["r1"].execute("show sip-ua calls")
    assert "Total SIP call legs:1" in calls and "STATE_ACTIVE" in calls
    assert f"Remote media address    : {p3._own_ip()}" in calls

    assert _act(sim, p1.onhook())
    assert p1.call_state == p3.call_state == "onhook"
    assert p3.notice == "Call ended"
    assert "Total SIP call legs:0" in s["r1"].execute("show sip-ua calls")
    assert "Total SIP call legs:0" in s["r2"].execute("show sip-ua calls")


def test_far_side_hangs_up_and_calls_go_both_ways(lab):
    sim, s, p1, p3 = lab
    n1 = p1.lines[0][0]
    _act(sim, p1.dial("2001"))
    _act(sim, p3.answer())
    _act(sim, p3.onhook())                      # BYE from R2
    assert p1.call_state == "onhook" and p1.notice == "Call ended"
    assert not sim.get_router("r1").telephony.calls
    assert not sim.get_router("r2").telephony.calls
    _act(sim, p3.dial(n1))                      # the other way, through dial-peer 100
    assert p1.call_state == "ringing" and p1.remote_name == "Carol"
    assert p3.call_state == "ringback"
    _act(sim, p1.answer())
    assert p1.call_state == p3.call_state == "connected"
    _act(sim, p1.onhook())
    assert p3.notice == "Call ended"
    assert s["r1"].execute("show ephone-dn summary").count("IDLE") == 2


def test_caller_hangs_up_while_it_rings_sends_cancel(lab):
    sim, s, p1, p3 = lab
    mark = len(sim.trace)
    _act(sim, p1.dial("2001"))
    _act(sim, p1.onhook())
    assert p3.call_state == "onhook"
    assert p3.notice.startswith("Missed call from")
    statuses = [m.method or m.status for _, m in _sip(sim, mark)]
    assert "CANCEL" in statuses and 487 in statuses
    assert not sim.get_router("r1").telephony.calls
    assert not sim.get_router("r2").telephony.calls
    _act(sim, p1.dial("2001"))                  # nothing left behind
    assert p3.call_state == "ringing"


@pytest.mark.parametrize("number, prepare, notice", [
    ("2999", None, "Unknown number"),           # 404: not a number on R2
    ("2002", None, "Number unavailable"),       # 480: no phone has it
    ("2001", "offhook", "Busy"),                # 486
])
def test_far_side_refuses(lab, number, prepare, notice):
    sim, s, p1, p3 = lab
    if prepare:
        _act(sim, p3.offhook())
    _act(sim, p1.dial(number))
    assert p1.call_state == "failed"
    assert p1.notice == notice
    assert not sim.get_router("r1").telephony.calls
    _act(sim, p1.onhook())
    assert p1.call_state == "onhook"


def test_declined_across_the_trunk(lab):
    sim, s, p1, p3 = lab
    _act(sim, p1.dial("2001"))
    _act(sim, p3.onhook())                      # 603 Decline
    assert p1.call_state == "failed" and p1.notice == "Call declined"
    assert p3.call_state == "onhook"
    assert not sim.get_router("r1").telephony.calls
    assert not sim.get_router("r2").telephony.calls


def test_no_answer_from_the_far_call_server_times_out(lab):
    sim, s, p1, p3 = lab
    _cfg(s["r2"], "no telephony-service")       # R2 no longer answers SIP
    sim.run()
    _act(sim, p1.dial("2001"))
    assert p1.call_state == "dialing"
    assert "STATE_SENT_INVITE" in s["r1"].execute("show sip-ua calls")
    _settle(sim, INVITE_TIMEOUT + 2)
    assert p1.call_state == "failed"
    assert p1.notice == "Call failed: no answer from the far call server"
    assert not sim.get_router("r1").telephony.calls


def test_target_with_no_route(lab):
    sim, s, p1, p3 = lab
    _cfg(s["r1"], "dial-peer voice 200 voip", "session target ipv4:192.168.99.1")
    _act(sim, p1.dial("2001"))
    assert p1.call_state == "failed"
    assert p1.notice == "Call failed: no route to the far call server"
    assert not sim.get_router("r1").telephony.calls


def test_each_direction_needs_its_own_dial_peer(lab):
    sim, s, p1, p3 = lab
    _cfg(s["r2"], "no dial-peer voice 100")
    _act(sim, p3.dial(p1.lines[0][0]))
    assert p3.call_state == "failed" and p3.notice == "Unknown number"
    _act(sim, p3.onhook())
    _act(sim, p1.dial("2001"))                  # R1 -> R2 still works
    assert p3.call_state == "ringing"


def test_h323_default_is_not_modelled(lab):
    sim, s, p1, p3 = lab
    _cfg(s["r1"], "dial-peer voice 200 voip", "no session protocol")
    _act(sim, p1.dial("2001"))
    assert p1.call_state == "failed" and p1.notice == "Call failed"
    assert p3.call_state == "onhook"
    log = s["r1"].execute("show logging")
    assert "%SIM-4-H323" in log and "session protocol sipv2" in log


def test_local_numbers_win_over_dial_peers(lab):
    sim, s, p1, p3 = lab
    p2 = sim.get_host("phone2")
    _cfg(s["r1"], "dial-peer voice 1 voip", "destination-pattern 1...",
         "session protocol sipv2", "session target ipv4:10.0.0.2")
    _act(sim, p1.dial(p2.lines[0][0]))
    assert p2.call_state == "ringing"           # the ephone-dn, not the trunk
    assert not _sip(sim)[-1:] or _sip(sim)[-1][1].to_number != p2.lines[0][0]


def test_bind_control_source_interface(lab):
    sim, s, p1, p3 = lab
    _cfg(s["r1"], "voice service voip", "sip", "bind control source-interface g0/0")
    mark = len(sim.trace)
    _act(sim, p1.dial("2001"))
    assert p3.call_state == "ringing"
    invite = next(e.frame.payload for e in sim.trace[mark:] if isinstance(e, FrameTransmit)
                  and isinstance(e.frame.payload, IPv4Packet) and e.frame.payload.sip
                  and e.frame.payload.sip.method == "INVITE")
    assert invite.src == IPv4Address("10.150.0.1")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def test_show_dial_peer_voice_summary(lab):
    sim, s, p1, p3 = lab
    _cfg(s["r1"], "dial-peer voice 300 voip", "destination-pattern 9T")
    out = s["r1"].execute("show dial-peer voice summary")
    rows = {line.split()[0]: line for line in out.splitlines()[1:]}
    assert "2..." in rows["200"] and "ipv4:10.0.0.2" in rows["200"] and "sipv2" in rows["200"]
    assert " up " in rows["200"]
    assert "9T" in rows["300"] and "down" in rows["300"] and "h323" in rows["300"]


def test_running_config_and_reload_from_it(lab):
    sim, s, p1, p3 = lab
    _cfg(s["r1"], "voice service voip", "sip", "bind control source-interface g0/1",
         "exit", "exit", "dial-peer voice 200 voip", "codec g729r8")
    run = s["r1"].execute("show running-config")
    assert ("voice service voip\n allow-connections sip to sip\n sip\n"
            "  bind control source-interface GigabitEthernet0/1\n") in run
    assert ("dial-peer voice 200 voip\n description To R2\n destination-pattern 2...\n"
            " session protocol sipv2\n session target ipv4:10.0.0.2\n codec g729r8\n") in run
    assert run.index("dial-peer voice") < run.index("telephony-service")

    fresh, fs = _build(trunk=False)
    errors = load_config_text(fresh, "r1", run)
    assert errors == []
    again = fs["r1"].execute("show running-config")
    voice = lambda text: text[text.index("voice service"):text.index("line con")]  # noqa: E731
    assert voice(again) == voice(run)


def test_cli_prompts_and_errors(lab):
    sim, s, p1, p3 = lab
    r1 = s["r1"]
    r1.execute("configure terminal")
    r1.execute("voice service voip")
    assert r1.prompt().endswith("(conf-voi-serv)#")
    r1.execute("sip")
    assert r1.prompt().endswith("(conf-serv-sip)#")
    assert "Invalid input" in r1.execute("bind control source-interface g0/9")
    r1.execute("exit")
    assert r1.prompt().endswith("(conf-voi-serv)#")   # sip is under voice service
    assert "Invalid input" in r1.execute("allow-connections sip from sip")
    r1.execute("exit")
    assert r1.prompt().endswith("(config)#")
    assert "Only voip" in r1.execute("dial-peer voice 5 pots")
    r1.execute("dial-peer voice 5 voip")
    assert r1.prompt().endswith("(config-dial-peer)#")
    assert "Invalid input" in r1.execute("destination-pattern 2.x")
    assert "Invalid input" in r1.execute("session target 10.0.0.2")
    r1.execute("end")
    assert "config" not in r1.prompt()
    assert "Invalid input" in s["sw1"].execute("show dial-peer voice summary")
    _cfg(r1, "no voice service voip", "no dial-peer voice 5")
    run = r1.execute("show running-config")
    assert "voice service voip" not in run and "dial-peer voice 5 " not in run


def test_sip_message_survives_serialisation(lab):
    sim, s, p1, p3 = lab
    _act(sim, p1.dial("2001"))
    back = trace_from_json(trace_to_json(sim.trace))
    sips = [e.frame.payload.sip for e in back
            if isinstance(e, FrameTransmit) and isinstance(e.frame.payload, IPv4Packet)
            and e.frame.payload.sip is not None]
    invite = next(m for m in sips if m.method == "INVITE")
    assert invite.to_number == "2001" and invite.media == p1._own_ip()
    assert invite.summary.startswith("INVITE sip:2001 from")
    ringing = next(m for m in sips if m.status == 180)
    assert ringing.to_name == "Carol" and ringing.summary == "SIP/2.0 180 Ringing (INVITE)"

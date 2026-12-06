"""
The call server (l3/telephony.py, telephony-service on a router) and the
IP phone's side of it (devices/phone.py): TFTP from option 150,
registration, keepalives, calls and RTP between the phones.

    PHONE1 SW ── Fa0/1 SW1 Fa0/8 ── Gi0/0 R1  (10.150.0.1/24, DHCP + CME)
    PHONE2 SW ── Fa0/2

Fa0/1 and Fa0/2 are access VLAN 10 with voice VLAN 150; Fa0/8 is access
VLAN 150.
"""

from __future__ import annotations

from ipaddress import IPv4Address

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.devices.phone import REJECT_RETRY
from simulator_core.events import FrameTransmit
from simulator_core.frames import IPv4Packet, VoiceMessage
from simulator_core.l3.telephony import EXPIRE
from simulator_core.serialisation import trace_from_json, trace_to_json
from simulator_core.simulation import Simulation
from simulator_core.startup import load_config_text
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel

CME = ["telephony-service", "max-ephones 4", "max-dn 4",
       "ip source-address 10.150.0.1 port 2000", "auto assign 1 to 4", "exit",
       "ephone-dn 1", "number 1001", "name Alice", "exit",
       "ephone-dn 2", "number 1002", "name Bob", "exit"]


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _build(option150: bool = True, cme: bool = True):
    topo = Topology()
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    for n in range(1, 9):
        sw.add_interface(Interface(name=f"FastEthernet0/{n}", mac=MACAddress(f"aa:00:00:00:01:0{n}"),
                                   speed_kbps=100_000))
    topo.add_device(sw)
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    r1.supports_svi = r1.supports_l3_routing = True
    r1.add_interface(Interface(name="GigabitEthernet0/0", mac=MACAddress("aa:bb:cc:00:01:00")))
    topo.add_device(r1)
    for n in (1, 2):
        phone = Device(id=f"phone{n}", model=DeviceModel.HOST, hostname=f"PHONE{n}", is_phone=True)
        phone.add_interface(Interface(name="SW", mac=MACAddress(f"00:1e:4a:00:00:{n}1"),
                                      speed_kbps=1_000_000))
        phone.add_interface(Interface(name="PC", mac=MACAddress(f"00:1e:4a:00:00:{n}2"),
                                      speed_kbps=1_000_000))
        topo.add_device(phone)
        topo.add_link(Link(id=f"p{n}", endpoint_a=(f"phone{n}", "SW"),
                           endpoint_b=("sw1", f"FastEthernet0/{n}")))
    topo.add_link(Link(id="r", endpoint_a=("r1", "GigabitEthernet0/0"),
                       endpoint_b=("sw1", "FastEthernet0/8")))
    sim = Simulation(topo, seed=1)
    s = {d: CLISession(device_id=d, simulation=sim) for d in ("sw1", "r1")}
    for c in s.values():
        c.execute("enable")
    _cfg(s["sw1"], "vlan 10", "vlan 150",
         "interface range fa0/1 - 2", "switchport mode access", "switchport access vlan 10",
         "switchport voice vlan 150",
         "interface fa0/8", "switchport mode access", "switchport access vlan 150")
    pool = ["ip dhcp excluded-address 10.150.0.1 10.150.0.9", "ip dhcp pool VOICE",
            "network 10.150.0.0 255.255.255.0", "default-router 10.150.0.1"]
    if option150:
        pool.append("option 150 ip 10.150.0.1")
    _cfg(s["r1"], "interface g0/0", "ip address 10.150.0.1 255.255.255.0", "no shutdown",
         *pool)
    if cme:
        _cfg(s["r1"], *CME)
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
    return sim, s, sim.get_host("phone1"), sim.get_host("phone2")


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def test_phones_register_and_get_auto_assigned_lines(lab):
    sim, s, p1, p2 = lab
    assert p1.reg_state == p2.reg_state == "registered"
    assert p1.call_server == IPv4Address("10.150.0.1")
    numbers = sorted([p1.lines[0][0], p2.lines[0][0]])
    assert numbers == ["1001", "1002"]
    out = s["r1"].execute("show ephone registered")
    assert out.count("REGISTERED") == 2
    assert f"Mac:{p1.cisco_mac}" in out
    assert "IP:10.150.0." in out
    log = s["r1"].execute("show logging")
    assert "%IPPHONE-6-REGISTER" in log
    status = CLISession(device_id="phone1", simulation=sim).execute("status")
    assert "Registered with 10.150.0.1" in status


def test_no_option_150_means_no_call_server():
    sim, s = _build(option150=False)
    _settle(sim)
    p1 = sim.get_host("phone1")
    assert p1.dhcp_state() == "bound"
    assert p1.reg_state == "no tftp"
    assert "option 150" in p1.registration_text()


def test_tftp_unanswered_without_telephony_service():
    sim, s = _build(cme=False)
    _settle(sim, 25)
    p1 = sim.get_host("phone1")
    assert p1.reg_state == "tftp"
    assert p1.reg_misses >= 1
    assert "Asking TFTP server 10.150.0.1" in p1.registration_text()


def test_max_ephones_zero_rejects_until_raised():
    sim, s = _build(cme=False)
    _cfg(s["r1"], "telephony-service", "ip source-address 10.150.0.1", "exit",
         "ephone-dn 1")
    _settle(sim)
    p1 = sim.get_host("phone1")
    assert p1.reg_state == "rejected"
    assert "max-ephones 0" in p1.reg_reason
    out = _cfg(s["r1"], "ephone-dn 1")
    assert "exceeds max-dn 0" in out[0]
    _cfg(s["r1"], "telephony-service", "max-ephones 2", "max-dn 2")
    _settle(sim, REJECT_RETRY + 2)
    assert p1.reg_state == "registered"
    assert p1.lines == ()        # no auto assign: registered with no line


def test_static_ephone_and_restart_pushes_the_new_button(lab):
    sim, s, p1, p2 = lab
    tag = next(e.tag for e in sim.get_router("r1").telephony.ephones.values()
               if e.mac == p1.cisco_mac)
    old = p1.lines[0][0]
    other = "1002" if old == "1001" else "1001"
    _cfg(s["r1"], "ephone-dn 3", "number 1003", "exit", f"ephone {tag}", "button 1:3")
    assert p1.lines[0][0] == old            # not until the phone registers again
    _cfg(s["r1"], f"ephone {tag}", "restart")
    _settle(sim, 2)
    assert p1.reg_state == "registered"
    assert p1.lines[0][0] == "1003"
    assert other in {n for n, _ in p2.lines}


# ---------------------------------------------------------------------------
# Calls
# ---------------------------------------------------------------------------

def _numbers(p1, p2):
    return p1.lines[0][0], p2.lines[0][0]


def test_call_rings_connects_and_carries_voice(lab):
    sim, s, p1, p2 = lab
    n1, n2 = _numbers(p1, p2)
    assert _act(sim, p1.dial(n2))
    assert p1.call_state == "ringback"
    assert p2.call_state == "ringing"
    assert p2.remote_number == n1
    summary = s["r1"].execute("show ephone-dn summary")
    assert "RINGING" in summary and "ALERTING" in summary
    assert _act(sim, p2.answer())
    assert p1.call_state == p2.call_state == "connected"
    assert p1.peer_ip == p2._own_ip() and p2.peer_ip == p1._own_ip()
    assert p1.rtp_received > 0 and p2.rtp_received > 0
    assert "CONNECTED" in s["r1"].execute("show ephone-dn summary")
    before = p2.rtp_received
    _settle(sim, 11)
    assert p2.rtp_received > before     # a sample of the stream as time passes
    assert _act(sim, p1.onhook())
    assert p1.call_state == p2.call_state == "onhook"
    assert p2.notice == "Call ended"
    assert s["r1"].execute("show ephone-dn summary").count("IDLE") == 2


def test_after_the_other_side_hangs_up_both_can_be_called_again(lab):
    sim, s, p1, p2 = lab
    n1, n2 = _numbers(p1, p2)
    _act(sim, p1.dial(n2))
    _act(sim, p2.answer())
    _act(sim, p2.onhook())                      # the called phone ends the call
    assert p1.call_state == "onhook" and p1.notice == "Call ended"
    assert s["r1"].execute("show ephone-dn summary").count("IDLE") == 2
    _act(sim, p2.dial(n1))                      # the caller is not left "busy"
    assert p1.call_state == "ringing"
    _act(sim, p1.answer())
    _act(sim, p1.onhook())
    _act(sim, p1.dial(n2))
    assert p2.call_state == "ringing"


def test_rtp_goes_phone_to_phone(lab):
    sim, s, p1, p2 = lab
    n1, n2 = _numbers(p1, p2)
    mark = sim.trace_total if hasattr(sim, "trace_total") else 0
    p1.dial(n2)
    sim.run()
    p2.answer()
    sim.run()
    rtp = [e for e in sim.trace[mark:] if isinstance(e, FrameTransmit)
           and isinstance(e.frame.payload, IPv4Packet) and e.frame.payload.voice is not None
           and e.frame.payload.voice.kind == "rtp" and e.device_id == "phone1"]
    assert rtp
    assert rtp[0].frame.payload.dst == p2._own_ip()
    assert rtp[0].frame.vlan_tag == 150


def test_unknown_number_and_redial(lab):
    sim, s, p1, p2 = lab
    _act(sim, p1.dial("2"))
    assert p1.call_state == "failed"
    assert p1.notice == "Unknown number"
    _act(sim, p1.onhook())
    assert p1.call_state == "onhook"
    n2 = p2.lines[0][0]
    _act(sim, p1.dial(n2))
    _act(sim, p1.onhook())
    assert p1.last_dialled == n2
    assert _act(sim, p1.redial())
    assert p2.call_state == "ringing"


def test_busy_and_declined(lab):
    sim, s, p1, p2 = lab
    n1, n2 = _numbers(p1, p2)
    _act(sim, p2.offhook())
    assert p2.call_state == "dialing"           # dial tone from the call server
    _act(sim, p1.dial(n2))
    assert p1.call_state == "failed" and p1.notice == "Busy"
    _act(sim, p1.onhook())
    _act(sim, p2.onhook())
    _act(sim, p1.dial(n2))
    assert p2.call_state == "ringing"
    _act(sim, p2.onhook())                      # decline
    assert p1.call_state == "failed" and p1.notice == "Call declined"
    assert p2.call_state == "onhook"


def test_caller_hangs_up_while_ringing(lab):
    sim, s, p1, p2 = lab
    n1, n2 = _numbers(p1, p2)
    _act(sim, p1.dial(n2))
    _act(sim, p1.onhook())
    assert p2.call_state == "onhook"
    assert p2.notice.startswith("Missed call from")


def test_unregistered_phone_gets_no_dial_tone():
    sim, s = _build(cme=False)
    _settle(sim)
    p1 = sim.get_host("phone1")
    assert not p1.offhook()
    assert p1.call_state == "offhook"           # handset up, no dial tone


# ---------------------------------------------------------------------------
# Keepalives
# ---------------------------------------------------------------------------

def test_lost_phone_is_unregistered_after_keepalives_stop(lab):
    sim, s, p1, p2 = lab
    _cfg(s["sw1"], "interface fa0/2", "shutdown")
    _settle(sim, EXPIRE + 5)
    tel = sim.get_router("r1").telephony
    states = {e.mac: e.registered for e in tel.ephones.values()}
    assert states[p2.cisco_mac] is False
    assert states[p1.cisco_mac] is True
    assert "UNREGISTER_ABNORMAL" in s["r1"].execute("show logging")
    _cfg(s["sw1"], "interface fa0/2", "no shutdown")
    _settle(sim, 45)
    assert p2.reg_state == "registered"


def test_call_dropped_when_the_other_phone_disappears(lab):
    sim, s, p1, p2 = lab
    n1, n2 = _numbers(p1, p2)
    _act(sim, p1.dial(n2))
    _act(sim, p2.answer())
    _cfg(s["sw1"], "interface fa0/2", "shutdown")
    _settle(sim, EXPIRE + 5)
    assert p1.call_state == "onhook"
    assert p1.notice == "Call dropped"


def test_large_time_jump_keeps_registrations(lab):
    sim, s, p1, p2 = lab
    sim.advance_time(600)
    assert p1.reg_state == p2.reg_state == "registered"
    tel = sim.get_router("r1").telephony
    assert tel.registered_count() == 2


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def test_running_config_and_reload_from_it(lab):
    sim, s, p1, p2 = lab
    run = s["r1"].execute("show running-config")
    assert "telephony-service\n max-ephones 4\n max-dn 4\n" in run
    assert " ip source-address 10.150.0.1 port 2000" in run
    assert " auto assign 1 to 4" in run
    assert "ephone-dn  1\n number 1001\n name Alice" in run
    assert f" mac-address {p1.cisco_mac}" in run
    assert " option 150 ip 10.150.0.1" in run

    fresh, fs = _build(cme=False)
    errors = load_config_text(fresh, "r1", run)
    assert errors == []
    again = fs["r1"].execute("show running-config")
    voice = lambda text: text[text.index("telephony-service"):text.index("line con")]  # noqa: E731
    assert voice(again) == voice(run)


def test_cli_errors_and_prompts(lab):
    sim, s, p1, p2 = lab
    r1 = s["r1"]
    r1.execute("configure terminal")
    r1.execute("telephony-service")
    assert r1.prompt().endswith("(config-telephony)#")
    r1.execute("ephone-dn 2")                   # a global command from the sub-mode
    assert r1.prompt().endswith("(config-ephone-dn)#")
    r1.execute("ephone 1")
    assert r1.prompt().endswith("(config-ephone)#")
    assert "not configured" in r1.execute("button 1:9")
    assert "Invalid input" in r1.execute("mac-address zz")
    r1.execute("end")
    assert r1.prompt().endswith("#") and "config" not in r1.prompt()
    assert "Invalid input" in s["sw1"].execute("show ephone")
    assert "max-ephones 4" in r1.execute("show telephony-service")


def test_no_telephony_service_unregisters_everyone(lab):
    sim, s, p1, p2 = lab
    _cfg(s["r1"], "no telephony-service")
    sim.run()
    assert p1.reg_state != "registered"
    _settle(sim, 15)
    assert p1.reg_state == "tftp"               # nobody answers TFTP any more


def test_voice_message_survives_serialisation(lab):
    sim, s, p1, p2 = lab
    p1.dial(p2.lines[0][0])
    sim.run()
    back = trace_from_json(trace_to_json(sim.trace))
    voices = [e.frame.payload.voice for e in back
              if isinstance(e, FrameTransmit) and isinstance(e.frame.payload, IPv4Packet)
              and e.frame.payload.voice is not None]
    assert any(v.kind == "ring" for v in voices)
    assert all(isinstance(v, VoiceMessage) for v in voices)
    acks = [e.frame.payload.dhcp for e in back
            if isinstance(e, FrameTransmit) and isinstance(e.frame.payload, IPv4Packet)
            and e.frame.payload.dhcp is not None and e.frame.payload.dhcp.tftp_servers]
    assert acks and acks[0].tftp_servers == (IPv4Address("10.150.0.1"),)

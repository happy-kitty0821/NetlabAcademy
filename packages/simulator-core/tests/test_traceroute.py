"""
Traceroute: ICMP time exceeded and unreachables from routers, port
unreachable from destinations, IOS "traceroute" on routers and switches and
Windows "tracert" on PCs.

    PC-A ─ Gi0/0 R1 Gi0/1 ─(10.0.12.0/30)─ Gi0/1 R2 Gi0/0 ─ PC-B
    10.1.1.10      .1     .1             .2      .1      10.3.3.10
"""

from __future__ import annotations

from ipaddress import IPv4Address

import pytest

from simulator_core.events import FrameArrival
from simulator_core.frames import ICMPMessage, IPv4Packet, UDPProbe
from simulator_core.l3.traceroute import (
    ProbeReply, ProbeTracker, icmp_error, ios_hop_line, may_send_error, udp_probe,
    windows_hop_line,
)
from simulator_core.serialisation import _ipv4_packet_from_dict, _ipv4_packet_to_dict

from tests.test_e2e_labs import _build, _cli, _pc, _router, _session, _switch, two_router_lab

DST = IPv4Address("10.3.3.10")


@pytest.fixture()
def sim():
    return two_router_lab()


def _run(sim, dev: str, command: str) -> list[str]:
    return _session(sim, dev).execute(command).splitlines()


def _hops(lines: list[str]) -> list[str]:
    """The hop lines of a trace (they start with the TTL)."""
    return [l for l in lines if l[:3].strip().isdigit()]


def _arrivals(sim, start: int, dev: str):
    return [e.frame.payload for e in sim.trace[start:]
            if isinstance(e, FrameArrival) and e.device_id == dev
            and isinstance(e.frame.payload, IPv4Packet)]


# ── Windows tracert on a PC ──────────────────────────────────────────────────

def test_tracert_lists_each_hop(sim):
    lines = _run(sim, "pca", "tracert 10.3.3.10")
    assert lines[:4] == ["", "Tracing route to 10.3.3.10", "over a maximum of 30 hops:", ""]
    hops = _hops(lines)
    assert [h.split()[-1] for h in hops] == ["10.1.1.1", "10.0.12.2", "10.3.3.10"]
    assert all(h.count(" ms") == 3 for h in hops)
    assert lines[-1] == "Trace complete."


def test_tracert_through_a_router_without_a_route(sim):
    _cli(sim, "r1", "conf t", "no ip route 10.3.3.0 255.255.255.0 10.0.12.2", "end")
    hops = _hops(_run(sim, "pca", "tracert 10.3.3.10"))
    assert hops[0].endswith("10.1.1.1")
    assert hops[1] == "  2  10.1.1.1  reports: Destination host unreachable."
    assert len(hops) == 2


def test_tracert_silent_hops_time_out(sim):
    # Nobody has 10.3.3.99: R2 never gets an ARP reply, so nothing answers.
    lines = _run(sim, "pca", "tracert -h 5 10.3.3.99")
    assert "over a maximum of 5 hops:" in lines
    hops = _hops(lines)
    assert len(hops) == 5
    assert hops[2] == "  3     *        *        *     Request timed out."
    assert lines[-1] == "Trace complete."


def test_tracert_options_and_errors(sim):
    assert _run(sim, "pca", "tracert")[0].startswith("Usage: tracert")
    assert _run(sim, "pca", "tracert -x 10.3.3.10")[0] == "Bad option -x."
    assert _run(sim, "pca", "tracert -h")[0] == "A value must be supplied for option -h."
    assert _run(sim, "pca", "tracert -h 0 10.3.3.10")[0].startswith("Bad value for option -h")
    assert _run(sim, "pca", "tracert nosuchname") == [
        "Unable to resolve target system name nosuchname."]
    assert "Trace complete." in _run(sim, "pca", "tracert -d -h 3 10.3.3.10")
    # "traceroute" on a PC is tracert
    assert _run(sim, "pca", "traceroute 10.3.3.10")[1] == "Tracing route to 10.3.3.10"


def test_tracert_without_a_gateway():
    sim = _build([_pc("pca", "10.1.1.10/24"), _router("r1")], [("pca", "eth0", "r1", "Gi0/0")])
    lines = _run(sim, "pca", "tracert 10.9.9.9")
    assert lines[-1] == "Transmit error: code 1231."


# ── IOS traceroute on a router ───────────────────────────────────────────────

def test_router_traceroute(sim):
    lines = _run(sim, "r1", "traceroute 10.3.3.10")
    assert lines[:3] == ["Type escape sequence to abort.", "Tracing the route to 10.3.3.10",
                         "VRF info: (vrf in name/id, vrf out name/id)"]
    hops = _hops(lines)
    assert hops[0].startswith("  1 10.0.12.2 ") and hops[0].count("msec") == 3
    assert hops[1].startswith("  2 10.3.3.10 ") and hops[1].count("msec") == 3
    assert len(hops) == 2


def test_router_traceroute_to_a_router_interface(sim):
    # R2 answers port unreachable from the address that was traced.
    hops = _hops(_run(sim, "r1", "traceroute 10.3.3.1"))
    assert len(hops) == 1 and hops[0].startswith("  1 10.3.3.1 ")


def test_router_traceroute_options(sim):
    hops = _hops(_run(sim, "r2", "traceroute ip 10.1.1.10 numeric probe 2 ttl 2 5"))
    assert hops == [hops[0]] and hops[0].startswith("  2 10.1.1.10 ")
    assert hops[0].count("msec") == 2
    assert _hops(_run(sim, "r2", "traceroute 10.1.1.10 timeout 1 ttl 1 1"))[0].startswith(
        "  1 10.0.12.1 ")


def test_router_traceroute_errors(sim):
    assert "Invalid input" in "\n".join(_run(sim, "r1", "traceroute 10.3.3.10 bogus"))
    assert "Invalid input" in "\n".join(_run(sim, "r1", "traceroute 10.3.3.10 ttl 5 2"))
    assert "Invalid input" in "\n".join(_run(sim, "r1", "traceroute 10.3.3.10 probe 0"))
    assert _run(sim, "r1", "traceroute 10.3.3.10 probe") == ["% Incomplete command."]
    assert _run(sim, "r1", "traceroute") == ["% Incomplete command."]
    assert _run(sim, "r1", "traceroute 10.3..1") == [
        "% Unrecognized host or address, or protocol not running."]
    out = _run(sim, "r1", "traceroute 172.16.0.1")
    assert out[-1] == "% no route to the destination"


def test_router_traceroute_times_out_where_nothing_answers(sim):
    hops = _hops(_run(sim, "r1", "traceroute 10.3.3.99 ttl 1 4"))
    assert hops[0].startswith("  1 10.0.12.2 ")
    assert hops[1:] == ["  2  *  *  * ", "  3  *  *  * ", "  4  *  *  * "]


def test_user_exec_traceroute(sim):
    s = _session(sim, "r1")
    s.execute("disable")
    assert _hops(s.execute("traceroute 10.3.3.10").splitlines())


# ── A switch's management interface ──────────────────────────────────────────

@pytest.fixture()
def switched():
    """SW1 (Vlan1 10.1.1.2) ─ Gi0/0 R1 Gi0/1 ─ PC-B 10.2.2.10."""
    sim = _build([_switch("sw1"), _router("r1"), _pc("pcb", "10.2.2.10/24", "10.2.2.1")],
                 [("sw1", "Fa0/1", "r1", "Gi0/0"), ("pcb", "eth0", "r1", "Gi0/1")])
    sim.topology.devices["sw1"].supports_svi = True
    _cli(sim, "r1", "enable", "conf t", "int g0/0", "ip address 10.1.1.1 255.255.255.0",
         "no shut", "int g0/1", "ip address 10.2.2.1 255.255.255.0", "no shut", "end")
    _cli(sim, "sw1", "enable", "conf t", "int vlan 1", "ip address 10.1.1.2 255.255.255.0",
         "no shut", "exit", "ip default-gateway 10.1.1.1", "end")
    return sim


def test_switch_traceroute(switched):
    hops = _hops(_run(switched, "sw1", "traceroute 10.2.2.10"))
    assert hops[0].startswith("  1 10.1.1.1 ") and hops[1].startswith("  2 10.2.2.10 ")
    assert all("-" not in h for h in hops)          # no negative times


def test_tracing_to_a_switch(switched):
    hops = _hops(_run(switched, "pcb", "tracert 10.1.1.2"))
    assert [h.split()[-1] for h in hops] == ["10.2.2.1", "10.1.1.2"]
    assert _hops(_run(switched, "r1", "traceroute 10.1.1.2"))[0].startswith("  1 10.1.1.2 ")


def test_switch_without_management_interface():
    sim = _build([_switch("sw1")], [])
    out = _run(sim, "sw1", "traceroute 10.0.0.1")
    assert out[-1].startswith("% no management interface is up")


# ── On the wire ──────────────────────────────────────────────────────────────

def test_probes_and_answers_on_the_wire(sim):
    start = len(sim.trace)
    _run(sim, "r1", "traceroute 10.3.3.10 probe 1")
    seen_r1 = _arrivals(sim, start, "r1")
    errors = [p.payload for p in seen_r1 if isinstance(p.payload, ICMPMessage)]
    exceeded = next(e for e in errors if e.type == ICMPMessage.TIME_EXCEEDED)
    assert exceeded.original.udp_probe.dst_port == 33434 and exceeded.original.ttl == 1
    unreachable = next(e for e in errors if e.type == ICMPMessage.DEST_UNREACHABLE)
    assert unreachable.code == ICMPMessage.PORT_UNREACHABLE
    probes = [p for p in _arrivals(sim, start, "pcb") if p.udp_probe is not None]
    assert [p.ttl for p in probes] == [1]           # TTL 2 left R2 with 1


def test_time_exceeded_comes_from_the_ingress_interface(sim):
    start = len(sim.trace)
    _run(sim, "pca", "tracert -h 1 10.3.3.10")
    answers = [p for p in _arrivals(sim, start, "pca")
               if isinstance(p.payload, ICMPMessage) and p.payload.is_error]
    assert answers and {p.src for p in answers} == {IPv4Address("10.1.1.1")}


def test_no_icmp_error_about_an_icmp_error():
    probe = udp_probe(IPv4Address("10.0.0.1"), DST, 1, 33434)
    error = icmp_error(probe, ICMPMessage.TIME_EXCEEDED, 0, IPv4Address("10.0.0.254"))
    assert may_send_error(probe) and not may_send_error(error)
    zero = udp_probe(IPv4Address("0.0.0.0"), DST, 1, 33434)
    assert not may_send_error(zero)


def test_ping_still_works_and_ignores_trace_answers(sim):
    _run(sim, "pca", "tracert 10.3.3.10")
    out = _run(sim, "pca", "ping 10.3.3.10")
    assert "!!!!" in "\n".join(out)


def test_icmp_errors_and_probes_serialise():
    probe = udp_probe(IPv4Address("10.0.0.1"), DST, 3, 33440)
    error = icmp_error(probe, ICMPMessage.DEST_UNREACHABLE, 3, DST)
    back = _ipv4_packet_from_dict(_ipv4_packet_to_dict(error))
    assert back.payload.original.udp_probe == UDPProbe(src_port=49152, dst_port=33440)
    assert back.payload.code == 3 and back.payload.original.ttl == 3


# ── Formatting ───────────────────────────────────────────────────────────────

def _reply(ip: str, kind: str = "time-exceeded", code: int = 0, rtt: int = 4) -> ProbeReply:
    return ProbeReply(responder=IPv4Address(ip), kind=kind, code=code, rtt=rtt)


def test_ios_hop_lines():
    a = _reply("10.0.0.1")
    assert ios_hop_line(1, [a, a, a], DST) == "  1 10.0.0.1 4 msec 4 msec 4 msec"
    assert ios_hop_line(2, [a, None, a], DST) == "  2 10.0.0.1 4 msec *  4 msec"
    assert ios_hop_line(3, [None, None, None], DST) == "  3  *  *  * "
    b = _reply("10.0.0.2")
    assert ios_hop_line(4, [a, b, b], DST) == "  4 10.0.0.1 4 msec 10.0.0.2 4 msec 4 msec"
    h = _reply("10.0.0.1", "unreachable", ICMPMessage.HOST_UNREACHABLE)
    assert ios_hop_line(5, [h, h, h], DST) == "  5 10.0.0.1 !H  !H  !H"
    done = _reply(str(DST), "unreachable", ICMPMessage.PORT_UNREACHABLE)
    assert ios_hop_line(6, [done], DST) == "  6 10.3.3.10 4 msec"


def test_windows_hop_lines():
    a = _reply("10.0.0.1", rtt=1)
    assert windows_hop_line(1, [a, None, a]) == "  1     1 ms     *        1 ms  10.0.0.1"
    n = _reply("10.0.0.1", "unreachable", ICMPMessage.NET_UNREACHABLE)
    assert windows_hop_line(2, [n]) == "  2  10.0.0.1  reports: Destination net unreachable."


def test_tracker_ignores_unknown_and_repeated_answers():
    t = ProbeTracker()
    probe = udp_probe(IPv4Address("10.0.0.1"), DST, 1, 33434)
    error = icmp_error(probe, ICMPMessage.TIME_EXCEEDED, 0, IPv4Address("10.0.0.254"))
    assert not t.on_icmp(error, 5)                  # never sent
    t.sent(("udp", 33434), 2)
    assert t.on_icmp(error, 5) and not t.on_icmp(error, 9)
    assert t.take(("udp", 33434)).rtt == 3
    assert t.take(("udp", 33434)) is None

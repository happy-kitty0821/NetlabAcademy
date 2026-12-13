"""
Traceroute over IPv6, beside the IPv4 one in l3/traceroute.py (whose probe
tracker and run loop it reuses):

* IOS ``traceroute [ipv6] <address>`` sends UDP probes to ports 33434 and
  up; each router whose hop limit runs out answers with ICMPv6 *time
  exceeded*, the destination with *port unreachable* (code 4).
* Windows ``tracert <address>`` on a PC sends echo requests; the
  destination answers with an echo reply.

The probes are sent by l3/ipv6.py (``IPv6Stack.trace_send``), which also
matches the answers.  Addresses print as IOS prints IPv6: upper case.
"""

from __future__ import annotations

from ipaddress import IPv6Address
from typing import TYPE_CHECKING, Hashable, Optional

from simulator_core.frames import ICMPv6Message, IPv6Packet
from simulator_core.l3.traceroute import (
    DEFAULT_MAX_TTL, DEFAULT_PROBES, ProbeReply, ProbeTracker, SendProbe, _trace,
)

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation

#: ICMPv6 destination unreachable codes (RFC 4443).
NO_ROUTE = 0
ADMIN_PROHIBITED = 1
ADDRESS_UNREACHABLE = 3
PORT_UNREACHABLE = 4

#: IOS traceroute marks for an unreachable answer, by code.
_IOS_UNREACHABLE = {NO_ROUTE: "!N", ADMIN_PROHIBITED: "!A",
                    ADDRESS_UNREACHABLE: "!H", PORT_UNREACHABLE: "!P"}
#: Windows tracert wording, by code.
_WINDOWS_UNREACHABLE = {
    NO_ROUTE: "Destination net unreachable.",
    ADMIN_PROHIBITED: "Communication administratively prohibited.",
    ADDRESS_UNREACHABLE: "Destination host unreachable.",
    PORT_UNREACHABLE: "Destination port unreachable.",
}


def _text(addr) -> str:
    return str(addr).upper()


def probe_key(pkt: IPv6Packet) -> Optional[Hashable]:
    """The key a probe is tracked by: its UDP port, or its echo id and sequence."""
    probe = pkt.udp_probe
    if probe is not None:
        return ("udp", probe.dst_port)
    icmp = pkt.icmp
    if icmp is not None and icmp.type in (ICMPv6Message.ECHO_REQUEST, ICMPv6Message.ECHO_REPLY):
        return ("echo", icmp.identifier, icmp.sequence)
    return None


def answer(tracker: ProbeTracker, pkt: IPv6Packet, tick: int) -> bool:
    """
    An ICMPv6 message addressed to this device: True when it answered one
    of our probes (an error quoting it, or a tracert echo reply).
    """
    from simulator_core.l3.traceroute import TRACERT_IDENTIFIER
    icmp = pkt.icmp
    if icmp is None:
        return False
    if icmp.is_error and icmp.original is not None:
        kind = "time-exceeded" if icmp.type == ICMPv6Message.TIME_EXCEEDED else "unreachable"
        return tracker._answer(probe_key(icmp.original), pkt.src, kind, icmp.code, tick)
    if icmp.type == ICMPv6Message.ECHO_REPLY and icmp.identifier == TRACERT_IDENTIFIER:
        return tracker._answer(probe_key(pkt), pkt.src, "echo-reply", 0, tick)
    return False


def ios_traceroute(sim: "Simulation", tracker: ProbeTracker, send: SendProbe,
                   dst: IPv6Address, probes: int = DEFAULT_PROBES, ttl_min: int = 1,
                   ttl_max: int = DEFAULT_MAX_TTL) -> str:
    """Run an IOS IPv6 traceroute and return its output."""
    head = ["Type escape sequence to abort.", f"Tracing the route to {_text(dst)}", ""]
    lines, error = _trace(sim, tracker, send, dst, probes, ttl_min, ttl_max,
                          lambda ttl, replies: ios_hop_line(ttl, replies, dst))
    return "\n".join(head + lines + ([f"% {error}"] if error else []))


def ios_hop_line(ttl: int, replies: list[Optional[ProbeReply]], dst: IPv6Address) -> str:
    """One hop: '  1 2001:DB8:12::2 0 msec 0 msec 0 msec'."""
    if all(r is None for r in replies):
        return f"{ttl:>3}  " + "  ".join("*" for _ in replies) + " "
    line = f"{ttl:>3} "
    last = None
    for r in replies:
        if r is None:
            line += "*  "
            continue
        if r.responder != last:
            line += f"{_text(r.responder)} "
            last = r.responder
        if r.kind == "unreachable" and not (r.code == PORT_UNREACHABLE and r.responder == dst):
            line += _IOS_UNREACHABLE.get(r.code, "?") + "  "
        else:
            line += f"{r.rtt} msec "
    return line.rstrip()


def windows_tracert(sim: "Simulation", tracker: ProbeTracker, send: SendProbe,
                    dst: IPv6Address, probes: int = DEFAULT_PROBES,
                    max_hops: int = DEFAULT_MAX_TTL) -> str:
    """Run Windows tracert to an IPv6 address and return its output."""
    head = ["", f"Tracing route to {_text(dst)}", f"over a maximum of {max_hops} hops:", ""]
    lines, error = _trace(sim, tracker, send, dst, probes, 1, max_hops, windows_hop_line)
    if error:
        return "\n".join(head + lines + ["", error])
    return "\n".join(head + lines + ["", "Trace complete."])


def windows_hop_line(ttl: int, replies: list[Optional[ProbeReply]]) -> str:
    unreachable = next((r for r in replies if r is not None and r.kind == "unreachable"), None)
    if unreachable is not None:
        reason = _WINDOWS_UNREACHABLE.get(unreachable.code, "Destination unreachable.")
        return f"{ttl:>3}  {_text(unreachable.responder)}  reports: {reason}"
    cols = "".join(f"{'*':>6}   " if r is None else f"{max(r.rtt, 1):>6} ms" for r in replies)
    answered = next((r for r in replies if r is not None), None)
    tail = _text(answered.responder) if answered is not None else "Request timed out."
    return f"{ttl:>3}{cols}  {tail}"

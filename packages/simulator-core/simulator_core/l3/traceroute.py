"""
Traceroute: finding the routers on the way to a destination.

A probe is sent with TTL 1, then 2, 3, ...  Each router that decrements a
probe's TTL to zero drops it and answers with ICMP *time exceeded* from the
interface the probe came in on; the destination answers too.  So each TTL
reveals one more hop, until the destination answers or the maximum TTL is
reached.

* IOS ``traceroute`` (routers and switches) sends UDP probes to unused high
  ports, 33434 and up, three per TTL.  The destination answers with ICMP
  *port unreachable*.
* Windows ``tracert`` (PCs) sends ICMP echo requests; the destination answers
  with an echo reply.

Every device that can trace keeps a :class:`ProbeTracker`: it records when
each probe left and matches the answers, by the probe each ICMP error quotes
(or by the echo identifier and sequence).  The CLI runs one TTL at a time:
send the probes, run the simulation, read the answers.
"""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Callable, Hashable, Optional

from simulator_core.frames import ICMPMessage, IPv4Packet, UDPProbe

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation

#: First destination port of IOS traceroute probes.
BASE_PORT = 33434
#: Source port IOS uses for its probes (any ephemeral port will do).
SOURCE_PORT = 49152
#: Echo identifier of Windows tracert probes (pings use another).
TRACERT_IDENTIFIER = 0x7472     # "tr"

DEFAULT_PROBES = 3
DEFAULT_MAX_TTL = 30

#: IOS traceroute characters for an unreachable answer, by code.
_IOS_UNREACHABLE = {
    ICMPMessage.NET_UNREACHABLE: "!N",
    ICMPMessage.HOST_UNREACHABLE: "!H",
    ICMPMessage.PROTOCOL_UNREACHABLE: "!P",
    ICMPMessage.PORT_UNREACHABLE: "!U",
    ICMPMessage.ADMIN_PROHIBITED: "!A",
}
#: Windows tracert wording for an unreachable answer, by code.
_WINDOWS_UNREACHABLE = {
    ICMPMessage.NET_UNREACHABLE: "Destination net unreachable.",
    ICMPMessage.HOST_UNREACHABLE: "Destination host unreachable.",
    ICMPMessage.PROTOCOL_UNREACHABLE: "Destination protocol unreachable.",
    ICMPMessage.PORT_UNREACHABLE: "Destination port unreachable.",
    ICMPMessage.ADMIN_PROHIBITED: "Communication administratively prohibited.",
}


@dataclass(frozen=True)
class ProbeReply:
    """What came back for one probe."""

    responder: IPv4Address
    #: "time-exceeded", "unreachable" or "echo-reply"
    kind: str
    code: int
    rtt: int


def probe_key(pkt: IPv4Packet) -> Optional[Hashable]:
    """The key a probe is tracked by: its UDP port, or its echo id and sequence."""
    probe = pkt.udp_probe
    if probe is not None:
        return ("udp", probe.dst_port)
    icmp = pkt.icmp
    if icmp is not None and icmp.type in (ICMPMessage.ECHO_REQUEST, ICMPMessage.ECHO_REPLY):
        return ("echo", icmp.identifier, icmp.sequence)
    return None


class ProbeTracker:
    """The probes a device has sent and the answers that came back."""

    def __init__(self) -> None:
        self._sent: dict[Hashable, int] = {}
        self._replies: dict[Hashable, ProbeReply] = {}

    def clear(self) -> None:
        self._sent.clear()
        self._replies.clear()

    def sent(self, key: Hashable, tick: int) -> None:
        self._sent[key] = tick
        self._replies.pop(key, None)

    def take(self, key: Hashable) -> Optional[ProbeReply]:
        """The answer to probe *key* (None: it timed out); forgets the probe."""
        self._sent.pop(key, None)
        return self._replies.pop(key, None)

    def _answer(self, key: Optional[Hashable], responder: IPv4Address, kind: str,
                code: int, tick: int) -> bool:
        if key is None or key not in self._sent or key in self._replies:
            return False
        self._replies[key] = ProbeReply(responder=responder, kind=kind, code=code,
                                        rtt=tick - self._sent[key])
        return True

    def on_icmp(self, pkt: IPv4Packet, tick: int) -> bool:
        """
        An ICMP message addressed to this device: True when it answered one
        of our probes (an error quoting it, or a tracert echo reply).
        """
        icmp = pkt.icmp
        if icmp is None:
            return False
        if icmp.is_error and icmp.original is not None:
            kind = ("time-exceeded" if icmp.type == ICMPMessage.TIME_EXCEEDED
                    else "unreachable")
            return self._answer(probe_key(icmp.original), pkt.src, kind, icmp.code, tick)
        if icmp.type == ICMPMessage.ECHO_REPLY and icmp.identifier == TRACERT_IDENTIFIER:
            return self._answer(probe_key(pkt), pkt.src, "echo-reply", 0, tick)
        return False


# ---------------------------------------------------------------------------
# ICMP errors
# ---------------------------------------------------------------------------

def may_send_error(pkt: IPv4Packet) -> bool:
    """
    RFC 1812: never answer an ICMP error with an ICMP error, nor a packet
    from no address.
    """
    icmp = pkt.icmp
    if icmp is not None and icmp.is_error:
        return False
    return not (pkt.src.is_unspecified or pkt.src == IPv4Address("255.255.255.255"))


def icmp_error(original: IPv4Packet, icmp_type: int, code: int,
               src: IPv4Address) -> IPv4Packet:
    """An ICMP error from *src* about *original*, back to its sender."""
    return IPv4Packet(
        src=src, dst=original.src, protocol=IPv4Packet.PROTOCOL_ICMP, ttl=255,
        payload=ICMPMessage(type=icmp_type, code=code, sequence=0, identifier=0,
                            original=original),
    )


def port_unreachable(probe: IPv4Packet) -> IPv4Packet:
    """The destination's answer to a UDP probe for a port it does not use."""
    return icmp_error(probe, ICMPMessage.DEST_UNREACHABLE,
                      ICMPMessage.PORT_UNREACHABLE, probe.dst)


def udp_probe(src: IPv4Address, dst: IPv4Address, ttl: int, port: int) -> IPv4Packet:
    return IPv4Packet(src=src, dst=dst, protocol=IPv4Packet.PROTOCOL_UDP, ttl=ttl,
                      payload=UDPProbe(src_port=SOURCE_PORT, dst_port=port))


def echo_probe(src: IPv4Address, dst: IPv4Address, ttl: int, sequence: int) -> IPv4Packet:
    return IPv4Packet(src=src, dst=dst, protocol=IPv4Packet.PROTOCOL_ICMP, ttl=ttl,
                      payload=ICMPMessage(type=ICMPMessage.ECHO_REQUEST, code=0,
                                          sequence=sequence,
                                          identifier=TRACERT_IDENTIFIER))


# ---------------------------------------------------------------------------
# Running a trace
# ---------------------------------------------------------------------------

#: send(dst, ttl, n) -> the key of probe n, or why it cannot be sent (str)
SendProbe = Callable[[IPv4Address, int, int], object]


def _trace(sim: "Simulation", tracker: ProbeTracker, send: SendProbe, dst: IPv4Address,
           probes: int, ttl_min: int, ttl_max: int,
           hop_line: Callable[[int, list[Optional[ProbeReply]]], str],
           ) -> tuple[list[str], Optional[str]]:
    tracker.clear()
    lines: list[str] = []
    n = 0
    for ttl in range(ttl_min, ttl_max + 1):
        # One probe at a time, as traceroute waits for each answer (or its
        # timeout) before sending the next.
        replies = []
        for _ in range(probes):
            key = send(dst, ttl, n)
            n += 1
            if isinstance(key, str):
                return lines, key
            sim.run()
            replies.append(tracker.take(key))
        lines.append(hop_line(ttl, replies))
        if any(r is not None and (r.responder == dst or r.kind != "time-exceeded")
               for r in replies):
            break
    return lines, None


def ios_traceroute(sim: "Simulation", tracker: ProbeTracker, send: SendProbe,
                   dst: IPv4Address, probes: int = DEFAULT_PROBES, ttl_min: int = 1,
                   ttl_max: int = DEFAULT_MAX_TTL) -> str:
    """Run an IOS traceroute and return its output."""
    head = ["Type escape sequence to abort.", f"Tracing the route to {dst}",
            "VRF info: (vrf in name/id, vrf out name/id)"]
    lines, error = _trace(sim, tracker, send, dst, probes, ttl_min, ttl_max,
                          lambda ttl, replies: ios_hop_line(ttl, replies, dst))
    if error:
        return "\n".join(head + lines + [f"% {error}"])
    return "\n".join(head + lines)


def ios_hop_line(ttl: int, replies: list[Optional[ProbeReply]], dst: IPv4Address) -> str:
    """One hop as IOS prints it: '  1 10.0.0.1 4 msec *  0 msec'."""
    if all(r is None for r in replies):
        return f"{ttl:>3}  " + "  ".join("*" for _ in replies) + " "
    # A time is followed by one space, a mark ("*", "!H") by two.
    line = f"{ttl:>3} "
    last = None
    for r in replies:
        if r is None:
            line += "*  "
            continue
        if r.responder != last:
            line += f"{r.responder} "
            last = r.responder
        if r.kind == "unreachable" and not (
                r.code == ICMPMessage.PORT_UNREACHABLE and r.responder == dst):
            line += _IOS_UNREACHABLE.get(r.code, "?") + "  "
        else:
            line += f"{r.rtt} msec "
    return line.rstrip()


def windows_tracert(sim: "Simulation", tracker: ProbeTracker, send: SendProbe,
                    dst: IPv4Address, target: str, probes: int = DEFAULT_PROBES,
                    max_hops: int = DEFAULT_MAX_TTL) -> str:
    """Run Windows tracert and return its output."""
    name = f"{target} [{dst}]" if target != str(dst) else str(dst)
    head = ["", f"Tracing route to {name}",
            f"over a maximum of {max_hops} hops:", ""]
    lines, error = _trace(sim, tracker, send, dst, probes, 1, max_hops, windows_hop_line)
    if error:
        return "\n".join(head + lines + ["", error])
    return "\n".join(head + lines + ["", "Trace complete."])


def windows_hop_line(ttl: int, replies: list[Optional[ProbeReply]]) -> str:
    """One hop as tracert prints it."""
    unreachable = next((r for r in replies if r is not None and r.kind == "unreachable"), None)
    if unreachable is not None:
        reason = _WINDOWS_UNREACHABLE.get(unreachable.code, "Destination unreachable.")
        return f"{ttl:>3}  {unreachable.responder}  reports: {reason}"
    cols = "".join(f"{'*':>6}   " if r is None else f"{max(r.rtt, 1):>6} ms" for r in replies)
    answered = next((r for r in replies if r is not None), None)
    tail = str(answered.responder) if answered is not None else "Request timed out."
    return f"{ttl:>3}{cols}  {tail}"

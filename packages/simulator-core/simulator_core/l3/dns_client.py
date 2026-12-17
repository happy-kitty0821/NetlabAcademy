"""
simulator_core.l3.dns_client
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
The IOS name resolver of a router or switch, for ``ping <name>`` and
``show hosts``: DNS queries to the ``ip name-server`` addresses (and, on a
router, the DNS servers its DHCP leases bring).  Names given with
``ip host`` and ``ipv6 host`` are configuration (DeviceConfig.ip_hosts,
ipv6_hosts) and need no query.  Also here: DNS packets over IPv6, for every
device.

The answers are kept for ``show hosts`` only; every lookup asks again, so a
changed DNS record is seen at once.

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address
from typing import Optional, Union

from simulator_core.frames import DNSMessage, IPv6Packet

# First query ID (deterministic; apart from the PCs' IDs in devices/host.py).
_ID_BASE = 0x6D00


@dataclass
class IOSResolver:
    """DNS queries of one router or switch."""
    count: int = 0
    #: Queries waiting for an answer, by ID; answers that came back.
    pending: set = field(default_factory=set)
    answers: dict[int, DNSMessage] = field(default_factory=dict)
    #: Names learned from DNS: name -> (address, lab time).
    learned: dict[str, tuple[IPv4Address, float]] = field(default_factory=dict)
    learned6: dict[str, tuple[IPv6Address, float]] = field(default_factory=dict)

    def receive(self, msg: DNSMessage) -> None:
        if msg.is_response and msg.ident in self.pending:
            self.pending.discard(msg.ident)
            self.answers[msg.ident] = msg


def resolver(proto) -> IOSResolver:
    """The resolver of router or switch *proto*, created on first use."""
    return proto.__dict__.setdefault("name_resolver", IOSResolver())


def address_in(msg: DNSMessage) -> Optional[Union[IPv4Address, IPv6Address]]:
    """The first address of the type *msg* answers (A or AAAA)."""
    if msg.qtype == "AAAA":
        return next((IPv6Address(r.value) for r in msg.records if r.type == "AAAA"), None)
    return msg.answer


def send_ipv6(owner, dst: IPv6Address, msg: DNSMessage, iface_name: Optional[str] = None,
              src: Optional[IPv6Address] = None) -> bool:
    """Send a DNS message over IPv6; False when there is no way to *dst*."""
    stack = owner.ipv6
    hop = stack.route(dst, iface_name)
    if hop is None:
        return False
    src = src or stack._source_for(stack._device.interfaces[hop[0]], dst)
    if src is None:
        return False
    return stack.send(IPv6Packet(src=src, dst=dst, next_header=IPv6Packet.NEXT_HEADER_UDP,
                                 hop_limit=64, payload=msg), iface_name)


def receive_ipv6(owner, pkt: IPv6Packet, iface_name: str) -> None:
    """A DNS message for this device, over IPv6."""
    if hasattr(owner, "dns_in"):            # a PC or the Server (devices/host.py)
        owner.dns_in(pkt.src, pkt.dst, pkt.dns, iface_name)
    else:
        resolver(owner).receive(pkt.dns)


def query(sim, proto, server: Union[IPv4Address, IPv6Address], name: str,
          qtype: str = "A") -> Optional[DNSMessage]:
    """Ask *server* for *name* and run the simulation; None if nothing came back."""
    state = resolver(proto)
    state.count += 1
    ident = _ID_BASE + state.count
    state.pending.add(ident)
    msg = DNSMessage(ident=ident, name=name, qtype=qtype)
    if server.version == 6:
        if getattr(proto, "ipv6", None) is not None:
            send_ipv6(proto, server, msg)
    else:
        # (Sends any UDP payload, not just syslog.)
        proto.send_syslog(server, msg)
    sim.run()
    state.pending.discard(ident)
    answer = state.answers.pop(ident, None)
    if answer is not None and address_in(answer) is not None:
        learned = state.learned6 if qtype == "AAAA" else state.learned
        learned[name.lower()] = (address_in(answer), sim.lab_time)
    return answer


__all__ = ["IOSResolver", "address_in", "query", "receive_ipv6", "resolver", "send_ipv6"]

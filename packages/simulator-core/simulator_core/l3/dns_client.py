"""
simulator_core.l3.dns_client
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
The IOS name resolver of a router or switch, for ``ping <name>`` and
``show hosts``: DNS queries to the ``ip name-server`` addresses (and, on a
router, the DNS servers its DHCP leases bring).  Names given with
``ip host`` are configuration (DeviceConfig.ip_hosts) and need no query.

The answers are kept for ``show hosts`` only; every lookup asks again, so a
changed DNS record is seen at once.

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.frames import DNSMessage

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

    def receive(self, msg: DNSMessage) -> None:
        if msg.is_response and msg.ident in self.pending:
            self.pending.discard(msg.ident)
            self.answers[msg.ident] = msg


def resolver(proto) -> IOSResolver:
    """The resolver of router or switch *proto*, created on first use."""
    return proto.__dict__.setdefault("name_resolver", IOSResolver())


def query(sim, proto, server: IPv4Address, name: str) -> Optional[DNSMessage]:
    """Ask *server* for *name* and run the simulation; None if nothing came back."""
    state = resolver(proto)
    state.count += 1
    ident = _ID_BASE + state.count
    state.pending.add(ident)
    # (Sends any UDP payload, not just syslog.)
    proto.send_syslog(server, DNSMessage(ident=ident, name=name))
    sim.run()
    state.pending.discard(ident)
    answer = state.answers.pop(ident, None)
    if answer is not None and answer.answer is not None:
        state.learned[name.lower()] = (answer.answer, sim.lab_time)
    return answer


__all__ = ["IOSResolver", "query", "resolver"]

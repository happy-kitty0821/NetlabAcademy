"""
simulator_core.l2.dhcp_snooping
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
DHCP snooping and Dynamic ARP Inspection (DAI) settings and state of one
switch: trusted ports, rate limits, the binding table, option 82 and the
DAI counters.  devices/switch.py applies them to frames.

DHCP snooping (``ip dhcp snooping`` + ``ip dhcp snooping vlan <list>``):

- Server messages (OFFER, ACK, NAK) are dropped on untrusted ports, so
  only a server behind a trusted port can hand out addresses.
- Client messages from untrusted ports are checked (chaddr matches the
  source MAC, no relay information) and get option 82 inserted.
- An ACK seen on a trusted port adds a binding: client MAC, address,
  VLAN, port and lease.

DAI (``ip arp inspection vlan <list>``): ARP packets on untrusted ports
must match a binding (DHCP snooping or ``ip source binding``); the
optional ``validate`` checks compare the Ethernet and ARP addresses.

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.l3.dhcp import LAB_EPOCH

#: DAI rate limit on untrusted ports (packets per second).
DAI_DEFAULT_RATE = 15


def ios_time(seconds: float) -> str:
    """Lab time as an IOS log time: ``00:00:05 UTC Mon Mar 1 1993``."""
    t = LAB_EPOCH + timedelta(seconds=int(seconds))
    return f"{t:%H:%M:%S} UTC {t:%a} {t:%b} {t.day} {t.year}"


@dataclass
class SnoopingBinding:
    mac: str
    ip: IPv4Address
    vlan: int
    port: str
    expires: Optional[float]        # lab time; None = infinite
    kind: str = "dhcp-snooping"     # or "static" (ip source binding)


@dataclass
class DAIStats:
    forwarded: int = 0
    dropped: int = 0
    dhcp_drops: int = 0
    acl_drops: int = 0
    dhcp_permits: int = 0
    src_mac_failures: int = 0
    dst_mac_failures: int = 0
    ip_failures: int = 0


@dataclass
class DHCPSnooping:
    """``ip dhcp snooping ...`` on one switch."""

    enabled: bool = False
    vlans: set[int] = field(default_factory=set)
    #: Insert option 82 into client messages ("information option", on).
    option82: bool = True
    #: Accept client messages that already carry option 82 on untrusted
    #: ports ("information option allow-untrusted").
    allow_untrusted: bool = False
    #: Drop client messages whose chaddr is not the source MAC.
    verify_mac: bool = True
    trusted: set[str] = field(default_factory=set)
    rate_limit: dict[str, int] = field(default_factory=dict)
    bindings: dict[tuple[str, int], SnoopingBinding] = field(default_factory=dict)
    #: "ip source binding" entries: (mac, vlan) -> binding.
    static: dict[tuple[str, int], SnoopingBinding] = field(default_factory=dict)
    # Packets counted this lab second, per port: port -> (second, count).
    _counts: dict[str, tuple[int, int]] = field(default_factory=dict, repr=False)

    def active(self, vlan: int) -> bool:
        return self.enabled and vlan in self.vlans

    def is_trusted(self, port: str) -> bool:
        return port in self.trusted

    def over_rate(self, port: str, now: float) -> Optional[int]:
        """Count a packet on *port*; the count when it exceeds the rate limit."""
        limit = self.rate_limit.get(port)
        return _count(self._counts, port, now, limit)

    def expire(self, now: float) -> None:
        for key in [k for k, b in self.bindings.items()
                    if b.expires is not None and b.expires <= now]:
            del self.bindings[key]

    def all_bindings(self, now: float) -> list[SnoopingBinding]:
        self.expire(now)
        rows = list(self.bindings.values()) + list(self.static.values())
        return sorted(rows, key=lambda b: (b.vlan, b.ip))

    def binding_for_ip(self, ip: IPv4Address, vlan: int, now: float) -> Optional[SnoopingBinding]:
        """The binding (dynamic or static) holding *ip* in *vlan*."""
        self.expire(now)
        for b in list(self.static.values()) + list(self.bindings.values()):
            if b.ip == ip and b.vlan == vlan:
                return b
        return None


@dataclass
class ArpInspection:
    """``ip arp inspection ...`` on one switch."""

    vlans: set[int] = field(default_factory=set)
    #: "validate" checks: any of "src-mac", "dst-mac", "ip".
    validate: set[str] = field(default_factory=set)
    trusted: set[str] = field(default_factory=set)
    #: Configured rate per port (None = "limit rate none").  Untrusted
    #: ports without an entry use DAI_DEFAULT_RATE, trusted ports none.
    rate_limit: dict[str, Optional[int]] = field(default_factory=dict)
    stats: dict[int, DAIStats] = field(default_factory=dict)
    _counts: dict[str, tuple[int, int]] = field(default_factory=dict, repr=False)

    def active(self, vlan: int) -> bool:
        return vlan in self.vlans

    def is_trusted(self, port: str) -> bool:
        return port in self.trusted

    def rate_for(self, port: str) -> Optional[int]:
        if port in self.rate_limit:
            return self.rate_limit[port]
        return None if self.is_trusted(port) else DAI_DEFAULT_RATE

    def over_rate(self, port: str, now: float) -> Optional[int]:
        return _count(self._counts, port, now, self.rate_for(port))

    def stats_for(self, vlan: int) -> DAIStats:
        return self.stats.setdefault(vlan, DAIStats())


def _count(counts: dict, port: str, now: float, limit: Optional[int]) -> Optional[int]:
    second = int(now)
    last, n = counts.get(port, (second, 0))
    n = n + 1 if last == second else 1
    counts[port] = (second, n)
    if limit is not None and n > limit:
        counts[port] = (second, 0)
        return n
    return None

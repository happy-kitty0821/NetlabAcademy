"""
simulator_core.l3.dhcp
~~~~~~~~~~~~~~~~~~~~~~
The IOS DHCP server: address pools, excluded addresses, bindings and
conflicts, and how it answers DISCOVER / REQUEST / RELEASE.

The router glue (which interface a message arrived on, relaying with
``ip helper-address``, sending the reply) lives in devices/router.py;
this module only decides what to answer.

Simplifications:

- Address conflict detection stands in for IOS's ping check: an address
  already configured on any device in the lab is recorded as a conflict
  ("Ping") and skipped.
- Leases expire on lab time; clients do not renew on their own.

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from ipaddress import IPv4Address, IPv4Network
from typing import Optional

from simulator_core.frames import DHCPMessage

#: IOS default lease: one day.
DEFAULT_LEASE = 86400

_ZERO = IPv4Address("0.0.0.0")

#: The IOS clock starts at midnight on 1 March 1993.
LAB_EPOCH = datetime(1993, 3, 1)


def lab_clock(seconds: Optional[float]) -> str:
    """Lab time as an IOS date, e.g. ``Mar 02 1993 12:00 AM``."""
    if seconds is None:
        return "Infinite"
    return (LAB_EPOCH + timedelta(seconds=int(seconds))).strftime("%b %d %Y %I:%M %p")


def client_id(mac: str) -> str:
    """IOS client identifier of an Ethernet client: ``0100.5079.6668.00``."""
    digits = "01" + mac.replace(":", "").lower()
    return ".".join(digits[i:i + 4] for i in range(0, len(digits), 4))


def addresses_in_use(sim, client_mac) -> frozenset:
    """
    Addresses configured anywhere in the lab, apart from the client's own:
    what a server's ping check before an offer would find in use.
    """
    used = set()
    for device in sim.topology.devices.values():
        for iface in device.interfaces.values():
            if iface.ip_config is not None and iface.mac != client_mac:
                used.add(iface.ip_config.address)
    return frozenset(used)


@dataclass
class DHCPPool:
    """``ip dhcp pool <name>`` and its settings."""

    name: str
    network: Optional[IPv4Network] = None
    default_routers: list[IPv4Address] = field(default_factory=list)
    dns_servers: list[IPv4Address] = field(default_factory=list)
    domain_name: str = ""
    #: "option 150 ip <address> ...": TFTP servers, where IP phones find
    #: their call server (Cisco CME).
    tftp_servers: list[IPv4Address] = field(default_factory=list)
    #: Lease in seconds; None = infinite.
    lease: Optional[int] = DEFAULT_LEASE
    #: The ``lease`` command as typed (days, hours, minutes) or None for
    #: the default; "infinite" for an infinite lease.
    lease_config: object = None


@dataclass
class DHCPBinding:
    ip: IPv4Address
    mac: str
    pool: str
    expires: Optional[float]      # lab time; None = infinite


@dataclass
class DHCPConflict:
    ip: IPv4Address
    method: str                   # "Ping"
    detected: float               # lab time


#: Message counters for "show ip dhcp server statistics".
_RECEIVED = ("DHCPDISCOVER", "DHCPREQUEST", "DHCPDECLINE", "DHCPRELEASE", "DHCPINFORM")
_SENT = ("DHCPOFFER", "DHCPACK", "DHCPNAK")


class DHCPServer:
    """The DHCP server of one router."""

    def __init__(self) -> None:
        #: "service dhcp" (on by default).  Off stops both the server and
        #: the relay agent.
        self.enabled: bool = True
        #: "ip dhcp relay information trust-all": accept option 82 with a
        #: zero giaddr on every interface.
        self.relay_trust_all: bool = False
        self.pools: dict[str, DHCPPool] = {}
        #: "ip dhcp excluded-address <low> [<high>]", in configuration order.
        self.excluded: list[tuple[IPv4Address, IPv4Address]] = []
        self.bindings: dict[IPv4Address, DHCPBinding] = {}
        self.conflicts: dict[IPv4Address, DHCPConflict] = {}
        # Addresses offered but not yet requested: mac -> address.
        self._offers: dict[str, IPv4Address] = {}
        self.received: dict[str, int] = {k: 0 for k in _RECEIVED}
        self.sent: dict[str, int] = {k: 0 for k in _SENT}

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    def pool(self, name: str) -> DHCPPool:
        """The pool called *name*, created if new."""
        return self.pools.setdefault(name, DHCPPool(name=name))

    def remove_pool(self, name: str) -> bool:
        pool = self.pools.pop(name, None)
        if pool is None:
            return False
        for ip in [ip for ip, b in self.bindings.items() if b.pool == name]:
            del self.bindings[ip]
        return True

    def exclude(self, low: IPv4Address, high: IPv4Address) -> None:
        if (low, high) not in self.excluded:
            self.excluded.append((low, high))

    def unexclude(self, low: IPv4Address, high: IPv4Address) -> bool:
        if (low, high) in self.excluded:
            self.excluded.remove((low, high))
            return True
        return False

    def is_excluded(self, ip: IPv4Address) -> bool:
        return any(lo <= ip <= hi for lo, hi in self.excluded)

    # ------------------------------------------------------------------
    # Lookups
    # ------------------------------------------------------------------

    def pool_for(self, address: IPv4Address) -> Optional[DHCPPool]:
        """The pool serving the subnet of *address* (most specific first)."""
        matches = [p for p in self.pools.values()
                   if p.network is not None and address in p.network]
        return max(matches, key=lambda p: p.network.prefixlen, default=None)

    def expire(self, now: float) -> None:
        """Drop bindings whose lease has run out."""
        for ip in [ip for ip, b in self.bindings.items()
                   if b.expires is not None and b.expires <= now]:
            del self.bindings[ip]

    def leased_in(self, pool: DHCPPool) -> int:
        return sum(1 for b in self.bindings.values() if b.pool == pool.name)

    def _free(self, ip: IPv4Address, pool: DHCPPool, mac: str) -> bool:
        """May *ip* be given to *mac*?"""
        if pool.network is None or ip not in pool.network:
            return False
        if (pool.network.prefixlen < 31         # both addresses of a /31 are hosts
                and ip in (pool.network.network_address, pool.network.broadcast_address)):
            return False
        if self.is_excluded(ip) or ip in self.conflicts:
            return False
        bound = self.bindings.get(ip)
        if bound is not None and bound.mac != mac:
            return False
        return not any(o == ip and m != mac for m, o in self._offers.items())

    def next_free(self, pool: DHCPPool, mac: str = "",
                  in_use: frozenset = frozenset(), now: float = 0.0,
                  record: bool = False) -> Optional[IPv4Address]:
        """
        The lowest address of *pool* that can be handed out.  An address
        already configured in the lab (*in_use*) is a conflict: with
        *record* it is logged as one, as the IOS ping check would.
        """
        if pool.network is None:
            return None
        for ip in pool.network.hosts():
            if not self._free(ip, pool, mac):
                continue
            if ip in in_use:
                if record:
                    self.conflicts[ip] = DHCPConflict(ip=ip, method="Ping", detected=now)
                continue
            return ip
        return None

    # ------------------------------------------------------------------
    # Message handling
    # ------------------------------------------------------------------

    def handle(self, msg: DHCPMessage, segment: IPv4Address, server_id: IPv4Address,
               own_ips: set[IPv4Address], in_use: frozenset, now: float) -> Optional[DHCPMessage]:
        """
        Answer a client message.  *segment* is an address on the client's
        subnet (the receiving interface, or the relay's giaddr) and picks
        the pool; *server_id* is the address the server answers from.
        Returns the reply, or None when the server stays silent.
        """
        if msg.name in self.received:
            self.received[msg.name] += 1
        self.expire(now)
        mac = msg.client_mac.value
        if msg.msg_type == DHCPMessage.RELEASE:
            bound = self.bindings.get(msg.ciaddr)
            if bound is not None and bound.mac == mac:
                del self.bindings[msg.ciaddr]
            return None
        if msg.msg_type == DHCPMessage.DECLINE:
            ip = msg.requested_ip
            if ip is not None:
                self.bindings.pop(ip, None)
                self._offers.pop(mac, None)
                self.conflicts[ip] = DHCPConflict(ip=ip, method="Gratuitous ARP", detected=now)
            return None

        pool = self.pool_for(segment)
        if pool is None:
            return None                     # no pool for this subnet: silent

        if msg.msg_type == DHCPMessage.DISCOVER:
            ip = self._choose(pool, msg, in_use, now)
            if ip is None:
                return None                 # pool exhausted
            self._offers[mac] = ip
            return self._reply(DHCPMessage.OFFER, msg, ip, pool, server_id)

        if msg.msg_type == DHCPMessage.REQUEST:
            if msg.server_id is not None and msg.server_id not in own_ips:
                # The client took another server's offer.
                self._offers.pop(mac, None)
                return None
            ip = msg.requested_ip or (msg.ciaddr if msg.ciaddr != _ZERO else None)
            if ip is None or not self._free(ip, pool, mac):
                self._offers.pop(mac, None)
                return self._reply(DHCPMessage.NAK, msg, _ZERO, None, server_id)
            self._offers.pop(mac, None)
            # One binding per client in a pool: a client that moves to a
            # new address gives up the old one.
            for old in [a for a, b in self.bindings.items()
                        if b.mac == mac and b.pool == pool.name and a != ip]:
                del self.bindings[old]
            expires = None if pool.lease is None else now + pool.lease
            self.bindings[ip] = DHCPBinding(ip=ip, mac=mac, pool=pool.name, expires=expires)
            return self._reply(DHCPMessage.ACK, msg, ip, pool, server_id)
        return None

    def _choose(self, pool: DHCPPool, msg: DHCPMessage, in_use: frozenset,
                now: float) -> Optional[IPv4Address]:
        mac = msg.client_mac.value
        # A client keeps its binding, then gets the address it asks for.
        for ip, b in self.bindings.items():
            if b.mac == mac and b.pool == pool.name:
                return ip
        offered = self._offers.get(mac)
        for ip in (offered, msg.requested_ip):
            if ip is not None and self._free(ip, pool, mac) and ip not in in_use:
                return ip
        return self.next_free(pool, mac, in_use, now, record=True)

    def _reply(self, msg_type: int, request: DHCPMessage, yiaddr: IPv4Address,
               pool: Optional[DHCPPool], server_id: IPv4Address) -> DHCPMessage:
        name = DHCPMessage.NAMES[msg_type]
        self.sent[name] = self.sent.get(name, 0) + 1
        if pool is None:
            return DHCPMessage(msg_type=msg_type, xid=request.xid, client_mac=request.client_mac,
                               giaddr=request.giaddr, server_id=server_id,
                               relay_info=request.relay_info)
        return DHCPMessage(
            msg_type=msg_type, xid=request.xid, client_mac=request.client_mac,
            yiaddr=yiaddr, giaddr=request.giaddr, server_id=server_id,
            subnet_mask=pool.network.netmask if pool.network else None,
            routers=tuple(pool.default_routers), dns_servers=tuple(pool.dns_servers),
            domain_name=pool.domain_name, lease_time=pool.lease,
            relay_info=request.relay_info, tftp_servers=tuple(pool.tftp_servers),
        )

    # ------------------------------------------------------------------
    # clear ip dhcp ...
    # ------------------------------------------------------------------

    def clear_bindings(self, ip: Optional[IPv4Address] = None) -> None:
        if ip is None:
            self.bindings.clear()
            self._offers.clear()
        else:
            self.bindings.pop(ip, None)

    def clear_conflicts(self, ip: Optional[IPv4Address] = None) -> None:
        if ip is None:
            self.conflicts.clear()
        else:
            self.conflicts.pop(ip, None)


__all__ = [
    "DEFAULT_LEASE", "DHCPBinding", "DHCPConflict", "DHCPPool", "DHCPServer", "LAB_EPOCH",
    "client_id", "lab_clock",
]

"""
simulator_core.l3.ipv6
~~~~~~~~~~~~~~~~~~~~~~
IPv6 on routers and PCs, beside IPv4 (which it does not touch):

- addresses: "ipv6 address 2001:DB8::1/64", "... /64 eui-64" (modified
  EUI-64 from the MAC), "ipv6 address FE80::1 link-local", "ipv6 enable"
  (link-local only) and SLAAC ("ipv6 address autoconfig" on a router, a
  PC's automatic setting): every IPv6 interface has a link-local address,
  FE80::<EUI-64> unless one is configured;
- neighbour discovery (RFC 4861): NS / NA resolve link-layer addresses
  into the neighbour cache (INCMP, REACH, STALE, DELAY, PROBE, aged on lab
  time); duplicate address detection, simplified: a new address is
  announced with an NS from ::, and an NA for it marks it [DUP] with
  %IPV6_ND-4-DUPLICATE;
- router advertisements: a router with "ipv6 unicast-routing" sends one on
  each IPv6 interface when it comes up, every 200 s and in answer to a
  router solicitation ("ipv6 nd ra suppress [all]" stops them); its /64
  prefixes are what hosts build SLAAC addresses from, and the router's
  link-local address becomes their default gateway;
- routing (routers and multilayer switches with "ipv6 unicast-routing"):
  connected and local routes, static routes ("ipv6 route", recursive or
  through an exit interface, with administrative distance for floating
  routes), OSPFv3 routes (l3/ospfv3.py, distance 110), hop limit, and
  ICMPv6 time exceeded / destination unreachable;
- echo (ping) and traceroute probes (l3/traceroute6.py).

A multilayer switch runs IPv6 on its SVIs and routed ports: the switch
lists them (``ipv6_interfaces``) and sends through the VLAN.

Packets are real frames (ethertype 0x86DD, multicast to 33:33:xx:xx:xx:xx)
so they show in the packet trace.  Deterministic: no randomness.

No host I/O, no socket imports.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from ipaddress import IPv6Address, IPv6Network
from typing import TYPE_CHECKING, Optional

from simulator_core.addresses import MACAddress
from simulator_core.events import FrameTransmit
from simulator_core.frames import (EthernetFrame, ICMPv6Message, IPv6Packet, OSPFv3Hello, RAPrefix,
                                   UDPProbe)
from simulator_core.l3 import traceroute6
from simulator_core.l3.traceroute import BASE_PORT, SOURCE_PORT, TRACERT_IDENTIFIER, ProbeTracker
from simulator_core.types import InterfaceState

if TYPE_CHECKING:
    from simulator_core.devices.host import PingResult
    from simulator_core.simulation import Simulation
    from simulator_core.topology import Device, Interface


UNSPECIFIED = IPv6Address("::")
ALL_NODES = IPv6Address("FF02::1")
ALL_ROUTERS = IPv6Address("FF02::2")
ALL_SPF_ROUTERS = IPv6Address("FF02::5")      # OSPFv3
NULL0 = "Null0"                               # discard routes (static, OSPFv3 summaries)
ALL_DR_ROUTERS = IPv6Address("FF02::6")
LINK_LOCAL_NET = IPv6Network("FE80::/10")
MULTICAST_NET = IPv6Network("FF00::/8")

#: Lab-time constants (seconds), IOS defaults.
REACHABLE_TIME = 30.0
DELAY_TIME = 5.0
PROBE_TIME = 3.0
RA_INTERVAL = 200.0
#: The first RAs after an interface starts advertising: three, 16 s apart
#: (RFC 4861 MAX_INITIAL_RTR_ADVERT_INTERVAL), so hosts behind a switch
#: port still in spanning-tree listening / learning hear one.
INITIAL_RA_INTERVAL = 16.0
INITIAL_RAS = 3
RA_LIFETIME = 1800
DAD_TIME = 1.0
HOP_LIMIT = 64

#: ICMPv6 identifier of echoes a router or PC sends.
ECHO_IDENTIFIER = 0x0601
#: Ticks between successive echoes of one ping (as for IPv4).
ECHO_SPACING = 6

#: Static routes: administrative distance 1 unless given (1-254).
STATIC_DISTANCE = 1
#: How deep a recursive static route may resolve (a loop stops here).
MAX_RECURSION = 8

DROP_NO_ROUTE = "no route to the destination (no matching IPv6 route, prefix or gateway)"
DROP_NO_NA = ("no neighbor advertisement from the next hop - check its address, "
              "cabling and that IPv6 is enabled on its interface")


# ---------------------------------------------------------------------------
# Addresses
# ---------------------------------------------------------------------------

def fmt(addr) -> str:
    """An address as IOS prints it: compressed, upper case."""
    return str(addr).upper()


def eui64_id(mac: MACAddress) -> int:
    """Modified EUI-64 interface ID: FFFE in the middle, the U/L bit flipped."""
    octets = [int(x, 16) for x in mac.value.split(":")]
    octets[0] ^= 0x02
    eui = octets[:3] + [0xFF, 0xFE] + octets[3:]
    return int.from_bytes(bytes(eui), "big")


def eui64_address(prefix: IPv6Network, mac: MACAddress) -> IPv6Address:
    return IPv6Address(int(prefix.network_address) | eui64_id(mac))


def solicited_node(addr: IPv6Address) -> IPv6Address:
    return IPv6Address(int(IPv6Address("FF02::1:FF00:0")) | (int(addr) & 0xFFFFFF))


def multicast_mac(addr: IPv6Address) -> MACAddress:
    low = int(addr).to_bytes(16, "big")[-4:]
    return MACAddress("33:33:" + ":".join(f"{b:02x}" for b in low))


def is_multicast_mac(mac: MACAddress) -> bool:
    return mac.value.startswith("33:33:")


def is_link_local(addr: IPv6Address) -> bool:
    return addr in LINK_LOCAL_NET


def parse_address(text: str) -> Optional[IPv6Address]:
    try:
        return IPv6Address(text.strip())
    except ValueError:
        return None


def parse_prefixed(text: str) -> Optional[tuple[IPv6Address, int]]:
    """``2001:DB8::1/64`` -> (address, 64); None if it isn't one."""
    addr, sep, plen = text.strip().partition("/")
    a = parse_address(addr)
    if a is None or not sep or not plen.isdigit() or not 0 <= int(plen) <= 128:
        return None
    return a, int(plen)


def is_active(iface: "Interface") -> bool:
    """IPv6 runs on the interface (it has, or will build, an address)."""
    return bool(iface.ipv6_addresses or iface.ipv6_enable or iface.ipv6_autoconfig
                or iface.ipv6_link_local or iface.ipv6_slaac)


def link_local(iface: "Interface") -> Optional[IPv6Address]:
    if not is_active(iface):
        return None
    if iface.ipv6_link_local:
        return IPv6Address(iface.ipv6_link_local)
    return IPv6Address(int(IPv6Address("FE80::")) | eui64_id(iface.mac))


@dataclass(frozen=True)
class Assigned:
    """A global (or unique local) unicast address on an interface."""

    address: IPv6Address
    prefix_len: int
    kind: str = ""      # "" manual, "EUI", "EUI/CAL/PRE" (SLAAC)

    @property
    def network(self) -> IPv6Network:
        return IPv6Network(f"{self.address}/{self.prefix_len}", strict=False)


def global_addresses(iface: "Interface") -> list[Assigned]:
    out: list[Assigned] = []
    for text, plen, eui in iface.ipv6_addresses:
        if eui:
            net = IPv6Network(f"{text}/{plen}", strict=False)
            out.append(Assigned(eui64_address(net, iface.mac), plen, "EUI"))
        else:
            out.append(Assigned(IPv6Address(text), plen))
    for text, plen in iface.ipv6_slaac:
        out.append(Assigned(IPv6Address(text), plen, "EUI/CAL/PRE"))
    return out


def own_addresses(iface: "Interface") -> list[IPv6Address]:
    ll = link_local(iface)
    return ([ll] if ll is not None else []) + [a.address for a in global_addresses(iface)]


def usable(iface: "Interface") -> bool:
    return iface.admin_state == InterfaceState.UP and iface.oper_state == InterfaceState.UP


# ---------------------------------------------------------------------------
# Routing table
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Route6:
    network: IPv6Network
    code: str                         # "C", "L", "S", "O", "OI", "OE1", "OE2"
    interface: str                    # "Null0" for FF00::/8; "" recursive static
    next_hop: Optional[IPv6Address] = None
    distance: int = 0
    metric: int = 0
    process: int = 0                  # OSPFv3 process ID (OSPF routes)


@dataclass(frozen=True)
class StaticRoute6:
    """An "ipv6 route" line: kept as configured, installed when it resolves."""

    prefix: IPv6Network
    interface: Optional[str] = None
    next_hop: Optional[IPv6Address] = None
    distance: int = STATIC_DISTANCE

    def same_path(self, other: "StaticRoute6") -> bool:
        return (self.prefix, self.interface, self.next_hop) == (
            other.prefix, other.interface, other.next_hop)


class IPv6RoutingTable:
    def __init__(self) -> None:
        self._routes: list[Route6] = []

    @property
    def routes(self) -> list[Route6]:
        return sorted(self._routes, key=lambda r: (int(r.network.network_address),
                                                   r.network.prefixlen, r.code))

    def lookup(self, dst: IPv6Address, skip: Optional[IPv6Network] = None) -> Optional[Route6]:
        """Longest match for *dst* (lowest distance among equals), not via *skip*."""
        best: Optional[Route6] = None
        for r in self._routes:
            if (r.interface == "Null0" and r.code == "L") or dst not in r.network \
                    or r.network == skip:
                continue
            if (best is None or r.network.prefixlen > best.network.prefixlen
                    or (r.network.prefixlen == best.network.prefixlen
                        and r.distance < best.distance)):
                best = r
        return best


# ---------------------------------------------------------------------------
# The stack
# ---------------------------------------------------------------------------

@dataclass
class Neighbor:
    mac: MACAddress
    state: str            # "INCMP", "REACH", "STALE", "DELAY", "PROBE"
    since: float          # lab time the state began
    is_router: bool = False


@dataclass
class _Echo:
    sent: int
    result: "PingResult"


class IPv6Stack:
    """
    IPv6 of one router or PC.  Frames go out through the owner's
    ``ipv6_transmit(FrameTransmit)``, the way the device sends (a router
    maps a subinterface to its tagged parent).  A method, not a stored
    function, so a copied lab (copy.deepcopy) sends into the copy.
    """

    def __init__(self, owner, device: "Device", sim: "Simulation", *, router: bool) -> None:
        self.owner = owner
        self._device = device
        self._sim = sim
        self.is_router = router
        #: "ipv6 unicast-routing" (routers)
        self.unicast_routing = False
        self.routes = IPv6RoutingTable()
        #: "ipv6 route" lines, in the order configured
        self.static_routes: list[StaticRoute6] = []
        #: routes OSPFv3 computed (l3/ospfv3.py); installed when no lower distance has the prefix
        self.ospf_routes: list[Route6] = []
        #: traceroute probes this device sent and the answers
        self.trace = ProbeTracker()
        #: (interface, address) -> Neighbor
        self.neighbors: dict[tuple[str, IPv6Address], Neighbor] = {}
        #: packets waiting for neighbour discovery: (interface, next hop) -> [packets]
        self._waiting: dict[tuple[str, IPv6Address], list[IPv6Packet]] = {}
        self._asked: dict[tuple[str, IPv6Address], float] = {}
        self._echoes: dict[tuple[int, int], _Echo] = {}
        #: addresses being checked for duplicates: (interface, address) -> start
        self._tentative: dict[tuple[str, IPv6Address], float] = {}
        self.duplicates: set[tuple[str, IPv6Address]] = set()
        self._known: set[tuple[str, IPv6Address]] = set()
        #: interface -> lab time of its next periodic RA
        self._ra_due: dict[str, float] = {}
        #: interface -> initial RAs still to send (INITIAL_RAS)
        self._ra_burst: dict[str, int] = {}
        #: interfaces that solicited routers since they came up
        self._solicited: set[str] = set()
        #: default router learned from RAs, per interface (PCs, autoconfig)
        self.ra_router: dict[str, IPv6Address] = {}
        self.ra_sent = 0
        self.ra_received = 0

    # ── state that a reload clears ──────────────────────────────────────────

    def clear_runtime(self) -> None:
        self.neighbors.clear()
        self._waiting.clear()
        self._asked.clear()
        self._echoes.clear()
        self._tentative.clear()
        self.duplicates.clear()
        self._known.clear()
        self._ra_due.clear()
        self._ra_burst.clear()
        self._solicited.clear()
        self.ra_router.clear()
        self.trace.clear()
        for iface in self._device.interfaces.values():
            iface.ipv6_slaac = []

    def clear_neighbors(self, iface_name: Optional[str] = None) -> None:
        for key in [k for k in self.neighbors if iface_name is None or k[0] == iface_name]:
            del self.neighbors[key]

    # ── helpers ─────────────────────────────────────────────────────────────

    def _ifaces(self):
        """A router's interfaces; a switch's SVIs and routed ports; a PC's one port."""
        listed = getattr(self.owner, "ipv6_interfaces", None)
        if listed is not None:
            yield from listed()
            return
        for name, iface in self._device.interfaces.items():
            if self.is_router:
                yield name, iface
            elif not (iface.is_loopback or iface.is_svi or iface.is_subinterface):
                yield name, iface
                return

    def gateway(self, iface: "Interface") -> Optional[IPv6Address]:
        """A PC's default gateway: static, or the router its RAs came from."""
        if iface.ipv6_gateway:
            return parse_address(iface.ipv6_gateway)
        return self.ra_router.get(iface.name)

    def _now(self) -> float:
        return self._sim.lab_time

    def _source_for(self, iface: "Interface", dst: IPv6Address) -> Optional[IPv6Address]:
        """Source address towards *dst*: a global one on its prefix, else link-local."""
        if not is_link_local(dst) and dst not in MULTICAST_NET:
            globals_ = global_addresses(iface)
            for a in globals_:
                if dst in a.network:
                    return a.address
            if globals_:
                return globals_[0].address
        return link_local(iface)

    def _transmit(self, iface_name: str, dst_mac: MACAddress, pkt: IPv6Packet,
                  t: Optional[int] = None, src_mac: Optional[MACAddress] = None) -> None:
        iface = self._device.interfaces.get(iface_name)
        if iface is None:
            return
        frame = EthernetFrame(src_mac=src_mac or iface.mac, dst_mac=dst_mac,
                              ethertype=EthernetFrame.ETHERTYPE_IPV6, payload=pkt,
                              frame_id=str(uuid.uuid4()))
        self.owner.ipv6_transmit(FrameTransmit(time=t if t is not None else self._sim.clock + 1,
                                 seq=self._sim.next_seq(), device_id=self._device.id,
                                 interface_name=iface_name, frame=frame))

    def _icmp(self, src, dst, msg: ICMPv6Message, hop_limit: int = 255) -> IPv6Packet:
        return IPv6Packet(src=src, dst=dst, next_header=IPv6Packet.NEXT_HEADER_ICMPV6,
                          hop_limit=hop_limit, payload=msg)

    # ── configuration changes ───────────────────────────────────────────────

    def refresh(self) -> None:
        """
        After a configuration or link change: rebuild connected routes,
        start duplicate address detection for new addresses, send a router
        advertisement on interfaces that just started advertising, and let
        PCs (and "ipv6 address autoconfig") solicit routers.
        """
        now = self._now()
        # Duplicate address detection ends once its NS has had a run of the
        # simulation to be answered (or when DAD_TIME of lab time passes).
        self._tentative.clear()
        known: set[tuple[str, IPv6Address]] = set()
        routes: list[Route6] = []
        for name, iface in self._ifaces():
            up = usable(iface) and is_active(iface)
            if not up:
                self._ra_due.pop(name, None)
                self._solicited.discard(name)
                self.clear_neighbors(name)
                continue
            for addr in own_addresses(iface):
                known.add((name, addr))
                if (name, addr) not in self._known and not iface.is_loopback:
                    self._start_dad(name, iface, addr)
            if self.is_router:
                for a in global_addresses(iface):
                    if a.prefix_len < 128:
                        routes.append(Route6(a.network, "C", name))
                    routes.append(Route6(IPv6Network(f"{a.address}/128"), "L", name))
            if (self.is_router and self.unicast_routing and not iface.is_loopback
                    and not iface.ipv6_ra_suppress and name not in self._ra_due):
                self.send_ra(name)
                self._ra_due[name] = now + INITIAL_RA_INTERVAL
                self._ra_burst[name] = INITIAL_RAS - 1
            if (iface.ipv6_autoconfig and name not in self._solicited
                    and not iface.is_loopback):
                self._solicited.add(name)
                self._send_rs(name, iface)
        for key in self._known - known:
            self._tentative.pop(key, None)
            self.duplicates.discard(key)
        self._known = known
        if self.is_router:
            if any(is_active(i) for _, i in self._ifaces()):
                routes.append(Route6(MULTICAST_NET, "L", "Null0"))
            self.routes._routes = routes + self._resolved_statics(routes)
        if not self.unicast_routing:
            self._ra_due.clear()
        for name in [n for n in self._ra_burst if n not in self._ra_due]:
            del self._ra_burst[name]

    def rebuild_routes(self) -> None:
        """Re-select static and OSPF routes after OSPFv3 changed its routes."""
        if not self.is_router:
            return
        connected = [r for r in self.routes._routes if r.code in ("C", "L")]
        self.routes._routes = connected + self._resolved_statics(connected)

    def _resolved_statics(self, connected: list[Route6]) -> list[Route6]:
        """
        The static routes that can be used now: through an exit interface
        that is up with IPv6, or to a next hop another route reaches
        (recursively), and the OSPF routes.  For each prefix only the
        lowest administrative distance is installed, so a floating static
        waits behind a better route, and a connected network is never
        overridden.
        """
        ospf = [r for r in self.ospf_routes if self.unicast_routing]
        table = IPv6RoutingTable()
        table._routes = list(connected) + ospf
        found: list[Route6] = []
        pending = []
        for s in self.static_routes:
            if s.interface == NULL0:
                found.append(Route6(s.prefix, "S", NULL0, None, s.distance))
            elif s.interface:
                iface = self._device.interfaces.get(s.interface)
                if iface is not None and usable(iface) and is_active(iface):
                    found.append(Route6(s.prefix, "S", s.interface, s.next_hop, s.distance))
            elif s.next_hop is not None:
                pending.append(s)
        table._routes += found
        progress = True
        while pending and progress:
            progress = False
            for s in list(pending):
                if table.lookup(s.next_hop, skip=s.prefix) is not None:
                    route = Route6(s.prefix, "S", "", s.next_hop, s.distance)
                    found.append(route)
                    table._routes.append(route)
                    pending.remove(s)
                    progress = True
        best: dict[IPv6Network, int] = {}
        for r in connected + found + ospf:
            best[r.network] = min(best.get(r.network, 255), r.distance)
        return [r for r in found + ospf if r.distance == best[r.network]]

    def resolve(self, route: Route6, depth: int = 0) -> Optional[tuple[str, Optional[IPv6Address]]]:
        """(egress interface, next hop or None for on-link) of an installed route."""
        if route.interface:
            return route.interface, route.next_hop
        if depth >= MAX_RECURSION or route.next_hop is None:
            return None
        via = self.routes.lookup(route.next_hop, skip=route.network)
        if via is None:
            return None
        hop = self.resolve(via, depth + 1)
        if hop is None:
            return None
        return hop[0], hop[1] or route.next_hop

    def _start_dad(self, name: str, iface: "Interface", addr: IPv6Address) -> None:
        self._tentative[(name, addr)] = self._now()
        ns = ICMPv6Message(type=ICMPv6Message.NEIGHBOR_SOLICITATION, target=addr)
        dst = solicited_node(addr)
        self._transmit(name, multicast_mac(dst), self._icmp(UNSPECIFIED, dst, ns))

    # ── lab time ────────────────────────────────────────────────────────────

    def tick(self) -> None:
        """Timers due by now: DAD, neighbour states, periodic RAs."""
        now = self._now()
        for key, start in list(self._tentative.items()):
            if now - start >= DAD_TIME:
                del self._tentative[key]
        for key, nbr in list(self.neighbors.items()):
            age = now - nbr.since
            if nbr.state == "REACH" and age >= REACHABLE_TIME:
                nbr.state, nbr.since = "STALE", now
            elif nbr.state == "DELAY" and age >= DELAY_TIME:
                nbr.state, nbr.since = "PROBE", now
                self._send_ns(key[0], key[1], unicast=nbr.mac)
            elif nbr.state in ("PROBE", "INCMP") and age >= PROBE_TIME:
                del self.neighbors[key]
        for key, asked in list(self._asked.items()):
            if now - asked >= PROBE_TIME:
                del self._asked[key]
                self._waiting.pop(key, None)
        if self.is_router and self.unicast_routing:
            for name, due in list(self._ra_due.items()):
                iface = self._device.interfaces.get(name)
                if iface is None or iface.ipv6_ra_suppress:
                    continue
                if now >= due:
                    self.send_ra(name)
                    left = self._ra_burst.pop(name, 0) - 1
                    if left > 0:
                        self._ra_burst[name] = left
                    self._ra_due[name] = now + (INITIAL_RA_INTERVAL if left > 0 else RA_INTERVAL)

    # ── sending ─────────────────────────────────────────────────────────────

    def send_ra(self, name: str) -> None:
        iface = self._device.interfaces.get(name)
        ll = link_local(iface) if iface is not None else None
        if iface is None or ll is None or not usable(iface):
            return
        mac = iface.mac
        virtual = _fhrp_ra_source(self.owner, name)
        if virtual is False:
            return                  # another router is active for the IPv6 group: its RAs stand
        if virtual is not None:
            ll, mac = virtual       # the active HSRP / VRRP router: from the virtual addresses
        prefixes = tuple(RAPrefix(network=a.network) for a in global_addresses(iface)
                         if a.prefix_len == 64 and "CAL" not in a.kind)
        ra = ICMPv6Message(type=ICMPv6Message.ROUTER_ADVERTISEMENT, lladdr=mac,
                           router_lifetime=RA_LIFETIME, prefixes=prefixes)
        self.ra_sent += 1
        self._transmit(name, multicast_mac(ALL_NODES), self._icmp(ll, ALL_NODES, ra), src_mac=mac)

    def _send_rs(self, name: str, iface: "Interface") -> None:
        ll = link_local(iface)
        rs = ICMPv6Message(type=ICMPv6Message.ROUTER_SOLICITATION, lladdr=iface.mac)
        self._transmit(name, multicast_mac(ALL_ROUTERS), self._icmp(ll, ALL_ROUTERS, rs))

    def _send_ns(self, name: str, target: IPv6Address,
                 unicast: Optional[MACAddress] = None) -> None:
        iface = self._device.interfaces.get(name)
        if iface is None:
            return
        src = self._source_for(iface, target)
        if src is None:
            return
        ns = ICMPv6Message(type=ICMPv6Message.NEIGHBOR_SOLICITATION, target=target,
                           lladdr=iface.mac)
        dst = target if unicast is not None else solicited_node(target)
        self._transmit(name, unicast or multicast_mac(dst), self._icmp(src, dst, ns))

    def _deliver(self, name: str, next_hop: IPv6Address, pkt: IPv6Packet,
                 t: Optional[int] = None) -> None:
        """Send *pkt* to *next_hop* on *name*, resolving it first if needed."""
        nbr = self.neighbors.get((name, next_hop))
        if nbr is not None and nbr.state != "INCMP":
            if nbr.state == "STALE":
                nbr.state, nbr.since = "DELAY", self._now()
            self._transmit(name, nbr.mac, pkt, t)
            return
        key = (name, next_hop)
        self._waiting.setdefault(key, []).append(pkt)
        if key not in self._asked:
            self._asked[key] = self._now()
            self._send_ns(name, next_hop)

    def route(self, dst: IPv6Address, iface_hint: Optional[str] = None
              ) -> Optional[tuple[str, IPv6Address]]:
        """(egress interface, next hop) towards *dst*, or None."""
        if dst in MULTICAST_NET or is_link_local(dst):
            if iface_hint is None:
                return None
            return iface_hint, dst
        if self.is_router:
            r = self.routes.lookup(dst)
            hop = self.resolve(r) if r is not None else None
            if hop is None or hop[0] == NULL0:
                return None             # no route, or a discard route (Null0)
            return hop[0], (hop[1] or dst)
        for name, iface in self._ifaces():
            if not usable(iface) or not is_active(iface):
                return None
            if any(dst in a.network for a in global_addresses(iface)):
                return name, dst
            gw = self.gateway(iface)
            return (name, gw) if gw is not None else None
        return None

    def send(self, pkt: IPv6Packet, iface_hint: Optional[str] = None,
             t: Optional[int] = None) -> bool:
        """Send a packet this device originates; False if there is no route."""
        if pkt.dst in MULTICAST_NET:
            if iface_hint is None:
                return False
            self._transmit(iface_hint, multicast_mac(pkt.dst), pkt, t)
            return True
        hop = self.route(pkt.dst, iface_hint)
        if hop is None:
            return False
        self._deliver(hop[0], hop[1], pkt, t)
        return True

    # ── receiving ───────────────────────────────────────────────────────────

    def receive(self, name: str, frame: EthernetFrame, time: int) -> None:
        pkt = frame.payload
        iface = self._device.interfaces.get(name)
        if not isinstance(pkt, IPv6Packet) or iface is None or not is_active(iface):
            return
        virtual = _fhrp_virtual(self.owner, name)
        to_me = frame.dst_mac == iface.mac or frame.dst_mac in virtual.values()
        if not is_multicast_mac(frame.dst_mac) and not to_me:
            return                      # flooded unicast for someone else
        mine = own_addresses(iface) + list(virtual)
        groups = {ALL_NODES} | {solicited_node(a) for a in mine}
        if self.is_router and self.unicast_routing:
            groups |= {ALL_ROUTERS, ALL_SPF_ROUTERS, ALL_DR_ROUTERS}
        if self.is_router and "fhrp" in self.owner.__dict__:
            groups |= {FHRP_HSRP_GROUP, FHRP_VRRP_GROUP}
        if pkt.dst in mine or pkt.dst in groups:
            self._local(name, iface, frame, pkt, time)
            return
        if pkt.dst in MULTICAST_NET:
            return
        if any(pkt.dst in own_addresses(other) for _, other in self._ifaces()):
            # Another of this device's addresses.
            self._local(name, iface, frame, pkt, time)
            return
        # Addressed to another station: route it (a router only).
        if self.is_router and self.unicast_routing and to_me:
            self._forward(pkt, name)

    def _local(self, name: str, iface: "Interface", frame: EthernetFrame,
               pkt: IPv6Packet, time: int) -> None:
        """A packet for this device."""
        if pkt.icmp is not None:
            self._icmp_in(name, iface, frame, pkt, pkt.icmp, time)
        elif pkt.ospfv3 is not None:
            from simulator_core.l3 import ospfv3
            if is_link_local(pkt.src):
                ospfv3.receive(self._sim, self.owner, name, pkt.src, pkt.ospfv3)
            elif pkt.dst not in MULTICAST_NET:
                # A unicast hello from a global address: a virtual-link neighbour.
                ospfv3.receive_virtual(self._sim, self.owner, pkt.src, pkt.ospfv3)
        elif pkt.fhrp is not None:
            if is_link_local(pkt.src):
                from simulator_core.l3 import fhrp
                fhrp.receive(self._sim, self.owner, name, pkt.src, pkt.fhrp, frame.src_mac)
        elif pkt.udp_probe is not None and pkt.dst not in MULTICAST_NET:
            # A traceroute probe: no service on that port, so the trace has
            # arrived (the answer comes from the address probed).
            self._send_error(pkt, ICMPv6Message.DEST_UNREACHABLE,
                             traceroute6.PORT_UNREACHABLE, name, src=pkt.dst)
        elif pkt.dns is not None and pkt.dst not in MULTICAST_NET:
            from simulator_core.l3 import dns_client
            dns_client.receive_ipv6(self.owner, pkt, name)
        elif pkt.tcp is not None and pkt.dst not in MULTICAST_NET:
            from simulator_core.l3 import tcp
            tcp.receive(self._sim, self.owner, pkt)         # web pages (l3/web_server.py)

    def _forward(self, pkt: IPv6Packet, ingress: str) -> None:
        if is_link_local(pkt.dst) or is_link_local(pkt.src):
            return                      # link-local packets never leave the link
        if pkt.hop_limit <= 1:
            self._send_error(pkt, ICMPv6Message.TIME_EXCEEDED, 0, ingress)
            return
        hop = self.route(pkt.dst)
        egress = self._device.interfaces.get(hop[0]) if hop is not None else None
        if egress is None or not usable(egress):
            self._send_error(pkt, ICMPv6Message.DEST_UNREACHABLE, traceroute6.NO_ROUTE, ingress)
            return
        self._deliver(hop[0], hop[1], IPv6Packet(
            src=pkt.src, dst=pkt.dst, next_header=pkt.next_header,
            hop_limit=pkt.hop_limit - 1, payload=pkt.payload))

    def _send_error(self, pkt: IPv6Packet, icmp_type: int, code: int, ingress: str,
                    src: Optional[IPv6Address] = None) -> None:
        """
        ICMPv6 error about *pkt* back to its sender, from the interface it
        came in on (RFC 4443: never about an error, nor to multicast or ::).
        """
        if pkt.icmp is not None and pkt.icmp.is_error:
            return
        if pkt.src == UNSPECIFIED or pkt.src in MULTICAST_NET or pkt.dst in MULTICAST_NET:
            return
        if src is None:
            iface = self._device.interfaces.get(ingress)
            src = self._source_for(iface, pkt.src) if iface is not None else None
            if src is None:
                return
        error = ICMPv6Message(type=icmp_type, code=code, original=pkt)
        self.send(self._icmp(src, pkt.src, error, HOP_LIMIT),
                  ingress if is_link_local(pkt.src) else None)

    def _learn(self, name: str, addr: IPv6Address, mac: Optional[MACAddress],
               state: str, is_router: Optional[bool] = None) -> None:
        if mac is None or addr == UNSPECIFIED:
            return
        key = (name, addr)
        nbr = self.neighbors.get(key)
        now = self._now()
        if nbr is None:
            nbr = Neighbor(mac=mac, state=state, since=now)
            self.neighbors[key] = nbr
        else:
            if nbr.mac != mac or state == "REACH" or nbr.state == "INCMP":
                nbr.state, nbr.since = state, now
            nbr.mac = mac
        if is_router is not None:
            nbr.is_router = is_router
        waiting = self._waiting.pop(key, [])
        self._asked.pop(key, None)
        for k, pkt in enumerate(waiting):
            self._transmit(name, mac, pkt, self._sim.clock + 1 + k * ECHO_SPACING)

    def _icmp_in(self, name: str, iface: "Interface", frame: EthernetFrame,
                 pkt: IPv6Packet, msg: ICMPv6Message, time: int) -> None:
        mine = own_addresses(iface)
        t = msg.type
        virtual = _fhrp_virtual(self.owner, name)
        if t == ICMPv6Message.NEIGHBOR_SOLICITATION and msg.target in virtual:
            # The virtual address of an HSRP / VRRP group this router serves:
            # answered with the group's virtual MAC.
            vmac = virtual[msg.target]
            if pkt.src != UNSPECIFIED:
                self._learn(name, pkt.src, msg.lladdr or frame.src_mac, "STALE")
            na = ICMPv6Message(type=ICMPv6Message.NEIGHBOR_ADVERTISEMENT, target=msg.target,
                               lladdr=vmac, solicited=pkt.src != UNSPECIFIED, override=True,
                               router=True)
            dst = pkt.src if pkt.src != UNSPECIFIED else ALL_NODES
            self._transmit(name, msg.lladdr or frame.src_mac if pkt.src != UNSPECIFIED
                           else multicast_mac(ALL_NODES),
                           self._icmp(msg.target, dst, na), src_mac=vmac)
            return
        if t == ICMPv6Message.NEIGHBOR_SOLICITATION:
            if msg.target not in mine:
                return
            if pkt.src == UNSPECIFIED:
                # Another station's duplicate address detection: defend it.
                # Both checking the same address at once: both are duplicates.
                if (name, msg.target) in self._tentative:
                    self._duplicate(name, msg.target)
                    return
                na = ICMPv6Message(type=ICMPv6Message.NEIGHBOR_ADVERTISEMENT, target=msg.target,
                                   lladdr=iface.mac, override=True,
                                   router=self.is_router and self.unicast_routing)
                self._transmit(name, multicast_mac(ALL_NODES),
                               self._icmp(msg.target, ALL_NODES, na))
                return
            self._learn(name, pkt.src, msg.lladdr or frame.src_mac, "STALE")
            na = ICMPv6Message(type=ICMPv6Message.NEIGHBOR_ADVERTISEMENT, target=msg.target,
                               lladdr=iface.mac, solicited=True, override=True,
                               router=self.is_router and self.unicast_routing)
            self._transmit(name, msg.lladdr or frame.src_mac,
                           self._icmp(msg.target, pkt.src, na))
        elif t == ICMPv6Message.NEIGHBOR_ADVERTISEMENT:
            if msg.target is None or msg.target in virtual:
                return
            if (name, msg.target) in self._tentative or (
                    msg.target in mine and frame.src_mac != iface.mac):
                self._duplicate(name, msg.target)
                return
            if msg.solicited or (name, msg.target) in self.neighbors or (name, msg.target) in self._waiting:
                self._learn(name, msg.target, msg.lladdr or frame.src_mac,
                            "REACH" if msg.solicited else "STALE", is_router=msg.router)
        elif t == ICMPv6Message.ROUTER_SOLICITATION:
            if pkt.src != UNSPECIFIED:
                self._learn(name, pkt.src, msg.lladdr or frame.src_mac, "STALE")
            if (self.is_router and self.unicast_routing and iface.ipv6_ra_suppress != "all"
                    and not iface.is_loopback):
                self.send_ra(name)
        elif t == ICMPv6Message.ROUTER_ADVERTISEMENT:
            self.ra_received += 1
            self._learn(name, pkt.src, msg.lladdr or frame.src_mac, "STALE", is_router=True)
            if iface.ipv6_autoconfig:
                self._autoconfigure(name, iface, pkt.src, msg)
        elif t == ICMPv6Message.ECHO_REQUEST:
            on_link = is_link_local(pkt.src) or pkt.dst in MULTICAST_NET
            if on_link:
                self._learn(name, pkt.src, frame.src_mac, "STALE")
            self._echo_reply(pkt, name if on_link else None)
        elif t == ICMPv6Message.ECHO_REPLY:
            if traceroute6.answer(self.trace, pkt, time):
                return
            echo = self._echoes.pop((msg.sequence, msg.identifier), None)
            if echo is not None:
                from simulator_core.devices.host import EchoResult
                echo.result.received += 1
                echo.result.results.append(EchoResult(
                    sequence=msg.sequence, success=True,
                    rtt_ticks=time - echo.sent, drop_reason=None))
        elif msg.is_error:
            self._error_in(pkt, msg, time)

    def _error_in(self, pkt: IPv6Packet, msg: ICMPv6Message, time: int) -> None:
        """An ICMPv6 error for this device: a traceroute answer, or about a ping or a connection."""
        if traceroute6.answer(self.trace, pkt, time):
            return
        if msg.original is not None and msg.original.tcp is not None:
            if msg.type == ICMPv6Message.DEST_UNREACHABLE:
                from simulator_core.l3 import tcp
                tcp.on_icmpv6_error(self.owner, msg.original)
            return
        quoted = msg.original.icmp if msg.original is not None else None
        if quoted is None or quoted.type != ICMPv6Message.ECHO_REQUEST:
            return
        echo = self._echoes.pop((quoted.sequence, quoted.identifier), None)
        if echo is None:
            return
        from simulator_core.devices.host import EchoResult
        if msg.type == ICMPv6Message.TIME_EXCEEDED:
            reason = (f"the hop limit ran out at {fmt(pkt.src)} "
                      "(a routing loop, or too many hops)")
        else:
            reason = f"{fmt(pkt.src)} has no route to {fmt(msg.original.dst)}"
        echo.result.results.append(EchoResult(
            sequence=quoted.sequence, success=False, rtt_ticks=None, drop_reason=reason,
            unreachable=msg.type == ICMPv6Message.DEST_UNREACHABLE))

    def _duplicate(self, name: str, addr: IPv6Address) -> None:
        if (name, addr) in self.duplicates:
            return
        self.duplicates.add((name, addr))
        from simulator_core.naming import long_name
        self._sim.log_event(self._device.id, "IPV6_ND", 4, "DUPLICATE",
                            f"Duplicate address {fmt(addr)} on {long_name(name)}")

    def _autoconfigure(self, name: str, iface: "Interface", router: IPv6Address,
                       ra: ICMPv6Message) -> None:
        for p in ra.prefixes:
            if not p.autonomous or p.network.prefixlen != 64:
                continue
            addr = str(eui64_address(p.network, iface.mac))
            if all(a != addr for a, _ in iface.ipv6_slaac):
                iface.ipv6_slaac = iface.ipv6_slaac + [(addr, 64)]
                self._start_dad(name, iface, IPv6Address(addr))
                self._known.add((name, IPv6Address(addr)))
        if not self.is_router:
            if ra.router_lifetime > 0:
                self.ra_router[name] = router
            else:
                self.ra_router.pop(name, None)

    def _echo_reply(self, pkt: IPv6Packet, iface_hint: Optional[str] = None) -> None:
        msg = pkt.icmp
        src = pkt.dst
        if src in MULTICAST_NET:
            iface = self._device.interfaces.get(iface_hint or "")
            src = link_local(iface) if iface is not None else None
            if src is None:
                return
        reply = ICMPv6Message(type=ICMPv6Message.ECHO_REPLY, identifier=msg.identifier,
                              sequence=msg.sequence)
        self.send(self._icmp(src, pkt.src, reply, HOP_LIMIT), iface_hint)

    # ── ping ────────────────────────────────────────────────────────────────

    def ping(self, dst: IPv6Address, count: int = 5, iface_hint: Optional[str] = None,
             target_text: Optional[str] = None) -> "PingResult":
        """
        Send *count* echo requests; the result fills in as the simulation
        runs (then call ``finish_ping``).  IPv6 queues packets while it
        resolves the next hop, so the first echo is not lost to ND.
        """
        from simulator_core.devices.host import EchoResult, PingResult
        result = PingResult(target_ip=target_text or fmt(dst), count=count, sent=count, received=0)
        self._echoes.clear()

        def fail_all(reason: str) -> "PingResult":
            for seq in range(count):
                result.results.append(EchoResult(sequence=seq, success=False,
                                                 rtt_ticks=None, drop_reason=reason))
            return result

        for _, iface in self._ifaces():
            if dst in own_addresses(iface) and usable(iface):
                for seq in range(count):
                    result.results.append(EchoResult(sequence=seq, success=True,
                                                     rtt_ticks=0, drop_reason=None))
                result.received = count
                return result
        hop = self.route(dst, iface_hint)
        if hop is None:
            return fail_all(DROP_NO_ROUTE)
        iface = self._device.interfaces.get(hop[0])
        if iface is None or not usable(iface) or not is_active(iface):
            return fail_all("the egress interface is down or has no IPv6 address")
        src = self._source_for(iface, dst)
        if src is None:
            return fail_all(DROP_NO_ROUTE)
        start = self._sim.clock + 1
        for seq in range(count):
            msg = ICMPv6Message(type=ICMPv6Message.ECHO_REQUEST, identifier=ECHO_IDENTIFIER,
                                sequence=seq)
            t = start + seq * ECHO_SPACING
            self._echoes[(seq, ECHO_IDENTIFIER)] = _Echo(sent=t, result=result)
            if dst in MULTICAST_NET:
                self._transmit(hop[0], multicast_mac(dst), self._icmp(src, dst, msg, HOP_LIMIT), t)
            else:
                self._deliver(hop[0], hop[1], self._icmp(src, dst, msg, HOP_LIMIT), t)
        return result

    def finish_ping(self, result: "PingResult") -> None:
        """After the simulation ran: explain echoes that never left."""
        from simulator_core.devices.host import EchoResult
        stuck = any(self._waiting.values())
        for (seq, ident), echo in list(self._echoes.items()):
            if echo.result is result:
                del self._echoes[(seq, ident)]
                result.results.append(EchoResult(
                    sequence=seq, success=False, rtt_ticks=None,
                    drop_reason=DROP_NO_NA if stuck else None))
        for key in list(self._waiting):
            del self._waiting[key]

    # ── traceroute ──────────────────────────────────────────────────────────

    def trace_send(self, dst: IPv6Address, ttl: int, n: int):
        """
        Send traceroute probe *n* with hop limit *ttl* (a UDP probe from a
        router or switch, an echo request from a PC); returns its key, or
        why it cannot be sent.
        """
        hop = self.route(dst)
        iface = self._device.interfaces.get(hop[0]) if hop is not None else None
        if iface is None:
            return "no route to the destination" if self.is_router else \
                "Transmit error: code 1231."
        if not usable(iface) or not is_active(iface):
            return "egress interface down" if self.is_router else \
                "Unable to contact IP driver. General failure."
        src = self._source_for(iface, dst)
        if self.is_router:
            probe = IPv6Packet(src=src, dst=dst, next_header=IPv6Packet.NEXT_HEADER_UDP,
                               hop_limit=ttl,
                               payload=UDPProbe(src_port=SOURCE_PORT, dst_port=BASE_PORT + n))
        else:
            probe = self._icmp(src, dst, ICMPv6Message(
                type=ICMPv6Message.ECHO_REQUEST, identifier=TRACERT_IDENTIFIER, sequence=n), ttl)
        key = traceroute6.probe_key(probe)
        self.trace.sent(key, self._sim.clock + 1)
        self._deliver(hop[0], hop[1], probe)
        return key


# ---------------------------------------------------------------------------
# Packet trace
# ---------------------------------------------------------------------------

FHRP_HSRP_GROUP = IPv6Address("FF02::66")     # HSRP for IPv6
FHRP_VRRP_GROUP = IPv6Address("FF02::12")     # VRRPv3


def _fhrp_virtual(owner, name: str) -> dict:
    """Virtual IPv6 addresses this router serves on *name* (l3/fhrp.py): {address: MAC}."""
    if owner is None or "fhrp" not in getattr(owner, "__dict__", {}):
        return {}
    from simulator_core.l3 import fhrp
    return fhrp.virtual_v6(owner, name)


def _fhrp_ra_source(owner, name: str):
    if owner is None or "fhrp" not in getattr(owner, "__dict__", {}):
        return None
    from simulator_core.l3 import fhrp
    return fhrp.ra_source(owner, name)


def describe(pkt: IPv6Packet) -> tuple[str, str]:
    """(protocol, one-line description) of an IPv6 packet, as a capture shows it."""
    route = f"{fmt(pkt.src)} → {fmt(pkt.dst)}"
    if pkt.fhrp is not None:
        from simulator_core.l3 import fhrp
        return fhrp.protocol_name(pkt.fhrp), f"{pkt.fhrp.summary} {route}"
    probe = pkt.udp_probe
    if probe is not None:
        return "UDP", f"traceroute probe {route} port {probe.dst_port} hlim={pkt.hop_limit}"
    if pkt.ospfv3 is not None:
        return "OSPFv3", f"{pkt.ospfv3.summary} {route}"
    if pkt.dns is not None:
        return "DNS", f"{pkt.dns.summary} {route}"
    if pkt.tcp is not None:
        return pkt.tcp.http.protocol if pkt.tcp.http is not None else "TCP", f"{pkt.tcp.summary} {route}"
    m = pkt.icmp
    if m is None:
        return "IPv6", route
    if t_error := _ERROR_TEXT.get((m.type, m.code)):
        about = f" (about {fmt(m.original.dst)})" if m.original is not None else ""
        return "ICMPv6", f"{t_error}{about} {route}"
    t = m.type
    if t == ICMPv6Message.NEIGHBOR_SOLICITATION:
        if pkt.src == UNSPECIFIED:
            return "ICMPv6", f"neighbor solicitation (DAD) for {fmt(m.target)} {route}"
        return "ICMPv6", f"neighbor solicitation who-has {fmt(m.target)} {route}"
    if t == ICMPv6Message.NEIGHBOR_ADVERTISEMENT:
        flags = "".join(f for f, on in (("R", m.router), ("S", m.solicited), ("O", m.override)) if on)
        mac = f" is-at {m.lladdr.value}" if m.lladdr is not None else ""
        return "ICMPv6", (f"neighbor advertisement {fmt(m.target)}{mac}"
                          f"{' [' + flags + ']' if flags else ''} {route}")
    if t == ICMPv6Message.ROUTER_SOLICITATION:
        return "ICMPv6", f"router solicitation {route}"
    if t == ICMPv6Message.ROUTER_ADVERTISEMENT:
        prefixes = ", ".join(f"{fmt(p.network.network_address)}/{p.network.prefixlen}"
                             for p in m.prefixes) or "no prefix"
        return "ICMPv6", (f"router advertisement prefix {prefixes} "
                          f"lifetime {m.router_lifetime}s {route}")
    if t in (ICMPv6Message.ECHO_REQUEST, ICMPv6Message.ECHO_REPLY):
        kind = "echo request" if t == ICMPv6Message.ECHO_REQUEST else "echo reply"
        return "ICMPv6", f"{kind} {route} seq={m.sequence} hlim={pkt.hop_limit}"
    return "ICMPv6", f"{m.name.lower()} {route}"


_ERROR_TEXT = {
    (ICMPv6Message.TIME_EXCEEDED, 0): "time exceeded (hop limit)",
    (ICMPv6Message.DEST_UNREACHABLE, 0): "destination unreachable (no route)",
    (ICMPv6Message.DEST_UNREACHABLE, 1): "destination unreachable (administratively prohibited)",
    (ICMPv6Message.DEST_UNREACHABLE, 3): "destination unreachable (address)",
    (ICMPv6Message.DEST_UNREACHABLE, 4): "destination unreachable (port)",
}


def packet_to_dict(pkt: IPv6Packet) -> dict:
    m = pkt.icmp
    probe = pkt.udp_probe
    d = {
        "src": str(pkt.src), "dst": str(pkt.dst), "next_header": pkt.next_header,
        "hop_limit": pkt.hop_limit,
        "icmp": None if m is None else {
            "type": m.type, "code": m.code, "identifier": m.identifier, "sequence": m.sequence,
            "target": str(m.target) if m.target is not None else None,
            "lladdr": m.lladdr.value if m.lladdr is not None else None,
            "router": m.router, "solicited": m.solicited, "override": m.override,
            "router_lifetime": m.router_lifetime,
            "prefixes": [str(p.network) for p in m.prefixes],
            "original": packet_to_dict(m.original) if m.original is not None else None,
        },
    }
    if probe is not None:
        d["udp"] = {"src_port": probe.src_port, "dst_port": probe.dst_port}
    h = pkt.ospfv3
    if h is not None:
        d["ospfv3"] = {"router_id": str(h.router_id), "area": h.area, "iface_id": h.iface_id,
                       "hello": h.hello, "dead": h.dead, "priority": h.priority,
                       "dr": str(h.dr), "bdr": str(h.bdr),
                       "neighbors": [str(n) for n in h.neighbors], "stub": h.stub,
                       "nssa": h.nssa}
    if pkt.fhrp is not None:
        from simulator_core.l3 import fhrp
        d["fhrp"] = fhrp.message_to_dict(pkt.fhrp)
    if pkt.dns is not None:
        from simulator_core.serialisation import _dns_to_dict
        d["dns"] = _dns_to_dict(pkt.dns)
    if pkt.tcp is not None:
        from simulator_core.serialisation import _tcp_to_dict
        d["tcp"] = _tcp_to_dict(pkt.tcp)
    return d


def packet_from_dict(d: dict) -> IPv6Packet:
    m = d.get("icmp")
    icmp = None
    if m is not None:
        icmp = ICMPv6Message(
            type=m["type"], code=m.get("code", 0), identifier=m.get("identifier", 0),
            sequence=m.get("sequence", 0),
            target=IPv6Address(m["target"]) if m.get("target") else None,
            lladdr=MACAddress(m["lladdr"]) if m.get("lladdr") else None,
            router=m.get("router", False), solicited=m.get("solicited", False),
            override=m.get("override", False), router_lifetime=m.get("router_lifetime", 0),
            prefixes=tuple(RAPrefix(network=IPv6Network(p)) for p in m.get("prefixes", [])),
            original=packet_from_dict(m["original"]) if m.get("original") else None)
    payload = icmp
    if d.get("udp"):
        payload = UDPProbe(src_port=d["udp"]["src_port"], dst_port=d["udp"]["dst_port"])
    if d.get("ospfv3"):
        from ipaddress import IPv4Address
        h = d["ospfv3"]
        payload = OSPFv3Hello(
            router_id=IPv4Address(h["router_id"]), area=h["area"], iface_id=h["iface_id"],
            hello=h["hello"], dead=h["dead"], priority=h["priority"], dr=IPv4Address(h["dr"]),
            bdr=IPv4Address(h["bdr"]), neighbors=tuple(IPv4Address(n) for n in h["neighbors"]),
            stub=h["stub"], nssa=h.get("nssa", False))
    if d.get("fhrp"):
        from simulator_core.l3 import fhrp
        payload = fhrp.message_from_dict(d["fhrp"])
    if d.get("dns"):
        from simulator_core.serialisation import _dns_from_dict
        payload = _dns_from_dict(d["dns"])
    if d.get("tcp"):
        from simulator_core.serialisation import _tcp_from_dict
        payload = _tcp_from_dict(d["tcp"])
    return IPv6Packet(src=IPv6Address(d["src"]), dst=IPv6Address(d["dst"]),
                      next_header=d["next_header"], hop_limit=d["hop_limit"], payload=payload)


# ---------------------------------------------------------------------------
# A PC's settings, as the lab document keeps them
# ---------------------------------------------------------------------------

def host_settings(iface: "Interface") -> Optional[dict]:
    """``{"address": "2001:DB8::10/64" | None, "gateway": ... | None, "auto": bool}``,
    or None when the PC does not use IPv6."""
    static = next(((t, p) for t, p, _ in iface.ipv6_addresses), None)
    if static is None and not iface.ipv6_autoconfig and not iface.ipv6_gateway \
            and not iface.ipv6_dns_server:
        return None
    dns = {"dns": fmt(IPv6Address(iface.ipv6_dns_server))} if iface.ipv6_dns_server else {}
    return {
        "address": f"{fmt(IPv6Address(static[0]))}/{static[1]}" if static else None,
        "gateway": fmt(IPv6Address(iface.ipv6_gateway)) if iface.ipv6_gateway else None,
        "auto": bool(iface.ipv6_autoconfig),
        **dns,
    }


def apply_host_settings(iface: "Interface", settings: Optional[dict]) -> None:
    """Set a PC's IPv6 from *settings* (see host_settings); ValueError if invalid."""
    settings = settings or {}
    if not isinstance(settings, dict):
        raise ValueError("ipv6 must be an object.")
    auto = bool(settings.get("auto"))
    text = str(settings.get("address") or "").strip()
    gw_text = str(settings.get("gateway") or "").strip()
    entries: list = []
    if text and not auto:
        parsed = parse_prefixed(text)
        if parsed is None:
            raise ValueError(f"IPv6 address: {text!r} is not an address with a prefix "
                             "length (e.g. 2001:DB8:1::10/64).")
        addr, plen = parsed
        if (addr.is_multicast or addr.is_unspecified or addr.is_loopback
                or is_link_local(addr) or not 1 <= plen <= 128):
            raise ValueError(f"IPv6 address: {text!r} is not a host address.")
        entries = [(str(addr), plen, False)]
    gateway = None
    if gw_text and not auto:
        gw = parse_address(gw_text)
        if gw is None or gw.is_multicast or gw.is_unspecified:
            raise ValueError(f"IPv6 gateway: {gw_text!r} is not an IPv6 address.")
        gateway = str(gw)
    dns = None
    dns_text = str(settings.get("dns") or "").strip()
    if dns_text:
        dns = parse_address(dns_text)
        if dns is None or dns.is_multicast or dns.is_unspecified:
            raise ValueError(f"IPv6 DNS server: {dns_text!r} is not an IPv6 address.")
    iface.ipv6_addresses = entries
    iface.ipv6_dns_server = str(dns) if dns is not None else None
    iface.ipv6_gateway = gateway
    iface.ipv6_autoconfig = auto
    iface.ipv6_slaac = []

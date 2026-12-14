"""
First hop redundancy: HSRP, VRRP and GLBP (configured in cli/fhrp.py).

Two or more routers (or multilayer switches) on a LAN share a virtual
gateway address.  Hosts use the virtual IP as their default gateway; one
router answers ARP for it with a virtual MAC and routes the frames sent
to that MAC.  When that router fails, another takes the virtual MAC over
and the hosts never notice.

What is modelled:

* **HSRP** versions 1 and 2, IPv4, and IPv6 in version 2.  States Init,
  Listen, Speak, Standby and Active; hellos from Speak, Standby and Active
  routers; priority (default 100), ``preempt`` (off by default, with a
  minimum delay), timers, text and MD5 authentication, a virtual IP
  learned from the active router, and tracking that lowers the priority.
* **VRRP** version 2 (``vrrp N ip``) and version 3 (``fhrp version vrrp
  v3``, address families IPv4 and IPv6).  States Init, Backup and Master;
  only the master advertises; preemption on by default; the address owner
  (virtual IP = interface IP) has priority 255.
* **GLBP**: an active virtual gateway (AVG, elected like HSRP) and up to
  four active virtual forwarders (AVFs), one per member.  The AVG answers
  ARP for the virtual IP with each forwarder's MAC in turn (round-robin,
  weighted or host-dependent), so the hosts share the routers.  When a
  member fails, another takes its forwarder over.  Weighting with lower and
  upper thresholds and tracking.
* **Track objects** (``track N interface X line-protocol | ip routing``).

Groups run on lab time like OSPF (``run``): each round sends the hellos
that are due, delivers them, and moves every group on (``_settle``).  A
router that gives up a group because it was shut down or unconfigured
tells the others at once, as the resign message (HSRP, GLBP) or the
priority 0 advertisement (VRRP) does on IOS.

The data plane asks this module (``owns_mac``, ``arp_answer``,
``is_virtual_ip``, ``virtual_v6``, ``ra_source``) whether a frame, an ARP
request or an address belongs to an active group.

No host I/O, no socket imports.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address
from typing import Any, Optional, Union

from simulator_core.addresses import MACAddress
from simulator_core.types import InterfaceState

HSRP, VRRP, GLBP = "hsrp", "vrrp", "glbp"
PROTOCOLS = (HSRP, VRRP, GLBP)
NAMES = {HSRP: "HSRP", VRRP: "VRRP", GLBP: "GLBP"}

# HSRP and GLBP states (GLBP uses them for the gateway); VRRP has its own.
INIT, LISTEN, SPEAK, STANDBY, ACTIVE = "Init", "Listen", "Speak", "Standby", "Active"
BACKUP, MASTER = "Backup", "Master"
#: States in which a group sends hellos.
_SPEAKING = (SPEAK, STANDBY, ACTIVE)

HSRP_V1_GROUP = IPv4Address("224.0.0.2")
HSRP_V2_GROUP = IPv4Address("224.0.0.102")
GLBP_GROUP = IPv4Address("224.0.0.102")
VRRP_GROUP = IPv4Address("224.0.0.18")
HSRP_V6_GROUP = IPv6Address("FF02::66")
VRRP_V6_GROUP = IPv6Address("FF02::12")

HSRP_HELLO, HSRP_HOLD = 3.0, 10.0
GLBP_HELLO, GLBP_HOLD = 3.0, 10.0
VRRP_ADVERT = 1.0
DEFAULT_PRIORITY = 100
OWNER_PRIORITY = 255
DEFAULT_DECREMENT = 10
GLBP_WEIGHTING = 100
GLBP_MAX_FORWARDERS = 4
GLBP_FWD_PREEMPT = 30.0         # a forwarder's owner takes it back after this long
MAX_CATCH_UP = 120.0            # lab seconds replayed after an idle period

Address = Union[IPv4Address, IPv6Address]


# ---------------------------------------------------------------------------
# Configuration and state
# ---------------------------------------------------------------------------

@dataclass
class TrackObject:
    """``track N interface X line-protocol | ip routing``."""
    number: int
    interface: str
    kind: str = "line-protocol"          # or "ip routing"
    up: Optional[bool] = None
    changes: int = 0
    since: float = 0.0


@dataclass
class TrackRef:
    """What a group tracks: a track object, or (HSRP's older form) an interface."""
    obj: Optional[int] = None
    iface: Optional[str] = None
    decrement: Optional[int] = None

    @property
    def amount(self) -> int:
        return self.decrement if self.decrement is not None else DEFAULT_DECREMENT


@dataclass
class Peer:
    """Another router heard in the group."""
    state: str
    priority: int
    heard: float
    hold: float
    vip: Any = None
    weighting: int = GLBP_WEIGHTING
    forwarders: tuple = ()
    mac: Optional[MACAddress] = None
    forwarding: bool = True


@dataclass
class Forwarder:
    """A GLBP virtual forwarder, as this router sees it."""
    number: int
    owner: Address
    owner_mac: MACAddress
    state: str = LISTEN
    changes: int = 0
    since: float = 0.0
    #: when this router (the owner) could take its own forwarder back
    ready_since: Optional[float] = None


@dataclass
class Group:
    proto: str
    number: int
    iface: str
    family: int = 4
    version: int = 1
    #: primary virtual address (IPv6: the virtual link-local address)
    vip: Optional[Address] = None
    secondary: list = field(default_factory=list)
    #: "standby N ip" / "glbp N ip" typed without an address: learn it
    ip_enabled: bool = False
    #: IPv6 global virtual addresses: [(address, prefix length)]
    v6_globals: list = field(default_factory=list)
    v6_autoconfig: bool = False
    priority_cfg: Optional[int] = None
    preempt_cfg: Optional[bool] = None
    preempt_delay: int = 0
    #: configured timers as typed: (hello, hold, hello in msec, hold in msec);
    #: VRRP: (advertisement, 0, msec, False)
    timers_cfg: Optional[tuple] = None
    auth: Optional[tuple] = None         # ("text" | "md5" | "plain", key)
    name: Optional[str] = None
    description: Optional[str] = None
    tracks: list = field(default_factory=list)
    # GLBP
    weighting_max: int = GLBP_WEIGHTING
    lower: Optional[int] = None
    upper: Optional[int] = None
    load_balancing: str = "round-robin"
    # runtime
    state: str = INIT
    since: float = 0.0
    changes: int = 0
    last_tx: Optional[float] = None
    up_since: Optional[float] = None
    peers: dict = field(default_factory=dict)
    learned_vip: Optional[Address] = None
    forwarders: dict = field(default_factory=dict)
    fwd_enabled: bool = True
    rr: int = 0
    lb_counts: dict = field(default_factory=dict)

    @property
    def key(self) -> tuple:
        return (self.proto, self.iface, self.number, self.family)

    # ── configured values with their defaults ──────────────────────────────

    @property
    def priority(self) -> int:
        return self.priority_cfg if self.priority_cfg is not None else DEFAULT_PRIORITY

    @property
    def preempt(self) -> bool:
        if self.preempt_cfg is not None:
            return self.preempt_cfg
        return self.proto == VRRP

    @property
    def hello(self) -> float:
        if self.timers_cfg is not None:
            return self.timers_cfg[0]
        return VRRP_ADVERT if self.proto == VRRP else (HSRP_HELLO if self.proto == HSRP else GLBP_HELLO)

    @property
    def hold(self) -> float:
        if self.proto == VRRP:
            return 3 * self.hello
        if self.timers_cfg is not None:
            return self.timers_cfg[1]
        return HSRP_HOLD if self.proto == HSRP else GLBP_HOLD

    @property
    def virtual_ip(self) -> Optional[Address]:
        return self.vip if self.vip is not None else self.learned_vip

    def virtual_addresses(self) -> list:
        vip = self.virtual_ip
        out = [vip] if vip is not None else []
        out += list(self.secondary)
        out += [a for a, _ in self.v6_globals]
        return out


@dataclass
class FhrpState:
    groups: dict = field(default_factory=dict)      # key -> Group
    tracks: dict = field(default_factory=dict)      # number -> TrackObject
    vrrp_v3: bool = False                           # fhrp version vrrp v3
    hsrp_version: dict = field(default_factory=dict)  # interface -> 1 | 2
    logged: set = field(default_factory=set)

    def on(self, iface: str) -> list:
        return [g for g in self.groups.values() if g.iface == iface]

    def find(self, proto: str, iface: str, number: int, family: int = 4) -> Optional[Group]:
        return self.groups.get((proto, iface, number, family))

    def clear_runtime(self) -> None:
        for g in self.groups.values():
            _reset(g)
        for t in self.tracks.values():
            t.up, t.changes, t.since = None, 0, 0.0
        self.logged.clear()


def _reset(g: Group) -> None:
    g.state, g.since, g.changes = INIT, 0.0, 0
    g.last_tx = g.up_since = None
    g.peers.clear()
    g.learned_vip = None
    g.forwarders.clear()
    g.fwd_enabled = True
    g.rr = 0
    g.lb_counts.clear()


def state_of(owner) -> FhrpState:
    st = owner.__dict__.get("fhrp")
    if st is None:
        st = owner.__dict__["fhrp"] = FhrpState()
    return st


def peek(owner) -> Optional[FhrpState]:
    return owner.__dict__.get("fhrp") if owner is not None else None


# ---------------------------------------------------------------------------
# Addresses
# ---------------------------------------------------------------------------

def virtual_mac(g: Group, forwarder: int = 1) -> MACAddress:
    n = g.number
    if g.proto == HSRP:
        if g.family == 6:
            raw = f"000573a00{n:03x}"
        elif g.version == 2:
            raw = f"00000c9ff{n:03x}"
        else:
            raw = f"00000c07ac{n:02x}"
    elif g.proto == VRRP:
        raw = f"00005e00{'02' if g.family == 6 else '01'}{n:02x}"
    else:
        raw = f"0007b4{(n >> 8) & 0xff:02x}{n & 0xff:02x}{forwarder:02x}"
    return MACAddress(":".join(raw[i:i + 2] for i in range(0, 12, 2)))


def hsrp_link_local(g: Group) -> IPv6Address:
    """The virtual link-local address ``standby N ipv6 autoconfig`` builds: FE80::5:73FF:FEA0:N."""
    return IPv6Address(f"FE80::5:73FF:FEA0:{g.number:x}")


def _mcast_mac4(ip: IPv4Address) -> MACAddress:
    low = int(ip) & 0x7FFFFF
    return MACAddress("01:00:5e:" + ":".join(f"{(low >> s) & 0xff:02x}" for s in (16, 8, 0)))


def hello_group(g: Group) -> Address:
    if g.family == 6:
        return HSRP_V6_GROUP if g.proto == HSRP else VRRP_V6_GROUP
    if g.proto == HSRP:
        return HSRP_V2_GROUP if g.version == 2 else HSRP_V1_GROUP
    return VRRP_GROUP if g.proto == VRRP else GLBP_GROUP


def _device(owner):
    return owner._device


def _is_switch(owner) -> bool:
    return hasattr(owner, "l3_vlan_of")


def own_address(owner, g: Group) -> Optional[Address]:
    """This router's address in the group: the interface IP, or its link-local address."""
    iface = _device(owner).interfaces.get(g.iface)
    if iface is None:
        return None
    if g.family == 6:
        from simulator_core.l3 import ipv6 as V6
        return V6.link_local(iface)
    return iface.ip_config.address if iface.ip_config is not None else None


def is_owner(owner, g: Group) -> bool:
    """VRRP: the virtual IP is this interface's own address."""
    return g.proto == VRRP and g.family == 4 and g.vip is not None and g.vip == own_address(owner, g)


def _eligible(owner, g: Group) -> bool:
    if g.vip is None and (g.proto == VRRP or g.family == 6 or not g.ip_enabled):
        return False            # no virtual address configured: the group stays in Init
    iface = _device(owner).interfaces.get(g.iface)
    if iface is None or iface.admin_state != InterfaceState.UP or iface.oper_state != InterfaceState.UP:
        return False
    if _is_switch(owner) and not (iface.is_svi or iface.is_routed_port):
        return False
    if g.family == 6:
        from simulator_core.l3 import ipv6 as V6
        return V6.is_active(iface) and V6.usable(iface) and V6.link_local(iface) is not None
    return iface.ip_config is not None


def _track_up(owner, st: FhrpState, ref: TrackRef) -> bool:
    if ref.obj is not None:
        obj = st.tracks.get(ref.obj)
        return True if obj is None or obj.up is None else obj.up
    iface = _device(owner).interfaces.get(ref.iface or "")
    return iface is not None and _line_up(iface)


def _line_up(iface) -> bool:
    return iface.admin_state == InterfaceState.UP and iface.oper_state == InterfaceState.UP


def effective_priority(owner, st: FhrpState, g: Group) -> int:
    if is_owner(owner, g):
        return OWNER_PRIORITY
    p = g.priority
    if g.proto != GLBP:
        for ref in g.tracks:
            if not _track_up(owner, st, ref):
                p -= ref.amount
    return max(p, 0 if g.proto == HSRP else 1)


def effective_weighting(owner, st: FhrpState, g: Group) -> int:
    w = g.weighting_max
    for ref in g.tracks:
        if not _track_up(owner, st, ref):
            w -= ref.amount
    return max(w, 0)


def lower_threshold(g: Group) -> int:
    return g.lower if g.lower is not None else 1


def upper_threshold(g: Group) -> int:
    return g.upper if g.upper is not None else g.weighting_max


def master_down(g: Group, priority: int) -> float:
    """VRRP master down interval: three advertisements plus the skew time."""
    return 3 * g.hello + (256 - priority) / 256 * (g.hello if g.version == 3 else 1.0)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def _log_name(name: str) -> str:
    from simulator_core.naming import long_name
    return long_name(name)


def _set_state(sim, owner, st: FhrpState, g: Group, new: str, t: float) -> None:
    old = g.state
    if old == new:
        return
    g.state, g.since = new, t
    g.changes += 1
    dev = _device(owner).id
    from simulator_core.naming import short_name
    if g.proto == HSRP:
        if ACTIVE in (old, new) or STANDBY in (old, new):
            sim.log_event(dev, "HSRP", 5, "STATECHANGE",
                          f"{_log_name(g.iface)} Grp {g.number} state {old} -> {new}")
    elif g.proto == VRRP:
        if g.version == 3:
            fam = "IPv6" if g.family == 6 else "IPv4"
            sim.log_event(dev, "VRRP", 6, "STATE",
                          f"{_log_name(g.iface)} {fam} group {g.number} state {old.upper()} -> {new.upper()}")
        else:
            sim.log_event(dev, "VRRP", 6, "STATECHANGE",
                          f"{short_name(g.iface)} Grp {g.number} state {old} -> {new}")
    else:
        if ACTIVE in (old, new) or STANDBY in (old, new):
            sim.log_event(dev, "GLBP", 6, "STATECHANGE",
                          f"{_log_name(g.iface)} Grp {g.number} state {old} -> {new}")
    if new in (ACTIVE, MASTER) and g.proto != GLBP:
        # Announce at once: a hello (a coup when another router was active)
        # and a gratuitous ARP / unsolicited NA so switches learn the
        # virtual MAC's new port.
        _send_hello(sim, owner, st, g, op="coup" if _active_peer(g, t) else "hello")
        g.last_tx = t
        _announce(sim, owner, g)
    elif new in (ACTIVE,) and g.proto == GLBP:
        _send_hello(sim, owner, st, g)
        g.last_tx = t
    sim._fhrp_sent = True


def _rate_log(sim, owner, st: FhrpState, key: tuple, facility: str, severity: int,
              mnemonic: str, text: str) -> None:
    if key in st.logged:
        return
    st.logged.add(key)
    sim.log_event(_device(owner).id, facility, severity, mnemonic, text)


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------

def _transmit(sim, owner, iface_name: str, frame) -> None:
    from simulator_core.events import FrameTransmit
    if _is_switch(owner):
        vlan = owner.l3_vlan_of(iface_name)
        if vlan is not None:
            owner._svi_send(sim.clock + 1, frame, vlan)
        return
    owner._schedule_tx(FrameTransmit(time=sim.clock + 1, seq=sim.next_seq(),
                                     device_id=_device(owner).id, interface_name=iface_name,
                                     frame=frame))


def _auth_text(g: Group) -> str:
    if g.auth is None:
        return "cisco" if g.proto == HSRP and g.version == 1 and g.family == 4 else ""
    kind, key = g.auth
    return f"md5:{key}" if kind == "md5" else key


def _message(owner, st: FhrpState, g: Group, op: str = "hello"):
    from simulator_core.frames import GLBPMessage, HSRPMessage, VRRPMessage
    if g.proto == HSRP:
        return HSRPMessage(version=2 if g.family == 6 else g.version, op=op,
                           state=g.state if op != "resign" else g.state,
                           group=g.number, priority=effective_priority(owner, st, g),
                           hello=g.hello, hold=g.hold, vip=g.virtual_ip, auth=_auth_text(g))
    if g.proto == VRRP:
        prio = 0 if op == "resign" else effective_priority(owner, st, g)
        return VRRPMessage(version=g.version, group=g.number, priority=prio, interval=g.hello,
                           vips=tuple(g.virtual_addresses()), auth=_auth_text(g))
    fwds = tuple((f.number, f.state, str(f.owner), f.owner_mac.value)
                 for f in sorted(g.forwarders.values(), key=lambda f: f.number))
    return GLBPMessage(group=g.number, state=g.state, priority=effective_priority(owner, st, g),
                       weighting=effective_weighting(owner, st, g), hello=g.hello, hold=g.hold,
                       vip=g.virtual_ip, forwarders=fwds, auth=_auth_text(g),
                       forwarding=g.fwd_enabled)


def _send_hello(sim, owner, st: FhrpState, g: Group, op: str = "hello") -> None:
    from simulator_core.frames import EthernetFrame, IPv4Packet, IPv6Packet
    iface = _device(owner).interfaces.get(g.iface)
    src = own_address(owner, g)
    if iface is None or src is None:
        return
    msg = _message(owner, st, g, op)
    dst = hello_group(g)
    src_mac = iface.mac
    # The active HSRP router and the VRRP master send from the virtual MAC,
    # so switches learn where it is.  GLBP members send from their own MAC
    # (the active gateway names each forwarder's owner by it).
    if (g.proto == HSRP and g.state == ACTIVE) or (g.proto == VRRP and g.state == MASTER):
        src_mac = virtual_mac(g)
    if g.family == 6:
        from simulator_core.l3 import ipv6 as V6
        pkt = IPv6Packet(src=src, dst=dst,
                         next_header=IPv6Packet.NEXT_HEADER_VRRP if g.proto == VRRP else IPv6Packet.NEXT_HEADER_UDP,
                         hop_limit=255, payload=msg)
        frame = EthernetFrame(src_mac=src_mac, dst_mac=V6.multicast_mac(dst),
                              ethertype=EthernetFrame.ETHERTYPE_IPV6, payload=pkt,
                              frame_id=str(uuid.uuid4()))
    else:
        pkt = IPv4Packet(src=src, dst=dst,
                         protocol=IPv4Packet.PROTOCOL_VRRP if g.proto == VRRP else IPv4Packet.PROTOCOL_UDP,
                         ttl=255 if g.proto == VRRP else 1, payload=msg)
        frame = EthernetFrame(src_mac=src_mac, dst_mac=_mcast_mac4(dst),
                              ethertype=EthernetFrame.ETHERTYPE_IPV4, payload=pkt,
                              frame_id=str(uuid.uuid4()))
    _transmit(sim, owner, g.iface, frame)


def _announce(sim, owner, g: Group) -> None:
    """Gratuitous ARP (IPv4) or an unsolicited neighbour advertisement (IPv6) for the virtual address."""
    from simulator_core.frames import ARPMessage, EthernetFrame, ICMPv6Message, IPv6Packet
    from simulator_core.addresses import MACAddress as _M
    vmac = virtual_mac(g)
    vip = g.virtual_ip
    if vip is None:
        return
    if g.family == 6:
        from simulator_core.l3 import ipv6 as V6
        na = ICMPv6Message(type=ICMPv6Message.NEIGHBOR_ADVERTISEMENT, target=vip, lladdr=vmac,
                           override=True, router=True)
        pkt = IPv6Packet(src=vip, dst=V6.ALL_NODES, next_header=IPv6Packet.NEXT_HEADER_ICMPV6,
                         hop_limit=255, payload=na)
        frame = EthernetFrame(src_mac=vmac, dst_mac=V6.multicast_mac(V6.ALL_NODES),
                              ethertype=EthernetFrame.ETHERTYPE_IPV6, payload=pkt,
                              frame_id=str(uuid.uuid4()))
        _transmit(sim, owner, g.iface, frame)
        stack = getattr(owner, "ipv6", None)
        if stack is not None and stack.unicast_routing:
            stack.send_ra(g.iface)
        return
    broadcast = _M("ff:ff:ff:ff:ff:ff")
    for addr in [vip] + list(g.secondary):
        arp = ARPMessage(operation=ARPMessage.ARP_REPLY, sender_mac=vmac, sender_ip=addr,
                         target_mac=broadcast, target_ip=addr)
        frame = EthernetFrame(src_mac=vmac, dst_mac=broadcast, ethertype=EthernetFrame.ETHERTYPE_ARP,
                              payload=arp, frame_id=str(uuid.uuid4()))
        _transmit(sim, owner, g.iface, frame)


# ---------------------------------------------------------------------------
# Receiving
# ---------------------------------------------------------------------------

def _proto_of(msg) -> str:
    from simulator_core.frames import HSRPMessage, VRRPMessage
    if isinstance(msg, HSRPMessage):
        return HSRP
    if isinstance(msg, VRRPMessage):
        return VRRP
    return GLBP


def receive(sim, owner, iface_name: str, src: Address, msg, src_mac: Optional[MACAddress] = None) -> None:
    """An HSRP hello, VRRP advertisement or GLBP hello arriving on *iface_name*."""
    st = peek(owner)
    if st is None:
        return
    proto = _proto_of(msg)
    family = 6 if isinstance(src, IPv6Address) else 4
    g = st.find(proto, iface_name, msg.group, family)
    if g is None or g.state == INIT or src == own_address(owner, g):
        return
    if proto == HSRP and family == 4 and msg.version != g.version:
        return                                  # another multicast group: never heard
    if proto == VRRP and msg.version != g.version:
        return
    from simulator_core.naming import short_name
    if msg.auth != _auth_text(g):
        if proto == VRRP:
            _rate_log(sim, owner, st, ("auth", g.key, str(src)), "VRRP", 4, "BADAUTH",
                      f"Bad authentication from {src}, group {g.number}, type {1 if msg.auth else 0}, "
                      f"expected {1 if _auth_text(g) else 0}")
        else:
            _rate_log(sim, owner, st, ("auth", g.key, str(src)), NAMES[proto], 4, "BADAUTHRCVD",
                      f"Bad authentication from {src}, group {g.number}, remote state {msg.state}"
                      if proto == HSRP else
                      f"Bad authentication received from {src}, group {g.number}")
        return
    now = sim._fhrp_now if getattr(sim, "_fhrp_now", None) is not None else sim.lab_time
    vip = getattr(msg, "vip", None) if proto != VRRP else (msg.vips[0] if msg.vips else None)
    if proto == VRRP:
        hold = (master_down(g, effective_priority(owner, st, g)) if msg.priority
                else (256 - effective_priority(owner, st, g)) / 256)
        state = MASTER
    else:
        hold = msg.hold
        state = msg.state if getattr(msg, "op", "hello") != "resign" else INIT
    if vip is not None and g.vip is not None and vip != g.vip and state in (ACTIVE, MASTER):
        if proto == HSRP:
            _rate_log(sim, owner, st, ("vip", g.key, str(vip)), "HSRP", 4, "DIFFVIP1",
                      f"{_log_name(g.iface)} Grp {g.number} active routers virtual IP address "
                      f"{vip} is different to the locally configured address {g.vip}")
        elif proto == VRRP:
            _rate_log(sim, owner, st, ("vip", g.key, str(vip)), "VRRP", 4, "BADVIP",
                      f"{short_name(g.iface)} Grp {g.number} advertisement from {src} has "
                      f"a different virtual address {vip}")
    if g.vip is None and vip is not None and state == ACTIVE and proto != VRRP:
        g.learned_vip = vip
    if state == INIT:
        g.peers.pop(src, None)
    else:
        g.peers[src] = Peer(state=state, priority=msg.priority, heard=now, hold=hold, vip=vip,
                            weighting=getattr(msg, "weighting", GLBP_WEIGHTING),
                            forwarders=getattr(msg, "forwarders", ()), mac=src_mac,
                            forwarding=getattr(msg, "forwarding", True))


# ---------------------------------------------------------------------------
# Elections
# ---------------------------------------------------------------------------

def _prec(priority: int, addr) -> tuple:
    return (priority, int(addr) if addr is not None else 0)


def _alive(g: Group, t: float) -> dict:
    for a in [a for a, p in g.peers.items() if p.heard + p.hold <= t]:
        del g.peers[a]
    return g.peers


def _active_peer(g: Group, t: float):
    best = None
    for a, p in g.peers.items():
        if p.state in (ACTIVE, MASTER) and p.heard + p.hold > t:
            if best is None or _prec(p.priority, a) > _prec(best[1].priority, best[0]):
                best = (a, p)
    return best


def _settle(sim, owner, st: FhrpState, g: Group, t: float) -> None:
    if not _eligible(owner, g):
        if g.state != INIT:
            was = g.state
            _set_state(sim, owner, st, g, INIT, t)
            if was in (ACTIVE, MASTER, STANDBY) or g.proto == GLBP:
                _resign(sim, owner, g, t)
        g.peers.clear()
        g.up_since = None
        g.last_tx = None
        for f in g.forwarders.values():
            _set_fwd(sim, owner, g, f, INIT if f.state != INIT else f.state, t)
        return
    if g.up_since is None:
        g.up_since = t
    _alive(g, t)
    for _ in range(4):
        before = g.state
        if g.proto == VRRP:
            _settle_vrrp(sim, owner, st, g, t)
        else:
            _settle_hsrp(sim, owner, st, g, t)
        if g.state == before:
            break
    if g.proto == GLBP:
        _settle_forwarders(sim, owner, st, g, t)


def _settle_hsrp(sim, owner, st: FhrpState, g: Group, t: float) -> None:
    """HSRP, and GLBP's gateway election (the same states and rules)."""
    me = _prec(effective_priority(owner, st, g), own_address(owner, g))
    s = g.state
    if s == INIT:
        _set_state(sim, owner, st, g, LISTEN, t)
        return
    if g.virtual_ip is None:
        return                                  # nothing to stand for yet: listen
    active = _active_peer(g, t)
    act_prec = _prec(active[1].priority, active[0]) if active else None
    if s == ACTIVE:
        if active is not None and act_prec > me:
            _set_state(sim, owner, st, g, SPEAK, t)
        return
    others = [_prec(p.priority, a) for a, p in g.peers.items() if p.state in (SPEAK, STANDBY)]
    best_other = max(others) if others else None
    standby_alive = any(p.state == STANDBY for p in g.peers.values())
    if active is not None:
        if (g.preempt and me > act_prec and t >= (g.up_since or t) + g.preempt_delay):
            _set_state(sim, owner, st, g, ACTIVE, t)
            return
        if s == LISTEN:
            if not standby_alive and t >= g.since + g.hold:
                _set_state(sim, owner, st, g, SPEAK, t)
        elif s == SPEAK:
            if best_other is not None and best_other > me:
                if standby_alive:
                    _set_state(sim, owner, st, g, LISTEN, t)
            elif t >= g.since + g.hold:
                _set_state(sim, owner, st, g, STANDBY, t)
        elif s == STANDBY:
            if best_other is not None and best_other > me:
                _set_state(sim, owner, st, g, LISTEN, t)
        return
    # No active router.
    if s == STANDBY:
        _set_state(sim, owner, st, g, ACTIVE, t)
    elif s == SPEAK:
        if (best_other is None or me > best_other) and t >= g.since + g.hold:
            _set_state(sim, owner, st, g, STANDBY, t)
        elif best_other is not None and best_other > me and standby_alive:
            _set_state(sim, owner, st, g, LISTEN, t)
    elif s == LISTEN:
        if t >= g.since + g.hold:
            _set_state(sim, owner, st, g, SPEAK, t)


def _settle_vrrp(sim, owner, st: FhrpState, g: Group, t: float) -> None:
    prio = effective_priority(owner, st, g)
    me = _prec(prio, own_address(owner, g))
    s = g.state
    if g.vip is None:
        return
    master = _active_peer(g, t)
    m_prec = _prec(master[1].priority, master[0]) if master else None
    if s == INIT:
        _set_state(sim, owner, st, g, MASTER if prio == OWNER_PRIORITY else BACKUP, t)
        return
    if s == MASTER:
        if master is not None and m_prec > me:
            _set_state(sim, owner, st, g, BACKUP, t)
        return
    if master is None:
        if t >= g.since + master_down(g, prio):
            _set_state(sim, owner, st, g, MASTER, t)
    elif (g.preempt or prio == OWNER_PRIORITY) and me > m_prec \
            and t >= (g.up_since or t) + g.preempt_delay:
        _set_state(sim, owner, st, g, MASTER, t)


# ── GLBP forwarders ─────────────────────────────────────────────────────────

def _set_fwd(sim, owner, g: Group, f: Forwarder, new: str, t: float) -> None:
    if f.state == new:
        return
    old = f.state
    f.state, f.since = new, t
    f.changes += 1
    if ACTIVE in (old, new):
        sim.log_event(_device(owner).id, "GLBP", 6, "FWDSTATECHANGE",
                      f"{_log_name(g.iface)} Grp {g.number} Fwd {f.number} state {old} -> {new}")
    sim._fhrp_sent = True


def _settle_forwarders(sim, owner, st: FhrpState, g: Group, t: float) -> None:
    me = own_address(owner, g)
    iface = _device(owner).interfaces.get(g.iface)
    my_mac = iface.mac
    weight = effective_weighting(owner, st, g)
    if weight < lower_threshold(g):
        g.fwd_enabled = False
    elif weight >= upper_threshold(g):
        g.fwd_enabled = True
    # The forwarder assignment: the active gateway hands out numbers; the
    # others follow the list in its hellos.
    if g.state == ACTIVE:
        members = [(me, my_mac)] + sorted(((a, p.mac) for a, p in g.peers.items() if p.mac is not None),
                                          key=lambda m: int(m[0]))
        assigned = {f.owner for f in g.forwarders.values()}
        for addr, mac in members:
            if addr in assigned:
                continue
            free = [n for n in range(1, GLBP_MAX_FORWARDERS + 1) if n not in g.forwarders]
            if not free:
                break
            g.forwarders[free[0]] = Forwarder(number=free[0], owner=addr, owner_mac=mac, since=t)
            assigned.add(addr)
    else:
        active = _active_peer(g, t)
        if active is not None:
            listed = {n: (owner_ip, mac) for n, _state, owner_ip, mac in active[1].forwarders}
            for n, (owner_ip, mac) in listed.items():
                addr = IPv4Address(owner_ip)
                f = g.forwarders.get(n)
                if f is None or f.owner != addr:
                    g.forwarders[n] = Forwarder(number=n, owner=addr, owner_mac=MACAddress(mac), since=t)
    if g.virtual_ip is None:
        return
    for f in sorted(g.forwarders.values(), key=lambda f: f.number):
        holders = [a for a, p in g.peers.items()
                   if any(n == f.number and s == ACTIVE for n, s, _o, _m in p.forwarders)]
        if f.owner == me:
            if not g.fwd_enabled:
                f.ready_since = None
                _set_fwd(sim, owner, g, f, LISTEN, t)
                continue
            if f.ready_since is None:
                f.ready_since = t
            if not holders or t >= f.ready_since + GLBP_FWD_PREEMPT:
                _set_fwd(sim, owner, g, f, ACTIVE, t)
            continue
        owner_peer = g.peers.get(f.owner)
        owner_serves = owner_peer is not None and any(
            n == f.number and s == ACTIVE for n, s, _o, _m in owner_peer.forwarders)
        # The owner keeps its forwarder while it is alive and forwarding
        # (a newly assigned owner takes it up with its next hello).
        owner_keeps = owner_peer is not None and owner_peer.forwarding
        if owner_serves or owner_keeps or not g.fwd_enabled:
            _set_fwd(sim, owner, g, f, LISTEN, t)
            continue
        # The owner is gone (or its weighting fell below the lower
        # threshold): the member with the highest weighting, then the
        # highest address, takes the forwarder over.
        cands = [(p.weighting, int(a)) for a, p in g.peers.items()
                 if a != f.owner and p.weighting > 0 and p.forwarding]
        mine = (weight, int(me))
        if not cands or mine > max(cands):
            _set_fwd(sim, owner, g, f, ACTIVE, t)
        else:
            _set_fwd(sim, owner, g, f, LISTEN, t)


def _resign(sim, owner, g: Group, t: float) -> None:
    """
    The router gave the group up (interface shut, group removed): tell the
    others now, as HSRP's resign message and VRRP's priority 0
    advertisement do, so the standby takes over without waiting out the
    hold time.
    """
    me = own_address(owner, g)
    if me is None:
        return
    for _d, other, ost in _speakers(sim):
        if other is owner:
            continue
        for og in ost.groups.values():
            if (og.proto, og.number, og.family) != (g.proto, g.number, g.family) or me not in og.peers:
                continue
            if g.proto == VRRP:
                peer = og.peers[me]
                peer.hold = max(t - peer.heard, 0.0) + (256 - og.priority) / 256
            else:
                del og.peers[me]


# ---------------------------------------------------------------------------
# Lab time
# ---------------------------------------------------------------------------

def _speakers(sim) -> list:
    out = []
    for dev_id, owner in sorted(list(sim._routers.items()) + list(sim._switches.items())):
        if dev_id in sim._offline:
            continue
        st = owner.__dict__.get("fhrp")
        if st is not None and (st.groups or st.tracks):
            out.append((dev_id, owner, st))
    return out


def _sends(g: Group) -> bool:
    if g.proto == VRRP:
        return g.state == MASTER
    return g.state in _SPEAKING or (g.proto == GLBP and g.state == LISTEN and g.virtual_ip is not None)


def _next_event(speakers, after: float) -> Optional[float]:
    best = None

    def offer(x: Optional[float]) -> None:
        nonlocal best
        if x is not None and x > after and (best is None or x < best):
            best = x

    for _d, owner, st in speakers:
        for g in st.groups.values():
            if g.state == INIT:
                continue
            if _sends(g):
                offer(after if g.last_tx is None else g.last_tx + g.hello)
            if g.state in (LISTEN, SPEAK) and g.proto != VRRP:
                offer(g.since + g.hold)
            if g.state == BACKUP:
                offer(g.since + master_down(g, g.priority))
            for p in g.peers.values():
                offer(p.heard + p.hold)
            if g.preempt and g.up_since is not None:
                offer(g.up_since + g.preempt_delay)
            for f in g.forwarders.values():
                if f.ready_since is not None:
                    offer(f.ready_since + GLBP_FWD_PREEMPT)
    return best


def _sync_tracks(sim, owner, st: FhrpState, t: float) -> None:
    from simulator_core.naming import short_name
    device = _device(owner)
    for num in sorted(st.tracks):
        obj = st.tracks[num]
        iface = device.interfaces.get(obj.interface)
        up = iface is not None and _line_up(iface)
        if obj.kind == "ip routing":
            up = up and iface.ip_config is not None
        if obj.up is None:
            obj.up, obj.since = up, t
            continue
        if up != obj.up:
            sim.log_event(device.id, "TRACK", 6, "STATE",
                          f"{num} interface {short_name(obj.interface)} {obj.kind} "
                          f"{'Down' if up else 'Up'} -> {'Up' if up else 'Down'}")
            obj.up, obj.since = up, t
            obj.changes += 1


def _settle_all(sim, speakers, t: float) -> None:
    for _d, owner, st in speakers:
        for key in sorted(st.groups, key=_group_order):
            _settle(sim, owner, st, st.groups[key], t)


def _group_order(key: tuple) -> tuple:
    proto, iface, number, family = key
    return (iface, PROTOCOLS.index(proto), family, number)


def _round(sim, speakers, t: float) -> None:
    """Everything due at lab time *t*: groups move on, hellos go out and are delivered, until quiet."""
    sim._fhrp_now = t
    for _ in range(8):
        sim._fhrp_sent = False
        _settle_all(sim, speakers, t)
        for _d, owner, st in speakers:
            for key in sorted(st.groups, key=_group_order):
                g = st.groups[key]
                if _sends(g) and (g.last_tx is None or g.last_tx + g.hello <= t + 1e-9):
                    _send_hello(sim, owner, st, g)
                    g.last_tx = t
                    sim._fhrp_sent = True
        if not sim._fhrp_sent:
            break
        sim.run()
    sim._fhrp_now = None


def run(sim, exchange: bool = True) -> None:
    """
    Bring every group up to the current lab time.  With *exchange*, hellos
    due since the last run are sent and timers run; without it (a
    configuration or link change) groups only react to the change.
    """
    if getattr(sim, "_in_fhrp", False):
        return
    sim._in_fhrp = True
    try:
        now = sim.lab_time
        for dev_id in sim._offline:
            # A powered-off device keeps its configuration, not its roles.
            owner = sim._routers.get(dev_id) or sim._switches.get(dev_id)
            st = owner.__dict__.get("fhrp") if owner is not None else None
            if st is not None:
                for g in st.groups.values():
                    if g.state != INIT or g.peers or g.up_since is not None:
                        _reset(g)
        speakers = _speakers(sim)
        for _d, owner, st in speakers:
            _sync_tracks(sim, owner, st, now)
        start = getattr(sim, "_fhrp_clock", None)
        if not exchange:
            _round(sim, speakers, now)
            return
        if start is None:
            # First run: from when the earliest group came up.
            ups = [g.up_since for _d, _o, st in speakers for g in st.groups.values()
                   if g.up_since is not None]
            start = min(ups + [now])
            _round(sim, speakers, start)
        if now - start > MAX_CATCH_UP:
            shift = now - MAX_CATCH_UP - start
            for _d, _o, st in speakers:
                for g in st.groups.values():
                    g.since += shift
                    if g.last_tx is not None:
                        g.last_tx += shift
                    if g.up_since is not None:
                        g.up_since = min(g.up_since + shift, now)
                    for p in g.peers.values():
                        p.heard += shift
                    for f in g.forwarders.values():
                        if f.ready_since is not None:
                            f.ready_since += shift
            start = now - MAX_CATCH_UP
        t = start
        for _ in range(5000):
            nxt = _next_event(speakers, t)
            if nxt is None or nxt > now:
                break
            t = nxt
            _round(sim, speakers, t)
        _round(sim, speakers, now)
        sim._fhrp_clock = now
    finally:
        sim._in_fhrp = False


# ---------------------------------------------------------------------------
# Data plane
# ---------------------------------------------------------------------------

def _serving(g: Group) -> bool:
    if g.proto == HSRP:
        return g.state == ACTIVE
    if g.proto == VRRP:
        return g.state == MASTER
    return g.state == ACTIVE or any(f.state == ACTIVE for f in g.forwarders.values())


def owns_mac(owner, iface_name: str, mac: MACAddress) -> bool:
    """A frame to *mac* on *iface_name* is for this router: the virtual MAC of a group it serves."""
    st = peek(owner)
    if st is None:
        return False
    for g in st.on(iface_name):
        if g.proto == GLBP:
            if any(f.state == ACTIVE and virtual_mac(g, f.number) == mac for f in g.forwarders.values()):
                return True
        elif _serving(g) and virtual_mac(g) == mac:
            return True
    return False


def arp_answer(owner, iface_name: str, target: IPv4Address,
               requester: Optional[MACAddress] = None) -> Optional[MACAddress]:
    """The MAC to answer an ARP request for *target* with, when it is a virtual IP this router serves."""
    st = peek(owner)
    if st is None:
        return None
    for g in st.on(iface_name):
        if g.family != 4 or target not in ([g.virtual_ip] + list(g.secondary)):
            continue
        if g.proto != GLBP:
            if _serving(g):
                return virtual_mac(g)
            continue
        if g.state != ACTIVE:
            continue
        return _glbp_pick(owner, st, g, requester)
    return None


def is_glbp_mac(mac: MACAddress) -> bool:
    """A GLBP forwarder MAC (0007.b4xx.xxxx)."""
    return mac.value.startswith("00:07:b4")


def arp_frame_source(iface, vmac: MACAddress) -> MACAddress:
    """
    Who an ARP reply for a virtual IP comes from: the virtual MAC (HSRP,
    VRRP: switches learn it), or the active gateway's own MAC (GLBP: the
    reply hands out another router's forwarder MAC, which must not be
    learned on the gateway's port).
    """
    return iface.mac if is_glbp_mac(vmac) else vmac


def _glbp_pick(owner, st: FhrpState, g: Group, requester: Optional[MACAddress]) -> Optional[MACAddress]:
    """The forwarder the active gateway hands a host: round-robin, weighted or host-dependent."""
    active = []
    for f in sorted(g.forwarders.values(), key=lambda f: f.number):
        weight = None
        if f.state == ACTIVE:
            weight = effective_weighting(owner, st, g)
        else:
            for p in g.peers.values():
                if any(n == f.number and s == ACTIVE for n, s, _o, _m in p.forwarders):
                    weight = p.weighting
                    break
        if weight is not None:
            active.append((f, max(weight, 1)))
    if not active:
        return None
    if g.load_balancing == "host-dependent" and requester is not None:
        f = active[int(requester.value.replace(":", ""), 16) % len(active)][0]
    elif g.load_balancing == "weighted":
        def load(entry):
            f, w = entry
            return (g.lb_counts.get(f.number, 0) / w, f.number)
        f = min(active, key=load)[0]
        g.lb_counts[f.number] = g.lb_counts.get(f.number, 0) + 1
    else:
        f = active[g.rr % len(active)][0]
        g.rr += 1
    return virtual_mac(g, f.number)


def virtual_ips(owner) -> set:
    """IPv4 virtual addresses this router answers for (pings to the gateway address)."""
    st = peek(owner)
    if st is None:
        return set()
    out = set()
    for g in st.groups.values():
        if g.family == 4 and _serving(g) and g.virtual_ip is not None:
            out.add(g.virtual_ip)
            out.update(g.secondary)
    return out


def is_virtual_ip(owner, ip) -> bool:
    return ip in virtual_ips(owner)


def virtual_v6(owner, iface_name: str) -> dict:
    """IPv6 virtual addresses this router serves on *iface_name*: {address: virtual MAC}."""
    st = peek(owner)
    if st is None:
        return {}
    out = {}
    for g in st.on(iface_name):
        if g.family == 6 and _serving(g):
            for a in g.virtual_addresses():
                out[a] = virtual_mac(g)
    return out


def ra_source(owner, iface_name: str):
    """
    How RAs go out on *iface_name*: None as usual (no IPv6 group there),
    (virtual link-local, virtual MAC) when this router is active for an
    IPv6 group, or False when another router is (its RAs stand in for ours).
    """
    st = peek(owner)
    if st is None:
        return None
    groups = [g for g in st.on(iface_name) if g.family == 6]
    if not groups:
        return None
    for g in groups:
        if _serving(g) and g.virtual_ip is not None:
            return g.virtual_ip, virtual_mac(g)
    return False


def is_hello_group(dst) -> bool:
    return dst in (HSRP_V1_GROUP, HSRP_V2_GROUP, VRRP_GROUP, HSRP_V6_GROUP, VRRP_V6_GROUP)


# ---------------------------------------------------------------------------
# Trace serialisation
# ---------------------------------------------------------------------------

def message_to_dict(m) -> dict:
    from simulator_core.frames import GLBPMessage, HSRPMessage
    if isinstance(m, HSRPMessage):
        return {"kind": "hsrp", "version": m.version, "op": m.op, "state": m.state, "group": m.group,
                "priority": m.priority, "hello": m.hello, "hold": m.hold,
                "vip": str(m.vip) if m.vip is not None else None, "auth": m.auth, "summary": m.summary}
    if isinstance(m, GLBPMessage):
        return {"kind": "glbp", "group": m.group, "state": m.state, "priority": m.priority,
                "weighting": m.weighting, "hello": m.hello, "hold": m.hold,
                "vip": str(m.vip) if m.vip is not None else None,
                "forwarders": [list(f) for f in m.forwarders], "auth": m.auth,
                "forwarding": m.forwarding, "summary": m.summary}
    return {"kind": "vrrp", "version": m.version, "group": m.group, "priority": m.priority,
            "interval": m.interval, "vips": [str(v) for v in m.vips], "auth": m.auth,
            "summary": m.summary}


def message_from_dict(d: dict):
    from ipaddress import ip_address
    from simulator_core.frames import GLBPMessage, HSRPMessage, VRRPMessage
    vip = ip_address(d["vip"]) if d.get("vip") else None
    if d["kind"] == "hsrp":
        return HSRPMessage(version=d["version"], op=d["op"], state=d["state"], group=d["group"],
                           priority=d["priority"], hello=d["hello"], hold=d["hold"], vip=vip,
                           auth=d.get("auth", ""))
    if d["kind"] == "glbp":
        return GLBPMessage(group=d["group"], state=d["state"], priority=d["priority"],
                           weighting=d["weighting"], hello=d["hello"], hold=d["hold"], vip=vip,
                           forwarders=tuple(tuple(f) for f in d.get("forwarders", [])),
                           auth=d.get("auth", ""), forwarding=d.get("forwarding", True))
    return VRRPMessage(version=d["version"], group=d["group"], priority=d["priority"],
                       interval=d["interval"], vips=tuple(ip_address(v) for v in d.get("vips", [])),
                       auth=d.get("auth", ""))


def protocol_name(m) -> str:
    from simulator_core.frames import GLBPMessage, HSRPMessage
    if isinstance(m, HSRPMessage):
        return "HSRP"
    return "GLBP" if isinstance(m, GLBPMessage) else "VRRP"

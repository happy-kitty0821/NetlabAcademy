"""
simulator_core.l3.ospfv3
~~~~~~~~~~~~~~~~~~~~~~~~
OSPFv3 (RFC 5340) for IPv6 on routers and multilayer switches.

It runs the way OSPFv2 does here (l3/ospf.py, which is not changed):
hellos are real packets, neighbours form from them, DR / BDR are elected
on broadcast links, and the database exchange is instantaneous.  The
helpers that do not depend on the address family come from l3/ospf.py:
the configuration classes, router-ID choice, interface cost and timers,
the DR / BDR election, network components and Dijkstra.

What differs from OSPFv2:

- enabled per interface ("ipv6 ospf <pid> area <area>"), there are no
  network statements; "ipv6 router ospf <pid>" holds the process settings;
- hellos go from the interface's link-local address to FF02::5 (MAC
  33:33:00:00:00:05), hop limit 1, IPv6 next header 89;
- neighbours, DR and BDR are known by router ID, and each router names
  its end of a link with an interface ID;
- topology and prefixes are separate: router and network LSAs say who is
  connected to whom, intra-area-prefix LSAs carry the global prefixes
  (link-local addresses are never advertised; a loopback as /128 unless
  "ipv6 ospf network point-to-point");
- next hops are the neighbours' link-local addresses;
- the router ID is a 32-bit number picked from the IPv4 addresses as for
  OSPFv2; a router without any must be given one ("router-id").

Routes go into the IPv6 routing table (l3/ipv6.py) as O, OI, OE1, OE2,
ON1 and ON2 at distance 110.  Areas: backbone, normal, stub, totally
stubby, NSSA and totally NSSA.

The advanced features work as OSPFv2's do (see l3/ospf.py), with IPv6
prefixes:

- ``redistribute connected | static`` and ``default-information originate``;
- NSSA (RFC 3101): type-7 LSAs (ON1 / ON2) inside the area, translated to
  type 5 by the NSSA ABR with the highest router ID;
- ``area range`` on ABRs and ``summary-prefix`` on ASBRs, with Null0
  discard routes (``discard-route``);
- virtual links: unicast hellos from a global address of the ABR in the
  transit area to one of the far end's, routed through the transit area;
- ``distribute-list prefix-list`` in and out, ``area filter-list prefix``,
  with IPv6 prefix lists (l3/prefix_list.py);
- an IPv6 MTU mismatch (``ipv6 mtu``) leaves neighbours in EXSTART /
  EXCHANGE unless ``ipv6 ospf mtu-ignore``.

Not modelled: IPsec authentication, instance IDs and address families,
forwarding addresses, route-maps, max-metric and LSA throttling.

No host I/O, no sockets, no subprocess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address, IPv6Network
from typing import TYPE_CHECKING, Any, Optional

from simulator_core.addresses import MACAddress
from simulator_core.l3 import ospf as V2
from simulator_core.l3.ospf import (BROADCAST, DOWN, EXCHANGE, EXSTART, FULL, INIT, LOOPBACK, P2P,
                                    TWO_WAY, VIRTUAL, ZERO, AreaCfg, IfaceCfg, OSPFState, Process)

if TYPE_CHECKING:
    from simulator_core.frames import OSPFv3Hello

ALL_SPF_ROUTERS = IPv6Address("FF02::5")
OSPF_MAC = MACAddress("33:33:00:00:00:05")
DEFAULT_ROUTE = IPv6Network("::/0")
DISTANCE = 110
FACILITY = "OSPFv3"
DEFAULT_MTU = 1500
VL_HOP_LIMIT = 64            # virtual-link hellos are routed, unicast

__all__ = ["AreaCfg", "IfaceCfg", "OSPFState", "Process", "state_of", "has_ospf", "run",
           "receive", "receive_virtual", "remove_process", "reset_process", "iface_id"]


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

@dataclass
class Neighbor:
    """A neighbour on one link.  ``ip`` is its router ID: DR / BDR are router IDs in OSPFv3."""
    rid: IPv4Address
    ip: IPv4Address
    ll: IPv6Address
    iface_id: int
    priority: int
    state: str
    dr: IPv4Address = ZERO
    bdr: IPv4Address = ZERO
    last_heard: float = 0.0
    since: float = 0.0


@dataclass
class OspfIface:
    """
    An interface running OSPFv3.  ``addr`` is this router's ID (what the
    DR / BDR election compares), ``ll`` its link-local address.
    """
    name: str
    area: int
    addr: IPv4Address
    ll: IPv6Address
    iface_id: int
    kind: str
    passive: bool
    sig: tuple
    up_since: float
    prefixes: tuple = ()
    cost: int = 1
    hello: int = 10
    dead: int = 40
    priority: int = 1
    state: str = "DOWN"         # WAITING | DR | BDR | DROTHER | P2P | LOOPBACK
    dr: IPv4Address = ZERO
    bdr: IPv4Address = ZERO
    wait_until: Optional[float] = None
    last_tx: Optional[float] = None
    backup_seen: bool = False
    elect: bool = False
    neighbors: dict = field(default_factory=dict)       # rid -> Neighbor
    mtu: int = DEFAULT_MTU                               # the interface's IPv6 MTU
    vlink: Optional[tuple] = None                        # virtual link: (transit area, peer rid)
    peer_addr: Optional[IPv6Address] = None              # virtual link: the far end's global address

    def dr_iface_id(self) -> Optional[int]:
        """The DR's interface ID on this link (its network LSA's link state ID)."""
        if self.dr == ZERO:
            return None
        if self.dr == self.addr:
            return self.iface_id
        nbr = self.neighbors.get(self.dr)
        return nbr.iface_id if nbr is not None else None


def state_of(owner) -> OSPFState:
    """The device's OSPFv3 state, created on first use."""
    st = owner.__dict__.get("ospfv3")
    if st is None:
        st = owner.__dict__["ospfv3"] = OSPFState()
    return st


def has_ospf(owner) -> bool:
    st = owner.__dict__.get("ospfv3")
    return st is not None and bool(st.processes)


def _device_id(owner) -> str:
    return owner._device.id


def iface_id(owner, name: str) -> int:
    """An interface's ID, as IOS numbers them: its place among the device's interfaces."""
    names = list(owner._device.interfaces)
    return names.index(name) + 1 if name in names else 0


def _stack(owner):
    return getattr(owner, "ipv6", None)


def ipv6_mtu(iface) -> int:
    """The interface's IPv6 MTU: ``ipv6 mtu``, else ``mtu``, else 1500."""
    return getattr(iface, "ipv6_mtu", None) or getattr(iface, "mtu", None) or DEFAULT_MTU


def _eligible(owner) -> dict:
    """Interfaces that can run OSPFv3 now: IPv6 up on a routed interface, unicast routing on."""
    from simulator_core.l3 import ipv6 as V6
    stack = _stack(owner)
    if stack is None or not stack.unicast_routing:
        return {}
    return {name: iface for name, iface in stack._ifaces()
            if V6.usable(iface) and V6.is_active(iface)}


def _prefixes(iface, kind: str, cfg: Optional[IfaceCfg]) -> tuple:
    """The global prefixes an interface advertises (a loopback's addresses as /128)."""
    from simulator_core.l3 import ipv6 as V6
    whole = kind != LOOPBACK or (cfg is not None and cfg.network == "point-to-point")
    out = set()
    for a in V6.global_addresses(iface):
        out.add(a.network if whole else IPv6Network(f"{a.address}/128"))
    return tuple(sorted(out, key=lambda n: (int(n.network_address), n.prefixlen)))


# ---------------------------------------------------------------------------
# Logging and adjacency changes
# ---------------------------------------------------------------------------

def _log_adj(sim, owner, proc: Process, oi: OspfIface, nbr: Neighbor,
             old: str, new: str, reason: str) -> None:
    from simulator_core.naming import long_name
    if not proc.log_adj:
        return
    if not proc.log_detail and FULL not in (old, new) and new != DOWN:
        return
    if not proc.log_detail and new == DOWN and old != FULL:
        return
    sim.log_event(_device_id(owner), FACILITY, 5, "ADJCHG",
                  f"Process {proc.pid}, Nbr {nbr.rid} on {long_name(oi.name)} "
                  f"from {old} to {new}, {reason}")


def _dirty(sim) -> None:
    sim._ospfv3_dirty = True


def _set_state(sim, owner, proc, oi, nbr, new: str, reason: str, now: float) -> None:
    old = nbr.state
    if old == new:
        return
    if new == FULL and proc.log_detail:
        for a, b, why in (("2WAY", "EXSTART", "AdjOK?"), ("EXSTART", "EXCHANGE", "Negotiation Done"),
                          ("EXCHANGE", "LOADING", "Exchange Done")):
            _log_adj(sim, owner, proc, oi, nbr, a, b, why)
    if new == FULL:
        old = "LOADING"
    nbr.state = new
    nbr.since = now
    _dirty(sim)
    _log_adj(sim, owner, proc, oi, nbr, old, new, reason)


def _drop_neighbor(sim, owner, proc, oi, rid, reason: str) -> None:
    nbr = oi.neighbors.pop(rid, None)
    if nbr is None:
        return
    _log_adj(sim, owner, proc, oi, nbr, nbr.state, DOWN, f"Neighbor Down: {reason}")
    oi.elect = True
    _dirty(sim)


def _iface_down(sim, owner, proc, oi, reason: str) -> None:
    for rid in sorted(oi.neighbors):
        _drop_neighbor(sim, owner, proc, oi, rid, reason)


def reset_process(sim, owner, proc: Process, reason: str = "Adjacency forced to reset") -> None:
    """Drop every adjacency and forget run-time state (``clear ipv6 ospf process``)."""
    for oi in proc.ifaces.values():
        _iface_down(sim, owner, proc, oi, reason)
    proc.clear_runtime()


def remove_process(sim, owner, pid: int) -> None:
    """``no ipv6 router ospf <pid>``: adjacencies down, routes withdrawn, interfaces detached."""
    st = state_of(owner)
    proc = st.processes.pop(pid, None)
    if proc is None:
        return
    for oi in proc.ifaces.values():
        _iface_down(sim, owner, proc, oi, "Interface down or detached")
    for name in [n for n, cfg in st.iface_cfg.items() if cfg.process == pid]:
        st.iface_cfg[name].process = st.iface_cfg[name].area = None
        if st.iface_cfg[name].is_default():
            del st.iface_cfg[name]
    _install(owner, proc, {})


# ---------------------------------------------------------------------------
# Synchronising with the configuration
# ---------------------------------------------------------------------------

def _sync(sim, owner, st: OSPFState, now: float) -> None:
    """Bring the processes' interfaces in line with the configuration and link states."""
    from simulator_core.l3 import ipv6 as V6
    eligible = _eligible(owner)
    used_rids: list[IPv4Address] = []
    for pid in sorted(st.processes):
        proc = st.processes[pid]
        want = V2.pick_router_id(owner, proc, used_rids)
        if proc.router_id is None or (
                want is not None and want != proc.router_id
                and proc.router_id_cfg is not None and proc.neighbor_count() == 0):
            if proc.router_id is not None:
                for oi in proc.ifaces.values():
                    _iface_down(sim, owner, proc, oi, "Adjacency forced to reset")
                proc.ifaces.clear()
            proc.router_id = want
            if want is not None and proc.started_at is None:
                proc.started_at = now
        if proc.router_id is None:
            for oi in proc.ifaces.values():
                _iface_down(sim, owner, proc, oi, "Interface down or detached")
            proc.ifaces.clear()
            continue
        used_rids.append(proc.router_id)
        wanted = {}
        for name in sorted(eligible):
            cfg = st.iface_cfg.get(name)
            if cfg is not None and cfg.process == pid and cfg.area is not None:
                wanted[name] = (cfg.area, eligible[name])
        for name in list(proc.ifaces):
            vl = proc.ifaces[name]
            if vl.kind == VIRTUAL:
                # Virtual links come and go with their transit path (compute());
                # here only with their configuration.
                if vl.vlink not in proc.vlinks or not proc.area_cfg(vl.vlink[0]).normal:
                    _iface_down(sim, owner, proc, proc.ifaces.pop(name), "Interface down or detached")
                else:
                    vl.hello, vl.dead = proc.vlinks[vl.vlink].hello, proc.vlinks[vl.vlink].dead
                continue
            if name not in wanted:
                _iface_down(sim, owner, proc, proc.ifaces.pop(name), "Interface down or detached")
        for name, (area, iface) in wanted.items():
            cfg = st.iface_cfg.get(name)
            kind = V2.iface_kind(cfg, iface)
            passive = proc.is_passive(name)
            ll = V6.link_local(iface)
            sig = (area, ll, kind, passive, proc.router_id)
            oi = proc.ifaces.get(name)
            if oi is not None and oi.sig != sig:
                _iface_down(sim, owner, proc, oi, "Interface down or detached")
                oi = None
            if oi is None:
                oi = OspfIface(name=name, area=area, addr=proc.router_id, ll=ll,
                               iface_id=iface_id(owner, name), kind=kind, passive=passive,
                               sig=sig, up_since=now)
                proc.ifaces[name] = oi
                if kind == LOOPBACK:
                    oi.state = "LOOPBACK"
                elif kind == P2P:
                    oi.state = "P2P"
            prefixes = _prefixes(iface, kind, cfg)
            if prefixes != oi.prefixes:
                oi.prefixes = prefixes
                _dirty(sim)
            oi.cost = V2.iface_cost(proc, cfg, iface)
            oi.mtu = ipv6_mtu(iface)
            oi.hello, oi.dead = V2.timers(cfg)
            oi.priority = cfg.priority if cfg is not None else 1
            if kind == BROADCAST and oi.state == "DOWN":
                if oi.priority == 0:
                    oi.state = "DROTHER"
                else:
                    oi.state = "WAITING"
                    oi.wait_until = now + oi.dead


# ---------------------------------------------------------------------------
# Hellos
# ---------------------------------------------------------------------------

def _hello(proc: Process, oi: OspfIface) -> "OSPFv3Hello":
    from simulator_core.frames import OSPFv3Hello
    p2p = oi.kind in (P2P, VIRTUAL)
    return OSPFv3Hello(
        router_id=proc.router_id, area=oi.area, iface_id=oi.iface_id, hello=oi.hello,
        dead=oi.dead, priority=oi.priority, dr=ZERO if p2p else oi.dr,
        bdr=ZERO if p2p else oi.bdr, neighbors=tuple(sorted(oi.neighbors)),
        stub=proc.area_cfg(oi.area).stub, nssa=proc.area_cfg(oi.area).nssa,
    )


def _send_hello(sim, owner, proc: Process, oi: OspfIface) -> None:
    from simulator_core.frames import IPv6Packet
    stack = _stack(owner)
    if stack is not None and oi.kind == VIRTUAL:
        # A virtual link's hello is unicast to the far end's global address
        # and routed through the transit area like any packet the router sends.
        if oi.peer_addr is not None:
            stack.send(IPv6Packet(src=oi.ll, dst=oi.peer_addr, next_header=IPv6Packet.NEXT_HEADER_OSPF,
                                  hop_limit=VL_HOP_LIMIT, payload=_hello(proc, oi)))
        return
    if stack is None or oi.name not in owner._device.interfaces:
        return
    pkt = IPv6Packet(src=oi.ll, dst=ALL_SPF_ROUTERS, next_header=IPv6Packet.NEXT_HEADER_OSPF,
                     hop_limit=1, payload=_hello(proc, oi))
    stack._transmit(oi.name, OSPF_MAC, pkt)


def _rate_log(sim, owner, proc: Process, key: tuple, severity: int, mnemonic: str, text: str) -> None:
    if key in proc.logged:
        return
    proc.logged.add(key)
    sim.log_event(_device_id(owner), FACILITY, severity, mnemonic, text)


def _trigger(sim, owner, proc: Process, iface_name: str) -> None:
    trig = getattr(sim, "_ospfv3_triggered", None)
    if trig is not None:
        trig.add((id(owner), proc.pid, iface_name))


def receive(sim, owner, iface_name: str, src: IPv6Address, hello: "OSPFv3Hello") -> None:
    """A hello arrived on *iface_name* from link-local address *src*."""
    from simulator_core.l3 import ipv6 as V6
    from simulator_core.naming import long_name
    st = owner.__dict__.get("ospfv3")
    if st is None:
        return
    proc = st.process_of_iface(iface_name)
    if proc is None or proc.router_id is None:
        return
    oi = proc.ifaces[iface_name]
    if oi.passive or oi.kind == LOOPBACK:
        return
    now = getattr(sim, "_ospfv3_now", None)
    now = sim.lab_time if now is None else now
    where = long_name(iface_name)
    if hello.router_id == proc.router_id:
        if src != oi.ll:
            _rate_log(sim, owner, proc, ("dup", iface_name, src), 4, "DUP_RTRID_NBR",
                      f"OSPFv3 detected duplicate router-id {hello.router_id} from "
                      f"{V6.fmt(src)} on interface {where}")
        return
    if hello.area != oi.area:
        what = ("mismatched area ID, from backbone area must be virtual-link but not found"
                if hello.area == 0 else "mismatched area ID")
        _rate_log(sim, owner, proc, ("area", iface_name, src, hello.area), 4, "ERRRCV",
                  f"Received invalid packet: {what} from {V6.fmt(src)}, {where}")
        return
    if hello.hello != oi.hello or hello.dead != oi.dead:
        return
    if hello.stub != proc.area_cfg(oi.area).stub or hello.nssa != proc.area_cfg(oi.area).nssa:
        return
    _hear(sim, owner, proc, oi, src, hello, now)


def receive_virtual(sim, owner, src: IPv6Address, hello: "OSPFv3Hello") -> None:
    """A unicast hello for one of this router's global addresses: a virtual-link neighbour."""
    st = owner.__dict__.get("ospfv3")
    if st is None or hello.area != 0:
        return
    now = getattr(sim, "_ospfv3_now", None)
    now = sim.lab_time if now is None else now
    for pid in sorted(st.processes):
        proc = st.processes[pid]
        if proc.router_id is None or hello.router_id == proc.router_id:
            continue
        for oi in proc.ifaces.values():
            if oi.kind != VIRTUAL or oi.vlink[1] != hello.router_id:
                continue
            if hello.hello != oi.hello or hello.dead != oi.dead:
                return
            _hear(sim, owner, proc, oi, src, hello, now)
            return


def _hear(sim, owner, proc: Process, oi: OspfIface, src: IPv6Address, hello, now: float) -> None:
    """A hello that passed the checks: the neighbour's state moves on."""
    iface_name = oi.name
    nbr = oi.neighbors.get(hello.router_id)
    if nbr is None:
        nbr = Neighbor(rid=hello.router_id, ip=hello.router_id, ll=src, iface_id=hello.iface_id,
                       priority=hello.priority, state=INIT, dr=hello.dr, bdr=hello.bdr,
                       last_heard=now, since=now)
        oi.neighbors[hello.router_id] = nbr
        _log_adj(sim, owner, proc, oi, nbr, DOWN, INIT, "Received Hello")
        _trigger(sim, owner, proc, iface_name)
    before = (nbr.priority, nbr.dr, nbr.bdr, nbr.ll, nbr.iface_id)
    nbr.ll, nbr.iface_id = src, hello.iface_id
    nbr.priority, nbr.dr, nbr.bdr = hello.priority, hello.dr, hello.bdr
    nbr.last_heard = now
    if proc.router_id in hello.neighbors:
        if nbr.state == INIT:
            _set_state(sim, owner, proc, oi, nbr, TWO_WAY, "2-Way Received", now)
            oi.elect = True
            _trigger(sim, owner, proc, iface_name)
    elif nbr.state in (TWO_WAY, FULL):
        _set_state(sim, owner, proc, oi, nbr, INIT, "1-Way", now)
        oi.elect = True
    if before != (nbr.priority, nbr.dr, nbr.bdr, nbr.ll, nbr.iface_id):
        _dirty(sim)
    if oi.kind == BROADCAST:
        rid = hello.router_id
        if (oi.state == "WAITING" and V2._ORDER[nbr.state] >= 2
                and (hello.bdr == rid or (hello.dr == rid and hello.bdr == ZERO))):
            oi.backup_seen = True
        if before[:3] != (nbr.priority, nbr.dr, nbr.bdr) and V2._ORDER[nbr.state] >= 2:
            oi.elect = True


# ---------------------------------------------------------------------------
# Elections, adjacencies and timers
# ---------------------------------------------------------------------------

def _adjacencies(sim, owner, proc: Process, oi: OspfIface, now: float) -> None:
    for nbr in list(oi.neighbors.values()):
        if V2._ORDER[nbr.state] < 2:
            continue
        if oi.kind in (P2P, VIRTUAL):
            adjacent = True
        elif oi.state == "WAITING":
            adjacent = False
        else:
            adjacent = oi.state in ("DR", "BDR") or nbr.rid in (oi.dr, oi.bdr)
        if adjacent and nbr.state in (TWO_WAY, EXSTART, EXCHANGE):
            stuck = _dbd_stuck(sim, proc, oi, nbr)
            if stuck is None:
                _set_state(sim, owner, proc, oi, nbr, FULL, "Loading Done", now)
                continue
            if nbr.state == TWO_WAY:
                _set_state(sim, owner, proc, oi, nbr, EXSTART, "AdjOK?", now)
            if stuck == EXCHANGE and nbr.state == EXSTART:
                _set_state(sim, owner, proc, oi, nbr, EXCHANGE, "Negotiation Done", now)
            if nbr.state == EXCHANGE and now - nbr.since >= V2.EXCHANGE_GIVE_UP:
                # Database descriptions retransmitted and never acknowledged.
                from simulator_core.naming import long_name
                oi.neighbors.pop(nbr.rid, None)
                oi.elect = True
                _dirty(sim)
                if proc.log_adj:
                    sim.log_event(_device_id(owner), FACILITY, 5, "ADJCHG",
                                  f"Process {proc.pid}, Nbr {nbr.rid} on {long_name(oi.name)} "
                                  f"from EXCHANGE to DOWN, Neighbor Down: Too many retransmissions")
        elif not adjacent and V2._ORDER[nbr.state] > V2._ORDER[TWO_WAY]:
            _set_state(sim, owner, proc, oi, nbr, TWO_WAY, "AdjOK?", now)


def _dbd_stuck(sim, proc: Process, oi: OspfIface, nbr: Neighbor) -> Optional[str]:
    """
    How far the database exchange with *nbr* gets (l3/ospf.py ``_dbd_stuck``):
    a router drops database descriptions announcing a larger IPv6 MTU than
    its interface's, unless "ipv6 ospf mtu-ignore".  None when it completes,
    else EXSTART or EXCHANGE: where this router is stuck.
    """
    if oi.kind == VIRTUAL:
        return None                     # virtual links carry MTU 0
    peer = mine_cfg = None
    for _d, _o, st in _speakers(sim):
        for p in st.processes.values():
            if p is proc:
                mine_cfg = st.iface_cfg.get(oi.name)
            if p.router_id != nbr.rid:
                continue
            for other in p.ifaces.values():
                if other.ll == nbr.ll and other.kind != VIRTUAL:
                    peer = (st, other)
    if peer is None:
        return None
    peer_st, peer_oi = peer
    peer_cfg = peer_st.iface_cfg.get(peer_oi.name)
    reject_me = peer_oi.mtu > oi.mtu and not (mine_cfg is not None and mine_cfg.mtu_ignore)
    reject_peer = oi.mtu > peer_oi.mtu and not (peer_cfg is not None and peer_cfg.mtu_ignore)
    if not (reject_me or reject_peer):
        return None
    if reject_me:
        return EXSTART
    return EXCHANGE if int(proc.router_id) < int(nbr.rid) else EXSTART


def _settle(sim, owner, proc: Process, oi: OspfIface, now: float) -> None:
    for rid, nbr in sorted(oi.neighbors.items()):
        if now - nbr.last_heard >= oi.dead:
            _drop_neighbor(sim, owner, proc, oi, rid, "Dead timer expired")
    if oi.kind == BROADCAST:
        if oi.state == "WAITING" and (oi.backup_seen or (oi.wait_until is not None
                                                          and now >= oi.wait_until)):
            oi.wait_until = None
            oi.backup_seen = False
            V2._elect(proc, oi)
            _dirty(sim)
        elif oi.elect and oi.state != "WAITING":
            roles = (oi.dr, oi.bdr, oi.state)
            V2._elect(proc, oi)
            if roles != (oi.dr, oi.bdr, oi.state):
                _dirty(sim)
    oi.elect = False
    _adjacencies(sim, owner, proc, oi, now)


# ---------------------------------------------------------------------------
# Running OSPFv3 on lab time
# ---------------------------------------------------------------------------

def _speakers(sim) -> list[tuple[str, Any, OSPFState]]:
    out = []
    for dev_id, owner in sorted(list(sim._routers.items()) + list(sim._switches.items())):
        if dev_id in sim._offline:
            continue
        st = owner.__dict__.get("ospfv3")
        if st is not None and st.processes and _stack(owner) is not None:
            out.append((dev_id, owner, st))
    return out


def _round(sim, speakers, t: float) -> None:
    """Everything due at lab time *t*: hellos out, received, then timers and elections."""
    sim._ospfv3_now = t
    sim._ospfv3_triggered = set()
    sent = False
    for _d, owner, st in speakers:
        for proc in st.processes.values():
            if proc.router_id is None:
                continue
            for oi in proc.ifaces.values():
                if oi.passive or oi.kind == LOOPBACK:
                    continue
                due = oi.up_since if oi.last_tx is None else oi.last_tx + oi.hello
                if due <= t:
                    _send_hello(sim, owner, proc, oi)
                    oi.last_tx = t
                    sent = True
    if sent:
        sim.run()
    for _ in range(3):
        trig = sim._ospfv3_triggered
        if not trig:
            break
        sim._ospfv3_triggered = set()
        for _d, owner, st in speakers:
            for proc in st.processes.values():
                for oi in proc.ifaces.values():
                    if (id(owner), proc.pid, oi.name) in trig and not oi.passive:
                        _send_hello(sim, owner, proc, oi)
        sim.run()
    for _d, owner, st in speakers:
        for proc in st.processes.values():
            for oi in proc.ifaces.values():
                _settle(sim, owner, proc, oi, t)
    if getattr(sim, "_ospfv3_dirty", False):
        sim._ospfv3_dirty = False
        compute(sim, speakers, t)
    sim._ospfv3_now = None
    sim._ospfv3_triggered = None


def run(sim, exchange: bool = True) -> None:
    """Bring OSPFv3 up to the current lab time (see l3/ospf.py ``run``)."""
    now = sim.lab_time
    speakers = _speakers(sim)
    for _d, owner, st in speakers:
        _sync(sim, owner, st, now)
    if exchange and speakers:
        start = getattr(sim, "_ospfv3_clock", None)
        if start is None:
            ups = [oi.up_since for _d, _o, st in speakers for p in st.processes.values()
                   for oi in p.ifaces.values()]
            start = min(ups + [now])
        if now - start > V2.MAX_CATCH_UP:
            shift = now - V2.MAX_CATCH_UP - start
            for _d, _o, st in speakers:
                for proc in st.processes.values():
                    for oi in proc.ifaces.values():
                        if oi.last_tx is not None:
                            oi.last_tx += shift
                        if oi.wait_until is not None:
                            oi.wait_until += shift
                        oi.up_since = min(oi.up_since + shift, now)
                        for nbr in oi.neighbors.values():
                            nbr.last_heard += shift
            start = now - V2.MAX_CATCH_UP
        t = start
        for _ in range(2000):
            nxt = V2._next_event(speakers, t)
            if nxt is None or nxt > now:
                break
            t = nxt
            _round(sim, speakers, t)
    if exchange:
        sim._ospfv3_clock = now
    else:
        for _d, owner, st in speakers:
            for proc in st.processes.values():
                for oi in proc.ifaces.values():
                    if oi.elect:
                        _settle(sim, owner, proc, oi, now)
    if speakers:
        compute(sim, speakers, now)
    # Devices whose OSPFv3 stopped keep no OSPFv3 routes.
    active = {id(o) for _d, o, _s in speakers}
    for dev_id, owner in list(sim._routers.items()) + list(sim._switches.items()):
        st = owner.__dict__.get("ospfv3")
        if st is None or id(owner) in active:
            continue
        for proc in st.processes.values():
            for oi in proc.ifaces.values():
                _iface_down(sim, owner, proc, oi, "Interface down or detached")
            proc.ifaces.clear()
            proc.routes = {}
        stack = _stack(owner)
        if stack is not None and stack.ospf_routes:
            stack.ospf_routes = []
            stack.rebuild_routes()


# ---------------------------------------------------------------------------
# Link-state database and SPF
# ---------------------------------------------------------------------------

def _dr_key(oi: OspfIface) -> Optional[tuple]:
    did = oi.dr_iface_id()
    return None if did is None else (oi.dr, did)


def _router_lsa(node, area: int) -> dict:
    """
    Topology links (for Dijkstra, the shapes l3/ospf.py ``_spf`` reads)
    and the prefixes this router advertises itself in *area*.
    """
    proc = node.proc
    links, prefixes = [], []
    for oi in sorted(proc.ifaces.values(), key=lambda o: o.name):
        if oi.area != area:
            continue
        if oi.kind == VIRTUAL:
            for n in sorted(oi.neighbors.values(), key=lambda n: n.rid):
                if n.state == FULL:
                    links.append(("virtual", n.rid, oi.ll, oi.cost, oi.name, n.ll))
            continue
        own = [(p, oi.cost, oi.name) for p in oi.prefixes]
        if oi.kind == LOOPBACK:
            prefixes += own
            continue
        full = [n for n in oi.neighbors.values() if n.state == FULL]
        if oi.kind == P2P:
            for n in sorted(full, key=lambda n: n.rid):
                links.append(("p2p", n.rid, oi.ll, oi.cost, oi.name, n.ll, oi.iface_id, n.iface_id))
            prefixes += own
            continue
        dr_full = (oi.state == "DR" and full) or any(n.rid == oi.dr for n in full)
        key = _dr_key(oi)
        if dr_full and key is not None:
            links.append(("transit", key, oi.ll, oi.cost, oi.name, oi.prefixes, oi.iface_id))
        else:
            prefixes += own
    # V-bit: an up virtual link crosses this (transit) area.
    vlink = any(oi.kind == VIRTUAL and oi.vlink[0] == area
                and any(n.state == FULL for n in oi.neighbors.values())
                for oi in proc.ifaces.values())
    return {"links": links, "prefixes": prefixes, "abr": proc.is_abr, "asbr": proc.is_asbr,
            "vlink": vlink}


def _intra(root: IPv4Address, rlsa: dict, nlsa: dict, vhops: Optional[dict] = None) -> tuple[dict, dict]:
    """(prefix -> (cost, hops, adv router), router id -> (cost, hops, lsa)) in one area."""
    dist, hops = V2._spf(root, rlsa, nlsa, vhops)
    routes: dict = {}
    routers: dict = {}
    for v, d in dist.items():
        if v[0] == "N":
            net = nlsa[v[1]]
            for p in net[0]:
                V2._add_route(routes, p, d, hops[v], net[2])
        else:
            lsa = rlsa.get(v[1], {})
            routers[v[1]] = (d, hops[v], lsa)
            for p, cost, name in lsa.get("prefixes", []):
                nh = {(None, name)} if v[1] == root else hops[v]
                V2._add_route(routes, p, d + cost, nh, v[1])
    return routes, routers


def _externals(node) -> tuple[list, dict]:
    """
    (prefix, metric, type) of the external LSAs *node* originates
    (``redistribute``, ``default-information originate``), after
    ``distribute-list out`` and ``summary-prefix``; and the summaries'
    discard routes.
    """
    proc, owner = node.proc, node.owner
    stack = _stack(owner)
    if stack is None:
        return [], {}
    out = []
    ospf_ifaces = set(proc.ifaces)
    for kind, code in (("connected", "C"), ("static", "S")):
        opts = proc.redistribute.get(kind)
        if opts is None:
            continue
        for r in stack.routes.routes:
            if r.code != code or r.network.prefixlen == 0:
                continue
            if code == "C" and r.interface in ospf_ifaces:
                continue                    # already an OSPFv3 prefix
            if not (V2.list_permits(owner, proc.dist_out.get(kind), r.network, ("out", proc.pid))
                    and V2.list_permits(owner, proc.dist_out.get(""), r.network, ("out", proc.pid))):
                continue
            out.append((r.network, opts.get("metric") or V2.EXTERNAL_METRIC, opts.get("metric_type") or 2))
    di = proc.default_info
    if di is not None:
        has_default = any(r.network.prefixlen == 0 and not r.code.startswith("O")
                          for r in stack.routes._routes)
        if di.get("always") or has_default:
            out.append((DEFAULT_ROUTE, di.get("metric") or V2.DEFAULT_INFO_METRIC,
                        di.get("metric_type") or 2))
    seen: dict = {}
    for p, m, t in out:
        seen.setdefault(p, (p, m, t))
    return V2._summarize(proc, list(seen.values()))


def vl_name(proc: Process, key: tuple) -> str:
    """IOS numbers OSPFv3 virtual links OSPFv3_VL0, OSPFv3_VL1, ... in the process."""
    return f"OSPFv3_VL{sorted(proc.vlinks).index(key)}" if key in proc.vlinks else "OSPFv3_VL?"


def _global_in_area(node, area: int, prefer: Optional[str] = None) -> Optional[IPv6Address]:
    """A global address of *node* on one of its interfaces in *area* (*prefer*'s first)."""
    from simulator_core.l3 import ipv6 as V6
    stack = _stack(node.owner)
    if stack is None:
        return None
    ifaces = dict(stack._ifaces())
    names = sorted(n for n, oi in node.proc.ifaces.items() if oi.area == area and oi.kind != VIRTUAL)
    if prefer in names:
        names.remove(prefer)
        names.insert(0, prefer)
    for name in names:
        iface = ifaces.get(name)
        found = V6.global_addresses(iface) if iface is not None else []
        if found:
            return found[0].address
    return None


def _virtual_links(sim, nodes, i: int, intra: dict, comp: dict, now: float) -> tuple[dict, bool]:
    """
    Bring node *i*'s virtual links in line with their transit areas (see
    l3/ospf.py ``_virtual_links``): a link is up while the far end is
    reachable inside the transit area; its hellos go from a global address
    of this router there to one of the far end's.  Returns ({link name:
    next hops}, whether an adjacency went down).
    """
    node = nodes[i]
    proc, owner = node.proc, node.owner
    hops_out: dict = {}
    lost = False
    physical = {oi.area for oi in proc.ifaces.values() if oi.kind != VIRTUAL}
    base_id = len(owner._device.interfaces)
    for key in sorted(proc.vlinks):
        transit, peer = key
        name = vl_name(proc, key)
        info = None
        if transit in physical and transit != 0 and proc.area_cfg(transit).normal \
                and (i, transit) in intra:
            reach = intra[(i, transit)][1].get(peer)
            if reach is not None and reach[1]:
                j = next((j for j, m in enumerate(nodes)
                          if m.rid == peer and comp[transit].get(j) == comp[transit][i]), None)
                peer_addr = _global_in_area(nodes[j], transit) if j is not None else None
                first = sorted(reach[1], key=lambda h: (str(h[1]), str(h[0])))[0]
                my_addr = _global_in_area(node, transit, prefer=first[1])
                if peer_addr is not None and my_addr is not None:
                    info = (reach[0], set(reach[1]), peer_addr, my_addr)
        oi = next((o for o in proc.ifaces.values() if o.vlink == key), None)
        if oi is not None and (info is None or oi.name != name):
            lost |= any(n.state == FULL for n in oi.neighbors.values())
            _iface_down(sim, owner, proc, oi, "Interface down or detached")
            proc.ifaces.pop(oi.name, None)
            oi = None
        if info is None:
            continue
        cost, hops, peer_addr, my_addr = info
        if oi is None:
            cfg = proc.vlinks[key]
            oi = OspfIface(name=name, area=0, addr=proc.router_id, ll=my_addr,
                           iface_id=base_id + 1 + sorted(proc.vlinks).index(key), kind=VIRTUAL,
                           passive=False, sig=("vl", key), up_since=now, hello=cfg.hello,
                           dead=cfg.dead, state="P2P", vlink=key, priority=0)
            proc.ifaces[name] = oi
        oi.cost, oi.ll, oi.peer_addr = cost, my_addr, peer_addr
        hops_out[name] = hops
    return hops_out, lost


def compute(sim, speakers, now: float, _again: bool = True) -> None:
    """Build every area's database, run SPF everywhere and install the routes (as l3/ospf.py)."""
    nodes = [V2._Node(d, o, st, p) for d, o, st in speakers
             for p in (st.processes[k] for k in sorted(st.processes)) if p.router_id is not None]
    if not nodes:
        return
    for n in nodes:
        areas = V2._areas(n.proc)
        n.proc.is_abr = len(areas) > 1 and 0 in areas
    all_areas = sorted({a for n in nodes for a in V2._areas(n.proc)})
    comp = {a: V2._components(nodes, a) for a in all_areas}
    as_comp = V2._components(nodes, None, nonstub_only=True)

    def node_areas(i):
        return sorted(V2._areas(nodes[i].proc))

    # NSSA translation (RFC 3101): the NSSA ABR with the highest router ID.
    for n in nodes:
        n.proc.translates = set()
    for a in all_areas:
        groups: dict = {}
        for i, n in enumerate(nodes):
            if a in node_areas(i) and n.proc.is_abr and n.proc.area_cfg(a).nssa:
                groups.setdefault(comp[a][i], []).append(i)
        for members in groups.values():
            nodes[max(members, key=lambda i: int(nodes[i].rid))].proc.translates.add(a)
    for n in nodes:
        n.proc.is_asbr = bool(n.proc.redistribute or n.proc.default_info is not None
                              or n.proc.translates)

    rlsa = {a: {} for a in all_areas}       # area -> comp -> rid -> lsa
    nlsa = {a: {} for a in all_areas}       # area -> comp -> (dr rid, iface id) -> (prefixes, attached, adv)
    intra: dict = {}                        # (i, area) -> (routes, routers)
    vl_hops: dict = {}

    def build(a):
        for i, n in enumerate(nodes):
            if a in node_areas(i):
                rlsa[a].setdefault(comp[a][i], {}).setdefault(n.rid, _router_lsa(n, a))
        for i, n in enumerate(nodes):
            for oi in n.proc.ifaces.values():
                if oi.area != a or oi.kind != BROADCAST or oi.state != "DR":
                    continue
                full = sorted(nb.rid for nb in oi.neighbors.values() if nb.state == FULL)
                if not full:
                    continue
                key = (n.rid, oi.iface_id)
                c = comp[a][i]
                # The link's prefixes: those of every router attached by a transit link.
                prefixes = set()
                for lsa in rlsa[a].get(c, {}).values():
                    for link in lsa["links"]:
                        if link[0] == "transit" and link[1] == key:
                            prefixes.update(link[5])
                nlsa[a].setdefault(c, {})[key] = (
                    tuple(sorted(prefixes, key=lambda p: (int(p.network_address), p.prefixlen))),
                    [n.rid] + full, n.rid)
        for i, n in enumerate(nodes):
            if a in node_areas(i):
                c = comp[a][i]
                intra[(i, a)] = _intra(n.rid, rlsa[a].get(c, {}), nlsa[a].get(c, {}), vl_hops.get(i))

    for a in all_areas:
        if a != 0:
            build(a)
    # Virtual links follow their transit areas' paths.
    lost = False
    for i in range(len(nodes)):
        vl_hops[i], down = _virtual_links(sim, nodes, i, intra, comp, now)
        lost |= down
    if lost and _again:
        compute(sim, speakers, now, _again=False)
        return
    if 0 in all_areas:
        build(0)

    # External LSAs: type 5 from ASBRs in normal areas (and the NSSA
    # translators), type 7 inside each NSSA.
    own_ext: dict = {}
    ext_discard: dict = {}
    for i, n in enumerate(nodes):
        own_ext[i], ext_discard[i] = _externals(n)
    ext7: dict = {}             # (i, nssa area) -> [(prefix, metric, type)]
    for i, n in enumerate(nodes):
        for a in node_areas(i):
            cfg = n.proc.area_cfg(a)
            if not cfg.nssa:
                continue
            lst = [] if (n.proc.is_abr and cfg.nssa_no_redist) else list(own_ext[i])
            if (n.proc.is_abr and cfg.nssa_default is not None
                    and not any(p == DEFAULT_ROUTE for p, _m, _t in lst)):
                lst.append((DEFAULT_ROUTE, cfg.nssa_default.get("metric") or V2.DEFAULT_INFO_METRIC,
                            cfg.nssa_default.get("metric_type") or 2))
            if lst:
                ext7[(i, a)] = lst
    externals: dict = {}        # i -> type-5 LSAs it originates
    for i, n in enumerate(nodes):
        lst = list(own_ext[i]) if any(n.proc.area_cfg(a).normal for a in node_areas(i)) else []
        if n.proc.translates:
            seen = {p for p, _m, _t in lst}
            translated = []
            for a in sorted(n.proc.translates):
                for j in range(len(nodes)):
                    if j == i or comp[a].get(j) != comp[a][i]:
                        continue
                    for p, m, t in ext7.get((j, a), []):
                        if p != DEFAULT_ROUTE and p not in seen:
                            seen.add(p)
                            translated.append((p, m, t))
            translated, more = V2._summarize(n.proc, translated)
            ext_discard[i] = {**ext_discard[i], **more}
            lst += translated
        externals[i] = lst

    # Area ranges on ABRs: {(i, area): ({range: cost}, prefixes they cover)}.
    ranged: dict = {}
    for i, n in enumerate(nodes):
        if not n.proc.is_abr:
            continue
        for b in node_areas(i):
            cfg = n.proc.area_cfg(b)
            if not cfg.ranges:
                continue
            comps: dict = {}
            covered = set()
            for p, (cost, _h, _o) in intra[(i, b)][0].items():
                r = V2._covering(cfg.ranges, p)
                if r is not None:
                    comps.setdefault(r, []).append(cost)
                    covered.add(p)
            pick = min if n.proc.rfc1583 else max
            adv = {}
            for r, costs in comps.items():
                opt = cfg.ranges[r]
                if opt.get("advertise", True):
                    adv[r] = opt["cost"] if opt.get("cost") is not None else pick(costs)
            ranged[(i, b)] = (adv, covered)

    def summaries(inter_prev, inter_asbr_prev):
        s3: dict = {}
        s4: dict = {}
        for i, n in enumerate(nodes):
            if not n.proc.is_abr:
                continue
            owner, proc = n.owner, n.proc
            for a in node_areas(i):
                cfg = proc.area_cfg(a)
                lst: dict = {}

                def offer(p, cost, src_area):
                    out_list = proc.area_cfg(src_area).filter_out
                    if out_list is not None and not V2.list_permits(
                            owner, ("prefix", out_list), p, ("area-out", proc.pid, src_area)):
                        return
                    if cfg.filter_in is not None and not V2.list_permits(
                            owner, ("prefix", cfg.filter_in), p, ("area-in", proc.pid, a)):
                        return
                    if p not in lst or cost < lst[p]:
                        lst[p] = cost

                stubby = cfg.stub or cfg.nssa
                if cfg.stub or (cfg.nssa and cfg.no_summary):
                    lst[DEFAULT_ROUTE] = cfg.default_cost
                if not (stubby and cfg.no_summary):
                    for b in node_areas(i):
                        if b == a:
                            continue
                        adv, covered = ranged.get((i, b), ({}, set()))
                        for p, (cost, _h, _o) in intra[(i, b)][0].items():
                            if p not in covered:
                                offer(p, cost, b)
                        for p, cost in adv.items():
                            offer(p, cost, b)
                    if a != 0:
                        for p, (cost, _h, _o) in inter_prev.get((i, 0), {}).items():
                            if p not in lst and p not in intra[(i, a)][0]:
                                offer(p, cost, 0)
                s3[(i, a)] = lst
                if cfg.normal:
                    asb: dict = {}
                    for b in node_areas(i):
                        if b == a:
                            continue
                        for rid, (cost, _h, lsa) in intra[(i, b)][1].items():
                            if lsa.get("asbr") and rid != n.rid:
                                asb[rid] = min(cost, asb.get(rid, cost))
                    if a != 0:
                        for rid, (cost, _h) in inter_asbr_prev.get((i, 0), {}).items():
                            asb.setdefault(rid, cost)
                    s4[(i, a)] = asb
        return s3, s4

    def inter_area(s3, s4):
        inter: dict = {}
        inter_asbr: dict = {}
        for i, n in enumerate(nodes):
            for a in node_areas(i):
                if n.proc.is_abr and a != 0:
                    continue
                routes: dict = {}
                asbrs: dict = {}
                routers = intra[(i, a)][1]
                for j, m in enumerate(nodes):
                    if j == i or comp[a].get(j) != comp[a][i] or (j, a) not in s3:
                        continue
                    reach = routers.get(m.rid)
                    if reach is None:
                        continue
                    for p, cost in s3[(j, a)].items():
                        V2._add_route(routes, p, reach[0] + cost, reach[1], m.rid)
                    for rid, cost in s4.get((j, a), {}).items():
                        cur = asbrs.get(rid)
                        total = reach[0] + cost
                        if cur is None or total < cur[0]:
                            asbrs[rid] = (total, set(reach[1]))
                        elif total == cur[0]:
                            cur[1].update(reach[1])
                inter[(i, a)] = routes
                inter_asbr[(i, a)] = asbrs
        return inter, inter_asbr

    s3, s4 = summaries({}, {})
    inter, inter_asbr = inter_area(s3, s4)
    s3, s4 = summaries(inter, inter_asbr)
    inter, inter_asbr = inter_area(s3, s4)

    for i, n in enumerate(nodes):
        proc = n.proc
        areas = node_areas(i)
        best: dict = {}
        for a in areas:
            for p, (cost, nh, origin) in intra[(i, a)][0].items():
                V2._offer(best, p, (0, cost, 0), nh, origin, "O")
        for a in areas:
            for p, (cost, nh, origin) in inter.get((i, a), {}).items():
                V2._offer(best, p, (1, cost, 0), nh, origin, "OI")
        normal = [a for a in areas if proc.area_cfg(a).normal]
        if normal:
            for j, m in enumerate(nodes):
                if j == i or as_comp.get(j) != as_comp[i] or not externals.get(j):
                    continue
                path = None
                for a in normal:
                    r = intra[(i, a)][1].get(m.rid)
                    if r is not None and (path is None or r[0] < path[0]):
                        path = (r[0], set(r[1]))
                    elif r is not None and r[0] == path[0]:
                        path[1].update(r[1])
                    via = inter_asbr.get((i, a), {}).get(m.rid)
                    if path is None and via is not None:
                        path = (via[0], set(via[1]))
                if path is None:
                    continue
                for p, metric, mtype in externals[j]:
                    if mtype == 1:
                        V2._offer(best, p, (2, metric + path[0], 0), path[1], m.rid, "OE1")
                    else:
                        V2._offer(best, p, (3, metric, path[0]), path[1], m.rid, "OE2")
        for a in areas:
            if not proc.area_cfg(a).nssa:
                continue
            for j, m in enumerate(nodes):
                if j == i or comp[a].get(j) != comp[a][i] or (j, a) not in ext7:
                    continue
                r = intra[(i, a)][1].get(m.rid)
                if r is None:
                    continue
                for p, metric, mtype in ext7[(j, a)]:
                    if mtype == 1:
                        V2._offer(best, p, (2, metric + r[0], 1), r[1], m.rid, "ON1")
                    else:
                        V2._offer(best, p, (3, metric, r[0], 1), r[1], m.rid, "ON2")
        routes = {}
        for p, (rank, nh, origin, code) in best.items():
            hops = sorted((h for h in nh if h[0] is not None), key=lambda h: (str(h[1]), int(h[0])))
            routes[p] = {"code": code, "cost": rank[1], "hops": hops[:proc.max_paths],
                         "origin": origin, "connected": any(h[0] is None for h in nh)}
        if proc.dist_in:
            routes = V2._filter_in(n.owner, proc, routes)
        # Summary discard routes (Null0) on the router that summarises.
        proc.discards = {}
        if proc.is_abr and proc.discard_internal:
            for a in areas:
                for p, cost in ranged.get((i, a), ({}, set()))[0].items():
                    proc.discards[p] = ("internal", cost)
        if proc.discard_external:
            for p, metric in ext_discard.get(i, {}).items():
                proc.discards.setdefault(p, ("external", metric))
        for p, (_kind, cost) in proc.discards.items():
            cur = routes.get(p)
            if cur is not None and cur["code"] == "O":
                continue
            routes[p] = {"code": "O", "cost": cost, "hops": [], "origin": n.rid,
                         "connected": False, "discard": True}
        proc.routes = routes
        _store_db(sim, nodes, i, areas, comp, rlsa, nlsa, s3, externals, as_comp, now, ext7)
        _install(n.owner, proc, routes)


def _install(owner, proc: Process, routes: dict) -> None:
    """Replace the process's OSPFv3 routes in the device's IPv6 routing table."""
    from simulator_core.l3.ipv6 import NULL0, Route6
    stack = _stack(owner)
    if stack is None:
        return
    keep = [r for r in stack.ospf_routes if r.process != proc.pid]
    mine = []
    for prefix in sorted(routes, key=lambda p: (int(p.network_address), p.prefixlen)):
        info = routes[prefix]
        if info.get("discard"):
            # A summary's discard route: what it covers but no component reaches is dropped.
            mine.append(Route6(prefix, "O", NULL0, None, DISTANCE, info["cost"], proc.pid))
            continue
        if info["connected"] or not info["hops"]:
            continue
        for nh, iface in info["hops"]:
            mine.append(Route6(prefix, info["code"], iface, nh, DISTANCE, info["cost"], proc.pid))
    if keep + mine != stack.ospf_routes:
        stack.ospf_routes = keep + mine
        stack.rebuild_routes()


def _store_db(sim, nodes, i, areas, comp, rlsa, nlsa, s3, externals, as_comp, now, ext7=None) -> None:
    """What ``show ipv6 ospf database`` prints for node *i*."""
    n = nodes[i]
    proc = n.proc
    ext7 = ext7 or {}
    db: dict = {"areas": {}, "external": []}
    for a in areas:
        c = comp[a][i]
        adb = {"router": [], "network": [], "link": [], "prefix": [], "inter": [], "nssa": []}
        for rid, lsa in sorted(rlsa[a].get(c, {}).items()):
            meta = V2._lsa_meta(sim, ("v3router", a, rid), lsa["links"], now)
            bits = " ".join(b for b, on in (("B", lsa["abr"]), ("E", lsa["asbr"]),
                                            ("V", lsa.get("vlink"))) if on) or "None"
            adb["router"].append({"adv": rid, "meta": meta, "links": len(lsa["links"]),
                                  "bits": bits, "lsa": lsa})
            if lsa["prefixes"]:
                body = [(str(p), cost) for p, cost, _n in lsa["prefixes"]]
                adb["prefix"].append({"adv": rid, "id": 0, "ref": "0x2001", "ref_id": 0,
                                      "meta": V2._lsa_meta(sim, ("v3prefix", a, rid, 0), body, now),
                                      "prefixes": [p for p, _c, _n in lsa["prefixes"]]})
        for (dr, did), (prefixes, attached, adv) in sorted(nlsa[a].get(c, {}).items()):
            adb["network"].append({"adv": adv, "id": did, "attached": attached,
                                   "meta": V2._lsa_meta(sim, ("v3network", a, dr, did), attached, now)})
            if prefixes:
                body = [str(p) for p in prefixes]
                adb["prefix"].append({"adv": adv, "id": did, "ref": "0x2002", "ref_id": did,
                                      "meta": V2._lsa_meta(sim, ("v3prefix", a, dr, did), body, now),
                                      "prefixes": list(prefixes)})
        adb["prefix"].sort(key=lambda r: (int(r["adv"]), r["id"]))
        # Link LSAs: this router's and its neighbours' on each of its links in the area.
        for oi in sorted(proc.ifaces.values(), key=lambda o: o.name):
            if oi.area != a or oi.kind in (LOOPBACK, VIRTUAL):
                continue
            rows = [(proc.router_id, oi.iface_id, oi.ll, oi.prefixes)]
            for nb in sorted(oi.neighbors.values(), key=lambda x: x.rid):
                if V2._ORDER[nb.state] >= 2:
                    rows.append((nb.rid, nb.iface_id, nb.ll, ()))
            for rid, lid, ll, prefixes in rows:
                adb["link"].append({"adv": rid, "id": lid, "iface": oi.name, "ll": ll,
                                    "meta": V2._lsa_meta(sim, ("v3link", rid, lid), str(ll), now)})
        for j in [j for j in range(len(nodes)) if comp[a].get(j) == c]:
            other = nodes[j]
            for p, cost in sorted(s3.get((j, a), {}).items(),
                                  key=lambda kv: (int(kv[0].network_address), kv[0].prefixlen)):
                adb["inter"].append({"adv": other.rid, "prefix": p, "metric": cost,
                                     "meta": V2._lsa_meta(sim, ("v3inter", a, str(p), other.rid), cost, now)})
            for p, metric, mtype in ext7.get((j, a), []):
                adb["nssa"].append({"adv": other.rid, "prefix": p, "metric": metric, "type": mtype,
                                    "meta": V2._lsa_meta(sim, ("v3nssa", a, str(p), other.rid),
                                                         (metric, mtype), now)})
        db["areas"][a] = adb
    if any(proc.area_cfg(a).normal for a in areas):
        for j, m in enumerate(nodes):
            if as_comp.get(j) != as_comp[i]:
                continue
            for p, metric, mtype in externals.get(j, []):
                db["external"].append({"adv": m.rid, "prefix": p, "metric": metric, "type": mtype,
                                       "meta": V2._lsa_meta(sim, ("v3external", str(p), m.rid),
                                                            (metric, mtype), now)})
    sig = repr([(a, [(r["adv"], r["meta"][1]) for k in ("router", "network", "prefix", "inter", "nssa")
                     for r in db["areas"][a][k]]) for a in areas]
               + [(e["adv"], e["meta"][1]) for e in db["external"]])
    if sig != proc.db_sig:
        proc.db_sig = sig
        proc.spf_runs += 1
        proc.last_spf = now
    proc.db = db

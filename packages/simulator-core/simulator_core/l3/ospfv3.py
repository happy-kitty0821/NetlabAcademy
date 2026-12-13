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

Routes go into the IPv6 routing table (l3/ipv6.py) as O, OI, OE1 and OE2
at distance 110.  Areas: backbone, normal, stub and totally stubby.

Not modelled: NSSA, virtual links, area ranges, IPsec authentication,
redistribution other than "default-information originate", instance IDs
and address families.

No host I/O, no sockets, no subprocess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address, IPv6Network
from typing import TYPE_CHECKING, Any, Optional

from simulator_core.addresses import MACAddress
from simulator_core.l3 import ospf as V2
from simulator_core.l3.ospf import (BROADCAST, DOWN, FULL, INIT, LOOPBACK, P2P, TWO_WAY, ZERO,
                                    AreaCfg, IfaceCfg, OSPFState, Process)

if TYPE_CHECKING:
    from simulator_core.frames import OSPFv3Hello

ALL_SPF_ROUTERS = IPv6Address("FF02::5")
OSPF_MAC = MACAddress("33:33:00:00:00:05")
DEFAULT_ROUTE = IPv6Network("::/0")
DISTANCE = 110
FACILITY = "OSPFv3"

__all__ = ["AreaCfg", "IfaceCfg", "OSPFState", "Process", "state_of", "has_ospf", "run",
           "receive", "remove_process", "reset_process", "iface_id"]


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
    p2p = oi.kind == P2P
    return OSPFv3Hello(
        router_id=proc.router_id, area=oi.area, iface_id=oi.iface_id, hello=oi.hello,
        dead=oi.dead, priority=oi.priority, dr=ZERO if p2p else oi.dr,
        bdr=ZERO if p2p else oi.bdr, neighbors=tuple(sorted(oi.neighbors)),
        stub=proc.area_cfg(oi.area).stub,
    )


def _send_hello(sim, owner, proc: Process, oi: OspfIface) -> None:
    from simulator_core.frames import IPv6Packet
    stack = _stack(owner)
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
    if hello.stub != proc.area_cfg(oi.area).stub:
        return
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
        if oi.kind == P2P:
            adjacent = True
        elif oi.state == "WAITING":
            adjacent = False
        else:
            adjacent = oi.state in ("DR", "BDR") or nbr.rid in (oi.dr, oi.bdr)
        if adjacent and nbr.state == TWO_WAY:
            _set_state(sim, owner, proc, oi, nbr, FULL, "Loading Done", now)
        elif not adjacent and nbr.state == FULL:
            _set_state(sim, owner, proc, oi, nbr, TWO_WAY, "AdjOK?", now)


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
    return {"links": links, "prefixes": prefixes, "abr": proc.is_abr, "asbr": proc.is_asbr}


def _intra(root: IPv4Address, rlsa: dict, nlsa: dict) -> tuple[dict, dict]:
    """(prefix -> (cost, hops, adv router), router id -> (cost, hops, lsa)) in one area."""
    dist, hops = V2._spf(root, rlsa, nlsa)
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


def _externals(node) -> list[tuple]:
    """(prefix, metric, type) of the external LSAs *node* originates: the default route."""
    di = node.proc.default_info
    stack = _stack(node.owner)
    if di is None or stack is None:
        return []
    has_default = any(r.network.prefixlen == 0 and not r.code.startswith("O")
                      for r in stack.routes._routes)
    if di.get("always") or has_default:
        return [(DEFAULT_ROUTE, di.get("metric") or V2.DEFAULT_INFO_METRIC, di.get("metric_type") or 2)]
    return []


def compute(sim, speakers, now: float) -> None:
    """Build every area's database, run SPF everywhere and install the routes."""
    nodes = [V2._Node(d, o, st, p) for d, o, st in speakers
             for p in (st.processes[k] for k in sorted(st.processes)) if p.router_id is not None]
    if not nodes:
        return
    for n in nodes:
        areas = {oi.area for oi in n.proc.ifaces.values()}
        n.proc.is_abr = len(areas) > 1 and 0 in areas
        n.proc.is_asbr = n.proc.default_info is not None
    all_areas = sorted({oi.area for n in nodes for oi in n.proc.ifaces.values()})
    comp = {a: V2._components(nodes, a) for a in all_areas}
    as_comp = V2._components(nodes, None, nonstub_only=True)
    rlsa = {a: {} for a in all_areas}       # area -> comp -> rid -> lsa
    nlsa = {a: {} for a in all_areas}       # area -> comp -> (dr rid, iface id) -> (prefixes, attached, adv)
    for i, n in enumerate(nodes):
        for a in {oi.area for oi in n.proc.ifaces.values()}:
            rlsa[a].setdefault(comp[a][i], {}).setdefault(n.rid, _router_lsa(n, a))
    for i, n in enumerate(nodes):
        for oi in n.proc.ifaces.values():
            if oi.kind != BROADCAST or oi.state != "DR":
                continue
            full = sorted(nb.rid for nb in oi.neighbors.values() if nb.state == FULL)
            if not full:
                continue
            key = (n.rid, oi.iface_id)
            c = comp[oi.area][i]
            # The link's prefixes: those of every router attached by a transit link.
            prefixes = set()
            for lsa in rlsa[oi.area].get(c, {}).values():
                for link in lsa["links"]:
                    if link[0] == "transit" and link[1] == key:
                        prefixes.update(link[5])
            nlsa[oi.area].setdefault(c, {})[key] = (
                tuple(sorted(prefixes, key=lambda p: (int(p.network_address), p.prefixlen))),
                [n.rid] + full, n.rid)
    intra: dict = {}
    for i, n in enumerate(nodes):
        for a in {oi.area for oi in n.proc.ifaces.values()}:
            c = comp[a][i]
            intra[(i, a)] = _intra(n.rid, rlsa[a].get(c, {}), nlsa[a].get(c, {}))
    externals = {i: _externals(n) for i, n in enumerate(nodes)}

    def node_areas(i):
        return sorted({oi.area for oi in nodes[i].proc.ifaces.values()})

    def summaries(inter_prev, inter_asbr_prev):
        s3: dict = {}
        s4: dict = {}
        for i, n in enumerate(nodes):
            if not n.proc.is_abr:
                continue
            for a in node_areas(i):
                cfg = n.proc.area_cfg(a)
                lst: dict = {}
                if cfg.stub:
                    lst[DEFAULT_ROUTE] = cfg.default_cost
                if not (cfg.stub and cfg.no_summary):
                    for b in node_areas(i):
                        if b == a:
                            continue
                        for p, (cost, _h, _o) in intra[(i, b)][0].items():
                            if p not in lst or cost < lst[p]:
                                lst[p] = cost
                    if a != 0:
                        for p, (cost, _h, _o) in inter_prev.get((i, 0), {}).items():
                            if p not in lst and p not in intra[(i, a)][0]:
                                lst[p] = cost
                s3[(i, a)] = lst
                if not cfg.stub:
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
        nonstub = [a for a in areas if not proc.area_cfg(a).stub]
        if nonstub:
            for j, m in enumerate(nodes):
                if j == i or as_comp.get(j) != as_comp[i] or not externals.get(j):
                    continue
                path = None
                for a in nonstub:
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
        routes = {}
        for p, (rank, nh, origin, code) in best.items():
            hops = sorted((h for h in nh if h[0] is not None), key=lambda h: (str(h[1]), int(h[0])))
            routes[p] = {"code": code, "cost": rank[1], "hops": hops[:proc.max_paths],
                         "origin": origin, "connected": any(h[0] is None for h in nh)}
        proc.routes = routes
        _store_db(sim, nodes, i, areas, comp, rlsa, nlsa, s3, externals, as_comp, now)
        _install(n.owner, proc, routes)


def _install(owner, proc: Process, routes: dict) -> None:
    """Replace the process's OSPFv3 routes in the device's IPv6 routing table."""
    from simulator_core.l3.ipv6 import Route6
    stack = _stack(owner)
    if stack is None:
        return
    keep = [r for r in stack.ospf_routes if r.process != proc.pid]
    mine = []
    for prefix in sorted(routes, key=lambda p: (int(p.network_address), p.prefixlen)):
        info = routes[prefix]
        if info["connected"] or not info["hops"]:
            continue
        for nh, iface in info["hops"]:
            mine.append(Route6(prefix, info["code"], iface, nh, DISTANCE, info["cost"], proc.pid))
    if keep + mine != stack.ospf_routes:
        stack.ospf_routes = keep + mine
        stack.rebuild_routes()


def _store_db(sim, nodes, i, areas, comp, rlsa, nlsa, s3, externals, as_comp, now) -> None:
    """What ``show ipv6 ospf database`` prints for node *i*."""
    n = nodes[i]
    proc = n.proc
    db: dict = {"areas": {}, "external": []}
    for a in areas:
        c = comp[a][i]
        adb = {"router": [], "network": [], "link": [], "prefix": [], "inter": []}
        for rid, lsa in sorted(rlsa[a].get(c, {}).items()):
            meta = V2._lsa_meta(sim, ("v3router", a, rid), lsa["links"], now)
            bits = " ".join(b for b, on in (("B", lsa["abr"]), ("E", lsa["asbr"])) if on) or "None"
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
            if oi.area != a or oi.kind == LOOPBACK:
                continue
            rows = [(proc.router_id, oi.iface_id, oi.ll, oi.prefixes)]
            for nb in sorted(oi.neighbors.values(), key=lambda x: x.rid):
                if V2._ORDER[nb.state] >= 2:
                    rows.append((nb.rid, nb.iface_id, nb.ll, ()))
            for rid, lid, ll, prefixes in rows:
                adb["link"].append({"adv": rid, "id": lid, "iface": oi.name, "ll": ll,
                                    "meta": V2._lsa_meta(sim, ("v3link", rid, lid), str(ll), now)})
        for j in [j for j in range(len(nodes)) if comp[a].get(j) == c]:
            abr = nodes[j]
            for p, cost in sorted(s3.get((j, a), {}).items(),
                                  key=lambda kv: (int(kv[0].network_address), kv[0].prefixlen)):
                adb["inter"].append({"adv": abr.rid, "prefix": p, "metric": cost,
                                     "meta": V2._lsa_meta(sim, ("v3inter", a, str(p), abr.rid), cost, now)})
        db["areas"][a] = adb
    if any(not proc.area_cfg(a).stub for a in areas):
        for j, m in enumerate(nodes):
            if as_comp.get(j) != as_comp[i]:
                continue
            for p, metric, mtype in externals.get(j, []):
                db["external"].append({"adv": m.rid, "prefix": p, "metric": metric, "type": mtype,
                                       "meta": V2._lsa_meta(sim, ("v3external", str(p), m.rid),
                                                            (metric, mtype), now)})
    sig = repr([(a, [(r["adv"], r["meta"][1]) for k in ("router", "network", "prefix", "inter")
                     for r in db["areas"][a][k]]) for a in areas]
               + [(e["adv"], e["meta"][1]) for e in db["external"]])
    if sig != proc.db_sig:
        proc.db_sig = sig
        proc.spf_runs += 1
        proc.last_spf = now
    proc.db = db

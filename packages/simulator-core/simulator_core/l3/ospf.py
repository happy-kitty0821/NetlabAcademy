"""
simulator_core.l3.ospf
~~~~~~~~~~~~~~~~~~~~~~
OSPFv2 (RFC 2328) on routers and multilayer switches.

What runs as real packets and what is computed
----------------------------------------------
Hellos are real packets: IP protocol 89 to 224.0.0.5 (MAC
01:00:5e:00:00:05), TTL 1, sent every hello interval out of each OSPF
interface that is not passive.  They cross the simulated switches like any
other frame, so VLANs, trunks, STP blocking, shut ports and ACL-free paths
all decide which routers hear each other, and they appear in the packet
trace.

From the hellos each interface keeps its neighbours (INIT, 2WAY, FULL),
elects a DR and BDR on broadcast networks (RFC 2328 section 9.4: wait
timer, BackupSeen, priority 0 never elected, no pre-emption) and forms
adjacencies with the DR / BDR (DROTHERs stay 2WAY with each other).
Hellos are ignored, as on IOS, when the area, hello / dead intervals,
authentication, stub flag or (broadcast networks) subnet mask disagree.

Database exchange is instantaneous: a neighbour that should be adjacent
goes straight to FULL, and the link-state database of each area is what
flooding would give every router of that area connected by FULL
adjacencies: router LSAs, network LSAs from DRs, summary LSAs (types 3 and
4) from ABRs and external LSAs from ASBRs.  SPF (Dijkstra, with the
two-way check, so a broadcast / point-to-point network-type mismatch
reproduces "FULL but no routes") then installs O, O IA, O E1 and O E2
routes with up to ``maximum-paths`` equal-cost next hops.

Not modelled: NSSA, virtual links, area ranges / summary-address,
distribute-lists, OSPFv3, MTU mismatch (interfaces have no MTU here).

No host I/O, no sockets, no subprocess.
"""

from __future__ import annotations

import hashlib
import heapq
import uuid
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Network
from typing import TYPE_CHECKING, Any, Iterable, Optional

from simulator_core.addresses import MACAddress
from simulator_core.types import InterfaceState

if TYPE_CHECKING:
    from simulator_core.frames import OSPFHello
    from simulator_core.simulation import Simulation

ALL_SPF_ROUTERS = IPv4Address("224.0.0.5")
OSPF_MAC = MACAddress("01:00:5e:00:00:05")
ZERO = IPv4Address("0.0.0.0")
DEFAULT_ROUTE = IPv4Network("0.0.0.0/0")
DISTANCE = 110
LS_REFRESH = 1800            # seconds between LSA refreshes
INITIAL_SEQ = 0x80000001
MAX_CATCH_UP = 120.0         # lab seconds replayed after an idle period
EXTERNAL_METRIC = 20         # redistribute default metric
DEFAULT_INFO_METRIC = 1      # default-information originate default metric

# Neighbour states, in order.
DOWN, INIT, TWO_WAY, FULL = "DOWN", "INIT", "2WAY", "FULL"
_ORDER = {DOWN: 0, INIT: 1, TWO_WAY: 2, FULL: 3}

# Interface network types.
BROADCAST, P2P, LOOPBACK = "BROADCAST", "POINT_TO_POINT", "LOOPBACK"


# ---------------------------------------------------------------------------
# Area IDs
# ---------------------------------------------------------------------------

def parse_area(token: str) -> Optional[int]:
    """An area ID typed as a decimal number or in dotted form, else None."""
    if token.isdigit():
        value = int(token)
        return value if value <= 0xFFFFFFFF else None
    try:
        return int(IPv4Address(token))
    except ValueError:
        return None


def area_text(area: int, dotted: bool = False) -> str:
    """How IOS prints an area: as typed (decimal, or dotted)."""
    return str(IPv4Address(area)) if dotted else str(area)


def wildcard_ok(token: str) -> Optional[IPv4Address]:
    try:
        return IPv4Address(token)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass
class IfaceCfg:
    """``ip ospf ...`` interface settings (kept even with no process)."""
    process: Optional[int] = None
    area: Optional[int] = None
    area_dotted: bool = False
    cost: Optional[int] = None
    priority: int = 1
    hello: Optional[int] = None
    dead: Optional[int] = None
    network: Optional[str] = None          # "point-to-point" | "broadcast"
    auth: Optional[str] = None             # "null" | "plain" | "md5"; None: the area's
    auth_key: Optional[str] = None
    md5_keys: dict = field(default_factory=dict)   # key id -> key

    def is_default(self) -> bool:
        return self == IfaceCfg()


@dataclass
class AreaCfg:
    stub: bool = False
    no_summary: bool = False
    auth: Optional[str] = None             # "plain" | "md5"
    default_cost: int = 1


@dataclass
class Neighbor:
    rid: IPv4Address
    ip: IPv4Address
    priority: int
    state: str
    dr: IPv4Address = ZERO
    bdr: IPv4Address = ZERO
    last_heard: float = 0.0
    since: float = 0.0          # when the current state was entered


@dataclass
class OspfIface:
    name: str
    area: int
    addr: IPv4Address
    network: IPv4Network
    kind: str
    passive: bool
    sig: tuple
    up_since: float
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
    advertise_subnet: bool = False                       # loopback + network point-to-point

    @property
    def mask(self) -> IPv4Address:
        return self.network.netmask


@dataclass
class Process:
    pid: int
    router_id_cfg: Optional[IPv4Address] = None
    networks: list = field(default_factory=list)        # (address, wildcard, area, dotted)
    passive_default: bool = False
    passive: set = field(default_factory=set)
    nonpassive: set = field(default_factory=set)
    ref_bw: int = 100                                    # Mbit/s
    areas: dict = field(default_factory=dict)            # area -> AreaCfg
    area_dotted: dict = field(default_factory=dict)      # area -> typed dotted
    default_info: Optional[dict] = None                  # {always, metric, metric_type}
    redistribute: dict = field(default_factory=dict)     # "connected"/"static" -> {...}
    max_paths: int = 4
    log_adj: bool = True
    log_detail: bool = False
    # Run time
    router_id: Optional[IPv4Address] = None
    started_at: Optional[float] = None
    ifaces: dict = field(default_factory=dict)           # name -> OspfIface
    db: dict = field(default_factory=dict)               # see _store_db
    routes: dict = field(default_factory=dict)           # prefix -> route info
    is_abr: bool = False
    is_asbr: bool = False
    spf_runs: int = 0
    last_spf: Optional[float] = None
    db_sig: Any = None
    logged: set = field(default_factory=set)             # rate-limited messages

    def area_cfg(self, area: int) -> AreaCfg:
        return self.areas.get(area) or AreaCfg()

    def area_name(self, area: int) -> str:
        return area_text(area, self.area_dotted.get(area, False))

    def is_passive(self, name: str) -> bool:
        if self.passive_default:
            return name not in self.nonpassive
        return name in self.passive

    def neighbor_count(self) -> int:
        return sum(len(oi.neighbors) for oi in self.ifaces.values())

    def clear_runtime(self) -> None:
        self.router_id = None
        self.started_at = None
        self.ifaces.clear()
        self.db.clear()
        self.routes.clear()
        self.is_abr = self.is_asbr = False
        self.spf_runs = 0
        self.last_spf = None
        self.db_sig = None
        self.logged.clear()


class OSPFState:
    """A router's (or multilayer switch's) OSPF: processes and interface settings."""

    def __init__(self) -> None:
        self.processes: dict[int, Process] = {}
        self.iface_cfg: dict[str, IfaceCfg] = {}

    def cfg(self, name: str) -> IfaceCfg:
        return self.iface_cfg.setdefault(name, IfaceCfg())

    def process_of_iface(self, name: str) -> Optional[Process]:
        for pid in sorted(self.processes):
            if name in self.processes[pid].ifaces:
                return self.processes[pid]
        return None

    def clear_runtime(self) -> None:
        for proc in self.processes.values():
            proc.clear_runtime()


def state_of(owner) -> OSPFState:
    """The device's OSPF state, created on first use."""
    st = owner.__dict__.get("ospf")
    if st is None:
        st = owner.__dict__["ospf"] = OSPFState()
    return st


def has_ospf(owner) -> bool:
    st = owner.__dict__.get("ospf")
    return st is not None and bool(st.processes)


def _device_id(owner) -> str:
    return owner._device.id


def _is_switch(owner) -> bool:
    return hasattr(owner, "l3_vlan_of")


# ---------------------------------------------------------------------------
# Interfaces
# ---------------------------------------------------------------------------

def _eligible(owner, iface) -> bool:
    """An interface that can run OSPF now: an address, up/up, Layer 3."""
    if (iface.ip_config is None or iface.admin_state != InterfaceState.UP
            or iface.oper_state != InterfaceState.UP):
        return False
    if _is_switch(owner):
        return bool(owner.routing_enabled) and (iface.is_svi or iface.is_routed_port
                                                or iface.is_loopback)
    return True


def bandwidth_kbps(iface) -> int:
    """The interface bandwidth OSPF divides into the reference bandwidth."""
    from simulator_core.port_types import detect_port_type
    if iface.is_loopback:
        return 8_000_000
    if iface.is_svi:
        return 1_000_000
    if iface.oper_speed:
        return iface.oper_speed * 1000
    return iface.speed_kbps or detect_port_type(iface.name).speed_kbps or 1_000_000


def iface_cost(proc: Process, cfg: Optional[IfaceCfg], iface) -> int:
    if cfg is not None and cfg.cost is not None:
        return cfg.cost
    if iface.is_loopback:
        return 1
    return max(1, min(65535, (proc.ref_bw * 1000) // bandwidth_kbps(iface)))


def iface_kind(cfg: Optional[IfaceCfg], iface) -> str:
    if iface.is_loopback:
        return LOOPBACK
    if cfg is not None and cfg.network == "point-to-point":
        return P2P
    return BROADCAST


def timers(cfg: Optional[IfaceCfg]) -> tuple[int, int]:
    hello = cfg.hello if cfg is not None and cfg.hello else 10
    if cfg is not None and cfg.dead:
        return hello, cfg.dead
    return hello, hello * 4


def _wildcard_match(ip: IPv4Address, addr: IPv4Address, wildcard: IPv4Address) -> bool:
    keep = ~int(wildcard) & 0xFFFFFFFF
    return (int(ip) & keep) == (int(addr) & keep)


def network_area(proc: Process, ip: IPv4Address) -> Optional[int]:
    """The area of the most specific ``network`` statement covering *ip*."""
    best = None
    for addr, wildcard, area, _dotted in proc.networks:
        if _wildcard_match(ip, addr, wildcard):
            bits = bin(int(wildcard)).count("1")
            if best is None or bits < best[0]:
                best = (bits, area)
    return None if best is None else best[1]


def _claim_area(st: OSPFState, proc: Process, name: str, iface) -> Optional[int]:
    cfg = st.iface_cfg.get(name)
    if cfg is not None and cfg.process is not None:
        return cfg.area if cfg.process == proc.pid else None
    return network_area(proc, iface.ip_config.address)


def auth_of(st: OSPFState, proc: Process, name: str, area: int) -> tuple[int, str, int]:
    """(type, key, key id) an interface authenticates its hellos with."""
    cfg = st.iface_cfg.get(name)
    mode = cfg.auth if cfg is not None and cfg.auth is not None else proc.area_cfg(area).auth
    if mode == "plain":
        return 1, (cfg.auth_key or "") if cfg else "", 0
    if mode == "md5":
        keys = cfg.md5_keys if cfg is not None else {}
        if not keys:
            return 2, "", 0
        key_id = max(keys)
        return 2, keys[key_id], key_id
    return 0, "", 0


# ---------------------------------------------------------------------------
# Logging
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
    sim.log_event(_device_id(owner), "OSPF", 5, "ADJCHG",
                  f"Process {proc.pid}, Nbr {nbr.rid} on {long_name(oi.name)} "
                  f"from {old} to {new}, {reason}")


def _set_state(sim, owner, proc, oi, nbr, new: str, reason: str, now: float) -> None:
    old = nbr.state
    if old == new:
        return
    if new == FULL and proc.log_detail:
        for a, b, why in (("2WAY", "EXSTART", "AdjOK?"), ("EXSTART", "EXCHANGE", "Negotiation Done"),
                          ("EXCHANGE", "LOADING", "Exchange Done")):
            _log_adj(sim, owner, proc, oi, nbr, a, b, why)
        old = "LOADING"
    elif new == FULL:
        old = "LOADING"
    nbr.state = new
    nbr.since = now
    _dirty(sim)
    _log_adj(sim, owner, proc, oi, nbr, old, new, reason)


def _dirty(sim) -> None:
    """Adjacencies or DR roles changed: run SPF at this moment of the round."""
    sim._ospf_dirty = True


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
    """Drop every adjacency and forget run-time state (``clear ip ospf process``)."""
    for oi in proc.ifaces.values():
        _iface_down(sim, owner, proc, oi, reason)
    proc.clear_runtime()


def remove_process(sim, owner, pid: int) -> None:
    """``no router ospf <pid>``: adjacencies down, routes withdrawn."""
    st = state_of(owner)
    proc = st.processes.pop(pid, None)
    if proc is None:
        return
    for oi in proc.ifaces.values():
        _iface_down(sim, owner, proc, oi, "Interface down or detached")
    for cfg in st.iface_cfg.values():
        if cfg.process == pid:
            cfg.process = cfg.area = None
    _install(owner, proc, {}, sim.lab_time)


# ---------------------------------------------------------------------------
# Synchronising with the configuration
# ---------------------------------------------------------------------------

def pick_router_id(owner, proc: Process, taken: Iterable[IPv4Address] = ()) -> Optional[IPv4Address]:
    """Configured router-id, else the highest up loopback, else the highest up address."""
    if proc.router_id_cfg is not None:
        return proc.router_id_cfg
    taken = set(taken)
    loops, others = [], []
    for iface in owner._device.interfaces.values():
        if (iface.ip_config is None or iface.admin_state != InterfaceState.UP
                or iface.oper_state != InterfaceState.UP):
            continue
        addr = iface.ip_config.address
        if addr in taken:
            continue
        (loops if iface.is_loopback else others).append(addr)
    pool = loops or others
    return max(pool) if pool else None


def _sync(sim, owner, st: OSPFState, now: float) -> None:
    """Bring the processes' interfaces in line with the configuration and link states."""
    device = owner._device
    eligible = {n: i for n, i in device.interfaces.items() if _eligible(owner, i)}
    claimed: set[str] = set()
    used_rids: list[IPv4Address] = []
    for pid in sorted(st.processes):
        proc = st.processes[pid]
        want = pick_router_id(owner, proc, used_rids)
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
            continue
        used_rids.append(proc.router_id)
        wanted: dict[str, tuple[int, Any]] = {}
        for name in sorted(eligible):
            if name in claimed:
                continue
            area = _claim_area(st, proc, name, eligible[name])
            if area is None:
                continue
            claimed.add(name)
            wanted[name] = (area, eligible[name])
        for name in list(proc.ifaces):
            if name not in wanted:
                _iface_down(sim, owner, proc, proc.ifaces.pop(name), "Interface down or detached")
        for name, (area, iface) in wanted.items():
            cfg = st.iface_cfg.get(name)
            kind = iface_kind(cfg, iface)
            passive = proc.is_passive(name)
            sig = (area, str(iface.ip_config), kind, passive)
            oi = proc.ifaces.get(name)
            if oi is not None and oi.sig != sig:
                _iface_down(sim, owner, proc, oi, "Interface down or detached")
                oi = None
            if oi is None:
                oi = OspfIface(name=name, area=area, addr=iface.ip_config.address,
                               network=iface.ip_config.network, kind=kind, passive=passive,
                               sig=sig, up_since=now)
                proc.ifaces[name] = oi
                if kind == LOOPBACK:
                    oi.state = "LOOPBACK"
                elif kind == P2P:
                    oi.state = "P2P"
            oi.cost = iface_cost(proc, cfg, iface)
            oi.hello, oi.dead = timers(cfg)
            oi.priority = cfg.priority if cfg is not None else 1
            oi.advertise_subnet = bool(kind == LOOPBACK and cfg is not None
                                       and cfg.network == "point-to-point")
            if kind == BROADCAST and oi.state == "DOWN":
                if oi.priority == 0:
                    oi.state = "DROTHER"
                else:
                    oi.state = "WAITING"
                    oi.wait_until = now + oi.dead


# ---------------------------------------------------------------------------
# Hellos
# ---------------------------------------------------------------------------

def _hello(st: OSPFState, proc: Process, oi: OspfIface) -> "OSPFHello":
    from simulator_core.frames import OSPFHello
    auth_type, key, key_id = auth_of(st, proc, oi.name, oi.area)
    p2p = oi.kind == P2P
    return OSPFHello(
        router_id=proc.router_id, area=oi.area, mask=oi.mask, hello=oi.hello, dead=oi.dead,
        priority=oi.priority, dr=ZERO if p2p else oi.dr, bdr=ZERO if p2p else oi.bdr,
        neighbors=tuple(sorted(oi.neighbors)), stub=proc.area_cfg(oi.area).stub,
        auth_type=auth_type, auth_key=key, key_id=key_id,
    )


def _send_hello(sim, owner, st: OSPFState, proc: Process, oi: OspfIface) -> None:
    from simulator_core.events import FrameTransmit
    from simulator_core.frames import EthernetFrame, IPv4Packet
    iface = owner._device.interfaces.get(oi.name)
    if iface is None:
        return
    pkt = IPv4Packet(src=oi.addr, dst=ALL_SPF_ROUTERS, protocol=IPv4Packet.PROTOCOL_OSPF,
                     ttl=1, payload=_hello(st, proc, oi))
    frame = EthernetFrame(src_mac=iface.mac, dst_mac=OSPF_MAC,
                          ethertype=EthernetFrame.ETHERTYPE_IPV4, payload=pkt,
                          frame_id=str(uuid.uuid4()))
    if _is_switch(owner):
        vlan = owner.l3_vlan_of(oi.name)
        if vlan is not None:
            owner._svi_send(sim.clock + 1, frame, vlan)
        return
    owner._schedule_tx(FrameTransmit(time=sim.clock + 1, seq=sim.next_seq(),
                                     device_id=_device_id(owner), interface_name=oi.name,
                                     frame=frame))


def _rate_log(sim, owner, proc: Process, key: tuple, severity: int, mnemonic: str, text: str) -> None:
    if key in proc.logged:
        return
    proc.logged.add(key)
    sim.log_event(_device_id(owner), "OSPF", severity, mnemonic, text)


def _trigger(sim, owner, proc: Process, iface_name: str) -> None:
    trig = getattr(sim, "_ospf_triggered", None)
    if trig is not None:
        trig.add((id(owner), proc.pid, iface_name))


def receive(sim, owner, iface_name: str, src: IPv4Address, hello: "OSPFHello") -> None:
    """A hello arrived on *iface_name* (the logical interface: subinterface / SVI)."""
    from simulator_core.naming import long_name
    st = owner.__dict__.get("ospf")
    if st is None:
        return
    proc = st.process_of_iface(iface_name)
    if proc is None or proc.router_id is None:
        return
    oi = proc.ifaces[iface_name]
    if oi.passive or oi.kind == LOOPBACK:
        return
    now = getattr(sim, "_ospf_now", None)
    now = sim.lab_time if now is None else now
    where = long_name(iface_name)
    if hello.router_id == proc.router_id:
        if src != oi.addr:
            _rate_log(sim, owner, proc, ("dup", iface_name, src), 4, "DUP_RTRID_NBR",
                      f"OSPF detected duplicate router-id {hello.router_id} from {src} "
                      f"on interface {where}")
        return
    if hello.area != oi.area:
        what = ("mismatched area ID, from backbone area must be virtual-link but not found"
                if hello.area == 0 else "mismatched area ID")
        _rate_log(sim, owner, proc, ("area", iface_name, src, hello.area), 4, "ERRRCV",
                  f"Received invalid packet: {what} from {src}, {where}")
        return
    auth_type, key, key_id = auth_of(st, proc, oi.name, oi.area)
    if hello.auth_type != auth_type:
        return
    if auth_type == 1 and hello.auth_key != key:
        return
    if auth_type == 2:
        cfg = st.iface_cfg.get(iface_name)
        keys = cfg.md5_keys if cfg is not None else {}
        if keys.get(hello.key_id) is None or keys.get(hello.key_id) != hello.auth_key:
            return
    if hello.hello != oi.hello or hello.dead != oi.dead:
        return
    if oi.kind == BROADCAST and (hello.mask != oi.mask or src not in oi.network):
        return
    if hello.stub != proc.area_cfg(oi.area).stub:
        return
    nbr = oi.neighbors.get(hello.router_id)
    if nbr is None:
        nbr = Neighbor(rid=hello.router_id, ip=src, priority=hello.priority, state=INIT,
                       dr=hello.dr, bdr=hello.bdr, last_heard=now, since=now)
        oi.neighbors[hello.router_id] = nbr
        _log_adj(sim, owner, proc, oi, nbr, DOWN, INIT, "Received Hello")
        _trigger(sim, owner, proc, iface_name)
    before = (nbr.priority, nbr.dr, nbr.bdr, nbr.ip)
    nbr.ip, nbr.priority, nbr.dr, nbr.bdr = src, hello.priority, hello.dr, hello.bdr
    nbr.last_heard = now
    if proc.router_id in hello.neighbors:
        if nbr.state == INIT:
            _set_state(sim, owner, proc, oi, nbr, TWO_WAY, "2-Way Received", now)
            oi.elect = True
            _trigger(sim, owner, proc, iface_name)
    elif nbr.state in (TWO_WAY, FULL):
        _set_state(sim, owner, proc, oi, nbr, INIT, "1-Way", now)
        oi.elect = True
    if oi.kind == BROADCAST:
        if (oi.state == "WAITING" and _ORDER[nbr.state] >= 2
                and (hello.bdr == src or (hello.dr == src and hello.bdr == ZERO))):
            oi.backup_seen = True
        if before != (nbr.priority, nbr.dr, nbr.bdr, nbr.ip) and _ORDER[nbr.state] >= 2:
            oi.elect = True


# ---------------------------------------------------------------------------
# DR / BDR election (RFC 2328 9.4) and adjacencies
# ---------------------------------------------------------------------------

def _elect(proc: Process, oi: OspfIface) -> None:
    """
    RFC 2328 9.4: BDR from the routers not declaring themselves DR (those
    declaring themselves BDR first), DR from those declaring themselves DR
    (else the BDR), highest priority then router ID; repeated once when
    this router's own role changes.  An existing DR / BDR keeps its role.
    """
    others = [(n.priority, n.rid, n.ip, n.dr, n.bdr) for n in oi.neighbors.values()
              if _ORDER[n.state] >= 2 and n.priority > 0]

    def calc(my_dr, my_bdr):
        pool = list(others)
        if oi.priority > 0:
            pool.append((oi.priority, proc.router_id, oi.addr, my_dr, my_bdr))
        not_dr = [c for c in pool if c[3] != c[2]]
        declared_bdr = [c for c in not_dr if c[4] == c[2]]
        bdr_from = declared_bdr or not_dr
        bdr = max(bdr_from, key=lambda c: (c[0], int(c[1])))[2] if bdr_from else ZERO
        declared_dr = [c for c in pool if c[3] == c[2]]
        dr = max(declared_dr, key=lambda c: (c[0], int(c[1])))[2] if declared_dr else bdr
        return dr, bdr

    dr, bdr = calc(oi.dr, oi.bdr)
    if (dr == oi.addr) != (oi.dr == oi.addr) or (bdr == oi.addr) != (oi.bdr == oi.addr):
        dr, bdr = calc(dr, bdr)
    if dr == bdr:
        bdr = ZERO
    oi.dr, oi.bdr = dr, bdr
    if oi.priority == 0:
        oi.state = "DROTHER"
    elif dr == oi.addr:
        oi.state = "DR"
    elif bdr == oi.addr:
        oi.state = "BDR"
    else:
        oi.state = "DROTHER"


def _adjacencies(sim, owner, proc: Process, oi: OspfIface, now: float) -> None:
    for nbr in list(oi.neighbors.values()):
        if _ORDER[nbr.state] < 2:
            continue
        if oi.kind == P2P:
            adjacent = True
        elif oi.state == "WAITING":
            adjacent = False
        else:
            adjacent = (oi.state in ("DR", "BDR") or nbr.ip in (oi.dr, oi.bdr))
        if adjacent and nbr.state == TWO_WAY:
            _set_state(sim, owner, proc, oi, nbr, FULL, "Loading Done", now)
        elif not adjacent and nbr.state == FULL:
            _set_state(sim, owner, proc, oi, nbr, TWO_WAY, "AdjOK?", now)


def _settle(sim, owner, proc: Process, oi: OspfIface, now: float) -> None:
    """Timers and elections for one interface at lab time *now*."""
    for rid, nbr in sorted(oi.neighbors.items()):
        if now - nbr.last_heard >= oi.dead:
            _drop_neighbor(sim, owner, proc, oi, rid, "Dead timer expired")
    if oi.kind == BROADCAST:
        if oi.state == "WAITING" and (oi.backup_seen or (oi.wait_until is not None
                                                          and now >= oi.wait_until)):
            oi.wait_until = None
            oi.backup_seen = False
            oi.elect = True
            _elect(proc, oi)
            _dirty(sim)
        elif oi.elect and oi.state != "WAITING":
            roles = (oi.dr, oi.bdr, oi.state)
            _elect(proc, oi)
            if roles != (oi.dr, oi.bdr, oi.state):
                _dirty(sim)
    oi.elect = False
    _adjacencies(sim, owner, proc, oi, now)


# ---------------------------------------------------------------------------
# Running OSPF on lab time
# ---------------------------------------------------------------------------

def _speakers(sim) -> list[tuple[str, Any, OSPFState]]:
    out = []
    for dev_id, owner in sorted(list(sim._routers.items()) + list(sim._switches.items())):
        if dev_id in sim._offline:
            continue
        st = owner.__dict__.get("ospf")
        if st is not None and st.processes:
            out.append((dev_id, owner, st))
    return out


def _next_event(speakers, after: float) -> Optional[float]:
    best = None
    for _d, _o, st in speakers:
        for proc in st.processes.values():
            for oi in proc.ifaces.values():
                times = []
                if not oi.passive and oi.kind != LOOPBACK:
                    times.append(oi.up_since if oi.last_tx is None else oi.last_tx + oi.hello)
                if oi.state == "WAITING" and oi.wait_until is not None:
                    times.append(oi.wait_until)
                times += [n.last_heard + oi.dead for n in oi.neighbors.values()]
                for t in times:
                    t = max(t, after)
                    if best is None or t < best:
                        best = t
    return best


def _round(sim, speakers, t: float) -> None:
    """Everything due at lab time *t*: hellos out, received, then timers and elections."""
    sim._ospf_now = t
    sim._ospf_triggered = set()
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
                    _send_hello(sim, owner, st, proc, oi)
                    oi.last_tx = t
                    sent = True
    if sent:
        sim.run()
    # Hellos answered at once while neighbours appear (a triggered hello),
    # so two routers that come up together see each other in one round.
    for _ in range(3):
        trig = sim._ospf_triggered
        if not trig:
            break
        sim._ospf_triggered = set()
        for _d, owner, st in speakers:
            for proc in st.processes.values():
                for oi in proc.ifaces.values():
                    if (id(owner), proc.pid, oi.name) in trig and not oi.passive:
                        _send_hello(sim, owner, st, proc, oi)
        sim.run()
    for _d, owner, st in speakers:
        for proc in st.processes.values():
            for oi in proc.ifaces.values():
                _settle(sim, owner, proc, oi, t)
    if getattr(sim, "_ospf_dirty", False):
        sim._ospf_dirty = False
        compute(sim, speakers, t)
    sim._ospf_now = None
    sim._ospf_triggered = None


def run(sim: "Simulation", exchange: bool = True) -> None:
    """
    Bring OSPF up to the current lab time.  With *exchange*, hellos due
    since the last run are sent and timers run; without it (after a
    configuration change) only interfaces, adjacencies on interfaces that
    went down, and routes are updated.
    """
    now = sim.lab_time
    speakers = _speakers(sim)
    for _d, owner, st in speakers:
        _sync(sim, owner, st, now)
    if exchange:
        start = getattr(sim, "_ospf_clock", None)
        if start is None:
            # First run: from when the earliest OSPF interface came up.
            ups = [oi.up_since for _d, _o, st in speakers for p in st.processes.values()
                   for oi in p.ifaces.values()]
            start = min(ups + [now])
        if now - start > MAX_CATCH_UP:
            # Nothing changes while nobody touches the lab: replay only
            # the last MAX_CATCH_UP seconds, with every timer moved along.
            shift = now - MAX_CATCH_UP - start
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
            start = now - MAX_CATCH_UP
        t = start
        for _ in range(2000):
            nxt = _next_event(speakers, t)
            if nxt is None or nxt > now:
                break
            t = nxt
            _round(sim, speakers, t)
        sim._ospf_clock = now
    else:
        for _d, owner, st in speakers:
            for proc in st.processes.values():
                for oi in proc.ifaces.values():
                    if oi.elect:
                        _settle(sim, owner, proc, oi, now)
    compute(sim, speakers, now)
    # Devices whose OSPF stopped (process removed, offline, routing off)
    # keep no OSPF routes.
    active = {id(o) for _d, o, _s in speakers}
    for dev_id, owner in list(sim._routers.items()) + list(sim._switches.items()):
        st = owner.__dict__.get("ospf")
        if st is None or id(owner) in active:
            continue
        for proc in st.processes.values():
            if proc.ifaces or proc.routes:
                for oi in proc.ifaces.values():
                    _iface_down(sim, owner, proc, oi, "Interface down or detached")
                proc.ifaces.clear()
                _install(owner, proc, {}, now)
                proc.routes = {}


# ---------------------------------------------------------------------------
# Link-state database and SPF
# ---------------------------------------------------------------------------

@dataclass
class _Node:
    dev_id: str
    owner: Any
    st: OSPFState
    proc: Process

    @property
    def rid(self) -> IPv4Address:
        return self.proc.router_id


def _router_lsa(node: _Node, area: int) -> dict:
    """The links of *node*'s router LSA for *area*."""
    proc = node.proc
    links = []
    for oi in sorted(proc.ifaces.values(), key=lambda o: o.name):
        if oi.area != area:
            continue
        if oi.kind == LOOPBACK:
            net = oi.network if oi.advertise_subnet else IPv4Network(f"{oi.addr}/32")
            links.append(("stub", net, oi.cost, oi.name))
            continue
        full = [n for n in oi.neighbors.values() if n.state == FULL]
        if oi.kind == P2P:
            for n in sorted(full, key=lambda n: n.rid):
                links.append(("p2p", n.rid, oi.addr, oi.cost, oi.name, n.ip))
            links.append(("stub", oi.network, oi.cost, oi.name))
            continue
        dr_full = (oi.state == "DR" and full) or any(n.ip == oi.dr for n in full)
        if dr_full and oi.dr != ZERO:
            links.append(("transit", oi.dr, oi.addr, oi.cost, oi.name))
        else:
            links.append(("stub", oi.network, oi.cost, oi.name))
    return {"links": links, "abr": proc.is_abr, "asbr": proc.is_asbr}


def _network_lsas(node: _Node, area: int) -> list[tuple]:
    out = []
    for oi in node.proc.ifaces.values():
        if oi.area == area and oi.kind == BROADCAST and oi.state == "DR":
            full = sorted(n.rid for n in oi.neighbors.values() if n.state == FULL)
            if full:
                out.append((oi.addr, oi.network, [node.rid] + full))
    return out


def _spf(root: IPv4Address, rlsa: dict, nlsa: dict) -> tuple[dict, dict]:
    """
    Dijkstra over router (R) and transit network (N) vertices.  Returns
    (distance, next hops) per vertex; next hops are sets of
    (next-hop address or None, outgoing interface).
    """
    start = ("R", root)
    dist = {start: 0}
    hops: dict = {start: set()}
    done = set()
    heap = [(0, 1, str(root), start)]
    while heap:
        d, _o, _k, v = heapq.heappop(heap)
        if v in done:
            continue
        done.add(v)
        edges = []
        if v[0] == "R":
            for link in rlsa.get(v[1], {}).get("links", []):
                if link[0] == "p2p":
                    back = rlsa.get(link[1], {}).get("links", [])
                    if not any(b[0] == "p2p" and b[1] == v[1] for b in back):
                        continue
                    nh = {(link[5], link[4])} if v == start else hops[v]
                    edges.append((("R", link[1]), link[3], nh))
                elif link[0] == "transit":
                    net = nlsa.get(link[1])
                    if net is None or v[1] not in net[1]:
                        continue
                    nh = {(None, link[4])} if v == start else hops[v]
                    edges.append((("N", link[1]), link[3], nh))
        else:
            net = nlsa[v[1]]
            attached_direct = all(h[0] is None for h in hops[v]) and hops[v]
            for rid in net[1]:
                links = rlsa.get(rid, {}).get("links", [])
                mine = [l for l in links if l[0] == "transit" and l[1] == v[1]]
                if not mine:
                    continue
                if attached_direct:
                    nh = {(mine[0][2], h[1]) for h in hops[v]}
                else:
                    nh = hops[v]
                edges.append((("R", rid), 0, nh))
        for w, cost, nh in edges:
            if w in done:
                continue
            nd = d + cost
            if w not in dist or nd < dist[w]:
                dist[w] = nd
                hops[w] = set(nh)
                heapq.heappush(heap, (nd, 0 if w[0] == "N" else 1, str(w[1]), w))
            elif nd == dist[w]:
                hops[w] |= set(nh)
    return dist, hops


def _add_route(table: dict, prefix: IPv4Network, cost: int, nh: set, origin) -> None:
    cur = table.get(prefix)
    if cur is None or cost < cur[0]:
        table[prefix] = (cost, set(nh), origin)
    elif cost == cur[0]:
        cur[1].update(nh)


def _intra(root: IPv4Address, rlsa: dict, nlsa: dict) -> tuple[dict, dict]:
    """(prefix -> (cost, hops, adv router), router rid -> (cost, hops, lsa))."""
    dist, hops = _spf(root, rlsa, nlsa)
    routes: dict = {}
    routers: dict = {}
    for v, d in dist.items():
        if v[0] == "N":
            dr_ip = v[1]
            net = nlsa[dr_ip][0]
            _add_route(routes, net, d, hops[v], nlsa[dr_ip][2])
        else:
            lsa = rlsa.get(v[1], {})
            routers[v[1]] = (d, hops[v], lsa)
            for link in lsa.get("links", []):
                if link[0] == "stub":
                    nh = {(None, link[3])} if v[1] == root else hops[v]
                    _add_route(routes, link[1], d + link[2], nh, v[1])
    return routes, routers


def _components(nodes: list[_Node], area: Optional[int], nonstub_only: bool = False) -> dict:
    """node index -> component id, joined by two-way FULL adjacencies (in *area*)."""
    by_rid: dict = {}
    for i, n in enumerate(nodes):
        by_rid.setdefault(n.rid, i)
    parent = list(range(len(nodes)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def full_with(n: _Node, rid, a) -> bool:
        return any(oi.area == a and rid in oi.neighbors and oi.neighbors[rid].state == FULL
                   for oi in n.proc.ifaces.values())

    for i, n in enumerate(nodes):
        for oi in n.proc.ifaces.values():
            if area is not None and oi.area != area:
                continue
            if nonstub_only and n.proc.area_cfg(oi.area).stub:
                continue
            for rid, nbr in oi.neighbors.items():
                j = by_rid.get(rid)
                if nbr.state != FULL or j is None or j == i:
                    continue
                if full_with(nodes[j], n.rid, oi.area):
                    parent[find(i)] = find(j)
    return {i: find(i) for i in range(len(nodes))}


def _externals(node: _Node) -> list[tuple]:
    """(prefix, metric, type) of the external LSAs *node* originates."""
    proc, owner = node.proc, node.owner
    from simulator_core.l3.routing import RouteSource
    out = []
    rt = owner.routing_table
    ospf_ifaces = set(proc.ifaces)

    def classful(net: IPv4Network) -> bool:
        first = int(net.network_address) >> 24
        bits = 8 if first < 128 else 16 if first < 192 else 24
        return net.prefixlen == bits

    for kind, source in (("connected", RouteSource.CONNECTED), ("static", RouteSource.STATIC)):
        opts = proc.redistribute.get(kind)
        if opts is None:
            continue
        for r in rt.routes:
            if r.source != source or r.network.prefixlen == 0:
                continue
            if source == RouteSource.CONNECTED and r.outgoing_interface in ospf_ifaces:
                continue
            if not opts.get("subnets") and not classful(r.network):
                continue
            out.append((r.network, opts.get("metric") or EXTERNAL_METRIC, opts.get("metric_type") or 2))
    di = proc.default_info
    if di is not None:
        has_default = any(r.network.prefixlen == 0 and r.source != RouteSource.OSPF for r in rt.routes)
        if di.get("always") or has_default:
            out.append((DEFAULT_ROUTE, di.get("metric") or DEFAULT_INFO_METRIC, di.get("metric_type") or 2))
    seen = {}
    for p, m, t in out:
        seen.setdefault(p, (p, m, t))
    return list(seen.values())


def compute(sim, speakers, now: float) -> None:
    """Build every area's database, run SPF everywhere and install the routes."""
    nodes = [_Node(d, o, st, p) for d, o, st in speakers
             for p in (st.processes[k] for k in sorted(st.processes)) if p.router_id is not None]
    if not nodes:
        return
    for n in nodes:
        areas = {oi.area for oi in n.proc.ifaces.values()}
        n.proc.is_abr = len(areas) > 1 and 0 in areas
        n.proc.is_asbr = bool(n.proc.redistribute or n.proc.default_info is not None)
    all_areas = sorted({oi.area for n in nodes for oi in n.proc.ifaces.values()})
    comp = {a: _components(nodes, a) for a in all_areas}
    as_comp = _components(nodes, None, nonstub_only=True)
    rlsa = {a: {} for a in all_areas}       # area -> comp -> rid -> lsa
    nlsa = {a: {} for a in all_areas}       # area -> comp -> dr ip -> (net, attached, adv)
    for i, n in enumerate(nodes):
        for a in {oi.area for oi in n.proc.ifaces.values()}:
            c = comp[a][i]
            rlsa[a].setdefault(c, {}).setdefault(n.rid, _router_lsa(n, a))
            for dr_ip, net, attached in _network_lsas(n, a):
                nlsa[a].setdefault(c, {})[dr_ip] = (net, attached, n.rid)
    intra: dict = {}            # (i, area) -> (routes, routers)
    for i, n in enumerate(nodes):
        for a in {oi.area for oi in n.proc.ifaces.values()}:
            c = comp[a][i]
            intra[(i, a)] = _intra(n.rid, rlsa[a].get(c, {}), nlsa[a].get(c, {}))
    externals = {i: _externals(n) for i, n in enumerate(nodes)}

    def node_areas(i):
        return sorted({oi.area for oi in nodes[i].proc.ifaces.values()})

    def summaries(inter_prev):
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
                        _add_route(routes, p, reach[0] + cost, reach[1], m.rid)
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

    inter_asbr_prev: dict = {}
    s3, s4 = summaries({})
    inter, inter_asbr = inter_area(s3, s4)
    inter_asbr_prev = inter_asbr
    s3, s4 = summaries(inter)
    inter, inter_asbr = inter_area(s3, s4)

    for i, n in enumerate(nodes):
        proc = n.proc
        areas = node_areas(i)
        best: dict = {}           # prefix -> (rank, cost, tiebreak, hops, origin, code)
        for a in areas:
            for p, (cost, nh, origin) in intra[(i, a)][0].items():
                _offer(best, p, (0, cost, 0), nh, origin, "O")
        for a in areas:
            for p, (cost, nh, origin) in inter.get((i, a), {}).items():
                _offer(best, p, (1, cost, 0), nh, origin, "O IA")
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
                        _offer(best, p, (2, metric + path[0], 0), path[1], m.rid, "O E1")
                    else:
                        _offer(best, p, (3, metric, path[0]), path[1], m.rid, "O E2")
        routes = {}
        for p, (rank, nh, origin, code) in best.items():
            hops = sorted((h for h in nh if h[0] is not None), key=lambda h: (str(h[1]), int(h[0])))
            routes[p] = {"code": code, "cost": rank[1], "hops": hops[:proc.max_paths],
                         "origin": origin, "connected": any(h[0] is None for h in nh)}
        proc.routes = routes
        _store_db(sim, nodes, i, areas, comp, rlsa, nlsa, s3, s4, externals, as_comp, now)
        _install(n.owner, proc, routes, now)


def _offer(best: dict, prefix, rank: tuple, nh: set, origin, code: str) -> None:
    cur = best.get(prefix)
    if cur is None or rank < cur[0]:
        best[prefix] = (rank, set(nh), origin, code)
    elif rank == cur[0]:
        cur[1].update(nh)


def _install(owner, proc: Process, routes: dict, now: float) -> None:
    """Replace the process's OSPF routes in the routing table."""
    from simulator_core.l3.routing import RouteEntry, RouteSource
    rt = owner.routing_table
    old = {(r.network, r.next_hop, r.outgoing_interface): r for r in rt._routes
           if r.source == RouteSource.OSPF and r.ospf_process == proc.pid}
    rt._routes = [r for r in rt._routes
                  if not (r.source == RouteSource.OSPF and r.ospf_process == proc.pid)]
    taken = {r.network for r in rt._routes if r.active
             and r.source not in (RouteSource.OSPF, RouteSource.DHCP)}
    taken |= {r.network for r in rt._routes if r.source == RouteSource.OSPF}
    for prefix in sorted(routes, key=lambda p: (int(p.network_address), p.prefixlen)):
        info = routes[prefix]
        if prefix in taken or info["connected"] or not info["hops"]:
            continue
        for nh_ip, iface in info["hops"]:
            prev = old.get((prefix, nh_ip, iface))
            same = prev is not None and prev.ospf_type == info["code"] and prev.ospf_cost == info["cost"]
            rt._routes.append(RouteEntry(
                network=prefix, next_hop=nh_ip, outgoing_interface=iface,
                source=RouteSource.OSPF, metric=DISTANCE, ospf_type=info["code"],
                ospf_cost=info["cost"], ospf_process=proc.pid,
                installed_at=prev.installed_at if same else now, origin=info["origin"],
            ))


def _lsa_meta(sim, key: tuple, body: Any, now: float) -> tuple[int, int, int]:
    """(age, sequence number, checksum) of an LSA, kept across SPF runs."""
    reg = sim.__dict__.setdefault("_ospf_lsa", {})
    sig = hashlib.md5(repr(body).encode()).hexdigest()
    cur = reg.get(key)
    if cur is None:
        cur = reg[key] = [INITIAL_SEQ, now, sig]
    elif cur[2] != sig:
        refreshes = int((now - cur[1]) // LS_REFRESH)
        cur[0] = cur[0] + refreshes + 1
        cur[1], cur[2] = now, sig
    elapsed = max(0.0, now - cur[1])
    seq = cur[0] + int(elapsed // LS_REFRESH)
    age = int(elapsed % LS_REFRESH)
    checksum = int(hashlib.md5(f"{key}{sig}{seq}".encode()).hexdigest()[:4], 16)
    return age, seq, checksum


def _store_db(sim, nodes, i, areas, comp, rlsa, nlsa, s3, s4, externals, as_comp, now) -> None:
    """What ``show ip ospf database`` prints for node *i*."""
    proc = nodes[i].proc
    db: dict = {"areas": {}, "external": []}
    for a in areas:
        c = comp[a][i]
        members = [j for j in range(len(nodes)) if comp[a].get(j) == c]
        area_db = {"router": [], "network": [], "summary": [], "asbr": []}
        for rid, lsa in sorted(rlsa[a].get(c, {}).items()):
            age, seq, ck = _lsa_meta(sim, ("router", a, rid), lsa["links"], now)
            area_db["router"].append({"id": rid, "adv": rid, "age": age, "seq": seq, "checksum": ck,
                                      "links": len(lsa["links"]), "lsa": lsa})
        for dr_ip, (net, attached, adv) in sorted(nlsa[a].get(c, {}).items()):
            age, seq, ck = _lsa_meta(sim, ("network", a, dr_ip), (str(net), attached), now)
            area_db["network"].append({"id": dr_ip, "adv": adv, "age": age, "seq": seq,
                                       "checksum": ck, "mask": net.netmask, "attached": attached})
        for j in members:
            abr = nodes[j]
            for p, cost in sorted(s3.get((j, a), {}).items(), key=lambda kv: int(kv[0].network_address)):
                age, seq, ck = _lsa_meta(sim, ("summary", a, p, abr.rid), cost, now)
                area_db["summary"].append({"id": p.network_address, "adv": abr.rid, "age": age,
                                           "seq": seq, "checksum": ck, "mask": p.netmask,
                                           "metric": cost})
            for rid, cost in sorted(s4.get((j, a), {}).items()):
                age, seq, ck = _lsa_meta(sim, ("asbr", a, rid, abr.rid), cost, now)
                area_db["asbr"].append({"id": rid, "adv": abr.rid, "age": age, "seq": seq,
                                        "checksum": ck, "metric": cost})
        db["areas"][a] = area_db
    if any(not proc.area_cfg(a).stub for a in areas):
        for j, m in enumerate(nodes):
            if as_comp.get(j) != as_comp[i]:
                continue
            for p, metric, mtype in externals.get(j, []):
                age, seq, ck = _lsa_meta(sim, ("external", p, m.rid), (metric, mtype), now)
                db["external"].append({"id": p.network_address, "adv": m.rid, "age": age,
                                       "seq": seq, "checksum": ck, "mask": p.netmask,
                                       "metric": metric, "type": mtype})
    sig = repr([(a, [(r["id"], r["seq"]) for k in ("router", "network", "summary", "asbr")
                     for r in db["areas"][a][k]]) for a in areas]
               + [(e["id"], e["adv"], e["seq"]) for e in db["external"]])
    if sig != proc.db_sig:
        proc.db_sig = sig
        proc.spf_runs += 1
        proc.last_spf = now
    proc.db = db

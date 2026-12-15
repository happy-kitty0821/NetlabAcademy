"""
simulator_core.l3.nat
~~~~~~~~~~~~~~~~~~~~~
Inside source NAT and PAT on a router, as on IOS (the commands are in
cli/nat.py).

* ``ip nat inside`` / ``ip nat outside`` mark the interfaces.  Only packets
  routed from an inside interface out of an outside one have their source
  translated; packets arriving on an outside interface for an inside global
  address have their destination translated back before they are routed.
* ``ip nat inside source static <local> <global>`` (one to one, both ways)
  and ``ip nat inside source static tcp | udp <local> <port> <global>
  <port>`` (a port forward).
* ``ip nat pool <name> <start> <end> netmask <mask> | prefix-length <n>``
  and ``ip nat inside source list <acl> pool <name> [overload]`` (dynamic
  NAT: each inside host gets the next free pool address; with overload,
  PAT on the pool's first address).
* ``ip nat inside source list <acl> interface <if> overload`` (PAT on the
  outside interface's address).
* The access list picks the inside hosts: a packet is translated only when
  the list exists, has entries and permits it.  A packet the rules don't
  match is routed untranslated; one that needs a pool address when none
  is free is dropped (a "miss").
* PAT keeps flows apart by port: the ICMP echo identifier and the UDP
  ports of traceroute probes are rewritten when two inside hosts would
  otherwise share one.  An ICMP error about a translated packet (time
  exceeded, unreachable) is translated back, inner packet included, so
  traceroute works through NAT.
* Translations time out as on IOS (ICMP and DNS 60 s, UDP 300 s, TCP and
  simple dynamic entries 24 h) and are learned state: they are cleared at
  boot and by ``clear ip nat translation *``.
* The router answers ARP on an outside interface for the static and pool
  addresses in that interface's subnet (IOS adds them as aliases).

Application-level gateways (addresses inside SIP or DNS payloads) and
``ip nat outside source`` are not simulated.

No host I/O, no sockets.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from ipaddress import IPv4Address, IPv4Network
from typing import Optional

from simulator_core.frames import (AAAMessage, ICMPMessage, IPv4Packet, SNMPMessage, TCPSegment,
                                   TFTPMessage, UDPProbe)

#: Translation timeouts (seconds), the IOS defaults.
TIMEOUT_ICMP = 60.0
TIMEOUT_DNS = 60.0
TIMEOUT_UDP = 300.0
TIMEOUT_TCP = 86400.0
TIMEOUT_SIMPLE = 86400.0

#: First port / identifier PAT hands out when the inside one is taken.
PAT_FIRST = 1024

DROP_POOL_EXHAUSTED = "NAT: no free address in pool {pool} (translation failed)"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass
class Pool:
    name: str
    start: IPv4Address
    end: IPv4Address
    prefix: int

    @property
    def netmask(self) -> IPv4Address:
        return IPv4Network(f"0.0.0.0/{self.prefix}").netmask

    def addresses(self) -> list[IPv4Address]:
        return [IPv4Address(n) for n in range(int(self.start), int(self.end) + 1)]

    def __contains__(self, addr: IPv4Address) -> bool:
        return int(self.start) <= int(addr) <= int(self.end)


@dataclass(frozen=True)
class StaticRule:
    local: IPv4Address
    global_: IPv4Address
    protocol: Optional[str] = None      # "tcp" | "udp" for a port forward
    local_port: Optional[int] = None
    global_port: Optional[int] = None

    @property
    def is_port(self) -> bool:
        return self.protocol is not None

    def config(self) -> str:
        if self.is_port:
            return (f"ip nat inside source static {self.protocol} {self.local} {self.local_port} "
                    f"{self.global_} {self.global_port}")
        return f"ip nat inside source static {self.local} {self.global_}"


@dataclass(frozen=True)
class DynamicRule:
    acl: str
    pool: Optional[str] = None
    interface: Optional[str] = None
    overload: bool = False

    def config(self, long_name) -> str:
        target = f"pool {self.pool}" if self.pool else f"interface {long_name(self.interface)}"
        return f"ip nat inside source list {self.acl} {target}" + (" overload" if self.overload else "")


# ---------------------------------------------------------------------------
# Translations
# ---------------------------------------------------------------------------

@dataclass
class Translation:
    """
    One row of ``show ip nat translations``.  A simple entry (protocol None)
    maps an inside local address to an inside global one; an extended entry
    is one flow, with ports (the ICMP identifier for ICMP).
    """
    inside_local: IPv4Address
    inside_global: IPv4Address
    protocol: Optional[str] = None      # None | "icmp" | "udp" | "tcp"
    local_port: Optional[int] = None
    global_port: Optional[int] = None
    outside: Optional[IPv4Address] = None
    outside_port: Optional[int] = None
    static: bool = False
    timeout: float = TIMEOUT_SIMPLE
    created: float = 0.0
    last_used: float = 0.0

    @property
    def extended(self) -> bool:
        return self.protocol is not None


@dataclass
class NatState:
    inside: set[str] = field(default_factory=set)
    outside: set[str] = field(default_factory=set)
    pools: dict[str, Pool] = field(default_factory=dict)
    statics: list[StaticRule] = field(default_factory=list)
    dynamics: list[DynamicRule] = field(default_factory=list)
    translations: list[Translation] = field(default_factory=list)
    hits: int = 0
    misses: int = 0
    expired: int = 0
    #: pool name -> allocation failures
    pool_misses: dict[str, int] = field(default_factory=dict)

    @property
    def configured(self) -> bool:
        return bool(self.inside or self.outside or self.pools or self.statics or self.dynamics)

    # -- configuration -------------------------------------------------------

    def add_static(self, rule: StaticRule) -> Optional[str]:
        for r in self.statics:
            if r == rule:
                return None
            if r.is_port == rule.is_port and (
                    (not rule.is_port and (r.local == rule.local or r.global_ == rule.global_))
                    or (rule.is_port and r.protocol == rule.protocol
                        and r.global_ == rule.global_ and r.global_port == rule.global_port)):
                return (f"% {rule.global_} already mapped "
                        f"({r.local} -> {r.global_})")
        self.statics.append(rule)
        self._sync_static_entries()
        return None

    def remove_static(self, rule: StaticRule) -> bool:
        if rule not in self.statics:
            return False
        self.statics.remove(rule)
        self.translations = [t for t in self.translations
                             if not (t.inside_local == rule.local and t.inside_global == rule.global_)]
        self._sync_static_entries()
        return True

    def _sync_static_entries(self) -> None:
        """One permanent row per static rule (port forwards show their ports)."""
        have = {(t.inside_local, t.inside_global, t.protocol, t.local_port)
                for t in self.translations if t.static}
        for r in self.statics:
            key = (r.local, r.global_, r.protocol, r.local_port)
            if key not in have:
                self.translations.append(Translation(
                    inside_local=r.local, inside_global=r.global_, protocol=r.protocol,
                    local_port=r.local_port, global_port=r.global_port, static=True,
                    timeout=float("inf")))

    def set_dynamic(self, rule: DynamicRule) -> None:
        # One mapping per access list, as on IOS: a new one replaces it.
        self.dynamics = [r for r in self.dynamics if r.acl != rule.acl] + [rule]

    def remove_dynamic(self, acl: str) -> bool:
        before = len(self.dynamics)
        self.dynamics = [r for r in self.dynamics if r.acl != acl]
        return len(self.dynamics) != before

    def aliases(self) -> set[IPv4Address]:
        """Addresses the router answers ARP for on its outside interfaces."""
        out = {r.global_ for r in self.statics}
        for p in self.pools.values():
            out.update(p.addresses())
        return out

    # -- runtime --------------------------------------------------------------

    def clear_runtime(self) -> None:
        self.translations = [t for t in self.translations if t.static]
        self.hits = self.misses = self.expired = 0
        self.pool_misses.clear()

    def clear_dynamic(self) -> None:
        self.translations = [t for t in self.translations if t.static]

    def clear_statistics(self) -> None:
        self.hits = self.misses = self.expired = 0
        self.pool_misses.clear()

    def expire(self, now: float) -> None:
        keep = []
        for t in self.translations:
            if t.static or now - t.last_used < t.timeout:
                keep.append(t)
            else:
                self.expired += 1
        # A simple dynamic entry stays while a flow still uses its address.
        self.translations = keep

    def simple_for_local(self, local: IPv4Address) -> Optional[Translation]:
        return next((t for t in self.translations
                     if not t.extended and t.inside_local == local), None)

    def simple_for_global(self, glob: IPv4Address) -> Optional[Translation]:
        return next((t for t in self.translations
                     if not t.extended and t.inside_global == glob), None)

    def port_taken(self, proto: str, glob: IPv4Address, port: int) -> bool:
        return any(t.protocol == proto and t.inside_global == glob and t.global_port == port
                   for t in self.translations)

    def free_port(self, proto: str, glob: IPv4Address, wanted: Optional[int]) -> Optional[int]:
        if wanted is not None and not self.port_taken(proto, glob, wanted):
            return wanted
        port = PAT_FIRST
        while self.port_taken(proto, glob, port):
            port += 1
        return port


def state_of(owner) -> NatState:
    st = owner.__dict__.get("nat")
    if st is None:
        st = owner.__dict__["nat"] = NatState()
    return st


def peek_state(owner) -> Optional[NatState]:
    return owner.__dict__.get("nat") if owner is not None else None


# ---------------------------------------------------------------------------
# Packets: protocol and ports as NAT sees them
# ---------------------------------------------------------------------------

def _endpoints(pkt: IPv4Packet) -> tuple[Optional[str], Optional[int], Optional[int], bool]:
    """
    (protocol, source port, destination port, ports rewritable) for *pkt*.
    ICMP echoes use their identifier as both ports; traceroute probes carry
    real UDP ports.  Other UDP / TCP traffic in the simulator has its ports
    implied by the payload (DNS, syslog, Skinny...), so NAT translates its
    addresses and keeps its ports.
    """
    icmp = pkt.icmp
    if icmp is not None:
        if icmp.type in (ICMPMessage.ECHO_REQUEST, ICMPMessage.ECHO_REPLY):
            return "icmp", icmp.identifier, icmp.identifier, True
        return None, None, None, False
    probe = pkt.udp_probe
    if probe is not None:
        return "udp", probe.src_port, probe.dst_port, True
    segment = pkt.tcp
    if segment is not None:
        return "tcp", segment.src_port, segment.dst_port, True
    radius = pkt.aaa
    if radius is not None:
        return "udp", radius.src_port, radius.dst_port, True
    tftp = pkt.tftp
    if tftp is not None:
        return "udp", tftp.src_port, tftp.dst_port, True
    snmp = pkt.snmp
    if snmp is not None:
        return "udp", snmp.src_port, snmp.dst_port, True
    if pkt.protocol in (IPv4Packet.PROTOCOL_UDP, IPv4Packet.PROTOCOL_TCP):
        from simulator_core.l3.acl import flow_of
        f = flow_of(pkt)
        proto = "udp" if pkt.protocol == IPv4Packet.PROTOCOL_UDP else "tcp"
        return proto, f.src_port, f.dst_port, False
    return None, None, None, False


def _timeout(pkt: IPv4Packet, proto: Optional[str]) -> float:
    if proto == "icmp":
        return TIMEOUT_ICMP
    if pkt.dns is not None:
        return TIMEOUT_DNS
    if proto == "udp":
        return TIMEOUT_UDP
    if proto == "tcp":
        return TIMEOUT_TCP
    return TIMEOUT_SIMPLE


def _rewrite(pkt: IPv4Packet, *, src: Optional[IPv4Address] = None,
             dst: Optional[IPv4Address] = None, src_port: Optional[int] = None,
             dst_port: Optional[int] = None) -> IPv4Packet:
    payload = pkt.payload
    icmp = pkt.icmp
    if icmp is not None and icmp.type in (ICMPMessage.ECHO_REQUEST, ICMPMessage.ECHO_REPLY):
        port = src_port if icmp.type == ICMPMessage.ECHO_REQUEST else dst_port
        if port is None:
            port = src_port if src_port is not None else dst_port
        if port is not None and port != icmp.identifier:
            payload = replace(icmp, identifier=port)
    elif isinstance(payload, (UDPProbe, TCPSegment, AAAMessage, TFTPMessage, SNMPMessage)):
        payload = replace(payload,
                          src_port=src_port if src_port is not None else payload.src_port,
                          dst_port=dst_port if dst_port is not None else payload.dst_port)
        ftp = payload.ftp if isinstance(payload, TCPSegment) else None
        if (ftp is not None and ftp.code == 227 and src is not None
                and ftp.pasv_address == pkt.src):
            # The FTP ALG: a server's passive-mode reply names its own
            # (inside) address; the client must be told the translated one.
            payload = replace(payload, ftp=replace(ftp, pasv_address=src))
    return replace(pkt, src=src if src is not None else pkt.src,
                   dst=dst if dst is not None else pkt.dst, payload=payload)


def _error_original(pkt: IPv4Packet) -> Optional[IPv4Packet]:
    icmp = pkt.icmp
    if icmp is not None and icmp.is_error and icmp.original is not None:
        return icmp.original
    return None


def _with_original(pkt: IPv4Packet, original: IPv4Packet, **outer) -> IPv4Packet:
    return replace(pkt, payload=replace(pkt.icmp, original=original), **outer)


# ---------------------------------------------------------------------------
# Outside -> inside
# ---------------------------------------------------------------------------

def untranslate_inbound(sim, st: NatState, pkt: IPv4Packet) -> IPv4Packet:
    """
    A packet that arrived on an outside interface: if it is for an inside
    global address, give it the inside local address (and port) back.
    """
    now = sim.lab_time
    st.expire(now)
    original = _error_original(pkt)
    if original is not None:
        # An ICMP error about a packet we translated on its way out.
        proto, sport, _dport, _rw = _endpoints(original)
        t = _find_flow_by_global(st, proto, original.src, sport, original.dst)
        if t is None:
            t = st.simple_for_global(original.src) if original.src == pkt.dst else None
            if t is None:
                return pkt
            inner = _rewrite(original, src=t.inside_local)
        else:
            inner = _rewrite(original, src=t.inside_local, src_port=t.local_port)
        t.last_used = now
        st.hits += 1
        return _with_original(pkt, inner, dst=t.inside_local)

    proto, sport, dport, _rw = _endpoints(pkt)
    t = _find_flow_by_global(st, proto, pkt.dst, dport, pkt.src, sport)
    if t is not None:
        t.last_used = now
        st.hits += 1
        return _rewrite(pkt, dst=t.inside_local, dst_port=t.local_port)

    # A port forward, or a one-to-one mapping (static or dynamic).
    for r in st.statics:
        if r.is_port and r.global_ == pkt.dst and r.protocol == proto and r.global_port == dport:
            _new_flow(st, pkt, now, local=r.local, glob=r.global_, proto=proto,
                      lport=r.local_port, gport=r.global_port, outside=pkt.src, oport=sport)
            st.misses += 1
            return _rewrite(pkt, dst=r.local, dst_port=r.local_port)
    simple = st.simple_for_global(pkt.dst)
    if simple is not None:
        simple.last_used = now
        if proto is not None:
            _new_flow(st, pkt, now, local=simple.inside_local, glob=simple.inside_global,
                      proto=proto, lport=dport, gport=dport, outside=pkt.src, oport=sport)
        st.hits += 1
        return _rewrite(pkt, dst=simple.inside_local)
    return pkt


def _find_flow_by_global(st: NatState, proto, glob, gport, outside=None, oport=None):
    if proto is None:
        return None
    candidates = [t for t in st.translations
                  if t.extended and not (t.static and t.outside is None)
                  and t.protocol == proto and t.inside_global == glob and t.global_port == gport]
    if not candidates:
        return None
    if outside is not None:
        # A flow's replies come from the host it went to; anything else
        # for this address and port is not part of it.
        return next((t for t in candidates if t.outside == outside), None)
    return candidates[0]


def _new_flow(st, pkt, now, *, local, glob, proto, lport, gport, outside, oport) -> Translation:
    t = Translation(inside_local=local, inside_global=glob, protocol=proto,
                    local_port=lport, global_port=gport, outside=outside, outside_port=oport,
                    timeout=_timeout(pkt, proto), created=now, last_used=now)
    st.translations.append(t)
    return t


# ---------------------------------------------------------------------------
# Inside -> outside
# ---------------------------------------------------------------------------

def translate_outbound(sim, owner, st: NatState, pkt: IPv4Packet, egress: str):
    """
    A packet routed from an inside interface out of the outside interface
    *egress*.  Returns the translated packet, the packet unchanged when no
    rule matches, or a drop reason (str) when a pool has no free address.
    """
    now = sim.lab_time
    st.expire(now)
    original = _error_original(pkt)
    if original is not None:
        return _outbound_error(st, pkt, original, now)

    proto, sport, dport, rewritable = _endpoints(pkt)

    # An existing flow.
    if proto is not None:
        t = next((t for t in st.translations
                  if t.extended and t.outside is not None and t.protocol == proto
                  and t.inside_local == pkt.src and t.local_port == sport
                  and t.outside == pkt.dst and t.outside_port == dport), None)
        if t is not None:
            t.last_used = now
            st.hits += 1
            return _rewrite(pkt, src=t.inside_global, src_port=t.global_port)

    # A port forward answering, or a one-to-one static.
    for r in st.statics:
        if r.is_port and r.local == pkt.src and r.protocol == proto and r.local_port == sport:
            _new_flow(st, pkt, now, local=r.local, glob=r.global_, proto=proto,
                      lport=sport, gport=r.global_port, outside=pkt.dst, oport=dport)
            st.misses += 1
            return _rewrite(pkt, src=r.global_, src_port=r.global_port if rewritable else None)
    for r in st.statics:
        if not r.is_port and r.local == pkt.src:
            return _one_to_one(st, pkt, now, r.global_, proto, sport, dport)

    simple = st.simple_for_local(pkt.src)
    if simple is not None:
        simple.last_used = now
        return _one_to_one(st, pkt, now, simple.inside_global, proto, sport, dport)

    rule = _matching_rule(owner, st, pkt)
    if rule is None:
        return pkt
    st.misses += 1
    if rule.overload:
        glob = _overload_address(owner, st, rule, egress)
        if glob is None:
            return pkt
        if proto is None:
            # PAT needs ports: IOS cannot overload a portless protocol.
            return pkt
        # One inside address and port keeps one global port, whatever the
        # destination (IOS PAT is endpoint-independent).
        same = next((t for t in st.translations
                     if t.extended and not t.static and t.protocol == proto
                     and t.inside_local == pkt.src and t.local_port == sport
                     and t.inside_global == glob), None)
        if same is not None:
            gport = same.global_port
        else:
            gport = st.free_port(proto, glob, sport) if rewritable else sport
        _new_flow(st, pkt, now, local=pkt.src, glob=glob, proto=proto, lport=sport,
                  gport=gport, outside=pkt.dst, oport=dport)
        return _rewrite(pkt, src=glob, src_port=gport if rewritable else None)

    pool = st.pools.get(rule.pool)
    if pool is None:
        return pkt
    used = {t.inside_global for t in st.translations if not t.extended}
    used |= {r.global_ for r in st.statics}
    free = next((a for a in pool.addresses() if a not in used), None)
    if free is None:
        st.pool_misses[pool.name] = st.pool_misses.get(pool.name, 0) + 1
        return DROP_POOL_EXHAUSTED.format(pool=pool.name)
    st.translations.append(Translation(inside_local=pkt.src, inside_global=free,
                                       created=now, last_used=now))
    if proto is not None:
        _new_flow(st, pkt, now, local=pkt.src, glob=free, proto=proto, lport=sport,
                  gport=sport, outside=pkt.dst, oport=dport)
    return _rewrite(pkt, src=free)


def _one_to_one(st, pkt, now, glob, proto, sport, dport) -> IPv4Packet:
    if proto is not None:
        _new_flow(st, pkt, now, local=pkt.src, glob=glob, proto=proto, lport=sport,
                  gport=sport, outside=pkt.dst, oport=dport)
        st.misses += 1
    else:
        st.hits += 1
    return _rewrite(pkt, src=glob)


def _outbound_error(st: NatState, pkt: IPv4Packet, original: IPv4Packet, now) -> IPv4Packet:
    """An inside host's ICMP error about a packet that came in translated."""
    proto, _sport, dport, _rw = _endpoints(original)
    t = next((t for t in st.translations
              if t.extended and t.protocol == proto and t.inside_local == original.dst
              and t.local_port == dport and t.outside == original.src), None)
    st.hits += 1
    if t is not None:
        t.last_used = now
        inner = _rewrite(original, dst=t.inside_global, dst_port=t.global_port)
        return _with_original(pkt, inner, src=t.inside_global)
    glob = _simple_global(st, pkt.src)
    if glob is None:
        st.hits -= 1
        return pkt
    inner = _rewrite(original, dst=glob) if original.dst == pkt.src else original
    return _with_original(pkt, inner, src=glob)


def _simple_global(st: NatState, local: IPv4Address) -> Optional[IPv4Address]:
    for r in st.statics:
        if not r.is_port and r.local == local:
            return r.global_
    simple = st.simple_for_local(local)
    return simple.inside_global if simple else None


def _matching_rule(owner, st: NatState, pkt: IPv4Packet) -> Optional[DynamicRule]:
    from simulator_core.l3 import acl as A
    lists = A.peek_state(owner)
    if lists is None:
        return None
    flow = A.flow_of(pkt)
    for rule in st.dynamics:
        acl = lists.lists.get(rule.acl)
        if acl is None or not acl.entries:
            continue
        permitted, ace = acl.evaluate(flow)
        if ace is not None:
            ace.matches += 1
        if permitted:
            return rule
    return None


def _overload_address(owner, st: NatState, rule: DynamicRule, egress: str):
    if rule.pool:
        pool = st.pools.get(rule.pool)
        return pool.start if pool else None
    iface = owner._device.interfaces.get(rule.interface or egress)
    if iface is None or iface.ip_config is None:
        return None
    return iface.ip_config.address


# ---------------------------------------------------------------------------
# Static evaluation (assignment checks)
# ---------------------------------------------------------------------------

def predict(owner, st: Optional[NatState], flow, inside_iface: Optional[str],
            outside_iface: Optional[str]) -> tuple[Optional[str], str]:
    """
    What the configuration would do to a new flow from an inside host,
    without counting or creating anything: (inside global, explanation).
    The global is None when the packet would leave untranslated.  For a
    one-to-one pool, the global is the pool's range ("a.b.c.d-e.f.g.h").
    """
    if st is None or not st.configured:
        return None, "no NAT is configured"
    if inside_iface is None or inside_iface not in st.inside:
        return None, f"{inside_iface or 'the port towards the host'} is not an ip nat inside interface"
    if outside_iface is None or outside_iface not in st.outside:
        return None, f"{outside_iface or 'the port towards the destination'} is not an ip nat outside interface"
    for r in st.statics:
        if (r.is_port and r.local == flow.src and r.protocol == _proto_name(flow.protocol)
                and r.local_port == flow.src_port):
            return str(r.global_), f"static port mapping {r.local} {r.local_port} -> {r.global_} {r.global_port}"
    for r in st.statics:
        if not r.is_port and r.local == flow.src:
            return str(r.global_), f"static mapping {r.local} -> {r.global_}"
    from simulator_core.l3 import acl as A
    lists = A.peek_state(owner)
    for rule in st.dynamics:
        acl = lists.lists.get(rule.acl) if lists else None
        if acl is None or not acl.entries:
            continue
        permitted, _ace = acl.evaluate(flow)
        if not permitted:
            continue
        if rule.pool:
            pool = st.pools.get(rule.pool)
            if pool is None:
                return None, f"access list {rule.acl} matches, but pool {rule.pool} does not exist"
            if rule.overload:
                return str(pool.start), f"access list {rule.acl}, pool {pool.name} overload"
            return f"{pool.start}-{pool.end}", f"access list {rule.acl}, pool {pool.name}"
        iface = owner._device.interfaces.get(rule.interface or "")
        if iface is None or iface.ip_config is None:
            return None, f"access list {rule.acl} matches, but {rule.interface} has no address"
        return str(iface.ip_config.address), f"access list {rule.acl}, interface {rule.interface} overload"
    return None, "no static mapping or ip nat inside source list matches it"


def _proto_name(num: int) -> Optional[str]:
    return {IPv4Packet.PROTOCOL_TCP: "tcp", IPv4Packet.PROTOCOL_UDP: "udp",
            IPv4Packet.PROTOCOL_ICMP: "icmp"}.get(num)

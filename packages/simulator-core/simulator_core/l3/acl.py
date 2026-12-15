"""
simulator_core.l3.acl
~~~~~~~~~~~~~~~~~~~~~
IPv4 access control lists, as on IOS (the commands are in cli/acl.py).

* Numbered standard (1-99, 1300-1999) and extended (100-199, 2000-2699)
  lists, and named ``ip access-list standard | extended`` lists.
* Entries are checked in sequence order; the first entry that matches
  decides.  A packet that matches no entry is denied (the implicit
  ``deny any`` at the end).  An access list that is applied but does not
  exist, or has no entries, permits everything, as on IOS.
* ``ip access-group <acl> in | out`` on a routed interface (router ports
  and subinterfaces, and SVIs and routed ports of a multilayer switch).
  An inbound list checks every IPv4 packet the interface receives,
  including OSPF hellos and DHCP to the device; an outbound list checks
  only packets the device routes out of the interface, never packets the
  device sends itself.
* A denied packet is dropped and, unless it is itself an ICMP error, the
  sender gets ICMP unreachable "administratively prohibited" (type 3
  code 13), as with IOS's default ``ip unreachables``.
* Each entry counts its matches (``show access-lists``,
  ``clear access-list counters``); ``log`` / ``log-input`` entries write
  %SEC-6-IPACCESSLOG messages for the first packet of a flow, then at
  most once every five minutes per flow.

The simulator has no TCP connections apart from IP telephony's Skinny
(TCP 2000), so TCP entries are matched by the packets that exist (and by
the assignment checks, which evaluate a list against a described flow).

No host I/O, no sockets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.frames import IPv4Packet

# ---------------------------------------------------------------------------
# Names IOS uses for numbers
# ---------------------------------------------------------------------------

#: IP protocol keywords of an extended entry.
PROTOCOLS: dict[str, int] = {
    "ahp": 51, "eigrp": 88, "esp": 50, "gre": 47, "icmp": 1, "igmp": 2,
    "ipinip": 4, "nos": 94, "ospf": 89, "pcp": 108, "pim": 103, "tcp": 6, "udp": 17,
}
PROTOCOL_NAMES = {v: k for k, v in PROTOCOLS.items()}

TCP_PORTS: dict[str, int] = {
    "bgp": 179, "chargen": 19, "cmd": 514, "daytime": 13, "discard": 9, "domain": 53,
    "echo": 7, "exec": 512, "finger": 79, "ftp": 21, "ftp-data": 20, "gopher": 70,
    "hostname": 101, "ident": 113, "irc": 194, "klogin": 543, "kshell": 544, "login": 513,
    "lpd": 515, "msrpc": 135, "nntp": 119, "pop2": 109, "pop3": 110, "smtp": 25,
    "sunrpc": 111, "tacacs": 49, "talk": 517, "telnet": 23, "time": 37, "uucp": 540,
    "whois": 43, "www": 80,
}
UDP_PORTS: dict[str, int] = {
    "biff": 512, "bootpc": 68, "bootps": 67, "discard": 9, "dnsix": 195, "domain": 53,
    "echo": 7, "isakmp": 500, "mobile-ip": 434, "nameserver": 42, "netbios-dgm": 138,
    "netbios-ns": 137, "netbios-ss": 139, "non500-isakmp": 4500, "ntp": 123,
    "pim-auto-rp": 496, "rip": 520, "snmp": 161, "snmptrap": 162, "sunrpc": 111,
    "syslog": 514, "tacacs": 49, "talk": 517, "tftp": 69, "time": 37, "who": 513,
    "xdmcp": 177,
}

#: ICMP message keywords: name -> (type, code or None for any code).
ICMP_TYPES: dict[str, tuple[int, Optional[int]]] = {
    "administratively-prohibited": (3, 13),
    "echo": (8, None),
    "echo-reply": (0, None),
    "host-unreachable": (3, 1),
    "net-unreachable": (3, 0),
    "packet-too-big": (3, 4),
    "parameter-problem": (12, None),
    "port-unreachable": (3, 3),
    "protocol-unreachable": (3, 2),
    "redirect": (5, None),
    "source-quench": (4, None),
    "time-exceeded": (11, None),
    "timestamp-reply": (14, None),
    "timestamp-request": (13, None),
    "traceroute": (30, None),
    "ttl-exceeded": (11, 0),
    "unreachable": (3, None),
}
_ICMP_NAMES = {v: k for k, v in ICMP_TYPES.items()}

STANDARD_RANGES = ((1, 99), (1300, 1999))
EXTENDED_RANGES = ((100, 199), (2000, 2699))

ANY_WILDCARD = IPv4Address("255.255.255.255")
HOST_WILDCARD = IPv4Address("0.0.0.0")

#: Seconds between two log messages for the same flow (IOS: 5 minutes).
LOG_INTERVAL = 300.0

#: Ports the simulator's ephemeral (client) side uses.
_EPHEMERAL = 49152


def numbered_kind(name: str) -> Optional[str]:
    """"standard" / "extended" for an access-list number, None otherwise."""
    if not name.isdigit():
        return None
    n = int(name)
    if any(lo <= n <= hi for lo, hi in STANDARD_RANGES):
        return "standard"
    if any(lo <= n <= hi for lo, hi in EXTENDED_RANGES):
        return "extended"
    return None


def port_name(protocol: int, port: int) -> str:
    """The keyword IOS prints for a port (``www``), or the number."""
    table = TCP_PORTS if protocol == 6 else UDP_PORTS
    for name, number in table.items():
        if number == port:
            return name
    return str(port)


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PortMatch:
    """``eq 80 443`` / ``neq 23`` / ``lt 1024`` / ``gt 1023`` / ``range 20 21``."""
    op: str
    ports: tuple[int, ...]

    def matches(self, port: Optional[int]) -> bool:
        if port is None:
            return False
        if self.op == "eq":
            return port in self.ports
        if self.op == "neq":
            return port not in self.ports
        if self.op == "lt":
            return port < self.ports[0]
        if self.op == "gt":
            return port > self.ports[0]
        return self.ports[0] <= port <= self.ports[1]   # range

    def text(self, protocol: int) -> str:
        return f"{self.op} " + " ".join(port_name(protocol, p) for p in self.ports)


@dataclass
class Ace:
    """One access-list entry (an ACE)."""
    seq: int
    action: str                       # "permit" | "deny"
    src: IPv4Address
    src_wild: IPv4Address
    # Extended entries only:
    protocol: Optional[int] = None    # None = "ip" (any protocol)
    dst: IPv4Address = IPv4Address("0.0.0.0")
    dst_wild: IPv4Address = ANY_WILDCARD
    src_ports: Optional[PortMatch] = None
    dst_ports: Optional[PortMatch] = None
    icmp_type: Optional[int] = None
    icmp_code: Optional[int] = None
    icmp_name: Optional[str] = None   # the keyword typed (echo, unreachable, ...)
    established: bool = False
    log: Optional[str] = None         # "log" | "log-input"
    remarks: list[str] = field(default_factory=list)   # remarks typed before it
    matches: int = 0

    # -- display -------------------------------------------------------------

    @staticmethod
    def _addr(addr: IPv4Address, wild: IPv4Address, standard: bool) -> str:
        if wild == ANY_WILDCARD:
            return "any"
        if wild == HOST_WILDCARD:
            return str(addr) if standard else f"host {addr}"
        return f"{addr} {wild}"

    def body(self, standard: bool, show: bool = False) -> str:
        """The entry after its sequence number, as IOS prints it."""
        if standard:
            if show and self.src_wild not in (ANY_WILDCARD, HOST_WILDCARD):
                text = f"{self.action} {self.src}, wildcard bits {self.src_wild}"
            else:
                text = f"{self.action} {self._addr(self.src, self.src_wild, True)}"
        else:
            proto = "ip" if self.protocol is None else PROTOCOL_NAMES.get(self.protocol, str(self.protocol))
            parts = [self.action, proto, self._addr(self.src, self.src_wild, False)]
            if self.src_ports is not None:
                parts.append(self.src_ports.text(self.protocol or 0))
            parts.append(self._addr(self.dst, self.dst_wild, False))
            if self.dst_ports is not None:
                parts.append(self.dst_ports.text(self.protocol or 0))
            if self.icmp_name:
                parts.append(self.icmp_name)
            elif self.icmp_type is not None:
                parts.append(str(self.icmp_type))
                if self.icmp_code is not None:
                    parts.append(str(self.icmp_code))
            if self.established:
                parts.append("established")
            text = " ".join(parts)
        if self.log:
            text += f" {self.log}"
        return text

    # -- matching ------------------------------------------------------------

    def matches_flow(self, flow: "Flow", standard: bool) -> bool:
        if not _addr_match(flow.src, self.src, self.src_wild):
            return False
        if standard:
            return True
        if self.protocol is not None and flow.protocol != self.protocol:
            return False
        if not _addr_match(flow.dst, self.dst, self.dst_wild):
            return False
        if self.src_ports is not None and not self.src_ports.matches(flow.src_port):
            return False
        if self.dst_ports is not None and not self.dst_ports.matches(flow.dst_port):
            return False
        if self.icmp_type is not None:
            if flow.icmp_type != self.icmp_type:
                return False
            if self.icmp_code is not None and flow.icmp_code != self.icmp_code:
                return False
        if self.established and not flow.established:
            return False
        return True


def _addr_match(addr: IPv4Address, base: IPv4Address, wild: IPv4Address) -> bool:
    care = ~int(wild) & 0xFFFFFFFF
    return (int(addr) & care) == (int(base) & care)


def normalise(addr: IPv4Address, wild: IPv4Address) -> IPv4Address:
    """IOS keeps only the bits the wildcard checks: 10.1.1.5 0.0.0.255 -> 10.1.1.0."""
    return IPv4Address(int(addr) & ~int(wild) & 0xFFFFFFFF)


@dataclass
class AccessList:
    name: str
    kind: str                          # "standard" | "extended"
    entries: list[Ace] = field(default_factory=list)
    trailing_remarks: list[str] = field(default_factory=list)

    @property
    def standard(self) -> bool:
        return self.kind == "standard"

    @property
    def numbered(self) -> bool:
        return self.name.isdigit()

    def next_seq(self) -> int:
        return (max((e.seq for e in self.entries), default=0) // 10 + 1) * 10

    def add(self, ace: Ace) -> Optional[str]:
        """Insert *ace* in sequence order; an error message if the number is taken."""
        if any(e.seq == ace.seq for e in self.entries):
            return "% Duplicate sequence number"
        ace.remarks = self.trailing_remarks
        self.trailing_remarks = []
        self.entries.append(ace)
        self.entries.sort(key=lambda e: e.seq)
        return None

    def remove_seq(self, seq: int) -> bool:
        for i, e in enumerate(self.entries):
            if e.seq == seq:
                del self.entries[i]
                return True
        return False

    def remove_matching(self, ace: Ace) -> bool:
        """``no permit ...`` in a named list: remove the identical entry."""
        for i, e in enumerate(self.entries):
            if e.body(self.standard) == ace.body(self.standard):
                del self.entries[i]
                return True
        return False

    def resequence(self, start: int = 10, step: int = 10) -> None:
        for i, e in enumerate(self.entries):
            e.seq = start + i * step

    def evaluate(self, flow: "Flow") -> tuple[bool, Optional[Ace]]:
        """(permitted, entry that matched).  No entries: permit everything."""
        if not self.entries:
            return True, None
        for e in self.entries:
            if e.matches_flow(flow, self.standard):
                return e.action == "permit", e
        return False, None


# ---------------------------------------------------------------------------
# Flows: what an entry looks at in a packet
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Flow:
    src: IPv4Address
    dst: IPv4Address
    protocol: int
    src_port: Optional[int] = None
    dst_port: Optional[int] = None
    icmp_type: Optional[int] = None
    icmp_code: Optional[int] = None
    established: bool = False


#: Skinny messages a phone sends to its call server (the rest come back).
_PHONE_TO_SERVER = {"register", "keepalive", "offhook", "digit", "answer"}


def flow_of(pkt: IPv4Packet) -> Flow:
    """The protocol, ports and ICMP type of *pkt* as an access list sees them."""
    base = dict(src=pkt.src, dst=pkt.dst, protocol=pkt.protocol)
    icmp = pkt.icmp
    if icmp is not None:
        return Flow(**base, icmp_type=icmp.type, icmp_code=icmp.code)
    if pkt.udp_probe is not None:
        return Flow(**base, src_port=pkt.udp_probe.src_port, dst_port=pkt.udp_probe.dst_port)
    if pkt.tcp is not None:
        return Flow(**base, src_port=pkt.tcp.src_port, dst_port=pkt.tcp.dst_port)
    if pkt.ntp is not None:
        return Flow(**base, src_port=123, dst_port=123)
    if pkt.aaa is not None:
        return Flow(**base, src_port=pkt.aaa.src_port, dst_port=pkt.aaa.dst_port)
    if pkt.tftp is not None:
        return Flow(**base, src_port=pkt.tftp.src_port, dst_port=pkt.tftp.dst_port)
    if pkt.snmp is not None:
        return Flow(**base, src_port=pkt.snmp.src_port, dst_port=pkt.snmp.dst_port)
    dhcp = pkt.dhcp
    if dhcp is not None:
        relayed = int(dhcp.giaddr) != 0
        if dhcp.from_client:
            sport = 67 if relayed and pkt.src == dhcp.giaddr else 68
            return Flow(**base, src_port=sport, dst_port=67)
        dport = 67 if relayed and pkt.dst == dhcp.giaddr else 68
        return Flow(**base, src_port=67, dst_port=dport)
    dns = pkt.dns
    if dns is not None:
        client = _EPHEMERAL + dns.ident % 16000
        if dns.is_response:
            return Flow(**base, src_port=53, dst_port=client)
        return Flow(**base, src_port=client, dst_port=53)
    if pkt.syslog is not None:
        return Flow(**base, src_port=_EPHEMERAL, dst_port=514)
    if pkt.sip is not None:
        return Flow(**base, src_port=5060, dst_port=5060)
    voice = pkt.voice
    if voice is not None:
        if voice.kind == "rtp":
            port = 16384 + (voice.call_id * 2) % 16384
            return Flow(**base, src_port=port, dst_port=port)
        if voice.kind == "tftp_request":
            return Flow(**base, src_port=_EPHEMERAL, dst_port=69)
        if voice.kind == "tftp_config":
            return Flow(**base, src_port=69, dst_port=_EPHEMERAL)
        to_server = voice.kind in _PHONE_TO_SERVER or (
            voice.kind == "release" and not voice.reason and not voice.number)
        # Skinny runs over one TCP connection the phone opens; "register"
        # is its first segment, every later one carries ACK.
        established = voice.kind != "register"
        if to_server:
            return Flow(**base, src_port=_EPHEMERAL, dst_port=2000, established=established)
        return Flow(**base, src_port=2000, dst_port=_EPHEMERAL, established=True)
    return Flow(**base)


# ---------------------------------------------------------------------------
# Per-device state
# ---------------------------------------------------------------------------

@dataclass
class AclState:
    lists: dict[str, AccessList] = field(default_factory=dict)
    #: interface name -> {"in": acl name, "out": acl name}
    bindings: dict[str, dict[str, str]] = field(default_factory=dict)
    #: (list, seq, flow) -> lab time of the last log message
    _logged: dict = field(default_factory=dict)

    def binding(self, iface: str, direction: str) -> Optional[str]:
        return self.bindings.get(iface, {}).get(direction)

    def bind(self, iface: str, direction: str, name: Optional[str]) -> None:
        dirs = self.bindings.setdefault(iface, {})
        if name is None:
            dirs.pop(direction, None)
            if not dirs:
                del self.bindings[iface]
        else:
            dirs[direction] = name

    def interfaces_using(self, name: str) -> list[tuple[str, str]]:
        return sorted((i, d) for i, dirs in self.bindings.items()
                      for d, n in dirs.items() if n == name)

    def clear_counters(self, name: Optional[str] = None) -> None:
        for acl in self.lists.values():
            if name is None or acl.name == name:
                for e in acl.entries:
                    e.matches = 0

    def clear_runtime(self) -> None:
        self.clear_counters()
        self._logged.clear()


def state_of(owner) -> AclState:
    """The device's access lists, created on first use."""
    st = owner.__dict__.get("acl")
    if st is None:
        st = owner.__dict__["acl"] = AclState()
    return st


def peek_state(owner) -> Optional[AclState]:
    return owner.__dict__.get("acl") if owner is not None else None


# ---------------------------------------------------------------------------
# Filtering
# ---------------------------------------------------------------------------

def check(sim, owner, iface: str, direction: str, pkt: IPv4Packet) -> Optional[str]:
    """
    Run the list applied to *iface* in *direction* ("in" / "out") on *pkt*.
    Returns None if the packet may pass, or the drop reason if it is denied.
    """
    st = peek_state(owner)
    if st is None:
        return None
    name = st.binding(iface, direction)
    if name is None:
        return None
    acl = st.lists.get(name)
    if acl is None:
        return None
    flow = flow_of(pkt)
    permitted, ace = acl.evaluate(flow)
    if ace is not None:
        ace.matches += 1
        if ace.log:
            _log(sim, owner, st, acl, ace, flow, iface)
    if permitted:
        return None
    how = f"entry {ace.seq}" if ace is not None else "implicit deny"
    return f"denied by access list {name} {direction} on {iface} ({how})"


def _log(sim, owner, st: AclState, acl: AccessList, ace: Ace, flow: Flow, iface: str) -> None:
    now = getattr(sim, "lab_time", 0.0) or 0.0
    key = (acl.name, ace.seq, flow.src, flow.dst, flow.protocol, flow.src_port, flow.dst_port)
    last = st._logged.get(key)
    if last is not None and now - last < LOG_INTERVAL:
        return
    st._logged[key] = now
    verb = "permitted" if ace.action == "permit" else "denied"
    where = ""
    if ace.log == "log-input":
        from simulator_core.naming import long_name
        dev_iface = owner._device.interfaces.get(iface)
        mac = f" {dev_iface.mac}" if dev_iface is not None else ""
        where = f" ({long_name(iface)}{mac})"
    if acl.standard:
        sim.log_event(owner._device.id, "SEC", 6, "IPACCESSLOGS",
                      f"list {acl.name} {verb} {flow.src}{where} 1 packet")
        return
    if flow.protocol in (6, 17) and flow.src_port is not None:
        proto = PROTOCOL_NAMES[flow.protocol]
        sim.log_event(owner._device.id, "SEC", 6, "IPACCESSLOGP",
                      f"list {acl.name} {verb} {proto} {flow.src}({flow.src_port}){where} -> "
                      f"{flow.dst}({flow.dst_port}), 1 packet")
    elif flow.protocol == 1:
        sim.log_event(owner._device.id, "SEC", 6, "IPACCESSLOGDP",
                      f"list {acl.name} {verb} icmp {flow.src}{where} -> {flow.dst} "
                      f"({flow.icmp_type}/{flow.icmp_code}), 1 packet")
    else:
        sim.log_event(owner._device.id, "SEC", 6, "IPACCESSLOGNP",
                      f"list {acl.name} {verb} {flow.protocol} {flow.src}{where} -> "
                      f"{flow.dst}, 1 packet")


def may_answer(pkt: IPv4Packet) -> bool:
    """
    Whether a denied packet gets ICMP administratively prohibited back:
    not for multicast or broadcast destinations (RFC 1812), nor for ICMP
    errors or packets from no address (``traceroute.may_send_error``).
    """
    from simulator_core.l3.traceroute import may_send_error
    return (not pkt.dst.is_multicast and pkt.dst != IPv4Address("255.255.255.255")
            and may_send_error(pkt))


def describe_flow_result(acl: Optional[AccessList], flow: Flow) -> tuple[bool, Optional[Ace]]:
    """Evaluate without counting (assignment checks): no list permits everything."""
    if acl is None:
        return True, None
    return acl.evaluate(flow)


def icmp_keyword(icmp_type: int, code: Optional[int]) -> Optional[str]:
    return _ICMP_NAMES.get((icmp_type, code))

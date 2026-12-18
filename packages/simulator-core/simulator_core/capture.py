"""
simulator_core.capture
~~~~~~~~~~~~~~~~~~~~~~
A packet capture view of the trace: each frame decoded layer by layer, as
Wireshark shows it, plus a flat map of Wireshark field names
(``ip.src``, ``tcp.port`` ...) for display filters.

The simulator models packets as structured data, not bytes, so:

* **Lengths** are the sizes the real frames would have, worked out from
  their headers (an Ethernet frame is at least 60 bytes, a Windows ping 74,
  an IOS ping 114).  Application data the simulator doesn't model (an SSH
  key exchange, a SIP body) is given a typical size: approximate.
* **Ports** the simulator implies (DHCP 67/68, DNS 53, NTP 123 ...) are
  shown; a client's own port for DNS is derived from the query ID.
* There is no hex or byte view, and no .pcap export.

No password, key or credential is ever shown: an OSPF or FHRP key, a
TACACS+ / RADIUS shared key or password, an FTP or Telnet password, an
SNMPv3 key or digest.  The decoder says that one is there and hidden
(and, for clear-text protocols, that a real capture would show it).  File
and page contents are not shown either, only their sizes.  SNMPv1/v2c
communities are shown, as the trace already shows them: they travel in
clear text, which is the lesson.
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv6Address
from typing import Any, Optional

from simulator_core.frames import (
    AAAMessage, ARPMessage, DHCPMessage, DNSMessage, DNSRecord, EthernetFrame, FTPMessage,
    GLBPMessage, HSRPMessage, HTTPMessage, ICMPMessage, ICMPv6Message, IPv4Packet, IPv6Packet,
    NTPMessage, OSPFHello, OSPFv3Hello, SipMessage, SNMPMessage, SyslogMessage, TCPSegment,
    TFTPMessage, UDPProbe, VoiceMessage, VRRPMessage,
)

__all__ = ["dissect", "export_text", "Dissection"]

# Echo data sizes: a PC pings with 32 bytes of data (Windows), a router or
# switch with a 100-byte datagram (IOS: 72 bytes of data), Windows tracert
# with 64.
_HOST_ICMP_ID = 0xACAD
_TRACERT_ID = 0x7472
_ECHO_DATA = {_HOST_ICMP_ID: 32, _TRACERT_ID: 64}
_IOS_ECHO_DATA = 72

_HIDDEN = "(hidden)"
_CLEAR_TEXT_NOTE = ("hidden here: this protocol sends it in clear text, so anyone "
                    "capturing this link could read it")

_IP_PROTOCOLS = {1: "ICMP", 6: "TCP", 17: "UDP", 58: "ICMPv6", 89: "OSPF", 112: "VRRP"}
_ETHERTYPES = {0x0800: "IPv4", 0x0806: "ARP", 0x86DD: "IPv6"}
_WELL_KNOWN_PORTS = {20: "ftp-data", 21: "ftp", 22: "ssh", 23: "telnet", 49: "tacacs", 53: "domain",
                     67: "bootps", 68: "bootpc", 69: "tftp", 80: "http", 123: "ntp", 161: "snmp",
                     162: "snmptrap", 443: "https", 514: "syslog", 1812: "radius",
                     1813: "radius-acct", 1985: "hsrp", 2000: "sccp", 2029: "hsrpv6",
                     3222: "glbp", 5060: "sip"}


class Dissection:
    """One frame decoded: ``layers`` (the tree), ``fields`` (for filters), the columns."""

    def __init__(self) -> None:
        self.layers: list[dict[str, Any]] = []
        self.fields: dict[str, list[Any]] = {}
        self.src = ""
        self.dst = ""
        self.length = 0

    # -- building ---------------------------------------------------------

    def layer(self, title: str, proto: str) -> list[dict[str, Any]]:
        """Open a layer (a protocol present in the frame); returns its field list."""
        fields: list[dict[str, Any]] = []
        self.layers.append({"title": title, "field": proto, "fields": fields})
        self.fields.setdefault(proto, [])
        return fields

    def add(self, into: list, label: str, value: Any, field: Optional[str] = None,
            raw: Any = None, children: Optional[list] = None) -> list[dict[str, Any]]:
        """
        One field: ``label: value``.  With *field* (a Wireshark name) the
        value (or *raw*) is also recorded for display filters.  Returns the
        field's children list, for nested fields.
        """
        item: dict[str, Any] = {"label": label, "value": "" if value is None else str(value)}
        if field:
            item["field"] = field
            self.value(field, value if raw is None else raw)
            # The value as a display filter compares it ("Apply as filter").
            item["filter"] = str(self.fields[field][-1])
        kids = children if children is not None else []
        if kids or children is not None:
            item["children"] = kids
        into.append(item)
        return kids

    def value(self, field: str, value: Any) -> None:
        """Record a filter value without showing a field (``ip.addr`` ...)."""
        if isinstance(value, (IPv4Address, IPv6Address)):
            value = str(value)
        if isinstance(value, bool):
            value = int(value)
        self.fields.setdefault(field, []).append(value)

    def to_dict(self) -> dict[str, Any]:
        return {"layers": self.layers, "fields": self.fields, "src": self.src,
                "dst": self.dst, "length": self.length}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def dissect(frame: EthernetFrame) -> Dissection:
    """Decode *frame* layer by layer."""
    d = Dissection()
    tagged = frame.vlan_tag is not None
    eth = d.layer(f"Ethernet II, Src: {frame.src_mac.value}, Dst: {_mac_name(frame.dst_mac.value)}", "eth")
    d.add(eth, "Destination", _mac_name(frame.dst_mac.value), "eth.dst", raw=frame.dst_mac.value)
    d.add(eth, "Source", frame.src_mac.value, "eth.src", raw=frame.src_mac.value)
    for mac in (frame.dst_mac.value, frame.src_mac.value):
        d.value("eth.addr", mac)

    if frame.bpdu_payload is not None or frame.cdp_payload is not None:
        # IEEE 802.3 length field + LLC (+ SNAP for CDP), not an EtherType.
        size = _bpdu(d, frame.bpdu_payload) if frame.bpdu_payload is not None else _cdp(d, frame.cdp_payload)
        llc = 8 if frame.cdp_payload is not None else 3
        eth.insert(2, {"label": "Length", "value": str(size + llc)})
        d.layers.insert(1, _llc_layer(d, cdp=frame.cdp_payload is not None))
        payload_len = size + llc
    else:
        etype = frame.ethertype
        type_text = f"{_ETHERTYPES.get(etype, 'Unknown')} (0x{etype:04x})"
        if tagged:
            d.add(eth, "Type", "802.1Q Virtual LAN (0x8100)", "eth.type", raw=0x8100)
        else:
            d.add(eth, "Type", type_text, "eth.type", raw=etype)
        payload_len = _l3(d, frame)

    if tagged:
        vlan = d.layer(f"802.1Q Virtual LAN, PRI: 0, DEI: 0, ID: {frame.vlan_tag}", "vlan")
        d.add(vlan, "Priority", "Best Effort (default) (0)", "vlan.priority", raw=0)
        d.add(vlan, "DEI", "Ineligible", "vlan.dei", raw=0)
        d.add(vlan, "ID", frame.vlan_tag, "vlan.id")
        if frame.bpdu_payload is None and frame.cdp_payload is None:
            etype = frame.ethertype
            d.add(vlan, "Type", f"{_ETHERTYPES.get(etype, 'Unknown')} (0x{etype:04x})", "vlan.etype", raw=etype)
        # The tag sits right after the Ethernet header.
        d.layers.insert(1, d.layers.pop())

    if frame.span_copy:
        d.add(eth, "SPAN copy", "a copy sent out of a monitor (SPAN) destination port")
    header = 14 + (4 if tagged else 0)
    d.length = max(60 + (4 if tagged else 0), header + payload_len)
    d.value("frame.len", d.length)
    if not d.src:
        d.src, d.dst = frame.src_mac.value, _mac_name(frame.dst_mac.value)
    return d


def _mac_name(mac: str) -> str:
    return "Broadcast (ff:ff:ff:ff:ff:ff)" if mac == "ff:ff:ff:ff:ff:ff" else mac


def _l3(d: Dissection, frame: EthernetFrame) -> int:
    payload = frame.payload
    if isinstance(payload, ARPMessage):
        return _arp(d, payload)
    if isinstance(payload, IPv4Packet):
        return _ipv4(d, payload)
    if isinstance(payload, IPv6Packet):
        return _ipv6(d, payload)
    return 0


# ---------------------------------------------------------------------------
# Layer 2: LLC, STP, CDP, ARP
# ---------------------------------------------------------------------------

def _llc_layer(d: Dissection, cdp: bool) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    if cdp:
        fields += [{"label": "DSAP", "value": "SNAP (0xaa)"}, {"label": "SSAP", "value": "SNAP (0xaa)"},
                   {"label": "Control field", "value": "U, func=UI (0x03)"},
                   {"label": "Organization Code", "value": "Cisco (0x00000c)"},
                   {"label": "PID", "value": "CDP (0x2000)"}]
    else:
        fields += [{"label": "DSAP", "value": "Spanning Tree BPDU (0x42)"},
                   {"label": "SSAP", "value": "Spanning Tree BPDU (0x42)"},
                   {"label": "Control field", "value": "U, func=UI (0x03)"}]
    d.fields.setdefault("llc", [])
    return {"title": "Logical-Link Control", "field": "llc", "fields": fields}


_RSTP_ROLES = {0: "Unknown", 1: "Alternate or Backup", 2: "Root", 3: "Designated"}


def _bridge_id(b) -> str:
    if b is None:
        return "-"
    return f"{b.priority} / {b.sys_id_ext} / {b.mac}"


def _bpdu(d: Dissection, b) -> int:
    rstp = b.version >= 2
    stp = d.layer("Spanning Tree Protocol", "stp")
    d.add(stp, "Protocol Identifier", "Spanning Tree Protocol (0x0000)")
    d.add(stp, "Protocol Version Identifier",
          "Rapid Spanning Tree (2)" if rstp else "Spanning Tree (0)", "stp.version", raw=b.version)
    d.add(stp, "BPDU Type", "Rapid/Multiple Spanning Tree (0x02)" if rstp else "Configuration (0x00)",
          "stp.type", raw=2 if rstp else 0)
    flags = d.add(stp, "BPDU flags", _stp_flags_text(b, rstp), children=[])
    d.add(flags, "Topology Change Acknowledgment", "Yes" if b.topology_change_ack else "No",
          "stp.flags.tcack", raw=b.topology_change_ack)
    if rstp:
        d.add(flags, "Agreement", "Yes" if b.agreement else "No", "stp.flags.agreement", raw=b.agreement)
        d.add(flags, "Forwarding", "Yes" if b.forwarding else "No", "stp.flags.forwarding", raw=b.forwarding)
        d.add(flags, "Learning", "Yes" if b.learning else "No", "stp.flags.learning", raw=b.learning)
        d.add(flags, "Port Role", _RSTP_ROLES.get(b.port_role, str(b.port_role)), "stp.flags.port_role",
              raw=b.port_role)
    d.add(flags, "Topology Change", "Yes" if b.topology_change else "No", "stp.flags.tc", raw=b.topology_change)
    root = b.root_bridge_id
    d.add(stp, "Root Identifier", _bridge_id(root), "stp.root.hw", raw=root.mac if root else "")
    if root is not None:
        d.value("stp.root.prio", root.priority)
    d.add(stp, "Root Path Cost", b.root_path_cost, "stp.root.cost")
    bridge = b.bridge_id
    d.add(stp, "Bridge Identifier", _bridge_id(bridge), "stp.bridge.hw", raw=bridge.mac if bridge else "")
    if bridge is not None:
        d.value("stp.bridge.prio", bridge.priority)
    port = b.port_id
    d.add(stp, "Port identifier", f"0x{port.value:04x}" if port else "-", "stp.port",
          raw=port.value if port else 0)
    for label, value, field in (("Message Age", b.message_age, "stp.msg_age"),
                                ("Max Age", b.max_age, "stp.max_age"),
                                ("Hello Time", b.hello_time, "stp.hello"),
                                ("Forward Delay", b.forward_delay, "stp.forward")):
        d.add(stp, label, value, field)
    if rstp:
        d.add(stp, "Version 1 Length", 0)
    return 36 if rstp else 35


def _stp_flags_text(b, rstp: bool) -> str:
    bits = 0
    bits |= 0x80 if b.topology_change_ack else 0
    bits |= 0x01 if b.topology_change else 0
    if rstp:
        bits |= 0x40 if b.agreement else 0
        bits |= 0x20 if b.forwarding else 0
        bits |= 0x10 if b.learning else 0
        bits |= (b.port_role & 3) << 2
    return f"0x{bits:02x}"


def _cdp(d: Dissection, c) -> int:
    cdp = d.layer("Cisco Discovery Protocol", "cdp")
    d.add(cdp, "Version", c.advertisement_version, "cdp.version")
    d.add(cdp, "TTL", f"{c.holdtime} seconds", "cdp.ttl", raw=c.holdtime)
    d.add(cdp, "Device ID", c.device_id, "cdp.deviceid")
    if c.ip_addresses:
        addrs = d.add(cdp, "Addresses", f"{len(c.ip_addresses)}", children=[])
        for a in c.ip_addresses:
            d.add(addrs, "IP Address", a, "cdp.nrgyz.ip_address")
    d.add(cdp, "Port ID", c.local_interface, "cdp.portid")
    d.add(cdp, "Capabilities", c.capabilities, "cdp.capabilities")
    d.add(cdp, "Software Version", c.software_version, "cdp.software_version")
    d.add(cdp, "Platform", c.platform, "cdp.platform")
    if c.vtp_domain:
        d.add(cdp, "VTP Management Domain", c.vtp_domain, "cdp.vtp_management_domain")
    d.add(cdp, "Native VLAN", c.native_vlan, "cdp.native_vlan")
    d.add(cdp, "Duplex", c.duplex.capitalize(), "cdp.duplex")
    if c.appliance_vlan is not None:
        d.add(cdp, "Appliance VLAN (voice VLAN)", c.appliance_vlan, "cdp.vlan")
    size = 4 + sum(4 + len(s) for s in (c.device_id, c.local_interface, c.software_version, c.platform))
    return size + 8 + 13 * len(c.ip_addresses) + 8 + 6 + 5 + len(c.vtp_domain)


def _arp(d: Dissection, m: ARPMessage) -> int:
    request = m.operation == ARPMessage.ARP_REQUEST
    arp = d.layer(f"Address Resolution Protocol ({'request' if request else 'reply'})", "arp")
    d.add(arp, "Hardware type", "Ethernet (1)", "arp.hw.type", raw=1)
    d.add(arp, "Protocol type", "IPv4 (0x0800)", "arp.proto.type", raw=0x0800)
    d.add(arp, "Hardware size", 6)
    d.add(arp, "Protocol size", 4)
    d.add(arp, "Opcode", f"{'request' if request else 'reply'} ({m.operation})", "arp.opcode", raw=m.operation)
    d.add(arp, "Sender MAC address", m.sender_mac.value, "arp.src.hw_mac", raw=m.sender_mac.value)
    d.add(arp, "Sender IP address", m.sender_ip, "arp.src.proto_ipv4")
    d.add(arp, "Target MAC address", m.target_mac.value, "arp.dst.hw_mac", raw=m.target_mac.value)
    d.add(arp, "Target IP address", m.target_ip, "arp.dst.proto_ipv4")
    if m.sender_ip == m.target_ip:
        d.add(arp, "Gratuitous ARP", "yes", "arp.isgratuitous", raw=True)
    return 28


# ---------------------------------------------------------------------------
# IPv4 and IPv6
# ---------------------------------------------------------------------------

def _ipv4(d: Dissection, pkt: IPv4Packet) -> int:
    d.src, d.dst = str(pkt.src), str(pkt.dst)
    ip = d.layer(f"Internet Protocol Version 4, Src: {pkt.src}, Dst: {pkt.dst}", "ip")
    index = len(ip)
    d.add(ip, "Version", 4, "ip.version")
    d.add(ip, "Header Length", "20 bytes (5)", "ip.hdr_len", raw=20)
    d.add(ip, "Differentiated Services Field", _dscp_text(pkt), "ip.dsfield.dscp", raw=_dscp(pkt))
    d.add(ip, "Flags", "0x0 (none)" if _is_icmp_error(pkt) else "0x2, Don't fragment",
          "ip.flags.df", raw=not _is_icmp_error(pkt))
    d.add(ip, "Fragment Offset", 0, "ip.frag_offset")
    d.add(ip, "Time to Live", pkt.ttl, "ip.ttl")
    name = _IP_PROTOCOLS.get(pkt.protocol, str(pkt.protocol))
    d.add(ip, "Protocol", f"{name} ({pkt.protocol})", "ip.proto", raw=pkt.protocol)
    d.add(ip, "Header Checksum", "[validation disabled]")
    d.add(ip, "Source Address", pkt.src, "ip.src")
    d.add(ip, "Destination Address", pkt.dst, "ip.dst")
    for a in (pkt.src, pkt.dst):
        d.value("ip.addr", str(a))
    body = _ipv4_payload(d, pkt)
    total = 20 + body
    ip.insert(index + 3, {"label": "Total Length", "value": str(total), "field": "ip.len"})
    d.value("ip.len", total)
    return total


def _dscp(pkt) -> int:
    # Routing protocols and FHRP are sent as CS6 (DSCP 48), as on IOS.
    inner = pkt.payload
    if isinstance(inner, (OSPFHello, OSPFv3Hello, HSRPMessage, VRRPMessage, GLBPMessage)):
        return 48
    if isinstance(inner, VoiceMessage) and inner.kind == "rtp":
        return 46
    return 0


def _dscp_text(pkt) -> str:
    dscp = _dscp(pkt)
    name = {48: "CS6", 46: "EF", 0: "CS0"}.get(dscp, str(dscp))
    return f"0x{dscp << 2:02x} (DSCP: {name}, ECN: Not-ECT)"


def _is_icmp_error(pkt) -> bool:
    return isinstance(pkt.payload, ICMPMessage) and pkt.payload.is_error


def _ipv6(d: Dissection, pkt: IPv6Packet) -> int:
    d.src, d.dst = str(pkt.src), str(pkt.dst)
    ip = d.layer(f"Internet Protocol Version 6, Src: {pkt.src}, Dst: {pkt.dst}", "ipv6")
    d.add(ip, "Version", 6, "ipv6.version")
    d.add(ip, "Traffic Class", "0x00 (DSCP: CS0, ECN: Not-ECT)", "ipv6.tclass", raw=0)
    d.add(ip, "Flow Label", "0x00000", "ipv6.flow", raw=0)
    index = len(ip)
    name = {58: "ICMPv6", 17: "UDP", 6: "TCP", 89: "OSPF", 112: "VRRP"}.get(pkt.next_header, str(pkt.next_header))
    d.add(ip, "Next Header", f"{name} ({pkt.next_header})", "ipv6.nxt", raw=pkt.next_header)
    d.add(ip, "Hop Limit", pkt.hop_limit, "ipv6.hlim")
    d.add(ip, "Source Address", pkt.src, "ipv6.src")
    d.add(ip, "Destination Address", pkt.dst, "ipv6.dst")
    for a in (pkt.src, pkt.dst):
        d.value("ipv6.addr", str(a))
    body = _ipv6_payload(d, pkt)
    ip.insert(index, {"label": "Payload Length", "value": str(body), "field": "ipv6.plen"})
    d.value("ipv6.plen", body)
    return 40 + body


def _ipv4_payload(d: Dissection, pkt: IPv4Packet) -> int:
    inner = pkt.payload
    if isinstance(inner, ICMPMessage):
        return _icmp(d, inner)
    if isinstance(inner, OSPFHello):
        return _ospf(d, inner)
    if isinstance(inner, VRRPMessage):
        return _vrrp(d, inner)
    if isinstance(inner, TCPSegment):
        return _tcp(d, inner)
    if isinstance(inner, VoiceMessage) and inner.protocol_name == "SCCP":
        return _tcp(d, TCPSegment(src_port=_voice_ports(inner, pkt)[0], dst_port=_voice_ports(inner, pkt)[1],
                                  flags="PSH-ACK"), voice=inner)
    return _udp_app(d, pkt.src, pkt.dst, inner)


def _ipv6_payload(d: Dissection, pkt: IPv6Packet) -> int:
    inner = pkt.payload
    if isinstance(inner, ICMPv6Message):
        return _icmpv6(d, inner)
    if isinstance(inner, OSPFv3Hello):
        return _ospfv3(d, inner)
    if isinstance(inner, VRRPMessage):
        return _vrrp(d, inner)
    if isinstance(inner, TCPSegment):
        return _tcp(d, inner)
    if inner is None:
        return 0
    return _udp_app(d, pkt.src, pkt.dst, inner)


# ---------------------------------------------------------------------------
# ICMP and ICMPv6
# ---------------------------------------------------------------------------

_ICMP_TYPES = {0: "Echo (ping) reply", 3: "Destination unreachable", 8: "Echo (ping) request",
               11: "Time-to-live exceeded"}
_UNREACHABLE_CODES = {0: "Network unreachable", 1: "Host unreachable", 2: "Protocol unreachable",
                      3: "Port unreachable", 13: "Communication administratively filtered"}


def _icmp(d: Dissection, m: ICMPMessage) -> int:
    icmp = d.layer("Internet Control Message Protocol", "icmp")
    d.add(icmp, "Type", f"{m.type} ({_ICMP_TYPES.get(m.type, 'unknown')})", "icmp.type", raw=m.type)
    if m.type == ICMPMessage.DEST_UNREACHABLE:
        code = f"{m.code} ({_UNREACHABLE_CODES.get(m.code, 'unknown')})"
    elif m.type == ICMPMessage.TIME_EXCEEDED:
        code = f"{m.code} (Time to live exceeded in transit)"
    else:
        code = str(m.code)
    d.add(icmp, "Code", code, "icmp.code", raw=m.code)
    d.add(icmp, "Checksum", "[validation disabled]")
    if m.is_error:
        quoted = m.original
        if quoted is not None:
            kids = d.add(icmp, "Original packet",
                         f"{quoted.src} → {quoted.dst}, {_IP_PROTOCOLS.get(quoted.protocol, quoted.protocol)}, "
                         f"TTL {quoted.ttl}", children=[])
            d.add(kids, "Source Address", quoted.src)
            d.add(kids, "Destination Address", quoted.dst)
            d.add(kids, "Protocol", _IP_PROTOCOLS.get(quoted.protocol, quoted.protocol))
            d.add(kids, "Time to Live", quoted.ttl)
        return 8 + 28
    d.add(icmp, "Identifier (BE)", f"{m.identifier} (0x{m.identifier:04x})", "icmp.ident", raw=m.identifier)
    d.add(icmp, "Sequence Number (BE)", m.sequence, "icmp.seq")
    size = len(m.payload) or _ECHO_DATA.get(m.identifier, _IOS_ECHO_DATA)
    d.add(icmp, "Data", f"{size} bytes", "data.len", raw=size)
    return 8 + size


_ND_TYPES = {133: "Router Solicitation", 134: "Router Advertisement",
             135: "Neighbor Solicitation", 136: "Neighbor Advertisement"}


def _icmpv6(d: Dissection, m: ICMPv6Message) -> int:
    icmp = d.layer("Internet Control Message Protocol v6", "icmpv6")
    d.add(icmp, "Type", f"{_ND_TYPES.get(m.type, m.name)} ({m.type})", "icmpv6.type", raw=m.type)
    d.add(icmp, "Code", m.code, "icmpv6.code")
    d.add(icmp, "Checksum", "[validation disabled]")
    t = m.type
    size = 8
    if t in (ICMPv6Message.ECHO_REQUEST, ICMPv6Message.ECHO_REPLY):
        d.add(icmp, "Identifier", f"0x{m.identifier:04x}", "icmpv6.echo.identifier", raw=m.identifier)
        d.add(icmp, "Sequence", m.sequence, "icmpv6.echo.sequence_number", raw=m.sequence)
        size += _ECHO_DATA.get(m.identifier, 52)
        d.add(icmp, "Data", f"{size - 8} bytes")
    elif t == ICMPv6Message.ROUTER_ADVERTISEMENT:
        d.add(icmp, "Cur hop limit", 64)
        d.add(icmp, "Managed address configuration (M)", "Set" if m.managed else "Not set",
              "icmpv6.nd.ra.flag.m", raw=m.managed)
        d.add(icmp, "Other configuration (O)", "Set" if m.other else "Not set",
              "icmpv6.nd.ra.flag.o", raw=m.other)
        d.add(icmp, "Router lifetime (s)", m.router_lifetime, "icmpv6.nd.ra.router_lifetime")
        size += 8
        for p in m.prefixes:
            opt = d.add(icmp, "ICMPv6 Option (Prefix information)", f"{p.network}", children=[])
            d.add(opt, "Prefix", p.network.network_address, "icmpv6.opt.prefix",
                  raw=str(p.network.network_address))
            d.add(opt, "Prefix Length", p.network.prefixlen)
            d.add(opt, "On-link flag (L)", "Set" if p.on_link else "Not set")
            d.add(opt, "Autonomous address-configuration flag (A)", "Set" if p.autonomous else "Not set")
            d.add(opt, "Valid Lifetime", p.valid)
            d.add(opt, "Preferred Lifetime", p.preferred)
            size += 32
    elif t in (ICMPv6Message.NEIGHBOR_SOLICITATION, ICMPv6Message.NEIGHBOR_ADVERTISEMENT):
        if t == ICMPv6Message.NEIGHBOR_ADVERTISEMENT:
            flags = d.add(icmp, "Flags", "".join(f for f, on in (("R", m.router), ("S", m.solicited),
                                                                    ("O", m.override)) if on) or "none",
                          children=[])
            d.add(flags, "Router", "Set" if m.router else "Not set", "icmpv6.nd.na.flag.r", raw=m.router)
            d.add(flags, "Solicited", "Set" if m.solicited else "Not set", "icmpv6.nd.na.flag.s", raw=m.solicited)
            d.add(flags, "Override", "Set" if m.override else "Not set", "icmpv6.nd.na.flag.o", raw=m.override)
        if m.target is not None:
            d.add(icmp, "Target Address", m.target,
                  "icmpv6.nd.ns.target_address" if t == ICMPv6Message.NEIGHBOR_SOLICITATION
                  else "icmpv6.nd.na.target_address", raw=str(m.target))
        size += 16
    elif m.is_error and m.original is not None:
        kids = d.add(icmp, "Original packet", f"{m.original.src} → {m.original.dst}", children=[])
        d.add(kids, "Source Address", m.original.src)
        d.add(kids, "Destination Address", m.original.dst)
        size += 48
    if m.lladdr is not None:
        source = t != ICMPv6Message.NEIGHBOR_ADVERTISEMENT
        label = "Source link-layer address" if source else "Target link-layer address"
        d.add(icmp, f"ICMPv6 Option ({label})", m.lladdr.value,
              "icmpv6.opt.linkaddr", raw=m.lladdr.value)
        size += 8
    return size


# ---------------------------------------------------------------------------
# OSPF and FHRP
# ---------------------------------------------------------------------------

def _area(area: int) -> str:
    return str(IPv4Address(area))


def _ospf(d: Dissection, m: OSPFHello) -> int:
    ospf = d.layer("Open Shortest Path First", "ospf")
    hdr = d.add(ospf, "OSPF Header", "", children=[])
    d.add(hdr, "Version", 2, "ospf.version")
    d.add(hdr, "Message Type", "Hello Packet (1)", "ospf.msg", raw=1)
    d.add(hdr, "Source OSPF Router", m.router_id, "ospf.srcrouter")
    d.add(hdr, "Area ID", f"{_area(m.area)}" + (" (Backbone)" if m.area == 0 else ""), "ospf.area_id",
          raw=_area(m.area))
    d.add(hdr, "Checksum", "[validation disabled]")
    auth = {0: "Null (0)", 1: "Simple password (1)", 2: "Cryptographic (2)"}.get(m.auth_type, str(m.auth_type))
    d.add(hdr, "Auth Type", auth, "ospf.auth.type", raw=m.auth_type)
    if m.auth_type == 1:
        d.add(hdr, "Auth Data (Simple)", f"{_HIDDEN} key hidden; {_CLEAR_TEXT_NOTE}")
    elif m.auth_type == 2:
        d.add(hdr, "Auth Crypt Key id", m.key_id, "ospf.auth.crypt.key_id")
        d.add(hdr, "Auth Crypt Data", f"{_HIDDEN} MD5 digest of the key and the packet")
    hello = d.add(ospf, "OSPF Hello Packet", "", children=[])
    d.add(hello, "Network Mask", m.mask, "ospf.hello.network_mask")
    d.add(hello, "Hello Interval [sec]", m.hello, "ospf.hello.hello_interval")
    opts = d.add(hello, "Options", _ospf_options(m.stub, m.nssa), children=[])
    d.add(opts, "(E) External Routing", "Not capable" if m.stub or m.nssa else "Capable",
          "ospf.v2.options.e", raw=not (m.stub or m.nssa))
    d.add(opts, "(N) NSSA", "Supported" if m.nssa else "Not supported", "ospf.v2.options.np", raw=m.nssa)
    d.add(hello, "Router Priority", m.priority, "ospf.hello.router_priority")
    d.add(hello, "Router Dead Interval [sec]", m.dead, "ospf.hello.router_dead_interval")
    d.add(hello, "Designated Router", m.dr, "ospf.hello.designated_router")
    d.add(hello, "Backup Designated Router", m.bdr, "ospf.hello.backup_designated_router")
    for n in m.neighbors:
        d.add(hello, "Active Neighbor", n, "ospf.hello.active_neighbor")
    return 24 + 20 + 4 * len(m.neighbors) + (16 if m.auth_type == 2 else 0)


def _ospf_options(stub: bool, nssa: bool) -> str:
    bits = 0x08 if nssa else (0x00 if stub else 0x02)
    return f"0x{bits:02x}" + (", (N) NSSA" if nssa else ", (E) External Routing" if not stub else "")


def _ospfv3(d: Dissection, m: OSPFv3Hello) -> int:
    ospf = d.layer("Open Shortest Path First", "ospf")
    hdr = d.add(ospf, "OSPF Header", "", children=[])
    d.add(hdr, "Version", 3, "ospf.version")
    d.add(hdr, "Message Type", "Hello Packet (1)", "ospf.msg", raw=1)
    d.add(hdr, "Source OSPF Router", m.router_id, "ospf.srcrouter")
    d.add(hdr, "Area ID", f"{_area(m.area)}" + (" (Backbone)" if m.area == 0 else ""), "ospf.area_id",
          raw=_area(m.area))
    d.add(hdr, "Instance ID", 0, "ospf.instance_id")
    hello = d.add(ospf, "OSPF Hello Packet", "", children=[])
    d.add(hello, "Interface ID", m.iface_id, "ospf.hello.interface_id")
    d.add(hello, "Router Priority", m.priority, "ospf.hello.router_priority")
    d.add(hello, "Options", _ospf_options(m.stub, m.nssa) + ", (V6) (R)")
    d.add(hello, "Hello Interval [sec]", m.hello, "ospf.hello.hello_interval")
    d.add(hello, "Router Dead Interval [sec]", m.dead, "ospf.hello.router_dead_interval")
    d.add(hello, "Designated Router", m.dr, "ospf.hello.designated_router")
    d.add(hello, "Backup Designated Router", m.bdr, "ospf.hello.backup_designated_router")
    for n in m.neighbors:
        d.add(hello, "Active Neighbor", n, "ospf.hello.active_neighbor")
    return 16 + 20 + 4 * len(m.neighbors)


def _fhrp_auth(d: Dissection, into: list, auth: str, field: str) -> None:
    if not auth:
        d.add(into, "Authentication", "None")
    elif auth.startswith("md5:"):
        d.add(into, "Authentication", f"MD5 {_HIDDEN} key and digest hidden", field, raw="md5")
    else:
        d.add(into, "Authentication Data", f"Plain text {_HIDDEN} key hidden; {_CLEAR_TEXT_NOTE}",
              field, raw="text")


def _hsrp(d: Dissection, m: HSRPMessage) -> int:
    hsrp = d.layer(f"Cisco Hot Standby Router Protocol{'v2' if m.version == 2 else ''}", "hsrp")
    d.add(hsrp, "Version", m.version, "hsrp.version")
    d.add(hsrp, "Op Code", f"{m.op.capitalize()}", "hsrp.opcode", raw=m.op)
    d.add(hsrp, "State", m.state.capitalize(), "hsrp.state", raw=m.state)
    d.add(hsrp, "Hellotime", f"Default ({m.hello:g} sec)" if m.hello == 3 else f"{m.hello:g} sec",
          "hsrp.hellotime", raw=m.hello)
    d.add(hsrp, "Holdtime", f"Default ({m.hold:g} sec)" if m.hold == 10 else f"{m.hold:g} sec",
          "hsrp.holdtime", raw=m.hold)
    d.add(hsrp, "Priority", m.priority, "hsrp.priority")
    d.add(hsrp, "Group", m.group, "hsrp.group")
    _fhrp_auth(d, hsrp, m.auth, "hsrp.auth")
    if m.vip is not None:
        d.add(hsrp, "Virtual IP Address", m.vip, "hsrp.virt_ip", raw=str(m.vip))
    return 20 if m.version == 1 else 40 + (16 if isinstance(m.vip, IPv6Address) else 0)


def _vrrp(d: Dissection, m: VRRPMessage) -> int:
    vrrp = d.layer("Virtual Router Redundancy Protocol", "vrrp")
    d.add(vrrp, "Version", m.version, "vrrp.version")
    d.add(vrrp, "Packet type", "Advertisement (1)", "vrrp.type", raw=1)
    d.add(vrrp, "Virtual Rtr ID", m.group, "vrrp.virt_rtr_id")
    d.add(vrrp, "Priority", f"{m.priority}" + (" (master is giving up)" if m.priority == 0 else ""),
          "vrrp.prio", raw=m.priority)
    d.add(vrrp, "Addr Count", len(m.vips), "vrrp.addr_count")
    d.add(vrrp, "Adver Int", f"{m.interval:g} sec", "vrrp.adver_int", raw=m.interval)
    for v in m.vips:
        d.add(vrrp, "IP Address", v, "vrrp.ip_addr", raw=str(v))
    if m.version == 2:
        _fhrp_auth(d, vrrp, m.auth, "vrrp.auth_type")
    per = 16 if m.vips and isinstance(m.vips[0], IPv6Address) else 4
    return 8 + per * len(m.vips) + (8 if m.version == 2 else 0)


def _glbp(d: Dissection, m: GLBPMessage) -> int:
    glbp = d.layer("Gateway Load Balancing Protocol", "glbp")
    d.add(glbp, "Version", 1, "glbp.version")
    d.add(glbp, "Group", m.group, "glbp.group")
    hello = d.add(glbp, "Hello", "", children=[])
    d.add(hello, "VG state", m.state.capitalize(), "glbp.hello.vgstate", raw=m.state)
    d.add(hello, "Priority", m.priority, "glbp.hello.priority")
    d.add(hello, "Hellotime", f"{m.hello:g} sec", "glbp.hello.hellotime", raw=m.hello)
    d.add(hello, "Holdtime", f"{m.hold:g} sec", "glbp.hello.holdtime", raw=m.hold)
    if m.vip is not None:
        d.add(hello, "Virtual IPv4", m.vip, "glbp.hello.virtualipv4", raw=str(m.vip))
    d.add(glbp, "Weighting", m.weighting, "glbp.reqresp.weighting")
    for fwd in m.forwarders:
        number, state = fwd[0], fwd[1]
        owner = fwd[2] if len(fwd) > 2 else ""
        kids = d.add(glbp, "Virtual Forwarder", f"{number}, {state}", children=[])
        d.add(kids, "Forwarder", number, "glbp.reqresp.forwarder", raw=number)
        d.add(kids, "VF state", state)
        if owner:
            d.add(kids, "Owner", owner)
    _fhrp_auth(d, glbp, m.auth, "glbp.auth.authtype")
    return 12 + 28 + 20 * len(m.forwarders)


# ---------------------------------------------------------------------------
# UDP and what it carries
# ---------------------------------------------------------------------------

def _udp(d: Dissection, src: int, dst: int, body: int) -> list[dict[str, Any]]:
    udp = d.layer(f"User Datagram Protocol, Src Port: {src}, Dst Port: {dst}", "udp")
    d.add(udp, "Source Port", _port_text(src), "udp.srcport", raw=src)
    d.add(udp, "Destination Port", _port_text(dst), "udp.dstport", raw=dst)
    for p in (src, dst):
        d.value("udp.port", p)
    d.add(udp, "Length", 8 + body, "udp.length", raw=8 + body)
    d.add(udp, "Checksum", "[validation disabled]")
    return udp


def _port_text(port: int) -> str:
    name = _WELL_KNOWN_PORTS.get(port)
    return f"{port} ({name})" if name else str(port)


def _dns_client_port(ident: int) -> int:
    return 49152 + ident % 16384


def _voice_ports(m: VoiceMessage, pkt) -> tuple[int, int]:
    """(source, destination) ports of a telephony message."""
    to_server = m.kind in ("tftp_request", "register", "keepalive", "offhook", "digit", "answer") or (
        m.kind == "release" and not m.reason)
    if m.protocol_name == "TFTP":
        return (49200, 69) if m.kind == "tftp_request" else (69, 49200)
    if m.protocol_name == "RTP":
        port = 16384 + 2 * (m.call_id % 8000)
        return port, port
    return (49300, 2000) if to_server else (2000, 49300)


def _udp_app(d: Dissection, src_ip, dst_ip, m) -> int:
    """A UDP datagram; the header is implied by the message it carries."""
    # Build the application layer first (to know its size), then put UDP before it.
    mark = len(d.layers)
    if isinstance(m, DHCPMessage):
        size = _dhcp(d, m)
        ports = (68, 67) if m.from_client else (67, 68)
    elif isinstance(m, DNSMessage):
        size = _dns(d, m)
        client = _dns_client_port(m.ident)
        ports = (53, client) if m.is_response else (client, 53)
    elif isinstance(m, SyslogMessage):
        size = _syslog(d, m)
        ports = (514, 514)
    elif isinstance(m, NTPMessage):
        size = _ntp(d, m)
        ports = (123, 123)
    elif isinstance(m, SNMPMessage):
        size = _snmp(d, m)
        ports = (m.src_port, m.dst_port)
    elif isinstance(m, TFTPMessage):
        size = _tftp(d, m)
        ports = (m.src_port, m.dst_port)
    elif isinstance(m, AAAMessage):
        size = _radius(d, m)
        ports = (m.src_port, m.dst_port)
    elif isinstance(m, HSRPMessage):
        size = _hsrp(d, m)
        port = 2029 if isinstance(m.vip, IPv6Address) else 1985
        ports = (port, port)
    elif isinstance(m, GLBPMessage):
        size = _glbp(d, m)
        ports = (3222, 3222)
    elif isinstance(m, SipMessage):
        size = _sip(d, m)
        ports = (5060, 5060)
    elif isinstance(m, VoiceMessage):
        size = _voice(d, m)
        ports = _voice_ports(m, None)
    elif isinstance(m, UDPProbe):
        size = 0
        ports = (m.src_port, m.dst_port)
    else:
        return 0
    app_layers = d.layers[mark:]
    del d.layers[mark:]
    _udp(d, ports[0], ports[1], size)
    d.layers.extend(app_layers)
    return 8 + size


def _dhcp(d: Dissection, m: DHCPMessage) -> int:
    dhcp = d.layer(f"Dynamic Host Configuration Protocol ({m.name.replace('DHCP', '').capitalize()})", "dhcp")
    d.add(dhcp, "Message type", "Boot Request (1)" if m.from_client else "Boot Reply (2)", "dhcp.type",
          raw=1 if m.from_client else 2)
    d.add(dhcp, "Hardware type", "Ethernet (0x01)")
    d.add(dhcp, "Hops", 1 if int(m.giaddr) else 0, "dhcp.hops")
    d.add(dhcp, "Transaction ID", f"0x{m.xid:08x}", "dhcp.id", raw=m.xid)
    d.add(dhcp, "Bootp flags", "0x0000 (Unicast)")
    d.add(dhcp, "Client IP address", m.ciaddr, "dhcp.ip.client")
    d.add(dhcp, "Your (client) IP address", m.yiaddr, "dhcp.ip.your")
    d.add(dhcp, "Next server IP address", "0.0.0.0")
    d.add(dhcp, "Relay agent IP address", m.giaddr, "dhcp.ip.relay")
    d.add(dhcp, "Client MAC address", m.client_mac.value, "dhcp.hw.mac_addr", raw=m.client_mac.value)
    d.add(dhcp, "Magic cookie", "DHCP")
    size = 240
    opt = d.add(dhcp, "Option", f"(53) DHCP Message Type ({m.name.replace('DHCP', '').capitalize()})",
                children=[])
    d.add(opt, "DHCP", f"{m.name.replace('DHCP', '').capitalize()} ({m.msg_type})", "dhcp.option.dhcp",
          raw=m.msg_type)
    size += 3

    def option(code: int, name: str, value: Any, field: str, raw: Any = None, length: int = 4) -> None:
        nonlocal size
        kids = d.add(dhcp, "Option", f"({code}) {name}", children=[])
        d.add(kids, name, value, field, raw=raw)
        size += 2 + length

    if m.server_id is not None:
        option(54, "DHCP Server Identifier", m.server_id, "dhcp.option.dhcp_server_id")
    if m.requested_ip is not None:
        option(50, "Requested IP Address", m.requested_ip, "dhcp.option.requested_ip_address")
    if m.lease_time is not None:
        option(51, "IP Address Lease Time", f"{m.lease_time} s", "dhcp.option.ip_address_lease_time",
               raw=m.lease_time)
    if m.subnet_mask is not None:
        option(1, "Subnet Mask", m.subnet_mask, "dhcp.option.subnet_mask")
    if m.routers:
        kids = d.add(dhcp, "Option", "(3) Router", children=[])
        for r in m.routers:
            d.add(kids, "Router", r, "dhcp.option.router")
        size += 2 + 4 * len(m.routers)
    if m.dns_servers:
        kids = d.add(dhcp, "Option", "(6) Domain Name Server", children=[])
        for r in m.dns_servers:
            d.add(kids, "Domain Name Server", r, "dhcp.option.domain_name_server")
        size += 2 + 4 * len(m.dns_servers)
    if m.domain_name:
        option(15, "Domain Name", m.domain_name, "dhcp.option.domain_name", length=len(m.domain_name))
    if m.tftp_servers:
        kids = d.add(dhcp, "Option", "(150) TFTP Server Address", children=[])
        for r in m.tftp_servers:
            d.add(kids, "TFTP Server Address", r, "dhcp.option.tftp_server_address")
        size += 2 + 4 * len(m.tftp_servers)
    if m.relay_info:
        option(82, "Agent Information Option", m.relay_info, "dhcp.option.agent_information_option",
               length=len(m.relay_info) + 4)
    d.add(dhcp, "Option", "(255) End")
    return max(300, size + 1)


def _dns_name_len(name: str) -> int:
    return len(name.rstrip(".")) + 2 if name else 1


def _dns_rdata_len(r: DNSRecord) -> int:
    if r.type == "A":
        return 4
    if r.type == "AAAA":
        return 16
    if r.type == "MX":
        return 2 + _dns_name_len(r.value)
    if r.type == "SRV":
        return 6 + _dns_name_len(r.value)
    if r.type == "TXT":
        return len(r.value) + 1
    if r.type == "SOA":
        return _dns_name_len(r.value) + 22
    return _dns_name_len(r.value)


def _dns(d: Dissection, m: DNSMessage) -> int:
    dns = d.layer(f"Domain Name System ({'response' if m.is_response else 'query'})", "dns")
    d.add(dns, "Transaction ID", f"0x{m.ident:04x}", "dns.id", raw=m.ident)
    flags = d.add(dns, "Flags", "Standard query response" if m.is_response else "Standard query",
                  children=[])
    d.add(flags, "Response", "Message is a response" if m.is_response else "Message is a query",
          "dns.flags.response", raw=m.is_response)
    d.add(flags, "Recursion desired", "Do query recursively", "dns.flags.recdesired", raw=True)
    if m.is_response:
        d.add(flags, "Authoritative", "Server is an authority for domain" if m.authoritative
              else "Server is not an authority for domain", "dns.flags.authoritative", raw=m.authoritative)
        rcode = {"NOERROR": "No error (0)", "SERVFAIL": "Server failure (2)", "NXDOMAIN": "No such name (3)"}
        d.add(flags, "Reply code", rcode.get(m.rcode, m.rcode), "dns.flags.rcode",
              raw={"NOERROR": 0, "SERVFAIL": 2, "NXDOMAIN": 3}.get(m.rcode, m.rcode))
    answers = m.all_records() if m.is_response else ()
    d.add(dns, "Questions", 1, "dns.count.queries")
    d.add(dns, "Answer RRs", len(answers), "dns.count.answers")
    d.add(dns, "Additional RRs", len(m.additional) if m.is_response else 0, "dns.count.add_rr")
    queries = d.add(dns, "Queries", "", children=[])
    q = d.add(queries, m.name, f"type {m.qtype}, class IN", children=[])
    d.add(q, "Name", m.name, "dns.qry.name")
    d.add(q, "Type", m.qtype, "dns.qry.type")
    size = 12 + _dns_name_len(m.name) + 4
    for title, records in (("Answers", answers), ("Additional records", m.additional if m.is_response else ())):
        if not records:
            continue
        section = d.add(dns, title, "", children=[])
        for r in records:
            rr = d.add(section, r.name, f"type {r.type}, class IN, {r.data}", children=[])
            d.add(rr, "Name", r.name, "dns.resp.name")
            d.add(rr, "Type", r.type, "dns.resp.type")
            d.add(rr, "Time to live", r.ttl, "dns.resp.ttl")
            field = {"A": "dns.a", "AAAA": "dns.aaaa", "CNAME": "dns.cname", "MX": "dns.mx.mail_exchange",
                     "NS": "dns.ns", "PTR": "dns.ptr.domain_name", "TXT": "dns.txt"}.get(r.type)
            d.add(rr, {"A": "Address", "AAAA": "AAAA Address"}.get(r.type, "Data"), r.data, field,
                  raw=r.value)
            size += 2 + 10 + _dns_rdata_len(r)
    return size


def _syslog(d: Dissection, m: SyslogMessage) -> int:
    syslog = d.layer("Syslog message", "syslog")
    facility, severity = 23, m.severity   # local7, as IOS sends
    names = ["EMERG", "ALERT", "CRIT", "ERR", "WARNING", "NOTICE", "INFO", "DEBUG"]
    d.add(syslog, "Facility", "LOCAL7 - reserved for local use (23)", "syslog.facility", raw=facility)
    d.add(syslog, "Level", f"{names[severity] if 0 <= severity < 8 else severity} - ({severity})",
          "syslog.level", raw=severity)
    d.add(syslog, "Message", f"{m.hostname}: {m.text}", "syslog.msg", raw=m.text)
    return len(m.text) + len(m.hostname) + 8


def _ntp(d: Dissection, m: NTPMessage) -> int:
    ntp = d.layer("Network Time Protocol (NTP Version 4, " + ("client)" if m.mode == "client" else "server)"),
                  "ntp")
    d.add(ntp, "Leap Indicator", "no warning (0)" if m.stratum < 16 else "unknown (clock unsynchronized) (3)")
    d.add(ntp, "Version number", "NTP Version 4 (4)", "ntp.flags.vn", raw=4)
    d.add(ntp, "Mode", "client (3)" if m.mode == "client" else "server (4)", "ntp.flags.mode",
          raw=3 if m.mode == "client" else 4)
    d.add(ntp, "Peer Clock Stratum", m.stratum, "ntp.stratum")
    if m.ref_id:
        d.add(ntp, "Reference ID", m.ref_id, "ntp.refid")
    d.add(ntp, "Transmit Timestamp", f"{m.transmit:.3f} (seconds since 1900)", "ntp.xmt", raw=m.transmit)
    return 48


_SNMP_LEVELS = {"noauth": "noAuthNoPriv", "auth": "authNoPriv", "priv": "authPriv"}


def _snmp(d: Dissection, m: SNMPMessage) -> int:
    snmp = d.layer("Simple Network Management Protocol", "snmp")
    version = {"1": "version-1 (0)", "2c": "v2c (1)", "3": "v3 (3)"}.get(m.version, m.version)
    d.add(snmp, "version", version, "snmp.version", raw={"1": 0, "2c": 1, "3": 3}.get(m.version, m.version))
    size = 20
    if m.version != "3":
        d.add(snmp, "community", m.community, "snmp.community")
        size += len(m.community)
        _snmp_pdu(d, snmp, m)
    else:
        glob = d.add(snmp, "msgGlobalData", "", children=[])
        d.add(glob, "msgID", m.request_id, "snmp.msgID")
        d.add(glob, "msgFlags", f"{_SNMP_LEVELS.get(m.level, m.level)}, reportable", "snmp.v3.flags.auth",
              raw=m.level in ("auth", "priv"))
        d.add(glob, "msgSecurityModel", "USM (3)")
        d.add(snmp, "msgAuthoritativeEngineID", m.engine_id or "(empty)", "snmp.engineid",
              raw=m.engine_id)
        d.add(snmp, "msgUserName", m.user, "snmp.msgUserName")
        if m.level in ("auth", "priv"):
            d.add(snmp, "msgAuthenticationParameters", f"{_HIDDEN} HMAC digest; the key is never sent")
        if m.level == "priv":
            d.add(snmp, "msgPrivacyParameters", f"{_HIDDEN} salt for the encryption")
            d.add(snmp, "encryptedPDU", "Encrypted with the privacy key: a capture can't read the PDU",
                  "snmp.encryptedPDU", raw=True)
            size += 60 + len(m.user) + len(m.engine_id)
        else:
            _snmp_pdu(d, snmp, m)
            size += 40 + len(m.user) + len(m.engine_id)
    for oid, _type, value in m.varbinds:
        size += len(str(oid)) + len(str(value)) + 6
    return size


def _snmp_pdu(d: Dissection, snmp: list, m: SNMPMessage) -> None:
    name = SNMPMessage._NAMES.get(m.pdu, m.pdu)
    pdu = d.add(snmp, "data", name, "snmp.data", raw=m.pdu, children=[])
    if m.pdu == "trap":
        d.add(pdu, "enterprise", m.enterprise, "snmp.enterprise")
        d.add(pdu, "generic-trap", m.generic_trap, "snmp.generic_trap")
        d.add(pdu, "specific-trap", m.specific_trap, "snmp.specific_trap")
    else:
        d.add(pdu, "request-id", m.request_id, "snmp.request_id")
        d.add(pdu, "error-status", m.error_status or "noError (0)", "snmp.error_status",
              raw=m.error_status or "noError")
        d.add(pdu, "error-index", m.error_index, "snmp.error_index")
    binds = d.add(pdu, "variable-bindings", f"{len(m.varbinds)} items", children=[])
    for oid, vtype, value in m.varbinds:
        shown = "Value (Null)" if value == "" else f"{vtype}: {value}"
        kids = d.add(binds, str(oid), shown, children=[])
        d.add(kids, "Object Name", oid, "snmp.name", raw=str(oid))
        if value != "":
            d.add(kids, "Value", value, "snmp.value", raw=str(value))


def _tftp(d: Dissection, m: TFTPMessage) -> int:
    tftp = d.layer("Trivial File Transfer Protocol", "tftp")
    ops = {"RRQ": "Read Request (1)", "WRQ": "Write Request (2)", "DATA": "Data Packet (3)",
           "ACK": "Acknowledgement (4)", "ERROR": "Error Code (5)"}
    d.add(tftp, "Opcode", ops.get(m.op, m.op), "tftp.opcode",
          raw={"RRQ": 1, "WRQ": 2, "DATA": 3, "ACK": 4, "ERROR": 5}.get(m.op, m.op))
    if m.op in ("RRQ", "WRQ"):
        d.add(tftp, "Source File" if m.op == "RRQ" else "Destination File", m.filename, "tftp.source_file")
        d.add(tftp, "Type", "octet", "tftp.type")
        return 2 + len(m.filename) + 1 + 6
    if m.op == "DATA":
        if m.last_block > m.block:
            d.add(tftp, "Blocks", f"{m.block}-{m.last_block} (shown as one packet)", "tftp.block", raw=m.block)
        else:
            d.add(tftp, "Block", m.block, "tftp.block")
        d.add(tftp, "Data", f"{m.size} bytes (file contents not shown)", "data.len", raw=m.size)
        return 4 + min(m.size, 512)
    if m.op == "ACK":
        d.add(tftp, "Block", m.block, "tftp.block")
        return 4
    d.add(tftp, "Error code", m.error_code, "tftp.error.code")
    d.add(tftp, "Error message", m.text, "tftp.error.message")
    return 4 + len(m.text) + 1


_RADIUS_CODES = {"Access-Request": 1, "Access-Accept": 2, "Access-Reject": 3,
                 "Accounting-Request": 4, "Accounting-Response": 5}


def _radius(d: Dissection, m: AAAMessage) -> int:
    radius = d.layer("RADIUS Protocol", "radius")
    code = _RADIUS_CODES.get(m.code, 0)
    d.add(radius, "Code", f"{m.code} ({code})", "radius.code", raw=code)
    d.add(radius, "Packet identifier", m.ident, "radius.id")
    d.add(radius, "Authenticator", f"{_HIDDEN} 16 bytes, made with the shared key")
    attrs = d.add(radius, "Attribute Value Pairs", "", children=[])
    size = 20
    if m.username:
        d.add(attrs, "User-Name", m.username, "radius.User_Name")
        size += 2 + len(m.username)
    if m.code == "Access-Request":
        d.add(attrs, "User-Password", f"{_HIDDEN} encrypted with the shared key")
        d.add(attrs, "Service-Type", "Login (1)")
        size += 18 + 6
    if m.privilege:
        d.add(attrs, "Cisco-AVPair", f"shell:priv-lvl={m.privilege}", "radius.Cisco_AVPair",
              raw=f"shell:priv-lvl={m.privilege}")
        size += 30
    if m.kind == "acct" and m.text:
        status = {"start": "Start (1)", "stop": "Stop (2)"}.get(m.text)
        if status:
            d.add(attrs, "Acct-Status-Type", status, "radius.Acct_Status_Type", raw=m.text)
        else:
            d.add(attrs, "Cisco-AVPair", f"cmd={m.text}", "radius.Cisco_AVPair", raw=f"cmd={m.text}")
        size += 6 + len(m.text)
    return size


def _sip(d: Dissection, m: SipMessage) -> int:
    sip = d.layer("Session Initiation Protocol", "sip")
    from simulator_core.frames import SIP_REASONS
    if m.is_request:
        d.add(sip, "Request-Line", f"{m.method} sip:{m.to_number} SIP/2.0", "sip.Request-Line",
              raw=f"{m.method} sip:{m.to_number}")
        d.value("sip.Method", m.method)
    else:
        reason = SIP_REASONS.get(m.status, "")
        d.add(sip, "Status-Line", f"SIP/2.0 {m.status} {reason}".rstrip(), "sip.Status-Line",
              raw=f"SIP/2.0 {m.status}")
        d.value("sip.Status-Code", m.status)
    head = d.add(sip, "Message Header", "", children=[])
    who = f'"{m.from_name}" <sip:{m.from_number}>' if m.from_name else f"<sip:{m.from_number}>"
    d.add(head, "From", who, "sip.from.user", raw=m.from_number)
    to = f'"{m.to_name}" <sip:{m.to_number}>' if m.to_name else f"<sip:{m.to_number}>"
    d.add(head, "To", to, "sip.to.user", raw=m.to_number)
    d.add(head, "Call-ID", m.call_id, "sip.Call-ID")
    if m.cseq:
        d.add(head, "CSeq", f"1 {m.cseq}", "sip.CSeq.method", raw=m.cseq)
    if m.media is not None:
        sdp = d.add(sip, "Message Body", "Session Description Protocol", children=[])
        d.add(sdp, "Connection Information (c)", f"IN IP4 {m.media}", "sdp.connection_info.address",
              raw=str(m.media))
        d.add(sdp, "Media Description (m)", "audio RTP/AVP 0 (G.711 PCMU)")
    return 350 + (150 if m.media is not None else 0)


def _voice(d: Dissection, m: VoiceMessage) -> int:
    if m.protocol_name == "RTP":
        rtp = d.layer("Real-Time Transport Protocol", "rtp")
        d.add(rtp, "Version", "RFC 1889 Version (2)")
        d.add(rtp, "Payload type", "ITU-T G.711 PCMU (0)", "rtp.p_type", raw=0)
        d.add(rtp, "Sequence number", m.seq, "rtp.seq")
        d.add(rtp, "Call", m.call_id)
        d.add(rtp, "Payload", "160 bytes of voice (20 ms)")
        return 12 + 160
    tftp = d.layer("Trivial File Transfer Protocol", "tftp")
    if m.kind == "tftp_request":
        name = f"SEP{m.mac.replace('.', '').upper()}.cnf.xml"
        d.add(tftp, "Opcode", "Read Request (1)", "tftp.opcode", raw=1)
        d.add(tftp, "Source File", name, "tftp.source_file")
        d.add(tftp, "Type", "octet", "tftp.type")
        return 2 + len(name) + 7
    d.add(tftp, "Opcode", "Data Packet (3)", "tftp.opcode", raw=3)
    d.add(tftp, "Block", 1, "tftp.block")
    d.add(tftp, "Data", f"phone configuration: call server {m.peer}")
    return 4 + 400


def _sccp(d: Dissection, m: VoiceMessage) -> int:
    sccp = d.layer("Skinny Client Control Protocol", "skinny")
    d.add(sccp, "Message", m.summary, "skinny.messageId", raw=m.kind)
    if m.mac:
        d.add(sccp, "Device name", f"SEP{m.mac.replace('.', '').upper()}", "skinny.DeviceName",
              raw=f"SEP{m.mac.replace('.', '').upper()}")
    if m.number:
        d.add(sccp, "Number", m.number, "skinny.callingPartyNumber")
    if m.call_id:
        d.add(sccp, "Call ID", m.call_id, "skinny.callIdentifier")
    for number, name in m.lines:
        d.add(sccp, "Line", f"{number} {name}".strip())
    if m.peer is not None:
        d.add(sccp, "Remote address", m.peer)
    if m.reason:
        d.add(sccp, "Reason", m.reason)
    return 12 + 24 + 8 * len(m.lines)


# ---------------------------------------------------------------------------
# TCP and what it carries
# ---------------------------------------------------------------------------

_TCP_BITS = (("URG", "tcp.flags.urg"), ("ACK", "tcp.flags.ack"), ("PSH", "tcp.flags.push"),
             ("RST", "tcp.flags.reset"), ("SYN", "tcp.flags.syn"), ("FIN", "tcp.flags.fin"))


def _tcp_flag_set(flags: str) -> set[str]:
    words = set(flags.replace("-", " ").replace(",", " ").split())
    # IOS-style "SYN-ACK" and lone data segments (PSH) also carry ACK, as every
    # segment after the first does; a SYN alone doesn't.
    if words and words != {"SYN"}:
        words.add("ACK")
    return words


def _tcp(d: Dissection, seg: TCPSegment, voice: Optional[VoiceMessage] = None) -> int:
    mark = len(d.layers)
    size = 0
    if voice is not None:
        size = _sccp(d, voice)
    elif seg.aaa is not None:
        size = _tacacs(d, seg.aaa)
    elif seg.ftp is not None:
        size = _ftp(d, seg.ftp)
    elif seg.http is not None:
        size = _http(d, seg.http)
    elif seg.data:
        size = _telnet_ssh(d, seg)
    app_layers = d.layers[mark:]
    del d.layers[mark:]

    words = _tcp_flag_set(seg.flags if voice is None else "PSH")
    if size and "PSH" not in words and voice is None and seg.http is None and seg.ftp is None:
        words |= {"PSH", "ACK"}
    shown = ", ".join(w for w in ("FIN", "SYN", "RST", "PSH", "ACK", "URG") if w in words)
    header = 24 if words == {"SYN"} or words == {"SYN", "ACK"} else 20
    tcp = d.layer(f"Transmission Control Protocol, Src Port: {seg.src_port}, Dst Port: {seg.dst_port}, "
                  f"Len: {size}", "tcp")
    d.add(tcp, "Source Port", _port_text(seg.src_port), "tcp.srcport", raw=seg.src_port)
    d.add(tcp, "Destination Port", _port_text(seg.dst_port), "tcp.dstport", raw=seg.dst_port)
    for p in (seg.src_port, seg.dst_port):
        d.value("tcp.port", p)
    d.add(tcp, "TCP Segment Len", size, "tcp.len")
    if seg.seq:
        d.add(tcp, "Sequence Number (raw)", seg.seq, "tcp.seq_raw")
    d.add(tcp, "Header Length", f"{header} bytes ({header // 4})", "tcp.hdr_len", raw=header)
    flags = d.add(tcp, "Flags", f"[{shown}]" if shown else "[]", children=[])
    for word, field in _TCP_BITS:
        d.add(flags, {"PSH": "Push", "RST": "Reset", "SYN": "Syn", "FIN": "Fin", "ACK": "Acknowledgment",
                      "URG": "Urgent"}[word], "Set" if word in words else "Not set", field, raw=word in words)
    if header == 24:
        d.add(tcp, "Options", "Maximum segment size: 1460 bytes", "tcp.options.mss_val", raw=1460)
    d.add(tcp, "Checksum", "[validation disabled]")
    d.layers.extend(app_layers)
    return header + size


def _telnet_ssh(d: Dissection, seg: TCPSegment) -> int:
    if seg.app == "ssh":
        ssh = d.layer("SSH Protocol", "ssh")
        if "SSH-2.0" in seg.data or "key exchange" in seg.data:
            d.add(ssh, "Message", seg.data, "ssh.message_code", raw=seg.data)
            return 1200 if "key exchange" in seg.data else 30
        d.add(ssh, "Encrypted Packet", "a capture can't read SSH: the session is encrypted",
              "ssh.encrypted_packet", raw=True)
        return 64
    if seg.app == "telnet":
        telnet = d.layer("Telnet", "telnet")
        d.add(telnet, "Data", f"one line typed on the session ({_CLEAR_TEXT_NOTE})", "telnet.data",
              raw=seg.data)
        return 24
    data = d.layer("Data", "data")
    d.add(data, "Data", seg.data, "data.data")
    return len(seg.data)


_TACACS_TYPES = {"authen": "Authentication (1)", "author": "Authorization (2)", "acct": "Accounting (3)"}


def _tacacs(d: Dissection, m: AAAMessage) -> int:
    tacacs = d.layer("TACACS+", "tacplus")
    d.add(tacacs, "Major version", "TACACS+")
    d.add(tacacs, "Type", _TACACS_TYPES.get(m.kind, m.kind), "tacplus.type",
          raw={"authen": 1, "author": 2, "acct": 3}.get(m.kind, m.kind))
    d.add(tacacs, "Session ID", m.ident, "tacplus.session_id")
    d.add(tacacs, "Flags", "0x00 (Encrypted payload)", "tacplus.flags.payload_type", raw=0)
    body = d.add(tacacs, "Encrypted body", "the body is encrypted with the shared key (hidden)", children=[])
    d.add(body, "Decrypted, as Wireshark shows it when given the key", "")
    d.add(body, "Message", m.code, "tacplus.body", raw=m.code)
    if m.username:
        d.add(body, "User", m.username, "tacplus.user")
    if m.code == "START" and m.kind == "authen":
        d.add(body, "Password", f"{_HIDDEN} never shown")
    if m.privilege:
        d.add(body, "Privilege level", m.privilege, "tacplus.priv_lvl")
    if m.text:
        d.add(body, "Accounting" if m.kind == "acct" else "Text", m.text)
    return 12 + 24 + len(m.username) + len(m.text)


def _ftp(d: Dissection, m: FTPMessage) -> int:
    if m.command == "DATA":
        data = d.layer("FTP Data", "ftp-data")
        d.add(data, "Data", f"{m.size} bytes (file contents not shown)", "ftp-data.len", raw=m.size)
        return m.size
    ftp = d.layer("File Transfer Protocol (FTP)", "ftp")
    if m.command:
        if m.command == "PASS":
            d.add(ftp, "Request", f"PASS {_HIDDEN}", "ftp.request", raw=True)
            d.add(ftp, "Request command", "PASS", "ftp.request.command")
            d.add(ftp, "Request arg", f"{_HIDDEN} the password: {_CLEAR_TEXT_NOTE}")
            return 15
        line = f"{m.command} {m.argument}".rstrip()
        d.add(ftp, "Request", line, "ftp.request", raw=True)
        d.add(ftp, "Request command", m.command, "ftp.request.command")
        if m.argument:
            d.add(ftp, "Request arg", m.argument, "ftp.request.arg")
        return len(line) + 2
    if m.code == 227 and m.pasv_address is not None:
        a = str(m.pasv_address).replace(".", ",")
        text = f"Entering Passive Mode ({a},{m.pasv_port // 256},{m.pasv_port % 256})"
    else:
        text = m.text
    d.add(ftp, "Response", f"{m.code} {text}".rstrip(), "ftp.response", raw=True)
    d.add(ftp, "Response code", m.code, "ftp.response.code")
    if m.code == 227 and m.pasv_address is not None:
        d.add(ftp, "Passive IP address", m.pasv_address, "ftp.passive.ip")
        d.add(ftp, "Passive port", m.pasv_port, "ftp.passive.port")
    return len(f"{m.code} {text}") + 2


def _http(d: Dissection, m: HTTPMessage) -> int:
    if m.tls:
        tls = d.layer("Transport Layer Security", "tls")
        if m.kind == "client_hello":
            d.add(tls, "Handshake Type", "Client Hello (1)", "tls.handshake.type", raw=1)
            d.add(tls, "Version", "TLS 1.2 (0x0303)")
            if m.host:
                d.add(tls, "Server Name Indication", m.host, "tls.handshake.extensions_server_name")
            return 517
        if m.kind == "server_hello":
            d.add(tls, "Handshake Type", "Server Hello (2), Certificate (11)", "tls.handshake.type", raw=2)
            d.add(tls, "Version", "TLS 1.2 (0x0303)")
            d.add(tls, "Certificate", f"issued to {m.certificate}", "x509sat.printableString",
                  raw=m.certificate)
            return 1300
        d.add(tls, "Content Type", "Application Data (23)", "tls.record.content_type", raw=23)
        d.add(tls, "Encrypted Application Data", f"{m.wire_size} bytes: a capture can't read HTTPS",
              "tls.app_data", raw=m.wire_size)
        return m.wire_size + 29
    http = d.layer("Hypertext Transfer Protocol", "http")
    if m.kind == "request":
        d.add(http, "Request Line", f"{m.method} {m.path} HTTP/1.1", "http.request.line",
              raw=f"{m.method} {m.path} HTTP/1.1")
        d.add(http, "Request Method", m.method, "http.request.method")
        d.add(http, "Request URI", m.path, "http.request.uri")
        d.add(http, "Host", m.host, "http.host")
        d.value("http.request", 1)
    elif m.kind == "response":
        d.add(http, "Status Line", f"HTTP/1.1 {m.status} {m.reason}", "http.response.line",
              raw=f"HTTP/1.1 {m.status} {m.reason}")
        d.add(http, "Status Code", m.status, "http.response.code")
        d.add(http, "Content-Type", m.content_type, "http.content_type")
        d.add(http, "Content-Length", m.size, "http.content_length")
        d.value("http.response", 1)
    else:
        d.add(http, "Page data", f"{m.size} bytes (page contents not shown)", "http.file_data", raw=m.size)
    return m.wire_size


# ---------------------------------------------------------------------------
# Text export
# ---------------------------------------------------------------------------

def export_text(packets: list[dict[str, Any]], title: str = "") -> str:
    """
    Packets as plain text, like Wireshark's "Export Packet Dissections → As
    Plain Text".  Each packet is a dict with ``no``, ``time``, ``src``,
    ``dst``, ``protocol``, ``length``, ``info``, optionally ``where``
    (device and port), ``dropped`` (the reason) and ``layers`` (from
    :func:`dissect`; missing for a packet no longer in the buffer).
    """
    lines: list[str] = []
    if title:
        lines += [title, ""]
    header = f"{'No.':>6}  {'Time':>10}  {'Source':<40} {'Destination':<40} {'Protocol':<9} {'Length':>6}  Info"
    for p in packets:
        lines.append(header)
        lines.append(f"{p['no']:>6}  {p['time']:>10.6f}  {str(p['src']):<40} {str(p['dst']):<40} "
                     f"{str(p['protocol']):<9} {p['length']:>6}  {p['info']}")
        if p.get("where"):
            lines.append(f"        Captured at {p['where']}")
        if p.get("dropped"):
            lines.append(f"        Dropped: {p['dropped']}")
        lines.append("")
        layers = p.get("layers")
        if layers is None:
            lines.append("    (no longer in the lab's capture buffer)")
        else:
            for layer in layers:
                lines.append(layer["title"])
                _export_fields(lines, layer["fields"], 1)
        lines.append("")
    return "\n".join(lines)


def _export_fields(lines: list[str], fields: list[dict[str, Any]], depth: int) -> None:
    pad = "    " * depth
    for f in fields:
        value = f.get("value", "")
        lines.append(f"{pad}{f['label']}: {value}" if value != "" else f"{pad}{f['label']}")
        if f.get("children"):
            _export_fields(lines, f["children"], depth + 1)

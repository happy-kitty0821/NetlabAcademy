"""
simulator_core.serialisation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
JSON serialisation and deserialisation for the simulation event trace.

Design
------
Each event class registers ``to_dict`` and ``from_dict`` implementations via
the :data:`_SERIALISERS` and :data:`_DESERIALISERS` mappings.  The public
helpers :func:`trace_to_json` and :func:`trace_from_json` delegate to these.

No ``eval``, no ``exec``, no ``pickle`` are used.  Only ``json``-safe Python
primitives (str, int, float, bool, list, dict, None) appear in the output.

No host I/O, no socket imports.
"""

from __future__ import annotations

from ipaddress import IPv4Address
from typing import Any

from simulator_core.addresses import MACAddress, ZERO_MAC
from simulator_core.events import (
    ARPCacheUpdated,
    ARPReplySent,
    ARPRequestSent,
    BPDUHelloEvent,
    CDPHelloEvent,
    EVENT_REGISTRY,
    ForwardDelayEvent,
    FrameArrival,
    FrameDropped,
    FrameTransmit,
    ICMPEchoReplySent,
    ICMPEchoRequestSent,
    MACTableLearned,
    SimulationEvent,
    TraceLimitReached,
)
from simulator_core.frames import (
    ARPMessage, DHCPMessage, DNSMessage, DNSRecord, EthernetFrame, ICMPMessage, IPv4Packet, SyslogMessage,
    OSPFHello, SipMessage, UDPProbe, VoiceMessage, HSRPMessage, VRRPMessage, GLBPMessage,
    TCPSegment, NTPMessage, AAAMessage, TFTPMessage, FTPMessage, HTTPMessage, SNMPMessage,
)
from simulator_core.l3 import fhrp as _fhrp


# ---------------------------------------------------------------------------
# Helpers: primitive types → dict and back
# ---------------------------------------------------------------------------


def _mac_to_str(mac: MACAddress) -> str:
    return mac.value


def _mac_from_str(s: str) -> MACAddress:
    return MACAddress(s)


def _ip_to_str(ip: IPv4Address) -> str:
    return str(ip)


def _ip_from_str(s: str) -> IPv4Address:
    return IPv4Address(s)


def _arp_to_dict(arp: ARPMessage) -> dict[str, Any]:
    return {
        "operation": arp.operation,
        "sender_mac": _mac_to_str(arp.sender_mac),
        "sender_ip": _ip_to_str(arp.sender_ip),
        "target_mac": _mac_to_str(arp.target_mac),
        "target_ip": _ip_to_str(arp.target_ip),
    }


def _arp_from_dict(d: dict[str, Any]) -> ARPMessage:
    return ARPMessage(
        operation=d["operation"],
        sender_mac=_mac_from_str(d["sender_mac"]),
        sender_ip=_ip_from_str(d["sender_ip"]),
        target_mac=_mac_from_str(d["target_mac"]),
        target_ip=_ip_from_str(d["target_ip"]),
    )


def _icmp_to_dict(icmp: ICMPMessage) -> dict[str, Any]:
    d = {
        "type": icmp.type,
        "code": icmp.code,
        "sequence": icmp.sequence,
        "identifier": icmp.identifier,
        "payload": icmp.payload.hex(),
    }
    if icmp.original is not None:
        d["original"] = _ipv4_packet_to_dict(icmp.original)
    return d


def _icmp_from_dict(d: dict[str, Any]) -> ICMPMessage:
    original = d.get("original")
    return ICMPMessage(
        type=d["type"],
        code=d["code"],
        sequence=d["sequence"],
        identifier=d["identifier"],
        payload=bytes.fromhex(d["payload"]),
        original=_ipv4_packet_from_dict(original) if original is not None else None,
    )


def _udp_probe_to_dict(m: UDPProbe) -> dict[str, Any]:
    return {"src_port": m.src_port, "dst_port": m.dst_port}


def _udp_probe_from_dict(d: dict[str, Any]) -> UDPProbe:
    return UDPProbe(src_port=d["src_port"], dst_port=d["dst_port"])


def _opt_ip(ip) -> Any:
    return None if ip is None else _ip_to_str(ip)


def _opt_ip_from(s) -> Any:
    return None if s is None else _ip_from_str(s)


def _dhcp_to_dict(m: DHCPMessage) -> dict[str, Any]:
    return {
        "msg_type": m.msg_type,
        "name": m.name,
        "xid": m.xid,
        "client_mac": _mac_to_str(m.client_mac),
        "ciaddr": _ip_to_str(m.ciaddr),
        "yiaddr": _ip_to_str(m.yiaddr),
        "giaddr": _ip_to_str(m.giaddr),
        "server_id": _opt_ip(m.server_id),
        "requested_ip": _opt_ip(m.requested_ip),
        "subnet_mask": _opt_ip(m.subnet_mask),
        "routers": [_ip_to_str(r) for r in m.routers],
        "dns_servers": [_ip_to_str(r) for r in m.dns_servers],
        "domain_name": m.domain_name,
        "lease_time": m.lease_time,
        "relay_info": m.relay_info,
        "tftp_servers": [_ip_to_str(a) for a in m.tftp_servers],
    }


def _dhcp_from_dict(d: dict[str, Any]) -> DHCPMessage:
    return DHCPMessage(
        msg_type=d["msg_type"], xid=d["xid"],
        client_mac=_mac_from_str(d["client_mac"]),
        ciaddr=_ip_from_str(d["ciaddr"]), yiaddr=_ip_from_str(d["yiaddr"]),
        giaddr=_ip_from_str(d["giaddr"]),
        server_id=_opt_ip_from(d.get("server_id")),
        requested_ip=_opt_ip_from(d.get("requested_ip")),
        subnet_mask=_opt_ip_from(d.get("subnet_mask")),
        routers=tuple(_ip_from_str(r) for r in d.get("routers", [])),
        dns_servers=tuple(_ip_from_str(r) for r in d.get("dns_servers", [])),
        domain_name=d.get("domain_name", ""),
        lease_time=d.get("lease_time"),
        relay_info=d.get("relay_info"),
        tftp_servers=tuple(_ip_from_str(a) for a in d.get("tftp_servers", [])),
    )


_DNS_RECORD_FIELDS = ("name", "type", "value", "ttl", "priority", "weight", "port")


def _dns_to_dict(m: DNSMessage) -> dict[str, Any]:
    def rows(records):
        return [{f: getattr(r, f) for f in _DNS_RECORD_FIELDS} for r in records]
    return {"ident": m.ident, "name": m.name, "is_response": m.is_response,
            "answer": _opt_ip(m.answer), "rcode": m.rcode, "qtype": m.qtype,
            "records": rows(m.records), "additional": rows(m.additional),
            "authoritative": m.authoritative, "hops": m.hops, "summary": m.summary}


def _dns_from_dict(d: dict[str, Any]) -> DNSMessage:
    def records(key: str) -> tuple[DNSRecord, ...]:
        return tuple(DNSRecord(**{f: r[f] for f in _DNS_RECORD_FIELDS if f in r})
                     for r in d.get(key) or [])
    return DNSMessage(ident=d["ident"], name=d["name"], is_response=d["is_response"],
                      answer=_opt_ip_from(d.get("answer")), rcode=d.get("rcode", "NOERROR"),
                      qtype=d.get("qtype", "A"), records=records("records"),
                      additional=records("additional"),
                      authoritative=d.get("authoritative", True), hops=d.get("hops", 0))


def _syslog_to_dict(m: SyslogMessage) -> dict[str, Any]:
    return {"hostname": m.hostname, "severity": m.severity, "text": m.text}


def _syslog_from_dict(d: dict[str, Any]) -> SyslogMessage:
    return SyslogMessage(hostname=d["hostname"], severity=d["severity"], text=d["text"])


def _voice_to_dict(m: VoiceMessage) -> dict[str, Any]:
    return {"kind": m.kind, "mac": m.mac, "number": m.number, "name": m.name,
            "call_id": m.call_id, "lines": [list(x) for x in m.lines],
            "peer": _opt_ip(m.peer), "reason": m.reason, "seq": m.seq,
            "summary": m.summary}


def _voice_from_dict(d: dict[str, Any]) -> VoiceMessage:
    return VoiceMessage(kind=d["kind"], mac=d.get("mac", ""), number=d.get("number", ""),
                        name=d.get("name", ""), call_id=d.get("call_id", 0),
                        lines=tuple((a, b) for a, b in d.get("lines", [])),
                        peer=_opt_ip_from(d.get("peer")), reason=d.get("reason", ""),
                        seq=d.get("seq", 0))


def _sip_to_dict(m: SipMessage) -> dict[str, Any]:
    return {"method": m.method, "status": m.status, "cseq": m.cseq, "call_id": m.call_id,
            "from_number": m.from_number, "from_name": m.from_name,
            "to_number": m.to_number, "to_name": m.to_name, "media": _opt_ip(m.media),
            "summary": m.summary}


def _sip_from_dict(d: dict[str, Any]) -> SipMessage:
    return SipMessage(method=d.get("method", ""), status=d.get("status", 0),
                      cseq=d.get("cseq", ""), call_id=d.get("call_id", ""),
                      from_number=d.get("from_number", ""), from_name=d.get("from_name", ""),
                      to_number=d.get("to_number", ""), to_name=d.get("to_name", ""),
                      media=_opt_ip_from(d.get("media")))


# The authentication key (plain text or MD5) never goes into the trace;
# the type and key ID are header fields and stay.
def _ospf_to_dict(m: OSPFHello) -> dict[str, Any]:
    return {"router_id": str(m.router_id), "area": m.area, "mask": str(m.mask),
            "hello": m.hello, "dead": m.dead, "priority": m.priority,
            "dr": str(m.dr), "bdr": str(m.bdr), "neighbors": [str(n) for n in m.neighbors],
            "stub": m.stub, "auth_type": m.auth_type,
            "key_id": m.key_id, "nssa": m.nssa, "summary": m.summary}


def _ospf_from_dict(d: dict[str, Any]) -> OSPFHello:
    return OSPFHello(router_id=IPv4Address(d["router_id"]), area=d["area"],
                     mask=IPv4Address(d["mask"]), hello=d["hello"], dead=d["dead"],
                     priority=d["priority"], dr=IPv4Address(d["dr"]), bdr=IPv4Address(d["bdr"]),
                     neighbors=tuple(IPv4Address(n) for n in d.get("neighbors", [])),
                     stub=d.get("stub", False), auth_type=d.get("auth_type", 0),
                     key_id=d.get("key_id", 0),
                     nssa=d.get("nssa", False))


def _tcp_to_dict(m: TCPSegment) -> dict[str, Any]:
    out = {"src_port": m.src_port, "dst_port": m.dst_port, "flags": m.flags,
           "app": m.app, "data": m.data, "seq": m.seq, "summary": m.summary}
    if m.aaa is not None:
        out["aaa"] = _aaa_to_dict(m.aaa)
    if m.ftp is not None:
        out["ftp"] = _ftp_to_dict(m.ftp)
    if m.http is not None:
        out["http"] = _http_to_dict(m.http)
    return out


def _tcp_from_dict(d: dict[str, Any]) -> TCPSegment:
    aaa = d.get("aaa")
    ftp = d.get("ftp")
    http = d.get("http")
    return TCPSegment(src_port=d["src_port"], dst_port=d["dst_port"], flags=d["flags"],
                      app=d.get("app", ""), data=d.get("data", ""), seq=d.get("seq", 0),
                      aaa=_aaa_from_dict(aaa) if aaa else None,
                      ftp=_ftp_from_dict(ftp) if ftp else None,
                      http=_http_from_dict(http) if http else None)


# A file's text (``chunk``) and a password's digest never go into the trace.
_FTP_FIELDS = ("command", "argument", "code", "text", "pasv_port", "size")


def _ftp_to_dict(m: FTPMessage) -> dict[str, Any]:
    out = {**{f: getattr(m, f) for f in _FTP_FIELDS}, "summary": m.summary}
    out["pasv_address"] = str(m.pasv_address) if m.pasv_address is not None else None
    return out


def _ftp_from_dict(d: dict[str, Any]) -> FTPMessage:
    address = d.get("pasv_address")
    return FTPMessage(**{f: d[f] for f in _FTP_FIELDS if f in d},
                      pasv_address=IPv4Address(address) if address else None)


# A page's text (``chunk``) never goes into the trace, and of an encrypted
# message (https) only its size does.
_HTTP_FIELDS = ("kind", "method", "host", "path", "status", "reason", "content_type", "size",
                "tls", "certificate")


def _http_to_dict(m: HTTPMessage) -> dict[str, Any]:
    if m.encrypted:
        return {"kind": "data", "size": m.wire_size, "tls": True, "summary": m.summary}
    return {**{f: getattr(m, f) for f in _HTTP_FIELDS}, "summary": m.summary}


def _http_from_dict(d: dict[str, Any]) -> HTTPMessage:
    return HTTPMessage(**{f: d[f] for f in _HTTP_FIELDS if f in d})


_TFTP_FIELDS = ("op", "src_port", "dst_port", "filename", "block", "last_block", "size",
                "error_code", "text")


def _tftp_to_dict(m: TFTPMessage) -> dict[str, Any]:
    return {**{f: getattr(m, f) for f in _TFTP_FIELDS}, "summary": m.summary}


def _tftp_from_dict(d: dict[str, Any]) -> TFTPMessage:
    return TFTPMessage(**{f: d[f] for f in _TFTP_FIELDS if f in d})


# ``sealed`` (the values of an authPriv PDU) is never saved.
_SNMP_FIELDS = ("version", "pdu", "src_port", "dst_port", "request_id", "community", "user",
                "level", "engine_id", "auth", "priv", "error_status", "error_index",
                "enterprise", "generic_trap", "specific_trap")


def _snmp_to_dict(m: SNMPMessage) -> dict[str, Any]:
    return {**{f: getattr(m, f) for f in _SNMP_FIELDS},
            "varbinds": [list(v) for v in m.varbinds], "summary": m.summary}


def _snmp_from_dict(d: dict[str, Any]) -> SNMPMessage:
    return SNMPMessage(**{f: d[f] for f in _SNMP_FIELDS if f in d},
                       varbinds=tuple(tuple(v) for v in d.get("varbinds", [])))


_AAA_FIELDS = ("protocol", "kind", "code", "ident", "username", "privilege", "text",
               "key_tag", "proof", "src_port", "dst_port")


def _aaa_to_dict(m: AAAMessage) -> dict[str, Any]:
    return {**{f: getattr(m, f) for f in _AAA_FIELDS}, "summary": m.summary}


def _aaa_from_dict(d: dict[str, Any]) -> AAAMessage:
    return AAAMessage(**{f: d[f] for f in _AAA_FIELDS if f in d})


def _ntp_to_dict(m: NTPMessage) -> dict[str, Any]:
    return {"mode": m.mode, "stratum": m.stratum, "transmit": m.transmit,
            "ref_id": m.ref_id, "summary": m.summary}


def _ntp_from_dict(d: dict[str, Any]) -> NTPMessage:
    return NTPMessage(mode=d["mode"], stratum=d["stratum"], transmit=d["transmit"],
                      ref_id=d.get("ref_id", ""))


# payload_type → (payload class, to_dict, from_dict); ICMP is the default.
_IPV4_PAYLOADS: dict[str, tuple[type, Any, Any]] = {
    "dhcp": (DHCPMessage, _dhcp_to_dict, _dhcp_from_dict),
    "dns": (DNSMessage, _dns_to_dict, _dns_from_dict),
    "syslog": (SyslogMessage, _syslog_to_dict, _syslog_from_dict),
    "udp": (UDPProbe, _udp_probe_to_dict, _udp_probe_from_dict),
    "voice": (VoiceMessage, _voice_to_dict, _voice_from_dict),
    "sip": (SipMessage, _sip_to_dict, _sip_from_dict),
    "ospf": (OSPFHello, _ospf_to_dict, _ospf_from_dict),
    "hsrp": (HSRPMessage, _fhrp.message_to_dict, _fhrp.message_from_dict),
    "vrrp": (VRRPMessage, _fhrp.message_to_dict, _fhrp.message_from_dict),
    "glbp": (GLBPMessage, _fhrp.message_to_dict, _fhrp.message_from_dict),
    "tcp": (TCPSegment, _tcp_to_dict, _tcp_from_dict),
    "ntp": (NTPMessage, _ntp_to_dict, _ntp_from_dict),
    "tftp": (TFTPMessage, _tftp_to_dict, _tftp_from_dict),
    "aaa": (AAAMessage, _aaa_to_dict, _aaa_from_dict),
    "snmp": (SNMPMessage, _snmp_to_dict, _snmp_from_dict),
}


def _ipv4_packet_to_dict(pkt: IPv4Packet) -> dict[str, Any]:
    payload_type, payload = "icmp", None
    for name, (cls, to_dict, _) in _IPV4_PAYLOADS.items():
        if isinstance(pkt.payload, cls):
            payload_type, payload = name, to_dict(pkt.payload)
    return {
        "src": _ip_to_str(pkt.src),
        "dst": _ip_to_str(pkt.dst),
        "protocol": pkt.protocol,
        "ttl": pkt.ttl,
        "payload_type": payload_type,
        "payload": payload if payload is not None else _icmp_to_dict(pkt.payload),
    }


def _ipv4_packet_from_dict(d: dict[str, Any]) -> IPv4Packet:
    entry = _IPV4_PAYLOADS.get(d.get("payload_type", "icmp"))
    if entry is not None:
        payload: Any = entry[2](d["payload"])
    else:
        payload = _icmp_from_dict(d["payload"])
    return IPv4Packet(
        src=_ip_from_str(d["src"]),
        dst=_ip_from_str(d["dst"]),
        protocol=d["protocol"],
        ttl=d["ttl"],
        payload=payload,
    )


def _frame_to_dict(frame: EthernetFrame) -> dict[str, Any]:
    if frame.ethertype == EthernetFrame.ETHERTYPE_ARP:
        payload_dict = _arp_to_dict(frame.payload)  # type: ignore[arg-type]
        payload_type = "arp"
    elif frame.cdp_payload is not None:
        # CDP frames carry no IP/ARP payload
        payload_dict = {}
        payload_type = "cdp"
    elif frame.bpdu_payload is not None:
        # BPDU frames carry no IP/ARP payload
        payload_dict = {}
        payload_type = "bpdu"
    elif frame.ethertype == EthernetFrame.ETHERTYPE_IPV6:
        from simulator_core.l3.ipv6 import packet_to_dict
        payload_dict = packet_to_dict(frame.payload)  # type: ignore[arg-type]
        payload_type = "ipv6"
    else:
        payload_dict = _ipv4_packet_to_dict(frame.payload)  # type: ignore[arg-type]
        payload_type = "ipv4"
    d = {
        "src_mac": _mac_to_str(frame.src_mac),
        "dst_mac": _mac_to_str(frame.dst_mac),
        "ethertype": frame.ethertype,
        "payload_type": payload_type,
        "payload": payload_dict,
        "frame_id": frame.frame_id,
        "vlan_tag": frame.vlan_tag,
    }
    if frame.span_copy:
        d["span_copy"] = True
    return d


def _frame_from_dict(d: dict[str, Any]) -> EthernetFrame:
    frame = _untagged_frame_from_dict(d)
    tag = d.get("vlan_tag")
    span = bool(d.get("span_copy", False))
    if tag is None and not span:
        return frame
    from dataclasses import replace
    return replace(frame, vlan_tag=tag, span_copy=span)


def _untagged_frame_from_dict(d: dict[str, Any]) -> EthernetFrame:
    if d["payload_type"] == "arp":
        payload = _arp_from_dict(d["payload"])
        return EthernetFrame(
            src_mac=_mac_from_str(d["src_mac"]),
            dst_mac=_mac_from_str(d["dst_mac"]),
            ethertype=d["ethertype"],
            payload=payload,
            frame_id=d["frame_id"],
        )
    elif d["payload_type"] == "ipv6":
        from simulator_core.l3.ipv6 import packet_from_dict
        return EthernetFrame(
            src_mac=_mac_from_str(d["src_mac"]),
            dst_mac=_mac_from_str(d["dst_mac"]),
            ethertype=d["ethertype"],
            payload=packet_from_dict(d["payload"]),
            frame_id=d["frame_id"],
        )
    elif d["payload_type"] in ("cdp", "bpdu"):
        # CDP and BPDU frames have no serialisable payload in this implementation;
        # reconstruct as a bare frame (payload=None) for trace round-trip purposes.
        return EthernetFrame(
            src_mac=_mac_from_str(d["src_mac"]),
            dst_mac=_mac_from_str(d["dst_mac"]),
            ethertype=d["ethertype"],
            frame_id=d["frame_id"],
        )
    else:
        payload = _ipv4_packet_from_dict(d["payload"])
        return EthernetFrame(
            src_mac=_mac_from_str(d["src_mac"]),
            dst_mac=_mac_from_str(d["dst_mac"]),
            ethertype=d["ethertype"],
            payload=payload,
            frame_id=d["frame_id"],
        )


# ---------------------------------------------------------------------------
# Per-event-class serialisers
# ---------------------------------------------------------------------------

def _base_dict(event: SimulationEvent, type_name: str) -> dict[str, Any]:
    return {"type": type_name, "time": event.time, "seq": event.seq}


def _frame_transmit_to_dict(e: FrameTransmit) -> dict[str, Any]:
    d = _base_dict(e, "FrameTransmit")
    d["device_id"] = e.device_id
    d["interface_name"] = e.interface_name
    d["frame"] = _frame_to_dict(e.frame)
    return d


def _frame_arrival_to_dict(e: FrameArrival) -> dict[str, Any]:
    d = _base_dict(e, "FrameArrival")
    d["device_id"] = e.device_id
    d["interface_name"] = e.interface_name
    d["frame"] = _frame_to_dict(e.frame)
    return d


def _frame_dropped_to_dict(e: FrameDropped) -> dict[str, Any]:
    d = _base_dict(e, "FrameDropped")
    d["device_id"] = e.device_id
    d["interface_name"] = e.interface_name
    d["frame"] = _frame_to_dict(e.frame)
    d["reason"] = e.reason
    return d


def _arp_request_sent_to_dict(e: ARPRequestSent) -> dict[str, Any]:
    d = _base_dict(e, "ARPRequestSent")
    d["device_id"] = e.device_id
    d["message"] = _arp_to_dict(e.message)
    return d


def _arp_reply_sent_to_dict(e: ARPReplySent) -> dict[str, Any]:
    d = _base_dict(e, "ARPReplySent")
    d["device_id"] = e.device_id
    d["message"] = _arp_to_dict(e.message)
    return d


def _arp_cache_updated_to_dict(e: ARPCacheUpdated) -> dict[str, Any]:
    d = _base_dict(e, "ARPCacheUpdated")
    d["device_id"] = e.device_id
    d["ip_address"] = e.ip_address
    d["mac_address"] = e.mac_address
    return d


def _mac_table_learned_to_dict(e: MACTableLearned) -> dict[str, Any]:
    d = _base_dict(e, "MACTableLearned")
    d["switch_id"] = e.switch_id
    d["mac_address"] = e.mac_address
    d["interface_name"] = e.interface_name
    d["vlan"] = e.vlan
    return d


def _icmp_echo_request_sent_to_dict(e: ICMPEchoRequestSent) -> dict[str, Any]:
    d = _base_dict(e, "ICMPEchoRequestSent")
    d["src_device_id"] = e.src_device_id
    d["dst_device_id"] = e.dst_device_id
    d["device_id"] = e.src_device_id   # canvas convenience alias
    d["message"] = _icmp_to_dict(e.message)
    return d


def _icmp_echo_reply_sent_to_dict(e: ICMPEchoReplySent) -> dict[str, Any]:
    d = _base_dict(e, "ICMPEchoReplySent")
    d["src_device_id"] = e.src_device_id
    d["dst_device_id"] = e.dst_device_id
    d["device_id"] = e.src_device_id   # canvas convenience alias
    d["message"] = _icmp_to_dict(e.message)
    return d


def _trace_limit_reached_to_dict(e: TraceLimitReached) -> dict[str, Any]:
    d = _base_dict(e, "TraceLimitReached")
    d["limit"] = e.limit
    return d


def _cdp_hello_event_to_dict(e: CDPHelloEvent) -> dict[str, Any]:
    d = _base_dict(e, "CDPHelloEvent")
    d["device_id"] = e.device_id
    d["generation"] = e.generation
    return d


# Dispatch map: class → serialiser function.
_SERIALISERS: dict[type, Any] = {
    FrameTransmit: _frame_transmit_to_dict,
    FrameArrival: _frame_arrival_to_dict,
    FrameDropped: _frame_dropped_to_dict,
    ARPRequestSent: _arp_request_sent_to_dict,
    ARPReplySent: _arp_reply_sent_to_dict,
    ARPCacheUpdated: _arp_cache_updated_to_dict,
    MACTableLearned: _mac_table_learned_to_dict,
    ICMPEchoRequestSent: _icmp_echo_request_sent_to_dict,
    ICMPEchoReplySent: _icmp_echo_reply_sent_to_dict,
    TraceLimitReached: _trace_limit_reached_to_dict,
    CDPHelloEvent: _cdp_hello_event_to_dict,
}


# ---------------------------------------------------------------------------
# Per-event-class deserialisers
# ---------------------------------------------------------------------------

def _frame_transmit_from_dict(d: dict[str, Any]) -> FrameTransmit:
    return FrameTransmit(
        time=d["time"], seq=d["seq"],
        device_id=d["device_id"],
        interface_name=d["interface_name"],
        frame=_frame_from_dict(d["frame"]),
    )


def _frame_arrival_from_dict(d: dict[str, Any]) -> FrameArrival:
    return FrameArrival(
        time=d["time"], seq=d["seq"],
        device_id=d["device_id"],
        interface_name=d["interface_name"],
        frame=_frame_from_dict(d["frame"]),
    )


def _frame_dropped_from_dict(d: dict[str, Any]) -> FrameDropped:
    return FrameDropped(
        time=d["time"], seq=d["seq"],
        device_id=d["device_id"],
        interface_name=d.get("interface_name"),
        frame=_frame_from_dict(d["frame"]),
        reason=d["reason"],
    )


def _arp_request_sent_from_dict(d: dict[str, Any]) -> ARPRequestSent:
    return ARPRequestSent(
        time=d["time"], seq=d["seq"],
        device_id=d["device_id"],
        message=_arp_from_dict(d["message"]),
    )


def _arp_reply_sent_from_dict(d: dict[str, Any]) -> ARPReplySent:
    return ARPReplySent(
        time=d["time"], seq=d["seq"],
        device_id=d["device_id"],
        message=_arp_from_dict(d["message"]),
    )


def _arp_cache_updated_from_dict(d: dict[str, Any]) -> ARPCacheUpdated:
    return ARPCacheUpdated(
        time=d["time"], seq=d["seq"],
        device_id=d["device_id"],
        ip_address=d["ip_address"],
        mac_address=d["mac_address"],
    )


def _mac_table_learned_from_dict(d: dict[str, Any]) -> MACTableLearned:
    return MACTableLearned(
        time=d["time"], seq=d["seq"],
        switch_id=d["switch_id"],
        mac_address=d["mac_address"],
        interface_name=d["interface_name"],
        vlan=d["vlan"],
    )


def _icmp_echo_request_sent_from_dict(d: dict[str, Any]) -> ICMPEchoRequestSent:
    return ICMPEchoRequestSent(
        time=d["time"], seq=d["seq"],
        src_device_id=d["src_device_id"],
        dst_device_id=d["dst_device_id"],
        message=_icmp_from_dict(d["message"]),
    )


def _icmp_echo_reply_sent_from_dict(d: dict[str, Any]) -> ICMPEchoReplySent:
    return ICMPEchoReplySent(
        time=d["time"], seq=d["seq"],
        src_device_id=d["src_device_id"],
        dst_device_id=d["dst_device_id"],
        message=_icmp_from_dict(d["message"]),
    )


def _trace_limit_reached_from_dict(d: dict[str, Any]) -> TraceLimitReached:
    return TraceLimitReached(
        time=d["time"], seq=d["seq"],
        limit=d["limit"],
    )


def _cdp_hello_event_from_dict(d: dict[str, Any]) -> CDPHelloEvent:
    return CDPHelloEvent(
        time=d["time"], seq=d["seq"],
        device_id=d["device_id"],
        generation=d["generation"],
    )


_DESERIALISERS: dict[str, Any] = {
    "FrameTransmit": _frame_transmit_from_dict,
    "FrameArrival": _frame_arrival_from_dict,
    "FrameDropped": _frame_dropped_from_dict,
    "ARPRequestSent": _arp_request_sent_from_dict,
    "ARPReplySent": _arp_reply_sent_from_dict,
    "ARPCacheUpdated": _arp_cache_updated_from_dict,
    "MACTableLearned": _mac_table_learned_from_dict,
    "ICMPEchoRequestSent": _icmp_echo_request_sent_from_dict,
    "ICMPEchoReplySent": _icmp_echo_reply_sent_from_dict,
    "TraceLimitReached": _trace_limit_reached_from_dict,
    "CDPHelloEvent": _cdp_hello_event_from_dict,
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def trace_to_json(trace: list[SimulationEvent]) -> list[dict[str, Any]]:
    """
    Serialise a list of SimulationEvent objects to a list of JSON-safe dicts.

    Each dict has at minimum: ``"type"``, ``"time"``, ``"seq"``.

    Raises
    ------
    TypeError
        If an event class does not have a registered serialiser.
    """
    result = []
    for event in trace:
        serialiser = _SERIALISERS.get(type(event))
        if serialiser is None:
            raise TypeError(
                f"No serialiser registered for event type "
                f"{type(event).__name__!r}."
            )
        result.append(serialiser(event))
    return result


def trace_from_json(data: list[dict[str, Any]]) -> list[SimulationEvent]:
    """
    Deserialise a list of dicts (as produced by :func:`trace_to_json`) back to
    a list of typed SimulationEvent objects.

    Raises
    ------
    ValueError
        If a dict's ``"type"`` field does not name a known event class.
    KeyError
        If a required field is missing from a dict.
    """
    result = []
    for item in data:
        type_name = item.get("type")
        if not isinstance(type_name, str):
            raise ValueError(f"Event dict has no 'type' field: {item!r}")
        deserialiser = _DESERIALISERS.get(type_name)
        if deserialiser is None:
            raise ValueError(
                f"No deserialiser registered for event type {type_name!r}."
            )
        result.append(deserialiser(item))
    return result

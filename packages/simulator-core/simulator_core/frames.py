"""
simulator_core.frames
~~~~~~~~~~~~~~~~~~~~~
Wire-format domain objects: Ethernet frames, ARP messages, IPv4 packets and
ICMP messages.

All types are immutable frozen dataclasses.  They represent what is on the
wire; no mutable state lives here.

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address, IPv6Network
from typing import TYPE_CHECKING, ClassVar, Optional, Union

from simulator_core.addresses import MACAddress

if TYPE_CHECKING:
    from simulator_core.l2.stp import BPDU
    from simulator_core.l2.cdp import CDPEntry


# ---------------------------------------------------------------------------
# STP multicast MAC and ethertype sentinel
# ---------------------------------------------------------------------------

#: IEEE 802.1D STP multicast destination MAC address.
STP_MULTICAST_MAC: str = "01:80:c2:00:00:00"

# ---------------------------------------------------------------------------
# CDP multicast MAC and ethertype
# ---------------------------------------------------------------------------

#: Cisco CDP/VTP/DTP multicast destination MAC address.
CDP_MULTICAST_MAC: str = "01:00:0c:cc:cc:cc"

#: CDP ethertype (Cisco proprietary SNAP value used as discriminator).
ETHERTYPE_CDP: int = 0x2000


# ---------------------------------------------------------------------------
# ARP (RFC 826)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ARPMessage:
    """
    An ARP request or reply payload.

    Attributes
    ----------
    operation:
        1 = ARP request, 2 = ARP reply.
    sender_mac:
        MAC address of the sender.
    sender_ip:
        IPv4 address of the sender.
    target_mac:
        MAC address of the target.  For requests this is the zero MAC
        (``00:00:00:00:00:00``) because the sender does not yet know it.
    target_ip:
        IPv4 address being queried (request) or confirmed (reply).
    """

    operation: int          # 1 = request, 2 = reply
    sender_mac: MACAddress
    sender_ip: IPv4Address
    target_mac: MACAddress  # zero MAC for requests
    target_ip: IPv4Address

    ARP_REQUEST: int = 1
    ARP_REPLY: int = 2


# ---------------------------------------------------------------------------
# ICMP (RFC 792 subset — echo only)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ICMPMessage:
    """
    An ICMP message: echo request / reply (type 8 / 0), or an error a router
    or the destination sends back about a packet: destination unreachable
    (type 3) or time exceeded (type 11).

    Attributes
    ----------
    type:
        8 = echo request, 0 = echo reply, 3 = destination unreachable,
        11 = time exceeded.
    code:
        0 for echoes.  For unreachables: 0 network, 1 host, 2 protocol,
        3 port, 13 administratively prohibited.  0 for time exceeded in
        transit.
    sequence:
        Echo sequence number (monotonically increasing per ping session).
    identifier:
        Echo identifier — used to associate replies with the originating host.
    payload:
        Optional data bytes (not inspected by the simulator in this PoC).
    original:
        For an error: the packet it is about, as it arrived (real ICMP quotes
        its IP header and first 8 bytes).  Traceroute matches its probes
        with it.
    """

    type: int       # 8 = echo request, 0 = echo reply
    code: int
    sequence: int
    identifier: int
    payload: bytes = b""
    original: Optional["IPv4Packet"] = None

    ECHO_REQUEST: int = 8
    ECHO_REPLY: int = 0
    DEST_UNREACHABLE: int = 3
    TIME_EXCEEDED: int = 11

    # Destination-unreachable codes
    NET_UNREACHABLE: int = 0
    HOST_UNREACHABLE: int = 1
    PROTOCOL_UNREACHABLE: int = 2
    PORT_UNREACHABLE: int = 3
    ADMIN_PROHIBITED: int = 13

    @property
    def is_error(self) -> bool:
        """Destination unreachable or time exceeded."""
        return self.type in (self.DEST_UNREACHABLE, self.TIME_EXCEEDED)


@dataclass(frozen=True)
class UDPProbe:
    """
    A UDP datagram with no application data: what IOS traceroute sends,
    to an unused high port (33434 and up), so the destination answers
    with ICMP port unreachable.
    """

    src_port: int
    dst_port: int


# ---------------------------------------------------------------------------
# DHCP (RFC 2131 subset) -- carried in UDP 67/68
# ---------------------------------------------------------------------------

_ZERO_IP = IPv4Address("0.0.0.0")


@dataclass(frozen=True)
class DHCPMessage:
    """
    A DHCP message.  The UDP header is implied: client messages go to port
    67 (server), server messages to port 68 (client).

    Attributes
    ----------
    msg_type:
        Option 53: DISCOVER, OFFER, REQUEST, DECLINE, ACK, NAK or RELEASE.
    xid:
        Transaction ID chosen by the client; replies echo it.
    client_mac:
        ``chaddr``: the client's hardware address.
    ciaddr / yiaddr / giaddr:
        Client's current address, "your" (offered) address and the relay
        agent's address (0.0.0.0 when no relay forwarded the message).
    server_id / requested_ip:
        Options 54 and 50.
    subnet_mask / routers / dns_servers / domain_name / lease_time:
        Options 1, 3, 6, 15 and 51 (``lease_time`` None = infinite).
    tftp_servers:
        Option 150 (Cisco): TFTP servers, where IP phones find their call
        server.
    relay_info:
        Option 82 (relay agent information) as inserted by a DHCP snooping
        switch, or None.
    """

    msg_type: int
    xid: int
    client_mac: MACAddress
    ciaddr: IPv4Address = _ZERO_IP
    yiaddr: IPv4Address = _ZERO_IP
    giaddr: IPv4Address = _ZERO_IP
    server_id: Optional[IPv4Address] = None
    requested_ip: Optional[IPv4Address] = None
    subnet_mask: Optional[IPv4Address] = None
    routers: tuple[IPv4Address, ...] = ()
    dns_servers: tuple[IPv4Address, ...] = ()
    domain_name: str = ""
    lease_time: Optional[int] = None
    relay_info: Optional[str] = None
    #: Option 150: TFTP servers (an IP phone's call server).
    tftp_servers: tuple[IPv4Address, ...] = ()

    DISCOVER: ClassVar[int] = 1
    OFFER: ClassVar[int] = 2
    REQUEST: ClassVar[int] = 3
    DECLINE: ClassVar[int] = 4
    ACK: ClassVar[int] = 5
    NAK: ClassVar[int] = 6
    RELEASE: ClassVar[int] = 7

    NAMES: ClassVar[dict[int, str]] = {1: "DHCPDISCOVER", 2: "DHCPOFFER", 3: "DHCPREQUEST", 4: "DHCPDECLINE",
             5: "DHCPACK", 6: "DHCPNAK", 7: "DHCPRELEASE"}

    @property
    def name(self) -> str:
        return self.NAMES.get(self.msg_type, f"DHCP({self.msg_type})")

    @property
    def from_client(self) -> bool:
        """Sent by a client (to port 67) rather than by a server."""
        return self.msg_type in (self.DISCOVER, self.REQUEST, self.DECLINE, self.RELEASE)


# ---------------------------------------------------------------------------
# IPv4 packet (RFC 791 minimal subset)
# ---------------------------------------------------------------------------

#: The limited broadcast address (never routed).
LIMITED_BROADCAST = IPv4Address("255.255.255.255")


@dataclass(frozen=True)
class DNSRecord:
    """
    One DNS resource record.  ``value`` is the address, name or text;
    MX and SRV records also have a ``priority``, SRV a ``weight`` and ``port``.
    """

    name: str
    type: str                   # A, AAAA, CNAME, MX, NS, PTR, SRV, TXT, SOA
    value: str
    ttl: int = 3600
    priority: int = 0
    weight: int = 0
    port: int = 0

    @property
    def data_value(self) -> str:
        """The value as IOS and the panel print it (IPv6 addresses in upper case)."""
        return self.value.upper() if self.type == "AAAA" else self.value

    @property
    def data(self) -> str:
        """The record's data on one line, as a zone file has it."""
        if self.type == "MX":
            return f"{self.priority} {self.value}"
        if self.type == "SRV":
            return f"{self.priority} {self.weight} {self.port} {self.value}"
        return f'"{self.value}"' if self.type == "TXT" else self.data_value


@dataclass(frozen=True)
class DNSMessage:
    """
    A DNS query or response (UDP 53) for the ``qtype`` records of a name.

    ``records`` are the answers (a CNAME before the records it leads to) and
    ``additional`` the addresses of the servers they name; ``answer`` is the
    first IPv4 address among them.  ``rcode`` is "NOERROR" (with no records:
    the name exists without that type), "NXDOMAIN" (no such name) or
    "SERVFAIL".  ``hops``: how many servers have passed the query on.
    """

    ident: int
    name: str
    is_response: bool = False
    answer: Optional[IPv4Address] = None
    rcode: str = "NOERROR"
    qtype: str = "A"
    records: tuple[DNSRecord, ...] = ()
    additional: tuple[DNSRecord, ...] = ()
    authoritative: bool = True
    hops: int = 0

    def all_records(self) -> tuple[DNSRecord, ...]:
        """The answers; an older message only has ``answer``."""
        if self.records or self.answer is None:
            return self.records
        return (DNSRecord(name=self.name, type="A", value=str(self.answer)),)

    @property
    def summary(self) -> str:
        if not self.is_response:
            return f"DNS query {self.qtype} {self.name}"
        if self.records:
            shown = ", ".join(f"{r.type} {r.data}" for r in self.records[:4])
            more = f" (+{len(self.records) - 4})" if len(self.records) > 4 else ""
            return f"DNS response {self.name} {shown}{more}"
        if self.answer is not None:
            return f"DNS response {self.name} A {self.answer}"
        if self.rcode == "NOERROR":
            return f"DNS response {self.name} no {self.qtype} record"
        return f"DNS response {self.name} {self.rcode}"


@dataclass(frozen=True)
class SyslogMessage:
    """
    A syslog message a router or switch sends to a ``logging host`` (UDP 514).

    ``text`` is the message as the console prints it ("%LINK-3-UPDOWN: ...").
    """

    hostname: str
    severity: int
    text: str


@dataclass(frozen=True)
class VoiceMessage:
    """
    IP telephony between a phone and its call server, or between two phones
    in a call.

    * TFTP (UDP 69): ``tftp_request`` asks the option-150 server for the
      phone's configuration; ``tftp_config`` answers with the call server's
      address (``peer``, the ``ip source-address`` of telephony-service).
    * Skinny (SCCP, TCP 2000): ``register`` / ``register_ack`` (``lines``:
      (number, name) per button) / ``register_reject`` (``reason``),
      ``keepalive`` / ``keepalive_ack``, ``offhook`` / ``dialtone``,
      ``digit`` (one key, in ``number``), ``ring`` (to the called phone:
      the caller's ``number`` and ``name``), ``ringback`` (to the caller),
      ``answer``, ``connect`` (to both: the other phone's address in
      ``peer``), ``release`` (hang up, or the server ending a call, with a
      ``reason``) and ``reset`` (the server asks the phone to register
      again).
    * RTP (UDP): ``rtp``, the voice itself, sent phone to phone (``seq``).
    """

    kind: str
    mac: str = ""
    number: str = ""
    name: str = ""
    call_id: int = 0
    lines: tuple[tuple[str, str], ...] = ()
    peer: Optional[IPv4Address] = None
    reason: str = ""
    seq: int = 0

    SCCP_PORT = 2000
    TFTP_PORT = 69

    @property
    def protocol_name(self) -> str:
        if self.kind == "rtp":
            return "RTP"
        return "TFTP" if self.kind.startswith("tftp") else "SCCP"

    @property
    def ip_protocol(self) -> int:
        """6 (TCP) for Skinny, 17 (UDP) for TFTP and RTP."""
        return 17 if self.protocol_name != "SCCP" else 6

    @property
    def summary(self) -> str:
        k = self.kind
        if k == "tftp_request":
            return f"read SEP{self.mac.replace('.', '').upper()}.cnf.xml"
        if k == "tftp_config":
            return f"config: call server {self.peer}"
        if k == "register":
            return f"Register SEP{self.mac.replace('.', '').upper()}"
        if k == "register_ack":
            lines = ", ".join(n for n, _ in self.lines) or "no lines"
            return f"RegisterAck ({lines})"
        if k == "register_reject":
            return f"RegisterReject ({self.reason})"
        if k == "digit":
            return f"KeypadButton {self.number}"
        if k == "ring":
            return f"call {self.call_id}: ring from {self.number}"
        if k == "ringback":
            return f"call {self.call_id}: ringing {self.number}"
        if k == "connect":
            return f"call {self.call_id}: connected, voice to {self.peer}"
        if k == "release":
            why = f" ({self.reason})" if self.reason else ""
            return f"call {self.call_id}: release{why}"
        if k == "answer":
            return f"call {self.call_id}: answer"
        if k == "rtp":
            return f"voice call {self.call_id} seq={self.seq}"
        names = {"keepalive": "KeepAlive", "keepalive_ack": "KeepAliveAck",
                 "offhook": "OffHook", "dialtone": "StartTone DialTone", "reset": "Reset"}
        return names.get(k, k)


#: SIP response codes the call servers use, and their reason phrases.
SIP_REASONS = {
    100: "Trying", 180: "Ringing", 200: "OK", 404: "Not Found",
    480: "Temporarily Unavailable", 481: "Call/Transaction Does Not Exist",
    486: "Busy Here", 487: "Request Terminated", 603: "Decline",
}


@dataclass(frozen=True)
class SipMessage:
    """
    SIP (UDP 5060) between two call servers over a SIP trunk.

    A request has a ``method`` (INVITE, ACK, BYE, CANCEL); a response has
    a ``status`` (180 Ringing, 200 OK, 486 Busy Here, ...) and ``cseq``,
    the method it answers.  ``call_id`` ties the messages of one call
    together.  ``from_*`` is the caller, ``to_*`` the called number (and,
    in a response, its name).  ``media`` is the SDP connection address:
    where the sender's phone wants the RTP voice packets.
    """

    method: str = ""
    status: int = 0
    cseq: str = ""
    call_id: str = ""
    from_number: str = ""
    from_name: str = ""
    to_number: str = ""
    to_name: str = ""
    media: Optional[IPv4Address] = None

    PORT = 5060

    @property
    def is_request(self) -> bool:
        return bool(self.method)

    @property
    def summary(self) -> str:
        if self.method == "INVITE":
            who = f"{self.from_name} <{self.from_number}>" if self.from_name else self.from_number
            sdp = f" (voice at {self.media})" if self.media else ""
            return f"INVITE sip:{self.to_number} from {who}{sdp}"
        if self.method:
            return f"{self.method} sip:{self.to_number}"
        reason = SIP_REASONS.get(self.status, "")
        sdp = f", voice at {self.media}" if self.media else ""
        return f"SIP/2.0 {self.status} {reason} ({self.cseq}{sdp})"


@dataclass(frozen=True)
class OSPFHello:
    """
    An OSPFv2 Hello packet (IP protocol 89), sent every hello interval to
    224.0.0.5 out of each OSPF interface that is not passive.

    Neighbours only form when area, hello / dead intervals, the stub and
    NSSA flags, authentication and (on broadcast networks) the subnet mask agree.
    ``neighbors`` lists the router IDs heard on the segment, which is how
    a router sees itself in a neighbour's hello (two-way).  Area IDs and
    router IDs are carried as integers / addresses, DR and BDR as the
    interface addresses of those routers (0.0.0.0 for none).
    """

    router_id: IPv4Address
    area: int
    mask: IPv4Address
    hello: int
    dead: int
    priority: int
    dr: IPv4Address
    bdr: IPv4Address
    neighbors: tuple = ()
    stub: bool = False              # E-bit clear: the area is a stub area
    auth_type: int = 0              # 0 none, 1 plain text, 2 message digest
    auth_key: str = field(default="", repr=False)
    key_id: int = 0
    nssa: bool = False              # N-bit set: the area is a not-so-stubby area

    @property
    def summary(self) -> str:
        area = str(IPv4Address(self.area)) if self.area > 255 else str(self.area)
        dr = f", DR {self.dr}" if int(self.dr) else ""
        bdr = f", BDR {self.bdr}" if int(self.bdr) else ""
        return f"Hello from {self.router_id}, area {area}{dr}{bdr}"


# ---------------------------------------------------------------------------
# First hop redundancy (l3/fhrp.py)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HSRPMessage:
    """
    An HSRP message (UDP 1985 to 224.0.0.2 in version 1, 224.0.0.102 in
    version 2; UDP 2029 to FF02::66 for IPv6).  ``op`` is ``hello``,
    ``coup`` (a router with higher priority taking over) or ``resign``
    (the active router giving up).  ``auth`` is the text key, or
    ``md5:<key>`` for MD5 authentication.
    """

    version: int
    op: str
    state: str
    group: int
    priority: int
    hello: float
    hold: float
    vip: Optional[Union[IPv4Address, IPv6Address]] = None
    auth: str = field(default="", repr=False)

    @property
    def summary(self) -> str:
        vip = f", virtual IP {self.vip}" if self.vip is not None else ""
        return (f"HSRPv{self.version} {self.op.capitalize()} group {self.group}, "
                f"{self.state}, priority {self.priority}{vip}")


@dataclass(frozen=True)
class VRRPMessage:
    """
    A VRRP advertisement (IP protocol 112 to 224.0.0.18, or FF02::12),
    sent by the master only.  Priority 0 means the master is giving up.
    """

    version: int
    group: int
    priority: int
    interval: float
    vips: tuple = ()
    auth: str = field(default="", repr=False)

    @property
    def summary(self) -> str:
        vips = ", ".join(str(v) for v in self.vips)
        return f"VRRPv{self.version} Advertisement group {self.group}, priority {self.priority}, {vips}"


@dataclass(frozen=True)
class GLBPMessage:
    """
    A GLBP hello (UDP 3222 to 224.0.0.102), sent by every member.  It
    carries the sender's gateway (AVG) state and its forwarder weighting.
    ``forwarders`` lists (number, state, owner address) of the virtual
    forwarders the sender knows; the active gateway's list is the
    assignment every member follows.
    """

    group: int
    state: str
    priority: int
    weighting: int
    hello: float
    hold: float
    vip: Optional[IPv4Address] = None
    forwarders: tuple = ()
    auth: str = field(default="", repr=False)
    forwarding: bool = True         # False: weighting below the lower threshold

    @property
    def summary(self) -> str:
        vip = f", virtual IP {self.vip}" if self.vip is not None else ""
        return (f"GLBP Hello group {self.group}, {self.state}, priority {self.priority}, "
                f"weighting {self.weighting}{vip}")


FHRP_MESSAGES = (HSRPMessage, VRRPMessage, GLBPMessage)


# ---------------------------------------------------------------------------
# TCP (l3/tcp.py) and NTP (l3/ntp.py)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AAAMessage:
    """
    A TACACS+ or RADIUS exchange between a router or switch (the NAS) and
    an AAA server (l3/aaa.py, l3/aaa_server.py).  RADIUS messages are UDP
    datagrams (``src_port`` → 1812 / 1813); TACACS+ messages ride in the
    data segments of a TCP connection to port 49 (``TCPSegment.aaa``).

    No password or key is ever carried in the clear: ``key_tag`` is a short
    fingerprint of the shared key (the server compares it with the key it
    holds for the client) and ``proof`` a digest of the key and the
    password's hash, standing for the encrypted body.  No real
    cryptography is involved.

    ``kind`` is "authen", "author" or "acct"; ``code`` the message:
    RADIUS "Access-Request", "Access-Accept", "Access-Reject",
    "Accounting-Request", "Accounting-Response"; TACACS+ "START",
    "REPLY PASS" / "REPLY FAIL" / "REPLY ERROR", "REQUEST",
    "RESPONSE PASS_ADD" / "RESPONSE FAIL", "RECORD", "REPLY SUCCESS".
    """

    protocol: str                   # "tacacs" or "radius"
    kind: str                       # "authen", "author", "acct"
    code: str
    ident: int = 0                  # pairs a reply with its request
    username: str = ""
    privilege: int = 0              # granted priv-lvl (0: none)
    text: str = ""                  # accounting: "start" / "stop" / a command
    key_tag: str = ""
    proof: str = ""
    src_port: int = 0               # RADIUS only (TACACS+ uses the TCP ports)
    dst_port: int = 0

    @property
    def summary(self) -> str:
        if self.protocol == "radius":
            who = f" ({self.username})" if self.username else ""
            extra = f", priv-lvl {self.privilege}" if self.privilege else ""
            what = f" {self.text}" if self.text and self.kind == "acct" else ""
            return f"RADIUS {self.code}{what}{who}{extra}"
        kind = {"authen": "Authentication", "author": "Authorization", "acct": "Accounting"}[self.kind]
        who = f" ({self.username})" if self.username and self.code in ("START", "REQUEST", "RECORD") else ""
        what = f" {self.text}" if self.text and self.kind == "acct" else ""
        extra = f" priv-lvl={self.privilege}" if self.privilege else ""
        return f"TACACS+ {kind} {self.code}{what}{who}{extra}"


@dataclass(frozen=True)
class TCPSegment:
    """
    A TCP segment of a Telnet or SSH connection (l3/tcp.py).  The simulator
    has no byte stream: the handshake (SYN, SYN-ACK, ACK), one data segment
    and its ACK per command line, and the close (FIN, RST) travel through
    the network, so routing, ACLs and NAT apply to them.  ``app`` names
    what the connection carries ("ssh", "telnet") for the packet trace;
    ``data`` describes a data segment ("SSH-2.0 key exchange", "command").
    No real cryptography is involved.
    """

    src_port: int
    dst_port: int
    flags: str                      # "SYN", "SYN-ACK", "ACK", "PSH", "FIN", "RST"
    app: str = ""
    data: str = ""
    seq: int = 0                    # the client's initial sequence number on a SYN
    aaa: Optional["AAAMessage"] = None  # TACACS+: the message a data segment carries
    ftp: Optional["FTPMessage"] = None  # FTP: a command, a reply or a block of data
    http: Optional["HTTPMessage"] = None    # HTTP / HTTPS: a request, a response, TLS handshake

    @property
    def summary(self) -> str:
        if self.aaa is not None:
            return f"{self.aaa.summary}, port {self.src_port} → {self.dst_port}"
        if self.ftp is not None:
            return f"{self.ftp.summary}, port {self.src_port} → {self.dst_port}"
        if self.http is not None:
            return f"{self.http.summary}, port {self.src_port} → {self.dst_port}"
        if self.data:
            label = {"ssh": "SSH", "telnet": "Telnet"}.get(self.app, "TCP")
            return f"{label} {self.data}, port {self.src_port} → {self.dst_port}"
        return f"TCP {self.src_port} → {self.dst_port} [{self.flags}]"


@dataclass(frozen=True)
class TFTPMessage:
    """
    A TFTP packet (UDP, l3/file_transfer.py and l3/file_server.py).  The
    request (RRQ / WRQ) goes to port 69; the server answers from a port of
    its own (its transfer ID), and every later DATA, ACK and ERROR travels
    between the two transfer IDs, never port 69, as in RFC 1350.

    DATA carries 512-byte blocks; the last one is shorter (empty when the
    size is a multiple of 512).  A large file (an IOS image) is sent as a
    few summarised packets, each standing for blocks ``block`` to
    ``last_block``.  ``chunk`` is the text a DATA packet carries: it is
    kept out of the trace (serialisation.py), which shows only block
    numbers and sizes.
    """

    op: str                         # "RRQ", "WRQ", "DATA", "ACK", "ERROR"
    src_port: int
    dst_port: int
    filename: str = ""              # RRQ / WRQ
    block: int = 0
    last_block: int = 0             # DATA standing for several blocks (0: just ``block``)
    size: int = 0                   # bytes this DATA packet carries
    error_code: int = 0
    text: str = ""                  # ERROR: its message
    chunk: str = field(default="", compare=False, repr=False)

    #: RFC 1350 error codes.
    NOT_FOUND = 1
    ACCESS_VIOLATION = 2
    DISK_FULL = 3
    ILLEGAL_OPERATION = 4
    UNKNOWN_TID = 5

    @property
    def summary(self) -> str:
        if self.op in ("RRQ", "WRQ"):
            what = "Read" if self.op == "RRQ" else "Write"
            return f"TFTP {what} Request {self.filename}, port {self.src_port} → {self.dst_port}"
        if self.op == "DATA":
            blocks = (f"blocks {self.block}-{self.last_block}" if self.last_block > self.block
                      else f"block {self.block}")
            return f"TFTP DATA {blocks} ({self.size} bytes), port {self.src_port} → {self.dst_port}"
        if self.op == "ACK":
            return f"TFTP ACK block {self.block}, port {self.src_port} → {self.dst_port}"
        return f"TFTP ERROR {self.error_code} {self.text}, port {self.src_port} → {self.dst_port}"


@dataclass(frozen=True)
class FTPMessage:
    """
    What an FTP segment carries (``TCPSegment.ftp``, l3/file_transfer.py
    and l3/file_server.py): a command on the control connection (port 21),
    a reply to it, or a block of a file on the passive data connection.

    The password (PASS) is never carried: ``proof`` is a digest standing
    for it, and the trace shows "PASS ****".  A data block's ``chunk`` (the
    file's text) is kept out of the trace like a TFTP block's.
    """

    command: str = ""               # "USER", "PASS", "TYPE", "PASV", "RETR", "STOR", "QUIT", "DATA"
    argument: str = ""
    code: int = 0                   # a reply: 220, 331, 230, 530, 227, 150, 226, ...
    text: str = ""
    proof: str = ""                 # PASS: stands for the password
    pasv_address: Optional[IPv4Address] = None      # 227: where to connect for data
    pasv_port: int = 0
    size: int = 0                   # 150: the file's size; DATA: bytes in this block
    chunk: str = field(default="", compare=False, repr=False)

    @property
    def summary(self) -> str:
        if self.command == "DATA":
            return f"FTP-DATA {self.size} bytes"
        if self.command == "PASS":
            return "FTP Request PASS ****"
        if self.command:
            arg = f" {self.argument}" if self.argument else ""
            return f"FTP Request {self.command}{arg}"
        if self.code == 227 and self.pasv_address is not None:
            a = str(self.pasv_address).replace(".", ",")
            return (f"FTP Response 227 Entering Passive Mode "
                    f"({a},{self.pasv_port // 256},{self.pasv_port % 256})")
        return f"FTP Response {self.code} {self.text}".rstrip()


@dataclass(frozen=True)
class HTTPMessage:
    """
    What a web connection's segment carries (``TCPSegment.http``,
    l3/web_server.py and l3/web_client.py): the request, the response's
    headers, a piece of the page, or for HTTPS the TLS handshake first.

    ``tls`` marks a message of an HTTPS connection: after the handshake the
    trace shows only "Application Data" and its size, as a capture does
    (no real cryptography is involved).  ``chunk`` (the page's text) is kept
    out of every trace.
    """

    kind: str                       # "client_hello", "server_hello", "request", "response", "data"
    method: str = ""                # request: "GET", "HEAD"
    host: str = ""                  # request: the Host header; client_hello: the server name (SNI)
    path: str = ""
    status: int = 0
    reason: str = ""
    content_type: str = ""
    size: int = 0                   # response: the page's size; data: bytes in this piece
    tls: bool = False
    certificate: str = ""           # server_hello: who the certificate is issued to
    chunk: str = field(default="", compare=False, repr=False)

    @property
    def encrypted(self) -> bool:
        """True when a capture cannot read it."""
        return self.tls and self.kind not in ("client_hello", "server_hello")

    @property
    def wire_size(self) -> int:
        """Bytes in this message as a capture counts them (a response: its headers)."""
        if self.kind == "request":
            return len(f"{self.method} {self.path} HTTP/1.1\r\nHost: {self.host}\r\n\r\n")
        if self.kind == "response":
            return len(f"HTTP/1.1 {self.status} {self.reason}\r\nContent-Type: {self.content_type}"
                       f"\r\nContent-Length: {self.size}\r\nConnection: close\r\n\r\n")
        return self.size

    @property
    def protocol(self) -> str:
        return "TLS" if self.tls else "HTTP"

    @property
    def summary(self) -> str:
        if self.kind == "client_hello":
            return f"TLS Client Hello{f' (SNI={self.host})' if self.host else ''}"
        if self.kind == "server_hello":
            return f"TLS Server Hello, Certificate ({self.certificate})"
        if self.tls:
            return f"TLS Application Data, {self.wire_size} bytes"
        if self.kind == "request":
            return f"HTTP {self.method} {self.path} (Host: {self.host})"
        if self.kind == "response":
            return f"HTTP {self.status} {self.reason} ({self.content_type}, {self.size} bytes)"
        return f"HTTP page data, {self.size} bytes"


@dataclass(frozen=True)
class NTPMessage:
    """
    An NTP packet (UDP 123): a client request or a server reply.
    ``transmit`` is the sender's clock (UTC seconds since 1900) and
    ``stratum`` its stratum (16 = not synchronized).  ``ref_id`` is the
    reference the server is synchronized to (its own address for a master:
    ".LOCL." on IOS).
    """

    mode: str                       # "client" or "server"
    stratum: int
    transmit: float
    ref_id: str = ""

    @property
    def summary(self) -> str:
        return f"NTP {self.mode.capitalize()}, stratum {self.stratum}"


# Type alias for payloads carried inside an IPv4 packet.  DHCP, DNS and
# syslog messages each stand for a UDP datagram carrying them.
@dataclass(frozen=True)
class SNMPMessage:
    """
    An SNMP message (UDP 161 for requests, 162 for traps and informs;
    l3/snmp.py, l3/snmp_manager.py).  Not BER-encoded: the fields stand for
    the message's parts.

    ``varbinds`` are (OID, type, value) triples.  v1 and v2c carry the
    community in the clear, as the real protocols do.  v3 carries the user
    and the security level; ``auth`` is a per-message digest standing for
    the HMAC (never the key or a hash of it), and at authPriv the PDU is
    encrypted: ``varbinds`` is empty and the values travel in ``sealed``,
    which never appears in the trace or a saved packet (serialisation.py).
    No real cryptography is involved.

    ``pdu``: "get", "getnext", "set", "response", "trap" (v1 Trap-PDU),
    "trap2" (SNMPv2-Trap), "inform", "report".
    """

    version: str                    # "1", "2c", "3"
    pdu: str
    src_port: int
    dst_port: int
    request_id: int = 0
    community: str = ""
    user: str = ""                  # v3
    level: str = ""                 # v3: "noauth", "auth", "priv"
    engine_id: str = ""             # v3: the authoritative engine
    auth: str = ""                  # v3: digest of the auth key and this message
    priv: str = ""                  # v3: stands for the encryption with the priv key
    error_status: str = ""          # "" (noError), "noSuchName", "noAccess", ...
    error_index: int = 0
    varbinds: tuple = ()
    # v1 Trap-PDU
    enterprise: str = ""
    generic_trap: int = 0
    specific_trap: int = 0
    sealed: tuple = field(default=(), compare=False, repr=False)

    _NAMES = {"get": "GetRequest", "getnext": "GetNextRequest", "set": "SetRequest",
              "response": "Response", "trap": "Trap", "trap2": "SNMPv2-Trap",
              "inform": "InformRequest", "report": "Report"}

    @property
    def summary(self) -> str:
        name = self._NAMES.get(self.pdu, self.pdu)
        if self.version == "3":
            who = f"user {self.user}, {dict(noauth='noAuthNoPriv', auth='authNoPriv', priv='authPriv').get(self.level, self.level)}"
        else:
            who = f"community {self.community}"
        if self.version == "3" and self.level == "priv":
            body = "encrypted PDU"
        else:
            shown = [f"{oid}" + (f" = {value}" if value != "" and self.pdu not in ("get", "getnext") else "")
                     for oid, _type, value in self.varbinds[:3]]
            body = ", ".join(shown) + (" …" if len(self.varbinds) > 3 else "")
        error = f" {self.error_status}" if self.error_status else ""
        return (f"SNMPv{self.version} {name}{error} ({who}) {body}".rstrip()
                + f", port {self.src_port} → {self.dst_port}")


IPv4Payload = Union[ICMPMessage, DHCPMessage, DNSMessage, SyslogMessage, UDPProbe,
                    VoiceMessage, SipMessage, OSPFHello, HSRPMessage, VRRPMessage, GLBPMessage,
                    TCPSegment, NTPMessage, AAAMessage, TFTPMessage, SNMPMessage]


@dataclass(frozen=True)
class IPv4Packet:
    """
    An IPv4 packet header and payload.

    Only the fields relevant to the simulator's forwarding model are present.

    Attributes
    ----------
    src:
        Source IPv4 address.
    dst:
        Destination IPv4 address.
    protocol:
        IP protocol number: 1 = ICMP.
    ttl:
        Time-to-live hop count.  Decremented on each router hop (Stage C).
    payload:
        The encapsulated payload (ICMPMessage in this PoC).
    """

    src: IPv4Address
    dst: IPv4Address
    protocol: int           # 1 = ICMP
    ttl: int
    payload: IPv4Payload

    PROTOCOL_ICMP: int = 1
    PROTOCOL_TCP: int = 6
    PROTOCOL_UDP: int = 17
    PROTOCOL_OSPF: int = 89
    PROTOCOL_VRRP: int = 112

    @property
    def dhcp(self) -> Optional[DHCPMessage]:
        """The DHCP message this packet carries, if any."""
        return self.payload if isinstance(self.payload, DHCPMessage) else None

    @property
    def dns(self) -> Optional[DNSMessage]:
        """The DNS message this packet carries, if any."""
        return self.payload if isinstance(self.payload, DNSMessage) else None

    @property
    def syslog(self) -> Optional[SyslogMessage]:
        """The syslog message this packet carries, if any."""
        return self.payload if isinstance(self.payload, SyslogMessage) else None

    @property
    def udp_probe(self) -> Optional[UDPProbe]:
        """The traceroute probe this packet carries, if any."""
        return self.payload if isinstance(self.payload, UDPProbe) else None

    @property
    def voice(self) -> Optional[VoiceMessage]:
        """The telephony message (TFTP, Skinny, RTP) this packet carries, if any."""
        return self.payload if isinstance(self.payload, VoiceMessage) else None

    @property
    def sip(self) -> Optional[SipMessage]:
        """The SIP message (a SIP trunk between call servers) this packet carries, if any."""
        return self.payload if isinstance(self.payload, SipMessage) else None

    @property
    def ospf(self) -> Optional[OSPFHello]:
        """The OSPF hello this packet carries, if any."""
        return self.payload if isinstance(self.payload, OSPFHello) else None

    @property
    def fhrp(self):
        """The HSRP, VRRP or GLBP message this packet carries, if any."""
        return self.payload if isinstance(self.payload, FHRP_MESSAGES) else None

    @property
    def tcp(self) -> Optional[TCPSegment]:
        """The Telnet / SSH segment this packet carries, if any."""
        return self.payload if isinstance(self.payload, TCPSegment) else None

    @property
    def aaa(self) -> Optional[AAAMessage]:
        """The RADIUS message this packet carries (TACACS+ rides in ``tcp``), if any."""
        return self.payload if isinstance(self.payload, AAAMessage) else None

    @property
    def ntp(self) -> Optional[NTPMessage]:
        """The NTP message this packet carries, if any."""
        return self.payload if isinstance(self.payload, NTPMessage) else None

    @property
    def tftp(self) -> Optional[TFTPMessage]:
        """The TFTP packet this packet carries, if any."""
        return self.payload if isinstance(self.payload, TFTPMessage) else None

    @property
    def snmp(self) -> Optional[SNMPMessage]:
        """The SNMP message this packet carries, if any."""
        return self.payload if isinstance(self.payload, SNMPMessage) else None

    @property
    def icmp(self) -> Optional[ICMPMessage]:
        """The ICMP message this packet carries, if any."""
        return self.payload if isinstance(self.payload, ICMPMessage) else None


# ---------------------------------------------------------------------------
# IPv6 (l3/ipv6.py)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RAPrefix:
    """A prefix information option in a router advertisement."""

    network: IPv6Network
    valid: int = 2592000         # seconds (IOS default: 30 days)
    preferred: int = 604800      # seconds (IOS default: 7 days)
    autonomous: bool = True      # A flag: hosts may build an address from it (SLAAC)
    on_link: bool = True         # L flag


@dataclass(frozen=True)
class ICMPv6Message:
    """
    An ICMPv6 message: echo, neighbour discovery (RS, RA, NS, NA) or an
    error.  Only the fields the simulator's model uses are present.
    """

    type: int
    code: int = 0
    # Echo request / reply
    identifier: int = 0
    sequence: int = 0
    # NS / NA: the address asked about or advertised
    target: Optional[IPv6Address] = None
    # Source (NS, RS, RA) or target (NA) link-layer address option
    lladdr: Optional[MACAddress] = None
    # NA flags
    router: bool = False
    solicited: bool = False
    override: bool = False
    # RA: router lifetime (0: not a default router), M / O flags, prefixes
    router_lifetime: int = 0
    managed: bool = False
    other: bool = False
    prefixes: tuple[RAPrefix, ...] = ()
    # Errors: the packet that caused it
    original: Optional["IPv6Packet"] = None

    DEST_UNREACHABLE: ClassVar[int] = 1
    TIME_EXCEEDED: ClassVar[int] = 3
    ECHO_REQUEST: ClassVar[int] = 128
    ECHO_REPLY: ClassVar[int] = 129
    ROUTER_SOLICITATION: ClassVar[int] = 133
    ROUTER_ADVERTISEMENT: ClassVar[int] = 134
    NEIGHBOR_SOLICITATION: ClassVar[int] = 135
    NEIGHBOR_ADVERTISEMENT: ClassVar[int] = 136

    NAMES: ClassVar[dict] = {
        1: "Destination unreachable", 3: "Time exceeded",
        128: "Echo request", 129: "Echo reply",
        133: "Router solicitation", 134: "Router advertisement",
        135: "Neighbor solicitation", 136: "Neighbor advertisement",
    }

    @property
    def name(self) -> str:
        return self.NAMES.get(self.type, f"ICMPv6 type {self.type}")

    @property
    def is_error(self) -> bool:
        return self.type < 128


@dataclass(frozen=True)
class OSPFv3Hello:
    """
    An OSPFv3 Hello packet (IPv6 next header 89), sent every hello interval
    from the interface's link-local address to FF02::5.

    As in OSPFv2, neighbours only form when area, hello / dead intervals
    and the stub flag agree.  Unlike OSPFv2 there is no subnet mask, and
    DR and BDR are the router IDs of those routers (0.0.0.0 for none).
    ``iface_id`` is the sender's interface ID on this link.
    """

    router_id: IPv4Address
    area: int
    iface_id: int
    hello: int
    dead: int
    priority: int
    dr: IPv4Address
    bdr: IPv4Address
    neighbors: tuple = ()
    stub: bool = False              # E-bit clear: the area is a stub area
    nssa: bool = False              # N-bit set: the area is a not-so-stubby area

    @property
    def summary(self) -> str:
        area = str(IPv4Address(self.area)) if self.area > 255 else str(self.area)
        dr = f", DR {self.dr}" if int(self.dr) else ""
        bdr = f", BDR {self.bdr}" if int(self.bdr) else ""
        return f"Hello from {self.router_id}, area {area}{dr}{bdr}"


@dataclass(frozen=True)
class IPv6Packet:
    """An IPv6 packet header and payload: ICMPv6, a traceroute UDP probe, DNS, TCP (web) or an OSPFv3 hello."""

    src: IPv6Address
    dst: IPv6Address
    next_header: int        # 58 = ICMPv6, 17 = UDP, 89 = OSPF
    hop_limit: int
    payload: Optional[Union[ICMPv6Message, UDPProbe, OSPFv3Hello, HSRPMessage, VRRPMessage,
                            DNSMessage, TCPSegment]] = None

    NEXT_HEADER_ICMPV6: ClassVar[int] = 58
    NEXT_HEADER_TCP: ClassVar[int] = 6
    NEXT_HEADER_UDP: ClassVar[int] = 17
    NEXT_HEADER_OSPF: ClassVar[int] = 89
    NEXT_HEADER_VRRP: ClassVar[int] = 112

    @property
    def fhrp(self):
        """The HSRP or VRRP message this packet carries, if any."""
        return self.payload if isinstance(self.payload, FHRP_MESSAGES) else None

    @property
    def icmp(self) -> Optional[ICMPv6Message]:
        return self.payload if isinstance(self.payload, ICMPv6Message) else None

    @property
    def udp_probe(self) -> Optional[UDPProbe]:
        return self.payload if isinstance(self.payload, UDPProbe) else None

    @property
    def dns(self) -> Optional[DNSMessage]:
        return self.payload if isinstance(self.payload, DNSMessage) else None

    @property
    def tcp(self) -> Optional[TCPSegment]:
        return self.payload if isinstance(self.payload, TCPSegment) else None

    @property
    def ospfv3(self) -> Optional[OSPFv3Hello]:
        return self.payload if isinstance(self.payload, OSPFv3Hello) else None


# ---------------------------------------------------------------------------
# Ethernet frame
# ---------------------------------------------------------------------------

# Type alias for payloads carried inside an Ethernet frame.
EthernetPayload = Union[IPv4Packet, ARPMessage, IPv6Packet]


@dataclass(frozen=True)
class EthernetFrame:
    """
    An Ethernet II frame.

    Attributes
    ----------
    src_mac:
        Source MAC address.
    dst_mac:
        Destination MAC address (unicast, multicast, or broadcast).
    ethertype:
        EtherType field: 0x0800 = IPv4, 0x0806 = ARP, 0x0027 = BPDU sentinel.
    frame_id:
        A UUID string assigned at creation time.  Not part of the wire format;
        used to correlate events in the trace.
    payload:
        The encapsulated IP/ARP payload.  ``None`` for BPDU frames which
        carry their data in ``bpdu_payload``.
    bpdu_payload:
        BPDU carried by this frame.  Set only for STP BPDU frames; ``None``
        for all other frame types.
    vlan_tag:
        802.1Q VLAN ID carried in the frame's tag, or ``None`` for an
        untagged frame.  Switches set it when a frame leaves a trunk port on
        a non-native VLAN and read it when classifying a frame that arrives
        on a trunk.  End hosts and routers never send tagged frames.
    """

    # Required fields (no defaults) must come before optional fields.
    src_mac: MACAddress
    dst_mac: MACAddress
    ethertype: int          # 0x0800 = IPv4, 0x0806 = ARP, 0x0027 = BPDU, 0x2000 = CDP
    frame_id: str           # UUID assigned by caller
    payload: Optional[EthernetPayload] = None
    bpdu_payload: Optional["BPDU"] = None
    cdp_payload: Optional["CDPEntry"] = None
    vlan_tag: Optional[int] = None
    #: A SPAN copy sent out of a monitor destination port (l2/span.py).
    span_copy: bool = False

    ETHERTYPE_IPV4: int = 0x0800
    ETHERTYPE_ARP: int = 0x0806
    ETHERTYPE_IPV6: ClassVar[int] = 0x86DD
    #: LLC-based STP BPDU sentinel ethertype (not a real EtherType II value;
    #: used as a unique discriminator within the simulator).
    ETHERTYPE_BPDU: int = 0x0027
    #: CDP ethertype (Cisco proprietary SNAP value used as discriminator).
    ETHERTYPE_CDP: int = 0x2000

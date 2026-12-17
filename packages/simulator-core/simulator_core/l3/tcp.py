"""
TCP connections for Telnet and SSH (cli/remote.py, l3/remote.py), for
TACACS+ (port 49, l3/aaa.py: one request and its reply per connection),
for FTP (port 21 and a passive data connection, l3/file_transfer.py and
l3/file_server.py) and for web pages (ports 80 and 443, l3/web_client.py and
l3/web_server.py).  Web pages also travel over IPv6.

The simulator has no byte stream.  A connection is the IOS-visible part of
TCP, sent through the network as ``TCPSegment`` payloads so routing, ARP,
access lists, NAT and down links all apply to it:

- the handshake: SYN, SYN-ACK (or RST when nothing listens or the server
  refuses), ACK; for SSH one "SSH-2.0 key exchange" segment each way;
- one data segment (PSH) per command line, answered with an ACK: a session
  whose path broke is noticed at the next command;
- the close: FIN, answered with an ACK.

State is plain data kept on the device's protocol object
(``owner.__dict__["tcp"]``, like OSPF and FHRP), so a copy of the lab
(``copy.deepcopy``) copies it and a reload clears it.  Ephemeral ports come
from a per-device counter: the same lab gives the same ports every time.
No real cryptography is involved: "SSH" is the protocol's shape (port 22,
key exchange, version), not an encrypted channel.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from ipaddress import IPv4Address, IPv6Address
from typing import Optional, Union

from simulator_core.frames import ICMPMessage, IPv4Packet, IPv6Packet, TCPSegment

SSH_PORT = 22
TELNET_PORT = 23
FIRST_EPHEMERAL = 49152
KEX = "SSH-2.0 key exchange"
DATA = "data"

#: Results of a connect attempt.
CONNECTED = "connected"
REFUSED = "refused"             # RST: nothing listens, or the server said no
UNREACHABLE = "unreachable"     # ICMP unreachable / administratively prohibited
TIMED_OUT = "timed out"         # no answer at all
NO_ROUTE = "no route"           # the client cannot even send it


@dataclass
class Conn:
    """One end of a connection."""

    role: str                       # "client" or "server"
    app: str                        # "ssh", "telnet", "tacacs", "ftp", "http", ...
    local_ip: Union[IPv4Address, IPv6Address]
    local_port: int
    remote_ip: Union[IPv4Address, IPv6Address]
    remote_port: int
    state: str = "syn_sent"         # syn_sent, syn_rcvd, established, closed
    result: str = ""                # client: why it failed (REFUSED, UNREACHABLE)
    acked: bool = False             # the last data segment was acknowledged
    keyed: bool = False             # SSH: the key exchange finished; https: the TLS handshake
    # The client's initial sequence number: it pairs the two ends even
    # when NAT / PAT changed the addresses and ports in between.
    isn: int = 0
    # Server side: the vty line it occupies, who logged in, and when.
    vty: Optional[int] = None
    user: str = ""
    since: float = 0.0
    last_activity: float = 0.0
    # TACACS+: the reply to the last request (an AAAMessage), and whether
    # the server reset the connection instead.
    reply: object = None
    reset: bool = False
    # FTP: the replies received on a control connection, and the blocks of
    # a file received on a data connection (their text and size in bytes).
    # Web: the server's messages, and the pieces of the page.
    replies: list = field(default_factory=list)
    chunks: list = field(default_factory=list)
    received: int = 0

    @property
    def key(self) -> tuple:
        return (self.local_port, self.remote_ip, self.remote_port)


@dataclass
class TcpState:
    next_port: int = FIRST_EPHEMERAL
    conns: dict = field(default_factory=dict)       # Conn.key -> Conn
    # login block-for: lab times of recent failed logins, and the end of
    # the quiet period (cli/remote.py).
    failures: list = field(default_factory=list)
    quiet_until: float = 0.0
    total_failures: int = 0

    def allocate_port(self) -> int:
        port = self.next_port
        self.next_port = FIRST_EPHEMERAL if port >= 65535 else port + 1
        return port

    def servers(self) -> list[Conn]:
        """Connections into this device (vty sessions), by line."""
        return sorted((c for c in self.conns.values() if c.role == "server" and c.vty is not None),
                      key=lambda c: c.vty)

    def clear_runtime(self) -> None:
        """A reload: every connection is gone; the port counter carries on."""
        self.conns.clear()
        self.failures.clear()
        self.quiet_until = 0.0
        self.total_failures = 0


def state(owner) -> TcpState:
    st = owner.__dict__.get("tcp")
    if st is None:
        st = owner.__dict__["tcp"] = TcpState()
    return st


def owner_of(sim, device_id: str):
    """The protocol object (router, switch, host) of *device_id*, or None."""
    return (sim._routers.get(device_id) or sim._switches.get(device_id)
            or sim._hosts.get(device_id))


def own_addresses(owner) -> set[IPv4Address]:
    """The IPv4 addresses a device answers on."""
    if hasattr(owner, "_own_ips"):                  # router
        return set(owner._own_ips())
    if hasattr(owner, "own_ips") and getattr(owner, "routing_enabled", False):
        return set(owner.own_ips())                 # multilayer switch, ip routing
    if hasattr(owner, "_mgmt_svis"):                # switch: its SVIs / routed ports
        return {svi.ip_config.address for _vlan, svi in owner._mgmt_svis()}
    own = owner._own_ip() if hasattr(owner, "_own_ip") else None
    return {own} if own is not None else set()


def source_for(owner, dst: Union[IPv4Address, IPv6Address]):
    """The address *owner* sends to *dst* from, or why it cannot send."""
    if dst.version == 6:
        stack = getattr(owner, "ipv6", None)
        hop = stack.route(dst, _ipv6_hint(owner)) if stack is not None else None
        src = stack._source_for(stack._device.interfaces[hop[0]], dst) if hop is not None else None
        return src if src is not None else "no IPv6 route"
    if hasattr(owner, "_egress_for"):               # router: the egress interface
        egress = owner._egress_for(dst)
        return egress if isinstance(egress, str) else egress.ip_config.address
    if hasattr(owner, "_mgmt_next_hop"):            # switch: the management SVI
        path = owner._mgmt_next_hop(dst, owner._mgmt_svis())
        if isinstance(path, str):
            return path
        (_vlan, svi), _hop = path
        return svi.ip_config.address
    own = owner._own_ip()
    if own is None:
        return "no IP address configured"
    iface = owner._primary_interface()
    if dst not in iface.ip_config.network and not iface.default_gateway:
        return "no default gateway configured"
    return own


def _ipv6_hint(owner) -> Optional[str]:
    """The interface a PC or server reaches link-local addresses on (its only one)."""
    return owner._own_iface_name() if hasattr(owner, "_own_iface_name") else None


def send(owner, src: Optional[Union[IPv4Address, IPv6Address]], dst: Union[IPv4Address, IPv6Address],
         payload, protocol: int = IPv4Packet.PROTOCOL_TCP) -> Optional[str]:
    """Send a TCP (or UDP) payload *owner* originates; why it cannot, or None."""
    if src is None:
        src = source_for(owner, dst)
        if isinstance(src, str):
            return src
    if dst.version == 6:
        pkt6 = IPv6Packet(src=src, dst=dst, next_header=protocol, hop_limit=64, payload=payload)
        return None if owner.ipv6.send(pkt6, _ipv6_hint(owner)) else "no IPv6 route"
    pkt = IPv4Packet(src=src, dst=dst, protocol=protocol, ttl=255, payload=payload)
    if hasattr(owner, "_send_routed"):
        return owner._send_routed(pkt)
    if hasattr(owner, "_mgmt_send"):
        return owner._mgmt_send(pkt)
    return owner._send_packet(replace(pkt, ttl=64))


def _reply(owner, pkt: IPv4Packet, flags: str, data: str = "") -> None:
    seg = pkt.tcp
    send(owner, pkt.dst, pkt.src, TCPSegment(src_port=seg.dst_port, dst_port=seg.src_port,
                                             flags=flags, app=seg.app, data=data))


def _segment(conn: Conn, flags: str, data: str = "") -> TCPSegment:
    return TCPSegment(src_port=conn.local_port, dst_port=conn.remote_port, flags=flags,
                      app=conn.app, data=data)


# ---------------------------------------------------------------------------
# Client side
# ---------------------------------------------------------------------------

def open_connection(sim, owner, dst: Union[IPv4Address, IPv6Address], port: int, app: str,
                    source: Optional[IPv4Address] = None) -> Conn:
    """
    Connect *owner* to *dst*:*port* (runs the simulation).  The returned
    connection is ``established`` (and, for SSH, keyed) or ``closed`` with
    ``result`` saying why.
    """
    st = state(owner)
    src = source if source is not None else source_for(owner, dst)
    conn = Conn(role="client", app=app, local_ip=IPv4Address("0.0.0.0"), local_port=0,
                remote_ip=dst, remote_port=port, state="closed")
    if isinstance(src, str):
        conn.result = NO_ROUTE
        return conn
    conn.local_ip = src
    conn.local_port = st.allocate_port()
    conn.state = "syn_sent"
    conn.isn = sim.next_seq()
    st.conns[conn.key] = conn
    error = send(owner, src, dst, replace(_segment(conn, "SYN"), seq=conn.isn))
    if error is not None:
        conn.state, conn.result = "closed", NO_ROUTE
    else:
        sim.run()
    if conn.state == "syn_sent":
        conn.state, conn.result = "closed", TIMED_OUT
    if conn.state == "established" and app == "ssh" and not conn.keyed:
        conn.state, conn.result = "closed", TIMED_OUT
    if conn.state != "established":
        st.conns.pop(conn.key, None)
    else:
        conn.since = conn.last_activity = sim.lab_time
    return conn


def send_data(sim, owner, conn: Conn) -> bool:
    """One command line over an established connection: True if acknowledged."""
    st = state(owner)
    if st.conns.get(conn.key) is not conn or conn.state != "established":
        return False
    conn.acked = False
    if send(owner, conn.local_ip, conn.remote_ip, _segment(conn, "PSH", DATA)) is not None:
        return False
    sim.run()
    if conn.acked:
        conn.last_activity = sim.lab_time
    return conn.acked and conn.state == "established"


def request(sim, owner, conn: Conn, msg, carrier: str = "aaa") -> object:
    """
    TACACS+: send *msg* in a data segment and run the simulation.  The
    reply (an AAAMessage), "reset" when the server reset the connection,
    or None when nothing came back.  With ``carrier="ftp"`` *msg* is an FTP
    command, with "http" a web message; the replies collect in
    ``conn.replies``.
    """
    st = state(owner)
    if st.conns.get(conn.key) is not conn or conn.state != "established":
        return None
    conn.reply, conn.reset = None, False
    seg = replace(_segment(conn, "PSH"), **{carrier: msg})
    if send(owner, conn.local_ip, conn.remote_ip, seg) is not None:
        return None
    sim.run()
    if conn.reset:
        return "reset"
    return conn.reply


def push(owner, conn: Conn, msg, carrier: str = "ftp") -> None:
    """Send an FTP or web message (a reply or a block of data) on *conn*; no run."""
    send(owner, conn.local_ip, conn.remote_ip, replace(_segment(conn, "PSH"), **{carrier: msg}))


def finish(owner, conn: Conn) -> None:
    """Close *conn* from inside the simulation (a server end): FIN, no run."""
    st = state(owner)
    if st.conns.get(conn.key) is conn:
        del st.conns[conn.key]
    if conn.state == "established":
        send(owner, conn.local_ip, conn.remote_ip, _segment(conn, "FIN"))
    conn.state = "closed"


def close(sim, owner, conn: Conn, notify: bool = True) -> None:
    """Close our end; with *notify*, send FIN so the other end frees it too."""
    st = state(owner)
    if st.conns.get(conn.key) is conn:
        del st.conns[conn.key]
    if notify and conn.state == "established":
        send(owner, conn.local_ip, conn.remote_ip, _segment(conn, "FIN"))
        sim.run()
    conn.state = "closed"


def find_server(sim, conn: Conn):
    """(device id, server end) of a client connection, if a server still has it."""
    for device_id in sorted(sim.topology.devices):
        owner = owner_of(sim, device_id)
        if owner is None or "tcp" not in owner.__dict__:
            continue
        for other in owner.__dict__["tcp"].conns.values():
            if other.role == "server" and other.isn == conn.isn:
                return device_id, other
    return None, None


# ---------------------------------------------------------------------------
# Receiving
# ---------------------------------------------------------------------------

def receive(sim, owner, pkt: IPv4Packet) -> None:
    """A TCP segment for one of *owner*'s addresses."""
    seg = pkt.tcp
    st = state(owner)
    key = (seg.dst_port, pkt.src, seg.src_port)
    conn = st.conns.get(key)
    flags = seg.flags
    if flags == "SYN" and seg.app == "tacacs":
        # The Server appliance's TACACS+ service (l3/aaa_server.py).
        from simulator_core.l3 import aaa_server
        if seg.dst_port != aaa_server.TACACS_PORT or not aaa_server.tacacs_admits(owner):
            _reply(owner, pkt, "RST")
            return
        st.conns[key] = Conn(role="server", app="tacacs", local_ip=pkt.dst,
                             local_port=seg.dst_port, remote_ip=pkt.src,
                             remote_port=seg.src_port, state="syn_rcvd",
                             since=sim.lab_time, last_activity=sim.lab_time, isn=seg.seq)
        _reply(owner, pkt, "SYN-ACK")
        return
    if flags == "SYN" and seg.app in ("ftp", "ftp-data"):
        # The Server appliance's FTP service (l3/file_server.py).
        from simulator_core.l3 import file_server
        if not file_server.ftp_admits(sim, owner, pkt):
            _reply(owner, pkt, "RST")
            return
        st.conns[key] = Conn(role="server", app=seg.app, local_ip=pkt.dst,
                             local_port=seg.dst_port, remote_ip=pkt.src,
                             remote_port=seg.src_port, state="syn_rcvd",
                             since=sim.lab_time, last_activity=sim.lab_time, isn=seg.seq)
        _reply(owner, pkt, "SYN-ACK")
        return
    if flags == "SYN" and seg.app in ("http", "https"):
        # The Server appliance's web server (l3/web_server.py).
        from simulator_core.l3 import web_server
        served = web_server.protocol_on(owner, seg.dst_port)
        if served is None:
            _reply(owner, pkt, "RST")
            return
        st.conns[key] = Conn(role="server", app=served, local_ip=pkt.dst,
                             local_port=seg.dst_port, remote_ip=pkt.src,
                             remote_port=seg.src_port, state="syn_rcvd",
                             since=sim.lab_time, last_activity=sim.lab_time, isn=seg.seq)
        _reply(owner, pkt, "SYN-ACK")
        return
    if flags == "SYN":
        from simulator_core.l3 import remote
        line = remote.admit(sim, owner, pkt)
        if line is None:
            _reply(owner, pkt, "RST")
            return
        st.conns[key] = Conn(role="server", app=seg.app, local_ip=pkt.dst,
                             local_port=seg.dst_port, remote_ip=pkt.src,
                             remote_port=seg.src_port, state="syn_rcvd", vty=line,
                             since=sim.lab_time, last_activity=sim.lab_time, isn=seg.seq)
        _reply(owner, pkt, "SYN-ACK")
        return
    if conn is None:
        # Nothing here for it (the server reloaded): reset the other end.
        if flags not in ("RST", "ACK"):
            _reply(owner, pkt, "RST")
        return
    if flags == "SYN-ACK" and conn.state == "syn_sent":
        conn.state = "established"
        _reply(owner, pkt, "ACK")
        if conn.app == "ssh":
            _reply(owner, pkt, "PSH", KEX)
        return
    if flags == "ACK":
        if conn.state == "syn_rcvd":
            conn.state = "established"
            if conn.app in ("ftp", "ftp-data"):
                from simulator_core.l3 import file_server
                file_server.ftp_connected(sim, owner, conn)
        else:
            conn.acked = True
        return
    if flags == "PSH" and seg.ftp is not None:
        if conn.role == "server":
            from simulator_core.l3 import file_server
            conn.last_activity = sim.lab_time
            _reply(owner, pkt, "ACK")
            file_server.ftp_segment(sim, owner, conn, seg.ftp)
        else:
            if seg.ftp.command == "DATA":
                conn.chunks.append(seg.ftp.chunk)
                conn.received += seg.ftp.size
            else:
                conn.replies.append(seg.ftp)
            _reply(owner, pkt, "ACK")
        return
    if flags == "PSH" and seg.http is not None:
        _reply(owner, pkt, "ACK")
        if conn.role == "server":
            from simulator_core.l3 import web_server
            conn.last_activity = sim.lab_time
            web_server.segment(sim, owner, conn, seg.http)
        elif seg.http.kind == "data":
            conn.chunks.append(seg.http.chunk)
            conn.received += seg.http.size
        else:
            conn.replies.append(seg.http)
        return
    if flags == "PSH" and seg.aaa is not None:
        if conn.role == "server":
            from simulator_core.l3 import aaa_server
            conn.state = "established"
            answer = aaa_server.tacacs_answer(sim, owner, pkt)
            if answer == aaa_server.RESET:
                _reply(owner, pkt, "RST")
                del st.conns[key]
            elif answer is not None:
                send(owner, pkt.dst, pkt.src, TCPSegment(src_port=seg.dst_port, dst_port=seg.src_port,
                                                         flags="PSH", app=seg.app, aaa=answer))
        else:
            conn.reply = seg.aaa
            _reply(owner, pkt, "ACK")
        return
    if flags == "PSH":
        if conn.role == "server":
            conn.last_activity = sim.lab_time
            if seg.data == KEX:
                conn.state = "established"
                _reply(owner, pkt, "PSH", KEX)
            else:
                _reply(owner, pkt, "ACK")
        elif seg.data == KEX:
            conn.keyed = True
        else:
            _reply(owner, pkt, "ACK")       # data from the server (SCP)
        return
    if flags == "RST":
        if conn.state == "syn_sent":
            conn.result = REFUSED
        conn.reset = True
        conn.state = "closed"
        del st.conns[key]
        _ftp_closed(sim, owner, conn)
        return
    if flags == "FIN":
        _reply(owner, pkt, "ACK")
        conn.state = "closed"
        del st.conns[key]
        _ftp_closed(sim, owner, conn)


def _ftp_closed(sim, owner, conn: Conn) -> None:
    if conn.role == "server" and conn.app in ("ftp", "ftp-data"):
        from simulator_core.l3 import file_server
        file_server.ftp_closed(sim, owner, conn)


def on_icmp_error(owner, pkt: IPv4Packet) -> None:
    """ICMP unreachable about a SYN we sent: the connect fails at once."""
    icmp = pkt.icmp
    original = icmp.original if icmp is not None else None
    if (icmp is not None and icmp.type == ICMPMessage.DEST_UNREACHABLE and original is not None
            and original.tftp is not None):
        from simulator_core.l3 import file_transfer
        file_transfer.on_icmp_error(owner, original)    # a TFTP request nobody answers
        return
    if (icmp is None or icmp.type != ICMPMessage.DEST_UNREACHABLE or original is None
            or original.tcp is None or "tcp" not in owner.__dict__):
        return
    seg = original.tcp
    conn = owner.__dict__["tcp"].conns.get((seg.src_port, original.dst, seg.dst_port))
    if conn is not None and conn.state == "syn_sent":
        conn.state, conn.result = "closed", UNREACHABLE


def on_icmpv6_error(owner, original: IPv6Packet) -> None:
    """ICMPv6 unreachable about the SYN *original* we sent: the connect fails at once."""
    if "tcp" not in owner.__dict__:
        return
    seg = original.tcp
    conn = owner.__dict__["tcp"].conns.get((seg.src_port, original.dst, seg.dst_port))
    if conn is not None and conn.state == "syn_sent":
        conn.state, conn.result = "closed", UNREACHABLE


def expire(sim) -> bool:
    """
    Lab time passed: a vty session idle longer than its line's
    ``exec-timeout`` is closed by the server (IOS default 10 minutes).
    True when a FIN was sent (the caller runs the simulation).
    """
    sent = False
    for device_id in sorted(sim.topology.devices):
        owner = owner_of(sim, device_id)
        if owner is None or "tcp" not in owner.__dict__:
            continue
        device = sim.topology.devices[device_id]
        vtys = getattr(device.config, "vty_lines", [])
        st = owner.__dict__["tcp"]
        for conn in list(st.servers()):
            line = next((v for v in vtys if v.line_num == conn.vty), None)
            timeout = line.exec_timeout if line is not None else 0
            if timeout and sim.lab_time - conn.last_activity >= timeout:
                send(owner, conn.local_ip, conn.remote_ip, _segment(conn, "FIN"))
                del st.conns[conn.key]
                sent = True
    return sent

"""
simulator_core.l3.file_transfer
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
The TFTP and FTP clients of routers and switches (``copy ... tftp:``,
``copy ftp: ...``; the commands are in cli/file_transfer.py, the servers
in l3/file_server.py).

A transfer runs while the command runs, through the simulated network,
so routing, ARP, access lists and NAT apply to every packet; no lab time
passes.

- TFTP: the request goes from an ephemeral port to port 69; the first
  reply names the server's transfer ID, and the rest of the transfer runs
  between the two.  A packet from another port gets ERROR 5.  When a run
  of the simulation ends with the transfer unfinished, the last packet is
  sent once more; if that brings nothing, the transfer has timed out (and
  the server is told with an ERROR packet).
- FTP: a control connection to port 21 (USER, PASS, TYPE I, PASV), then a
  data connection to the port the 227 reply names, then RETR or STOR.
  Downloading, the server closes the data connection when the file has
  been sent; uploading, the client does, and the server answers 226 once
  it stored the file.

Nothing is kept unless the whole file arrived: the caller gets the text
(or an image's size) only from a finished transfer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.frames import FTPMessage, IPv4Packet, TFTPMessage
from simulator_core.l3 import file_server as F


@dataclass
class Outcome:
    """What a transfer did: ``error`` is IOS's reason ("Timed out", ...) or ""."""
    error: str = ""
    text: Optional[str] = None      # a configuration file that arrived
    size: int = 0                   # bytes moved
    source: Optional[IPv4Address] = None    # the address the transfer went from

    @property
    def ok(self) -> bool:
        return not self.error


@dataclass
class TftpClient:
    op: str                         # "RRQ" (get) or "WRQ" (put)
    server: IPv4Address
    src: IPv4Address
    port: int
    server_port: Optional[int] = None   # the server's transfer ID, from its first reply
    plan: list = field(default_factory=list)    # WRQ: the DATA packets
    index: int = -1                 # WRQ: the packet waiting for its ACK (-1: the request)
    chunks: list = field(default_factory=list)  # RRQ: what arrived
    size: int = 0
    expected: int = 1               # RRQ: the block expected next
    done: bool = False
    error: Optional[tuple] = None   # (code, text) of an ERROR, or ("icmp", "")
    last: Optional[TFTPMessage] = None


def runtime(owner) -> dict:
    """Transfers in progress: local port -> TftpClient."""
    rt = owner.__dict__.get("xfer")
    if rt is None:
        rt = owner.__dict__["xfer"] = {}
    return rt


def source_address(owner, name: str) -> Optional[IPv4Address]:
    """The address of interface *name* (``ip tftp | ftp source-interface``)."""
    if not name:
        return None
    iface = owner._device.interfaces.get(name)
    if iface is None or iface.ip_config is None:
        return None
    return iface.ip_config.address


def _send_ip(owner, pkt: IPv4Packet) -> None:
    if hasattr(owner, "_send_routed"):
        owner._send_routed(pkt)
    elif hasattr(owner, "_mgmt_send"):
        owner._mgmt_send(pkt)


# ---------------------------------------------------------------------------
# TFTP
# ---------------------------------------------------------------------------

def _send(owner, t: TftpClient, msg: TFTPMessage) -> Optional[str]:
    from simulator_core.l3 import tcp
    t.last = msg
    return tcp.send(owner, t.src, t.server, msg, protocol=IPv4Packet.PROTOCOL_UDP)


def receive(sim, owner, pkt: IPv4Packet) -> None:
    """A TFTP packet for this router or switch."""
    from simulator_core.l3 import tcp
    msg = pkt.tftp
    t = runtime(owner).get(msg.dst_port)
    if t is None:
        if msg.dst_port == F.TFTP_PORT:
            # No TFTP server on IOS here: nothing listens on port 69.
            from simulator_core.l3 import traceroute
            _send_ip(owner, traceroute.port_unreachable(pkt))
        elif msg.op != "ERROR":
            tcp.send(owner, pkt.dst, pkt.src,
                     TFTPMessage(op="ERROR", src_port=msg.dst_port, dst_port=msg.src_port,
                                 error_code=TFTPMessage.UNKNOWN_TID, text="Unknown transfer ID"),
                     protocol=IPv4Packet.PROTOCOL_UDP)
        return
    if t.done:
        return
    if t.server_port is None and pkt.src == t.server:
        t.server_port = msg.src_port                # the server's transfer ID
    if pkt.src != t.server or msg.src_port != t.server_port:
        if msg.op != "ERROR":
            tcp.send(owner, pkt.dst, pkt.src,
                     TFTPMessage(op="ERROR", src_port=msg.dst_port, dst_port=msg.src_port,
                                 error_code=TFTPMessage.UNKNOWN_TID, text="Unknown transfer ID"),
                     protocol=IPv4Packet.PROTOCOL_UDP)
        return
    if msg.op == "ERROR":
        t.error, t.done = (msg.error_code, msg.text), True
        return
    if t.op == "RRQ" and msg.op == "DATA":
        last = max(msg.block, msg.last_block)
        if msg.block == t.expected:
            t.chunks.append(msg.chunk)
            t.size += msg.size
            t.expected = last + 1
            if F.is_final(msg):
                t.done = True
        _send(owner, t, TFTPMessage(op="ACK", src_port=t.port, dst_port=t.server_port, block=last))
        return
    if t.op == "WRQ" and msg.op == "ACK":
        waiting = 0 if t.index < 0 else t.plan[t.index][1]
        if msg.block != waiting:
            return
        t.index += 1
        if t.index >= len(t.plan):
            t.done = True
            return
        first, last, size, chunk = t.plan[t.index]
        _send(owner, t, TFTPMessage(op="DATA", src_port=t.port, dst_port=t.server_port,
                                    block=first, last_block=last if last > first else 0,
                                    size=size, chunk=chunk))


def on_icmp_error(owner, original: IPv4Packet) -> None:
    """Destination unreachable about a TFTP packet we sent."""
    t = runtime(owner).get(original.tftp.src_port)
    if t is not None and not t.done:
        t.error, t.done = ("icmp", ""), True


_TFTP_ERRORS = {
    TFTPMessage.NOT_FOUND: "No such file or directory",
    TFTPMessage.ACCESS_VIOLATION: "Permission denied",
    TFTPMessage.DISK_FULL: "No space left on device",
    TFTPMessage.UNKNOWN_TID: "Undefined error",
}


def tftp(sim, owner, server: IPv4Address, filename: str, put: bool = False,
         text: Optional[str] = None, size: int = 0,
         source: Optional[IPv4Address] = None) -> Outcome:
    """
    Read *filename* from *server* (or write it: *put*, with the file's
    *text*, or an image's *size* when *text* is None).
    """
    from simulator_core.l3 import tcp
    src = source if source is not None else tcp.source_for(owner, server)
    if isinstance(src, str):
        return Outcome(error="Timed out")
    port = tcp.state(owner).allocate_port()
    t = TftpClient(op="WRQ" if put else "RRQ", server=server, src=src, port=port)
    if put:
        t.plan = F.tftp_plan(text, len(text.encode()) if text is not None else size)
    rt = runtime(owner)
    rt[port] = t
    try:
        error = _send(owner, t, TFTPMessage(op=t.op, src_port=port, dst_port=F.TFTP_PORT,
                                            filename=filename))
        if error is not None:
            return Outcome(error="Timed out", source=src)
        sim.run()
        if not t.done and t.last is not None:
            # One retransmission of the last packet, as a TFTP client does.
            _send(owner, t, t.last)
            sim.run()
        if not t.done:
            _abort(sim, owner, t, "Transfer timed out")
            return Outcome(error="Timed out", source=src)
        if t.error is not None:
            if t.error[0] == "icmp":
                _abort(sim, owner, t, "Socket error")
                return Outcome(error="Socket error", source=src)
            return Outcome(error=_TFTP_ERRORS.get(t.error[0], "Undefined error"), source=src)
        if put:
            moved = sum(p[2] for p in t.plan)
            return Outcome(size=moved, source=src)
        return Outcome(text=_text_of(t.chunks, t.size), size=t.size, source=src)
    finally:
        rt.pop(port, None)


def _abort(sim, owner, t: TftpClient, why: str) -> None:
    """Tell the server the transfer is over (when its transfer ID is known)."""
    if t.server_port is not None:
        _send(owner, t, TFTPMessage(op="ERROR", src_port=t.port, dst_port=t.server_port,
                                    error_code=0, text=why))
        sim.run()


def _text_of(chunks: list[str], size: int) -> Optional[str]:
    """The file's text, or None when it is an image (no text came with it)."""
    text = F.from_chunks(chunks)
    return text if text is not None and len(text.encode()) == size else None


# ---------------------------------------------------------------------------
# FTP
# ---------------------------------------------------------------------------

def ftp(sim, owner, server: IPv4Address, username: str, password: str, filename: str,
        put: bool = False, text: Optional[str] = None, size: int = 0,
        source: Optional[IPv4Address] = None) -> Outcome:
    """Like ``tftp``, over FTP (passive mode) with a login."""
    from simulator_core.l3 import tcp
    ctrl = tcp.open_connection(sim, owner, server, F.FTP_PORT, "ftp", source)
    if ctrl.state != "established":
        if ctrl.result == tcp.REFUSED:
            return Outcome(error="Connection refused")
        return Outcome(error="Timed out")
    src = ctrl.local_ip

    def command(cmd: str, argument: str = "", **extra) -> list:
        ctrl.replies.clear()
        tcp.request(sim, owner, ctrl, FTPMessage(command=cmd, argument=argument, **extra),
                    carrier="ftp")
        return list(ctrl.replies)

    def code_of(replies: list) -> int:
        return replies[-1].code if replies else 0

    def bye(error: str, data=None) -> Outcome:
        if data is not None and data.state == "established":
            tcp.close(sim, owner, data)
        if ctrl.state == "established":
            command("QUIT")
            tcp.close(sim, owner, ctrl)
        return Outcome(error=error, source=src)

    if not any(r.code == 220 for r in ctrl.replies):
        return bye("Timed out")
    if code_of(command("USER", username)) != 331:
        return bye("Permission denied")
    if code_of(command("PASS", proof=F.ftp_proof(password))) != 230:
        return bye("Permission denied")
    command("TYPE", "I")
    replies = command("PASV")
    if code_of(replies) != 227 or replies[-1].pasv_address is None:
        return bye("Timed out")
    data = tcp.open_connection(sim, owner, replies[-1].pasv_address, replies[-1].pasv_port,
                               "ftp-data", src)
    if data.state != "established":
        return bye("Timed out")
    if not put:
        replies = command("RETR", filename)
        codes = [r.code for r in replies]
        if 550 in codes:
            return bye("No such file or directory", data)
        opened = next((r for r in replies if r.code == 150), None)
        if opened is None or 226 not in codes or data.received != opened.size:
            return bye("Timed out", data)
        result = Outcome(text=_text_of(data.chunks, data.received), size=data.received, source=src)
        bye("")
        return result
    replies = command("STOR", filename)
    if code_of(replies) != 150:
        why = "No space left on device" if code_of(replies) == 452 else "Permission denied"
        return bye(why, data)
    moved = 0
    for piece_size, chunk in F.stream_plan(text, len(text.encode()) if text is not None else size):
        tcp.push(owner, data, FTPMessage(command="DATA", size=piece_size, chunk=chunk))
        moved += piece_size
    sim.run()
    ctrl.replies.clear()
    tcp.close(sim, owner, data)             # the end of the file: the server stores it
    if code_of(list(ctrl.replies)) != 226:
        why = "Permission denied" if code_of(list(ctrl.replies)) in (553, 426) else "Timed out"
        return bye(why)
    bye("")
    return Outcome(size=moved, source=src)

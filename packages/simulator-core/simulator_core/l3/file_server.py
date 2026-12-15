"""
simulator_core.l3.file_server
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
The Server appliance's file services (its Services panel's Files tab):
TFTP and FTP, answering the routers and switches that copy files to and
from it (l3/file_transfer.py, cli/file_transfer.py).

- TFTP (UDP 69): a read or write request arrives on port 69; the server
  answers from a port of its own (its transfer ID) and the transfer runs
  between the two transfer IDs.  A packet from any other port gets
  ERROR 5 (unknown transfer ID).  With TFTP turned off a request gets
  ERROR 2 (access violation).
- FTP (TCP 21, passive mode only): a login (USER / PASS against the
  server's accounts, or "anonymous" when allowed, read-only), then PASV
  reserves a data port (50000-50999) for that control connection and the
  client's address as the server sees it; RETR and STOR move the file over
  that data connection.  With FTP turned off a connection is reset.
- The file store: up to MAX_FILES files, configuration text up to
  MAX_TEXT bytes each, plus every platform's IOS image (read-only
  references: a name and a size).  A received file is stored only once
  it arrived in full: a broken transfer leaves the old file as it was.
- A log of transfers.

No real FTP or TFTP process, no host I/O.  Packets carry block numbers
and sizes; a file's text travels in each packet's ``chunk``, which the
trace never shows.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import Any, Optional

from simulator_core.frames import FTPMessage, IPv4Packet, TFTPMessage

TFTP_PORT = 69
FTP_PORT = 21
PASV_FIRST = 50000
PASV_LAST = 50999
BLOCK = 512
#: Most packets (or segments) a file is sent in: larger files are summarised.
MAX_PIECES = 16
#: Most files the store holds besides the platform images.
MAX_FILES = 100
#: Most text a configuration file may hold.
MAX_TEXT = 64 * 1024
#: Transfers a server keeps open at once; the oldest is forgotten (a client
#: that went away without an ERROR the server could receive).
MAX_SESSIONS = 16
#: How many log records the server keeps (oldest dropped first).
MAX_LOG_ENTRIES = 500

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_USER_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")


def valid_name(name: str) -> bool:
    return bool(_NAME_RE.match(name or ""))


def password_hash(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def ftp_proof(password: str) -> str:
    """What stands for an FTP password in PASS (no real cryptography)."""
    return _proof(password_hash(password))


def _proof(pw_hash: str) -> str:
    return hashlib.sha256(f"ftp|{pw_hash}".encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Splitting a file into packets (shared with l3/file_transfer.py)
# ---------------------------------------------------------------------------

def to_chunks(text: str) -> list[str]:
    """A text's bytes, 512 per block (latin-1 strings), with the closing short block."""
    data = text.encode()
    pieces = [data[i:i + BLOCK] for i in range(0, len(data), BLOCK)]
    if not pieces or len(pieces[-1]) == BLOCK:
        pieces.append(b"")          # RFC 1350: a short (empty) block ends the transfer
    return [p.decode("latin-1") for p in pieces]


def from_chunks(chunks: list[str]) -> Optional[str]:
    """Reassemble *chunks*; None when the bytes are not text."""
    try:
        return "".join(chunks).encode("latin-1").decode()
    except (UnicodeEncodeError, UnicodeDecodeError):
        return None


def tftp_plan(text: Optional[str], size: int) -> list[tuple[int, int, int, str]]:
    """
    The DATA packets for a file: (first block, last block, bytes, chunk).
    A configuration file is sent block by block; an image (*text* None) as
    at most MAX_PIECES summarised packets and its closing short block.
    """
    if text is not None:
        return [(n, n, len(c.encode("latin-1")), c) for n, c in enumerate(to_chunks(text), start=1)]
    full = size // BLOCK
    plan = []
    if full:
        per = -(-full // MAX_PIECES)
        first = 1
        while first <= full:
            last = min(full, first + per - 1)
            plan.append((first, last, (last - first + 1) * BLOCK, ""))
            first = last + 1
    plan.append((full + 1, full + 1, size % BLOCK, ""))
    return plan


def stream_plan(text: Optional[str], size: int) -> list[tuple[int, str]]:
    """The data segments for FTP / SCP: (bytes, chunk), at most MAX_PIECES."""
    if text is not None:
        data = text.encode()
        if not data:
            return []
        per = max(4096, -(-len(data) // MAX_PIECES))
        return [(len(data[i:i + per]), data[i:i + per].decode("latin-1"))
                for i in range(0, len(data), per)]
    if not size:
        return []
    per = -(-size // MAX_PIECES)
    return [(min(per, size - i), "") for i in range(0, size, per)]


def is_final(msg: TFTPMessage) -> bool:
    """The DATA packet that ends a transfer: a single block shorter than 512 bytes."""
    return msg.last_block <= msg.block and msg.size < BLOCK


def platform_images() -> dict[str, int]:
    """Every platform's IOS image: name -> size."""
    from simulator_core import platforms as P
    images = {}
    for plat in list(P._BY_NAME.values()) + list(P._ROUTERS.values()):
        if not plat.image.startswith("generic-"):
            images[plat.image] = plat.image_size
    return dict(sorted(images.items()))


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

@dataclass
class StoredFile:
    name: str
    kind: str                       # "config" or "image"
    text: str = ""
    size: int = 0
    source: str = ""                # who sent it ("" for a platform image)
    received: float = 0.0           # lab time
    readonly: bool = False

    @property
    def length(self) -> int:
        return len(self.text.encode()) if self.kind == "config" else self.size


@dataclass
class FTPAccount:
    username: str
    password_hash: str
    write: bool = True


@dataclass
class TransferRecord:
    seq: int
    received: float                 # lab time
    protocol: str                   # "tftp" or "ftp"
    client: str
    filename: str
    direction: str                  # "download" (from the server) or "upload"
    size: int
    result: str                     # "ok" or what went wrong
    username: str = ""


@dataclass
class TftpSession:
    op: str                         # "RRQ" or "WRQ"
    filename: str
    plan: list = field(default_factory=list)    # RRQ: the DATA packets to send
    index: int = 0                  # RRQ: the packet waiting for its ACK
    chunks: list = field(default_factory=list)  # WRQ: what arrived
    size: int = 0
    next_block: int = 1             # WRQ: the block expected next


@dataclass
class FtpSession:
    client: IPv4Address             # the client's address as the server sees it
    user: str = ""
    logged_in: bool = False
    write: bool = False
    pasv_port: int = 0
    data_key: Optional[tuple] = None
    op: str = ""                    # "STOR" while a file is arriving
    filename: str = ""
    chunks: list = field(default_factory=list)
    size: int = 0


class FileService:
    """TFTP and FTP on one Server appliance."""

    def __init__(self) -> None:
        self.tftp_enabled = False
        self.ftp_enabled = False
        self.anonymous = False          # FTP: "anonymous" may log in (read-only)
        self.accounts: dict[str, FTPAccount] = {}
        self.files: dict[str, StoredFile] = {
            name: StoredFile(name=name, kind="image", size=size, readonly=True)
            for name, size in platform_images().items()
        }
        self.log: list[TransferRecord] = []
        self._seq = 0
        # Transfers in progress (gone once a command finishes).
        self.tftp: dict[tuple, TftpSession] = {}    # (server port, client, client port)
        self.ftp: dict[tuple, FtpSession] = {}      # control connection key
        self.pasv: dict[int, tuple] = {}            # data port -> control connection key
        self.next_pasv = PASV_FIRST

    # -- the store -----------------------------------------------------------

    def user_files(self) -> list[StoredFile]:
        return [f for f in self.files.values() if not f.readonly]

    def can_store(self, name: str) -> Optional[str]:
        """Why *name* cannot be written, or None."""
        old = self.files.get(name)
        if old is not None and old.readonly:
            return "access violation"
        if old is None and len(self.user_files()) >= MAX_FILES:
            return "disk full"
        return None

    def store(self, name: str, chunks: list[str], size: int, source: str, now: float) -> Optional[str]:
        """Keep a file that arrived in full; why not, or None."""
        why = self.can_store(name)
        if why is not None:
            return why
        text = from_chunks(chunks)
        if text is not None and len(text.encode()) == size:
            if size > MAX_TEXT:
                return "disk full"
            self.files[name] = StoredFile(name=name, kind="config", text=text, size=size,
                                          source=source, received=now)
        else:
            self.files[name] = StoredFile(name=name, kind="image", size=size, source=source,
                                          received=now)
        return None

    def delete(self, name: str) -> bool:
        f = self.files.get(name)
        if f is None or f.readonly:
            return False
        del self.files[name]
        return True

    def record(self, now: float, protocol: str, client, filename: str, direction: str,
               size: int, result: str, username: str = "") -> None:
        self._seq += 1
        self.log.append(TransferRecord(seq=self._seq, received=now, protocol=protocol,
                                       client=str(client), filename=filename,
                                       direction=direction, size=size, result=result,
                                       username=username))
        if len(self.log) > MAX_LOG_ENTRIES:
            del self.log[: len(self.log) - MAX_LOG_ENTRIES]

    def clear_log(self) -> None:
        self.log.clear()

    def allocate_pasv(self) -> Optional[int]:
        for _ in range(PASV_LAST - PASV_FIRST + 1):
            port = self.next_pasv
            self.next_pasv = PASV_FIRST if port >= PASV_LAST else port + 1
            if port not in self.pasv:
                return port
        return None

    # -- configuration (Services panel) --------------------------------------

    def configure(self, data: dict[str, Any]) -> None:
        """
        Replace the settings with *data* (see ``to_dict``).  An account
        given without a password keeps the one it has.  Files are kept
        unless *data* lists them (a saved lab).  Raises ValueError, naming
        the field, when a value is invalid; nothing changes then.
        """
        accounts: dict[str, FTPAccount] = {}
        for n, item in enumerate(data.get("accounts") or [], start=1):
            if not isinstance(item, dict):
                raise ValueError(f"ftp account {n}: expected an object")
            name = str(item.get("username") or "").strip()
            if not _USER_RE.match(name) or name.lower() == "anonymous":
                raise ValueError(f"ftp account {n}: the username must be 1-64 letters, digits "
                                 "or . _ @ - (and not 'anonymous')")
            if name in accounts:
                raise ValueError(f"ftp account {name} is listed twice")
            password = item.get("password")
            if password:
                pw_hash = password_hash(str(password))
            elif item.get("password_hash"):
                pw_hash = str(item["password_hash"])
            elif name in self.accounts:
                pw_hash = self.accounts[name].password_hash
            else:
                raise ValueError(f"ftp account {name}: enter a password")
            accounts[name] = FTPAccount(username=name, password_hash=pw_hash,
                                        write=bool(item.get("write", True)))
        files = None
        if "files" in data:
            files = {}
            for n, item in enumerate(data.get("files") or [], start=1):
                if not isinstance(item, dict):
                    raise ValueError(f"file {n}: expected an object")
                name = str(item.get("name") or "")
                if not valid_name(name):
                    raise ValueError(f"file {name or n}: use 1-64 letters, digits, '.', '_' or '-'")
                kind = item.get("kind") or "config"
                if kind == "config":
                    text = str(item.get("text") or "")
                    if len(text.encode()) > MAX_TEXT:
                        raise ValueError(f"file {name}: larger than {MAX_TEXT} bytes")
                    files[name] = StoredFile(name=name, kind="config", text=text,
                                             size=len(text.encode()),
                                             source=str(item.get("source") or ""))
                else:
                    try:
                        size = int(item.get("size") or 0)
                    except (TypeError, ValueError):
                        size = -1
                    if not 0 <= size <= 2 ** 34:
                        raise ValueError(f"file {name}: not a size")
                    files[name] = StoredFile(name=name, kind="image", size=size,
                                             source=str(item.get("source") or ""))
            if len(files) > MAX_FILES:
                raise ValueError(f"at most {MAX_FILES} files")
        self.tftp_enabled = bool(data.get("tftp"))
        self.ftp_enabled = bool(data.get("ftp"))
        self.anonymous = bool(data.get("anonymous"))
        self.accounts = accounts
        if files is not None:
            images = {n: f for n, f in self.files.items() if f.readonly}
            self.files = {**images, **{n: f for n, f in files.items() if n not in images}}

    def to_dict(self) -> dict[str, Any]:
        """Settings, files and log for the Services panel: never a password."""
        return {
            "tftp": self.tftp_enabled,
            "ftp": self.ftp_enabled,
            "anonymous": self.anonymous,
            "accounts": [{"username": a.username, "write": a.write, "password_set": True}
                         for a in self.accounts.values()],
            "files": [{"name": f.name, "kind": f.kind, "size": f.length, "source": f.source,
                       "received": f.received, "readonly": f.readonly}
                      for f in sorted(self.files.values(), key=lambda f: (f.readonly, f.name))],
            "log": [{"seq": r.seq, "received": r.received, "protocol": r.protocol,
                     "client": r.client, "filename": r.filename, "direction": r.direction,
                     "size": r.size, "result": r.result, "username": r.username}
                    for r in self.log],
        }

    def file_text(self, name: str) -> Optional[str]:
        f = self.files.get(name)
        return f.text if f is not None and f.kind == "config" else None

    def saved(self) -> dict[str, Any]:
        """What a saved lab keeps (password hashes, and the files received)."""
        return {
            "tftp": self.tftp_enabled,
            "ftp": self.ftp_enabled,
            "anonymous": self.anonymous,
            "accounts": [{"username": a.username, "write": a.write,
                          "password_hash": a.password_hash} for a in self.accounts.values()],
            "files": [{"name": f.name, "kind": f.kind, "size": f.length, "source": f.source,
                       **({"text": f.text} if f.kind == "config" else {})}
                      for f in self.user_files()],
        }

    def is_default(self) -> bool:
        return not (self.tftp_enabled or self.ftp_enabled or self.anonymous
                    or self.accounts or self.user_files())


def peek(host) -> Optional[FileService]:
    return getattr(getattr(host, "services", None), "files", None)


# ---------------------------------------------------------------------------
# TFTP
# ---------------------------------------------------------------------------

def _send_tftp(host, pkt: IPv4Packet, msg: TFTPMessage) -> None:
    from simulator_core.l3 import tcp
    tcp.send(host, pkt.dst, pkt.src, msg, protocol=IPv4Packet.PROTOCOL_UDP)


def _error(host, pkt: IPv4Packet, src_port: int, code: int, text: str) -> None:
    _send_tftp(host, pkt, TFTPMessage(op="ERROR", src_port=src_port, dst_port=pkt.tftp.src_port,
                                      error_code=code, text=text))


def receive_tftp(sim, host, pkt: IPv4Packet) -> None:
    """A TFTP packet for the host *host* (the Server appliance, or a PC)."""
    from simulator_core.l3 import tcp
    msg = pkt.tftp
    svc = peek(host)
    if svc is None:
        if msg.dst_port == TFTP_PORT:
            # Nothing listens on port 69 here.
            from simulator_core.l3 import traceroute
            host._send_packet(traceroute.port_unreachable(pkt))
        return
    now = sim.lab_time
    if msg.dst_port == TFTP_PORT and msg.op in ("RRQ", "WRQ"):
        port = tcp.state(host).allocate_port()      # the server's transfer ID
        upload = msg.op == "WRQ"
        direction = "upload" if upload else "download"
        if not svc.tftp_enabled:
            _error(host, pkt, port, TFTPMessage.ACCESS_VIOLATION, "Access violation")
            svc.record(now, "tftp", pkt.src, msg.filename, direction, 0, "TFTP is off")
            return
        name = msg.filename.lstrip("/")
        if not valid_name(name):
            _error(host, pkt, port, TFTPMessage.ACCESS_VIOLATION, "Access violation")
            svc.record(now, "tftp", pkt.src, msg.filename, direction, 0, "bad file name")
            return
        key = (port, pkt.src, msg.src_port)
        if upload:
            why = svc.can_store(name)
            if why is not None:
                code = (TFTPMessage.DISK_FULL if why == "disk full"
                        else TFTPMessage.ACCESS_VIOLATION)
                _error(host, pkt, port, code, "Disk full" if why == "disk full" else "Access violation")
                svc.record(now, "tftp", pkt.src, name, direction, 0, why)
                return
            _open(svc, key, TftpSession(op="WRQ", filename=name))
            _send_tftp(host, pkt, TFTPMessage(op="ACK", src_port=port, dst_port=msg.src_port, block=0))
            return
        stored = svc.files.get(name)
        if stored is None:
            _error(host, pkt, port, TFTPMessage.NOT_FOUND, "File not found")
            svc.record(now, "tftp", pkt.src, name, direction, 0, "file not found")
            return
        plan = tftp_plan(stored.text if stored.kind == "config" else None, stored.length)
        _open(svc, key, TftpSession(op="RRQ", filename=name, plan=plan, size=stored.length))
        _send_data(host, pkt, port, msg.src_port, plan[0])
        return
    key = (msg.dst_port, pkt.src, msg.src_port)
    session = svc.tftp.get(key)
    if session is None:
        if msg.op != "ERROR":
            _error(host, pkt, msg.dst_port, TFTPMessage.UNKNOWN_TID, "Unknown transfer ID")
        return
    if msg.op == "ERROR":
        del svc.tftp[key]
        svc.record(now, "tftp", pkt.src, session.filename,
                   "upload" if session.op == "WRQ" else "download", 0, "aborted by the client")
        return
    if session.op == "RRQ" and msg.op == "ACK":
        first, last, _size, _chunk = session.plan[session.index]
        if msg.block != last:
            return                  # a duplicate ACK: ignore it
        session.index += 1
        if session.index >= len(session.plan):
            del svc.tftp[key]
            svc.record(now, "tftp", pkt.src, session.filename, "download", session.size, "ok")
            return
        _send_data(host, pkt, msg.dst_port, msg.src_port, session.plan[session.index])
        return
    if session.op == "WRQ" and msg.op == "DATA":
        if msg.block != session.next_block:
            # A retransmission of what already arrived: acknowledge it again.
            _send_tftp(host, pkt, TFTPMessage(op="ACK", src_port=msg.dst_port,
                                              dst_port=msg.src_port,
                                              block=max(msg.block, msg.last_block)))
            return
        session.chunks.append(msg.chunk)
        session.size += msg.size
        last = max(msg.block, msg.last_block)
        session.next_block = last + 1
        if is_final(msg):
            del svc.tftp[key]
            why = svc.store(session.filename, session.chunks, session.size, str(pkt.src), now)
            if why is not None:
                _error(host, pkt, msg.dst_port, TFTPMessage.DISK_FULL, "Disk full")
                svc.record(now, "tftp", pkt.src, session.filename, "upload", session.size, why)
                return
            svc.record(now, "tftp", pkt.src, session.filename, "upload", session.size, "ok")
        _send_tftp(host, pkt, TFTPMessage(op="ACK", src_port=msg.dst_port, dst_port=msg.src_port,
                                          block=last))


def _open(svc: FileService, key: tuple, session: TftpSession) -> None:
    while len(svc.tftp) >= MAX_SESSIONS:
        del svc.tftp[next(iter(svc.tftp))]
    svc.tftp[key] = session


def _send_data(host, pkt: IPv4Packet, port: int, client_port: int, piece) -> None:
    first, last, size, chunk = piece
    _send_tftp(host, pkt, TFTPMessage(op="DATA", src_port=port, dst_port=client_port, block=first,
                                      last_block=last if last > first else 0, size=size,
                                      chunk=chunk))


# ---------------------------------------------------------------------------
# FTP (the TCP connections are in l3/tcp.py)
# ---------------------------------------------------------------------------

def ftp_admits(sim, host, pkt: IPv4Packet) -> bool:
    """Accept a SYN: to port 21 when FTP is on, or to a reserved data port."""
    svc = peek(host)
    seg = pkt.tcp
    if svc is None or not svc.ftp_enabled:
        return False
    if seg.app == "ftp":
        return seg.dst_port == FTP_PORT
    ctrl = svc.pasv.get(seg.dst_port)
    session = svc.ftp.get(ctrl) if ctrl is not None else None
    return session is not None and session.client == pkt.src and session.data_key is None


def _ctrl_conn(host, key):
    from simulator_core.l3 import tcp
    return tcp.state(host).conns.get(key)


def ftp_connected(sim, host, conn) -> None:
    """A connection to the FTP service is established."""
    from simulator_core.l3 import tcp
    svc = peek(host)
    if svc is None:
        return
    if conn.app == "ftp":
        svc.ftp[conn.key] = FtpSession(client=conn.remote_ip)
        tcp.push(host, conn, FTPMessage(code=220, text="NetLab Academy FTP server ready"))
        return
    ctrl = svc.pasv.get(conn.local_port)
    session = svc.ftp.get(ctrl) if ctrl is not None else None
    if session is not None:
        session.data_key = conn.key


def _release(svc: FileService, session: FtpSession) -> None:
    if session.pasv_port:
        svc.pasv.pop(session.pasv_port, None)
    session.pasv_port = 0
    session.data_key = None
    session.op, session.filename, session.chunks, session.size = "", "", [], 0


def ftp_segment(sim, host, conn, msg: FTPMessage) -> None:
    """An FTP command on a control connection, or a block on a data connection."""
    from simulator_core.l3 import tcp
    svc = peek(host)
    if svc is None:
        return
    if conn.app == "ftp-data":
        ctrl = svc.pasv.get(conn.local_port)
        session = svc.ftp.get(ctrl) if ctrl is not None else None
        if session is not None and session.op == "STOR" and msg.command == "DATA":
            session.chunks.append(msg.chunk)
            session.size += msg.size
        return
    session = svc.ftp.get(conn.key)
    if session is None:
        return
    now = sim.lab_time

    def reply(code: int, text: str, **extra) -> None:
        tcp.push(host, conn, FTPMessage(code=code, text=text, **extra))

    cmd, arg = msg.command, msg.argument
    if cmd == "USER":
        session.user, session.logged_in = arg, False
        reply(331, f"Password required for {arg}")
        return
    if cmd == "PASS":
        account = svc.accounts.get(session.user)
        if session.user.lower() == "anonymous" and svc.anonymous:
            session.logged_in, session.write = True, False
            reply(230, "Anonymous access granted, restrictions apply")
        elif account is not None and msg.proof == _proof(account.password_hash):
            session.logged_in, session.write = True, account.write
            reply(230, f"User {session.user} logged in")
        else:
            svc.record(now, "ftp", conn.remote_ip, "", "login", 0, "login incorrect", session.user)
            reply(530, "Login incorrect")
        return
    if cmd == "QUIT":
        reply(221, "Goodbye")
        return
    if not session.logged_in:
        reply(530, "Please login with USER and PASS")
        return
    if cmd == "TYPE":
        reply(200, f"Type set to {arg or 'I'}")
        return
    if cmd == "PASV":
        _release(svc, session)
        port = svc.allocate_pasv()
        if port is None:
            reply(425, "No data port available")
            return
        svc.pasv[port] = conn.key
        session.pasv_port = port
        reply(227, "Entering Passive Mode", pasv_address=conn.local_ip, pasv_port=port)
        return
    if cmd not in ("RETR", "STOR"):
        reply(502, "Command not implemented")
        return
    name = arg.lstrip("/")
    direction = "download" if cmd == "RETR" else "upload"
    data = _ctrl_conn(host, session.data_key) if session.data_key is not None else None
    if data is None or data.state != "established":
        reply(425, "Can't open data connection")
        svc.record(now, "ftp", conn.remote_ip, name, direction, 0, "no data connection", session.user)
        _release(svc, session)
        return
    if not valid_name(name):
        reply(553, "File name not allowed")
        tcp.finish(host, data)
        _release(svc, session)
        return
    if cmd == "RETR":
        stored = svc.files.get(name)
        if stored is None:
            reply(550, f"{name}: No such file or directory")
            svc.record(now, "ftp", conn.remote_ip, name, direction, 0, "file not found", session.user)
            tcp.finish(host, data)
            _release(svc, session)
            return
        reply(150, f"Opening BINARY mode data connection for {name} ({stored.length} bytes)",
              size=stored.length)
        for size, chunk in stream_plan(stored.text if stored.kind == "config" else None,
                                       stored.length):
            tcp.push(host, data, FTPMessage(command="DATA", size=size, chunk=chunk))
        tcp.finish(host, data)
        _release(svc, session)
        reply(226, "Transfer complete")
        svc.record(now, "ftp", conn.remote_ip, name, direction, stored.length, "ok", session.user)
        return
    # STOR
    why = "permission denied" if not session.write else svc.can_store(name)
    if why is not None:
        reply(553 if why != "disk full" else 452, "Permission denied" if why != "disk full"
              else "Insufficient storage space")
        svc.record(now, "ftp", conn.remote_ip, name, direction, 0, why, session.user)
        tcp.finish(host, data)
        _release(svc, session)
        return
    session.op, session.filename, session.chunks, session.size = "STOR", name, [], 0
    reply(150, f"Opening BINARY mode data connection for {name}")


def ftp_closed(sim, host, conn) -> None:
    """A connection to the FTP service ended (FIN, or RST when ``conn.reset``)."""
    from simulator_core.l3 import tcp
    svc = peek(host)
    if svc is None:
        return
    now = sim.lab_time
    if conn.app == "ftp":
        session = svc.ftp.pop(conn.key, None)
        if session is not None:
            data = _ctrl_conn(host, session.data_key) if session.data_key is not None else None
            if data is not None:
                tcp.finish(host, data)
            _release(svc, session)
        return
    ctrl = svc.pasv.get(conn.local_port)
    session = svc.ftp.get(ctrl) if ctrl is not None else None
    if session is None or session.data_key != conn.key:
        return
    control = _ctrl_conn(host, ctrl)
    if session.op == "STOR":
        name, size = session.filename, session.size
        if conn.reset:
            why = "connection reset"
        else:
            why = svc.store(name, session.chunks, size, str(conn.remote_ip), now)
        svc.record(now, "ftp", conn.remote_ip, name, "upload", size, why or "ok", session.user)
        if control is not None:
            if why is None:
                tcp.push(host, control, FTPMessage(code=226, text="Transfer complete"))
            else:
                tcp.push(host, control, FTPMessage(code=426, text="Connection closed; transfer aborted"))
    _release(svc, session)

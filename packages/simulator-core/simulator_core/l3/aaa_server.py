"""
simulator_core.l3.aaa_server
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
The Server appliance's TACACS+ and RADIUS services (its Services panel's
AAA tab), answering the routers and switches that use it (l3/aaa.py).

- Clients (NAS): the routers and switches allowed to ask, each with its
  shared key, as on Cisco ISE.  A request from an address that is not a
  client is dropped (RADIUS: the NAS times out) or reset (TACACS+).  A
  request with the wrong key cannot be read: RADIUS drops it, TACACS+
  answers ERROR.  Either way the NAS tries its next method.
- Users: name, password (kept as a hash) and privilege level, returned
  as ``priv-lvl`` (TACACS+ authorization, RADIUS ``shell:priv-lvl``).
- A log of what it answered: authentications, authorizations and
  accounting records (exec start / stop, commands).

TACACS+ runs over TCP port 49 (the connection in l3/tcp.py), RADIUS over
UDP 1812 (authentication) and 1813 (accounting).  No real cryptography:
see ``frames.AAAMessage``.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from ipaddress import IPv4Address
from typing import Any, Optional, Union

from simulator_core.frames import AAAMessage

TACACS_PORT = 49
RADIUS_AUTH_PORT = 1812
RADIUS_ACCT_PORT = 1813

#: How many log records the server keeps (oldest dropped first).
MAX_LOG_ENTRIES = 500
_USER_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")

#: TACACS+ asks the client to reset the connection (unknown client).
RESET = "reset"


def key_tag(key: str) -> str:
    """A fingerprint of a shared key: equal keys give equal tags."""
    return hashlib.sha256(f"aaa-key|{key}".encode()).hexdigest()[:12]


def password_hash(password: str) -> str:
    """The hash users' passwords are kept as (as device_config.UserAccount)."""
    return hashlib.sha256(password.encode()).hexdigest()


def proof(key: str, pw_hash: str) -> str:
    """What stands for the encrypted password in a request."""
    return hashlib.sha256(f"{key}|{pw_hash}".encode()).hexdigest()[:16]


@dataclass
class AAAUser:
    username: str
    password_hash: str
    privilege: int = 1


@dataclass
class AAALogRecord:
    seq: int
    received: float                 # lab time
    protocol: str                   # "tacacs" or "radius"
    client: str
    username: str
    kind: str                       # "authen", "author", "acct"
    result: str                     # "pass", "fail", "error", "dropped", "record"
    detail: str = ""


class AAAService:
    """TACACS+ and RADIUS on one Server appliance."""

    def __init__(self) -> None:
        self.tacacs_enabled = False
        self.radius_enabled = False
        self.clients: dict[str, str] = {}           # NAS address -> shared key
        self.users: dict[str, AAAUser] = {}
        self.log: list[AAALogRecord] = []
        self._seq = 0

    # -- answering --------------------------------------------------------

    def enabled(self, protocol: str) -> bool:
        return self.tacacs_enabled if protocol == "tacacs" else self.radius_enabled

    def _record(self, now: float, msg: AAAMessage, client: IPv4Address, result: str,
                detail: str = "") -> None:
        self._seq += 1
        self.log.append(AAALogRecord(seq=self._seq, received=now, protocol=msg.protocol,
                                     client=str(client), username=msg.username, kind=msg.kind,
                                     result=result, detail=detail))
        if len(self.log) > MAX_LOG_ENTRIES:
            del self.log[: len(self.log) - MAX_LOG_ENTRIES]

    def handle(self, msg: AAAMessage, client: IPv4Address,
               now: float) -> Union[AAAMessage, str, None]:
        """
        The reply to a request from *client*: an AAAMessage, None (dropped:
        the NAS times out) or RESET (TACACS+: the connection is reset).
        """
        tacacs = msg.protocol == "tacacs"
        key = self.clients.get(str(client))
        if key is None:
            self._record(now, msg, client, "dropped", "unknown client")
            return RESET if tacacs else None
        if msg.key_tag != key_tag(key):
            self._record(now, msg, client, "error" if tacacs else "dropped", "shared key mismatch")
            if not tacacs:
                return None
            code = {"authen": "REPLY ERROR", "author": "RESPONSE ERROR", "acct": "REPLY ERROR"}[msg.kind]
            return self._reply(msg, code)
        user = self.users.get(msg.username)
        if msg.kind == "acct":
            self._record(now, msg, client, "record", msg.text)
            return self._reply(msg, "Accounting-Response" if not tacacs else "REPLY SUCCESS")
        if msg.kind == "author":
            if user is None:
                self._record(now, msg, client, "fail", "unknown user")
                return self._reply(msg, "RESPONSE FAIL")
            self._record(now, msg, client, "pass", f"priv-lvl={user.privilege}")
            return self._reply(msg, "RESPONSE PASS_ADD", privilege=user.privilege)
        ok = user is not None and proof(key, user.password_hash) == msg.proof
        if not ok:
            self._record(now, msg, client, "fail", "unknown user" if user is None else "wrong password")
            return self._reply(msg, "REPLY FAIL" if tacacs else "Access-Reject")
        self._record(now, msg, client, "pass")
        if tacacs:
            return self._reply(msg, "REPLY PASS")
        return self._reply(msg, "Access-Accept", privilege=user.privilege)

    @staticmethod
    def _reply(msg: AAAMessage, code: str, privilege: int = 0) -> AAAMessage:
        return replace(msg, code=code, privilege=privilege, text="", key_tag="", proof="",
                       src_port=msg.dst_port, dst_port=msg.src_port)

    def clear_log(self) -> None:
        self.log.clear()

    # -- configuration (Services panel) -----------------------------------

    def configure(self, data: dict[str, Any]) -> None:
        """
        Replace the configuration with *data* (see ``to_dict``).  A user
        given without a password keeps the one it has.  Raises ValueError,
        naming the field, when a value is invalid; nothing changes then.
        """
        clients: dict[str, str] = {}
        for n, item in enumerate(data.get("clients") or [], start=1):
            if not isinstance(item, dict):
                raise ValueError(f"aaa client {n}: expected an object")
            try:
                address = str(IPv4Address(str(item.get("address") or "").strip()))
            except ValueError:
                raise ValueError(f"aaa client {n}: enter the router's or switch's IPv4 address") from None
            key = str(item.get("key") or "")
            if not key or len(key) > 64 or any(c.isspace() for c in key):
                raise ValueError(f"aaa client {address}: the shared key must be 1-64 characters, no spaces")
            if address in clients:
                raise ValueError(f"aaa client {address} is listed twice")
            clients[address] = key
        users: dict[str, AAAUser] = {}
        for n, item in enumerate(data.get("users") or [], start=1):
            if not isinstance(item, dict):
                raise ValueError(f"aaa user {n}: expected an object")
            name = str(item.get("username") or "").strip()
            if not _USER_RE.match(name):
                raise ValueError(f"aaa user {n}: the username must be 1-64 letters, digits or . _ @ -")
            if name in users:
                raise ValueError(f"aaa user {name} is listed twice")
            try:
                privilege = int(item.get("privilege", 1))
            except (TypeError, ValueError):
                privilege = -1
            if not 0 <= privilege <= 15:
                raise ValueError(f"aaa user {name}: the privilege level must be 0-15")
            password = item.get("password")
            if password:
                pw_hash = password_hash(str(password))
            elif item.get("password_hash"):
                pw_hash = str(item["password_hash"])
            elif name in self.users:
                pw_hash = self.users[name].password_hash
            else:
                raise ValueError(f"aaa user {name}: enter a password")
            users[name] = AAAUser(username=name, password_hash=pw_hash, privilege=privilege)
        self.tacacs_enabled = bool(data.get("tacacs"))
        self.radius_enabled = bool(data.get("radius"))
        self.clients = clients
        self.users = users

    def to_dict(self) -> dict[str, Any]:
        """Configuration and log for the Services panel: never a password."""
        return {
            "tacacs": self.tacacs_enabled,
            "radius": self.radius_enabled,
            "clients": [{"address": a, "key": k} for a, k in self.clients.items()],
            "users": [{"username": u.username, "privilege": u.privilege, "password_set": True}
                      for u in self.users.values()],
            "log": [{"seq": r.seq, "received": r.received, "protocol": r.protocol,
                     "client": r.client, "username": r.username, "kind": r.kind,
                     "result": r.result, "detail": r.detail} for r in self.log],
        }

    def saved(self) -> dict[str, Any]:
        """What a saved lab keeps (password hashes, like a startup-config's secrets)."""
        return {
            "tacacs": self.tacacs_enabled,
            "radius": self.radius_enabled,
            "clients": [{"address": a, "key": k} for a, k in self.clients.items()],
            "users": [{"username": u.username, "privilege": u.privilege,
                       "password_hash": u.password_hash} for u in self.users.values()],
        }


def receive(sim, host, pkt) -> None:
    """A RADIUS request for the Server appliance *host* (UDP 1812 / 1813)."""
    from simulator_core.frames import IPv4Packet
    from simulator_core.l3 import tcp
    service = getattr(getattr(host, "services", None), "aaa", None)
    msg = pkt.aaa
    if service is None or not service.radius_enabled or msg is None:
        return
    if msg.code not in ("Access-Request", "Accounting-Request"):
        return
    reply = service.handle(msg, pkt.src, sim.lab_time)
    if isinstance(reply, AAAMessage):
        tcp.send(host, pkt.dst, pkt.src, reply, protocol=IPv4Packet.PROTOCOL_UDP)


def tacacs_admits(host) -> bool:
    service = getattr(getattr(host, "services", None), "aaa", None)
    return service is not None and service.tacacs_enabled


def tacacs_answer(sim, host, pkt) -> Union[AAAMessage, str, None]:
    """The reply to a TACACS+ request in a data segment."""
    service = getattr(getattr(host, "services", None), "aaa", None)
    if service is None or not service.tacacs_enabled:
        return RESET
    return service.handle(pkt.tcp.aaa, pkt.src, sim.lab_time)


def peek(host) -> Optional[AAAService]:
    return getattr(getattr(host, "services", None), "aaa", None)

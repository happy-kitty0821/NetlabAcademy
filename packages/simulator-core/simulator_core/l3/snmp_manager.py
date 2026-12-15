"""
The SNMP manager on the Server appliance (``ServerServices.snmp``): it
polls agents (Get, GetNext walks, Set) for the Services panel's SNMP tab
and the ``snmp`` check, and receives traps and informs on UDP 162.

v3 passwords given for a poll are hashed in memory for that one request
and never kept, logged or returned; the v3 users the trap receiver accepts
keep only key hashes (l3/snmp.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import Any, Optional

from simulator_core.frames import IPv4Packet, SNMPMessage
from simulator_core.l3 import snmp as S

MAX_LOG = 300
MAX_USERS = 20
_NAME_RE = re.compile(r"[A-Za-z0-9_.@-]{1,32}")
AUTH_PROTOCOLS = ("md5", "sha")
PRIV_PROTOCOLS = ("des", "3des", "aes128", "aes192", "aes256")


@dataclass
class ReceiverUser:
    auth: str = ""
    auth_hash: str = ""
    priv: str = ""
    priv_hash: str = ""


@dataclass
class TrapRecord:
    seq: int
    received: float
    source: str
    version: str
    kind: str                       # "trap" or "inform"
    name: str                       # community or user
    level: str
    trap: str                       # coldStart, linkDown, ...
    varbinds: list
    result: str                     # "ok" or why it was rejected


@dataclass
class SnmpManager:
    enabled: bool = False           # the trap receiver (UDP 162)
    users: dict[str, ReceiverUser] = field(default_factory=dict)
    log: list[TrapRecord] = field(default_factory=list)
    _seq: int = 0

    # -- the panel ----------------------------------------------------------

    def configure(self, data: dict[str, Any]) -> None:
        """
        {"enabled": bool, "users": [{"name", "auth", "auth_password", "priv",
        "priv_password"}]}.  A user given without a password keeps the key
        it has (same protocol).  ValueError names the bad field; nothing
        changes then.
        """
        users: dict[str, ReceiverUser] = {}
        for n, item in enumerate((data.get("users") or [])[:MAX_USERS + 1], start=1):
            if n > MAX_USERS:
                raise ValueError(f"snmp: at most {MAX_USERS} users")
            if not isinstance(item, dict):
                raise ValueError(f"snmp user {n}: expected an object")
            name = str(item.get("name") or "").strip()
            if not _NAME_RE.fullmatch(name):
                raise ValueError(f"snmp user {n}: the name must be 1-32 letters, digits or . _ @ -")
            if name in users:
                raise ValueError(f"snmp user {name} is listed twice")
            old = self.users.get(name)
            auth = str(item.get("auth") or "")
            priv = str(item.get("priv") or "")
            if auth and auth not in AUTH_PROTOCOLS:
                raise ValueError(f"snmp user {name}: authentication must be md5 or sha")
            if priv and priv not in PRIV_PROTOCOLS:
                raise ValueError(f"snmp user {name}: privacy must be des, 3des or aes128 / 192 / 256")
            if priv and not auth:
                raise ValueError(f"snmp user {name}: privacy needs authentication")
            user = ReceiverUser(auth=auth, priv=priv)
            for kind, proto in (("auth", auth), ("priv", priv)):
                if not proto:
                    continue
                password = str(item.get(f"{kind}_password") or "")
                if password:
                    if len(password) < 8:
                        raise ValueError(f"snmp user {name}: the {kind} password needs 8 characters or more")
                    setattr(user, f"{kind}_hash", S.key_hash(proto, password))
                elif item.get(f"{kind}_hash"):
                    value = str(item[f"{kind}_hash"])
                    if not re.fullmatch(r"[0-9a-f]{32}", value):
                        raise ValueError(f"snmp user {name}: not a key")
                    setattr(user, f"{kind}_hash", value)
                elif old is not None and getattr(old, kind) == proto and getattr(old, f"{kind}_hash"):
                    setattr(user, f"{kind}_hash", getattr(old, f"{kind}_hash"))
                else:
                    raise ValueError(f"snmp user {name}: enter the {kind} password")
            users[name] = user
        self.enabled = bool(data.get("enabled"))
        self.users = users

    def to_dict(self) -> dict[str, Any]:
        """For the panel: never a password or a key."""
        return {
            "enabled": self.enabled,
            "users": [{"name": n, "auth": u.auth, "priv": u.priv,
                       "auth_set": bool(u.auth_hash), "priv_set": bool(u.priv_hash)}
                      for n, u in self.users.items()],
            "log": [{"seq": r.seq, "received": r.received, "source": r.source, "version": r.version,
                     "kind": r.kind, "name": r.name, "level": r.level, "trap": r.trap,
                     "varbinds": r.varbinds, "result": r.result} for r in self.log],
        }

    def saved(self) -> dict[str, Any]:
        """What a saved lab keeps (key hashes)."""
        return {"enabled": self.enabled,
                "users": [{"name": n, "auth": u.auth, "priv": u.priv, "auth_hash": u.auth_hash,
                           "priv_hash": u.priv_hash} for n, u in self.users.items()]}

    def is_default(self) -> bool:
        return not self.enabled and not self.users

    def clear_log(self) -> None:
        self.log.clear()

    def record(self, now: float, source, msg: SNMPMessage, result: str) -> None:
        self._seq += 1
        binds = S.varbinds_of(msg) if result == "ok" else ()
        trap = ""
        if msg.pdu == "trap":
            generic = {v: k for k, v in S.GENERIC_TRAPS.items()}.get(msg.generic_trap)
            trap = S.name_of(S.TRAP_OIDS[generic]) if generic else (
                "ciscoConfigManEvent" if msg.enterprise == S.CONFIG_ENTERPRISE else
                f"enterpriseSpecific {msg.specific_trap}")
        else:
            oid = next((v for o, _t, v in binds if o == S.SNMP_TRAP_OID), "")
            trap = S.name_of(oid) if oid else ""
        self.log.append(TrapRecord(
            seq=self._seq, received=now, source=str(source), version=msg.version,
            kind="inform" if msg.pdu == "inform" else "trap",
            name=msg.user if msg.version == "3" else msg.community, level=msg.level,
            trap=trap,
            varbinds=[[S.name_of(o), t, v] for o, t, v in binds
                      if o not in (S.SYS_UPTIME, S.SNMP_TRAP_OID)],
            result=result))
        if len(self.log) > MAX_LOG:
            del self.log[: len(self.log) - MAX_LOG]


def _service(host) -> Optional[SnmpManager]:
    services = getattr(host, "services", None)
    return getattr(services, "snmp", None)


# ---------------------------------------------------------------------------
# Receiving
# ---------------------------------------------------------------------------

def receive(sim, host, pkt: IPv4Packet) -> None:
    """An SNMP message for a PC or the Server appliance."""
    from simulator_core.l3 import tcp, traceroute
    msg = pkt.snmp
    svc = _service(host)
    if msg.pdu in ("response", "report") and msg.dst_port not in (S.SNMP_PORT, S.TRAP_PORT):
        S.runtime(host).replies[msg.request_id] = msg       # the answer to a poll
        return
    if msg.dst_port != S.TRAP_PORT or msg.pdu not in ("trap", "trap2", "inform") \
            or svc is None or not svc.enabled:
        host._send_packet(traceroute.port_unreachable(pkt))   # nothing listens there
        return
    result, user = "ok", None
    if msg.version == "3":
        user = svc.users.get(msg.user)
        level = msg.level or "noauth"
        if user is None:
            result = "unknown user"
        elif (level != "noauth" and not user.auth) or (level == "priv" and not user.priv):
            result = "unsupported security level"
        elif level != "noauth" and msg.auth != S.digest(user.auth_hash, msg):
            result = "wrong digest"
        elif level == "priv" and msg.priv != S.digest(user.priv_hash, msg, "priv"):
            result = "decryption error"
    svc.record(sim.lab_time, pkt.src, msg, result)
    if msg.pdu == "inform" and result == "ok":
        reply = SNMPMessage(version=msg.version, pdu="response", src_port=msg.dst_port,
                            dst_port=msg.src_port, request_id=msg.request_id,
                            community=msg.community, user=msg.user, level=msg.level,
                            engine_id=msg.engine_id, varbinds=S.varbinds_of(msg))
        if user is not None:
            reply = S.seal(reply, user.auth_hash, user.priv_hash)
        tcp.send(host, pkt.dst, pkt.src, reply, protocol=IPv4Packet.PROTOCOL_UDP)


# ---------------------------------------------------------------------------
# Polling (the panel and the snmp check)
# ---------------------------------------------------------------------------

@dataclass
class Credentials:
    version: str = "2c"
    community: str = ""
    user: str = ""
    level: str = "noauth"
    auth: str = ""
    auth_password: str = field(default="", repr=False)
    priv: str = ""
    priv_password: str = field(default="", repr=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Credentials":
        """Checked credentials from a request (ValueError names the bad field)."""
        version = str(data.get("version") or "2c")
        if version not in ("1", "2c", "3"):
            raise ValueError("version must be 1, 2c or 3")
        cred = cls(version=version)
        if version in ("1", "2c"):
            cred.community = str(data.get("community") or "")
            if not 1 <= len(cred.community) <= 32 or any(c.isspace() for c in cred.community):
                raise ValueError("enter the community (1-32 characters, no spaces)")
            return cred
        cred.user = str(data.get("user") or "")
        if not _NAME_RE.fullmatch(cred.user):
            raise ValueError("enter the v3 user name")
        cred.level = str(data.get("level") or "noauth")
        if cred.level not in S.LEVELS:
            raise ValueError("level must be noauth, auth or priv")
        if cred.level != "noauth":
            cred.auth = str(data.get("auth") or "sha")
            cred.auth_password = str(data.get("auth_password") or "")
            if cred.auth not in AUTH_PROTOCOLS:
                raise ValueError("authentication must be md5 or sha")
            if not cred.auth_password:
                raise ValueError("enter the authentication password")
        if cred.level == "priv":
            cred.priv = str(data.get("priv") or "aes128")
            cred.priv_password = str(data.get("priv_password") or "")
            if cred.priv not in PRIV_PROTOCOLS:
                raise ValueError("privacy must be des, 3des or aes128 / 192 / 256")
            if not cred.priv_password:
                raise ValueError("enter the privacy password")
        return cred


@dataclass
class Answer:
    ok: bool
    error: str = ""                 # why there is no usable answer
    varbinds: tuple = ()
    error_status: str = ""
    error_index: int = 0


def request(sim, host, target: IPv4Address, cred: Credentials, pdu: str, varbinds: tuple) -> Answer:
    """One request from *host* to the agent at *target*: retried once, as managers do."""
    from simulator_core.l3 import tcp
    rt = S.runtime(host)
    auth_key = S.key_hash(cred.auth, cred.auth_password) if cred.auth_password else ""
    priv_key = S.key_hash(cred.priv, cred.priv_password) if cred.priv_password else ""
    request_id = rt.next_request
    rt.next_request += 1
    msg = SNMPMessage(version=cred.version, pdu=pdu, src_port=tcp.state(host).allocate_port(),
                      dst_port=S.SNMP_PORT, request_id=request_id, community=cred.community,
                      user=cred.user, level=cred.level if cred.version == "3" else "",
                      varbinds=varbinds)
    if cred.version == "3":
        # No engine discovery: the agent's engine ID is taken as known.
        msg = S.seal(msg, auth_key, priv_key)
    reply = None
    for _ in range(2):
        why = tcp.send(host, None, target, msg, protocol=IPv4Packet.PROTOCOL_UDP)
        if why is not None:
            return Answer(ok=False, error=f"Cannot send: {why}")
        sim.run()
        reply = rt.replies.pop(request_id, None)
        if reply is not None:
            break
    if reply is None:
        return Answer(ok=False, error=f"No response from {target} (timeout)")
    if reply.pdu == "report":
        oid = reply.varbinds[0][0] if reply.varbinds else ""
        return Answer(ok=False, error=f"Report: {S.name_of(oid)}")
    if cred.version == "3" and cred.level != "noauth":
        if reply.auth != S.digest(auth_key, reply):
            return Answer(ok=False, error="The response failed authentication")
    binds = S.varbinds_of(reply)
    if reply.error_status:
        return Answer(ok=False, error=f"Error: {reply.error_status} (index {reply.error_index})",
                      varbinds=binds, error_status=reply.error_status, error_index=reply.error_index)
    return Answer(ok=True, varbinds=binds)


def rows(binds: tuple) -> list[dict[str, str]]:
    return [{"oid": o, "name": S.name_of(o), "type": t, "value": v} for o, t, v in binds]


def get(sim, host, target, cred: Credentials, oids: list[str]) -> Answer:
    return request(sim, host, target, cred, "get", tuple((o, "NULL", "") for o in oids))


def walk(sim, host, target, cred: Credentials, subtree: str) -> Answer:
    """Repeated GetNext while the answers stay under *subtree*."""
    found: list = []
    oid = subtree
    for _ in range(S.MAX_WALK):
        answer = request(sim, host, target, cred, "getnext", ((oid, "NULL", ""),))
        if not answer.ok:
            if found and answer.error_status == "noSuchName":
                break                   # v1: the end of the MIB
            return Answer(ok=False, error=answer.error, varbinds=tuple(found))
        nxt = answer.varbinds[0]
        if nxt[1] == "endOfMibView" or not S.under(nxt[0], subtree):
            break
        found.append(nxt)
        oid = nxt[0]
    return Answer(ok=True, varbinds=tuple(found))


def set_value(sim, host, target, cred: Credentials, oid: str, value: str) -> Answer:
    return request(sim, host, target, cred, "set", ((oid, "STRING", value),))

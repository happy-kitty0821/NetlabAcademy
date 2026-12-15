"""
The SNMP agent of routers and switches (cli/snmp.py configures it), and
what agents and managers share: the MIB, views and the v3 security checks.

Requests arrive on UDP 161 (frames.SNMPMessage); traps and informs go to
the managers' port 162 (``snmp-server host``).  The manager is the Server
appliance (l3/snmp_manager.py).

Supported (see README, "SNMP"):

- v1 and v2c with communities (``ro`` / ``rw``, a view, a standard ACL);
  v3 with users, groups and the three security levels;
- Get, GetNext and Set (sysName, sysContact and sysLocation only); a walk
  is repeated GetNext.  No GetBulk;
- the system group and the ifTable (index, description, type, admin and
  oper status, unicast packets in and out, input errors);
- traps: coldStart at boot, linkDown / linkUp, authenticationFailure and
  ciscoConfigManEvent (a configuration change); v2c and v3 informs are
  acknowledged and retried once.

v3, simplified: the auth and priv keys are kept only as hashes; a message
carries a per-message digest (``auth``) standing for the HMAC, and at
authPriv its PDU is opaque in the trace.  The agent checks, in order:
unknown user, a level the user has no keys for, the digest, the
decryption, then the group (VACM): a level below the group's is refused
with authorizationError, as in RFC 3415.  Each USM failure gets a Report
(RFC 3414).  No BER encoding, engine discovery, time window or key
localisation.  No real cryptography.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.frames import IPv4Packet, SNMPMessage

SNMP_PORT = 161
TRAP_PORT = 162
TRAP_KINDS = ("authentication", "linkdown", "linkup", "coldstart", "warmstart", "config")
LEVELS = ("noauth", "auth", "priv")
LEVEL_NAMES = {"noauth": "noAuthNoPriv", "auth": "authNoPriv", "priv": "authPriv"}
MAX_WALK = 200
MAX_VARBINDS = 20

# ---------------------------------------------------------------------------
# OIDs
# ---------------------------------------------------------------------------

SYSTEM = "1.3.6.1.2.1.1"
SYS_DESCR, SYS_OBJECT_ID, SYS_UPTIME = f"{SYSTEM}.1.0", f"{SYSTEM}.2.0", f"{SYSTEM}.3.0"
SYS_CONTACT, SYS_NAME, SYS_LOCATION = f"{SYSTEM}.4.0", f"{SYSTEM}.5.0", f"{SYSTEM}.6.0"
IF_NUMBER = "1.3.6.1.2.1.2.1.0"
IF_ENTRY = "1.3.6.1.2.1.2.2.1"
IF_COLUMNS = {1: "ifIndex", 2: "ifDescr", 3: "ifType", 7: "ifAdminStatus", 8: "ifOperStatus",
              11: "ifInUcastPkts", 14: "ifInErrors", 17: "ifOutUcastPkts"}
WRITABLE = (SYS_CONTACT, SYS_NAME, SYS_LOCATION)
SNMP_TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"
TRAP_OIDS = {"coldstart": "1.3.6.1.6.3.1.1.5.1", "warmstart": "1.3.6.1.6.3.1.1.5.2",
             "linkdown": "1.3.6.1.6.3.1.1.5.3", "linkup": "1.3.6.1.6.3.1.1.5.4",
             "authentication": "1.3.6.1.6.3.1.1.5.5", "config": "1.3.6.1.4.1.9.9.43.2.0.1"}
GENERIC_TRAPS = {"coldstart": 0, "warmstart": 1, "linkdown": 2, "linkup": 3, "authentication": 4}
CONFIG_ENTERPRISE = "1.3.6.1.4.1.9.9.43.2"
CCM_SOURCE, CCM_DESTINATION = "1.3.6.1.4.1.9.9.43.1.1.6.1.3", "1.3.6.1.4.1.9.9.43.1.1.6.1.5"
USM_STATS = {"unsupported": "1.3.6.1.6.3.15.1.1.1.0", "unknown_user": "1.3.6.1.6.3.15.1.1.3.0",
             "wrong_digest": "1.3.6.1.6.3.15.1.1.5.0", "decryption": "1.3.6.1.6.3.15.1.1.6.0"}

#: Names a view or a manager may use for a subtree.
SUBTREES = {"iso": "1", "internet": "1.3.6.1", "mgmt": "1.3.6.1.2", "mib-2": "1.3.6.1.2.1",
            "system": SYSTEM, "interfaces": "1.3.6.1.2.1.2", "ifTable": "1.3.6.1.2.1.2.2",
            "ifEntry": IF_ENTRY, "snmp": "1.3.6.1.2.1.11", "private": "1.3.6.1.4",
            "enterprises": "1.3.6.1.4.1", "cisco": "1.3.6.1.4.1.9", "snmpV2": "1.3.6.1.6"}
OBJECT_NAMES = {SYS_DESCR: "sysDescr.0", SYS_OBJECT_ID: "sysObjectID.0", SYS_UPTIME: "sysUpTime.0",
                SYS_CONTACT: "sysContact.0", SYS_NAME: "sysName.0", SYS_LOCATION: "sysLocation.0",
                IF_NUMBER: "ifNumber.0", SNMP_TRAP_OID: "snmpTrapOID.0"}
_OBJECT_OIDS = {v.split(".")[0]: k.rsplit(".", 1)[0] for k, v in OBJECT_NAMES.items()}
_OBJECT_OIDS.update({name: f"{IF_ENTRY}.{col}" for col, name in IF_COLUMNS.items()})
_REPORT_NAMES = {v: k for k, v in USM_STATS.items()}

_SYS_OBJECT_IDS = {"CISCO2911/K9": "1.3.6.1.4.1.9.1.1045", "ISR4331/K9": "1.3.6.1.4.1.9.1.1873",
                   "ASR1001-X": "1.3.6.1.4.1.9.1.1861", "WS-C2960-24TT-L": "1.3.6.1.4.1.9.1.716",
                   "C9300-48P": "1.3.6.1.4.1.9.1.2494", "C9500-16X": "1.3.6.1.4.1.9.1.2571"}


def oid_key(oid: str) -> tuple[int, ...]:
    try:
        return tuple(int(p) for p in oid.strip(".").split("."))
    except ValueError:
        return ()


def resolve(text: str) -> Optional[str]:
    """A numeric OID from "1.3.6.1.2.1.1.5.0", "sysName.0", "system" or "ifDescr.2"."""
    text = text.strip().strip(".")
    if not text:
        return None
    if text in SUBTREES:
        return SUBTREES[text]
    head, _, rest = text.partition(".")
    if head in _OBJECT_OIDS:
        return _OBJECT_OIDS[head] + (f".{rest}" if rest else "")
    if head in SUBTREES:
        return SUBTREES[head] + (f".{rest}" if rest else "")
    return text if oid_key(text) else None


def name_of(oid: str) -> str:
    """"sysName.0", "ifDescr.2" or the numeric OID."""
    if oid in OBJECT_NAMES:
        return OBJECT_NAMES[oid]
    if oid.startswith(IF_ENTRY + "."):
        col, _, index = oid[len(IF_ENTRY) + 1:].partition(".")
        if col.isdigit() and int(col) in IF_COLUMNS and index:
            return f"{IF_COLUMNS[int(col)]}.{index}"
    if oid in _REPORT_NAMES:
        return {"unsupported": "usmStatsUnsupportedSecLevels.0", "unknown_user": "usmStatsUnknownUserNames.0",
                "wrong_digest": "usmStatsWrongDigests.0",
                "decryption": "usmStatsDecryptionErrors.0"}[_REPORT_NAMES[oid]]
    for name, trap in TRAP_OIDS.items():
        if oid == trap:
            return {"coldstart": "coldStart", "warmstart": "warmStart", "linkdown": "linkDown",
                    "linkup": "linkUp", "authentication": "authenticationFailure",
                    "config": "ciscoConfigManEvent"}[name]
    return oid


def under(oid: str, subtree: str) -> bool:
    return oid == subtree or oid.startswith(subtree + ".")


# ---------------------------------------------------------------------------
# Security: key hashes and per-message digests (no real cryptography)
# ---------------------------------------------------------------------------

def key_hash(protocol: str, password: str) -> str:
    """What an agent or manager keeps of a v3 password (never the password)."""
    return hashlib.sha256(f"snmp-usm|{protocol}|{password}".encode()).hexdigest()[:32]


def digest(key: str, msg: SNMPMessage, what: str = "auth") -> str:
    """The per-message digest standing for the HMAC (or the encryption)."""
    body = f"{what}|{key}|{msg.request_id}|{msg.user}|{msg.pdu}|{msg.engine_id}"
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def seal(msg: SNMPMessage, auth_key: str = "", priv_key: str = "") -> SNMPMessage:
    """Sign (auth) and encrypt (priv) a v3 message with the given key hashes."""
    from dataclasses import replace
    if msg.version != "3" or msg.level == "noauth":
        return msg
    if msg.level == "priv":
        msg = replace(msg, varbinds=(), sealed=msg.varbinds)
        msg = replace(msg, priv=digest(priv_key, msg, "priv"))
    return replace(msg, auth=digest(auth_key, msg))


def varbinds_of(msg: SNMPMessage) -> tuple:
    """The varbinds, decrypted for authPriv."""
    return msg.sealed if msg.version == "3" and msg.level == "priv" else msg.varbinds


# ---------------------------------------------------------------------------
# Runtime (counters, pending informs, the trap queue)
# ---------------------------------------------------------------------------

@dataclass
class HostStats:
    sent: int = 0
    dropped: int = 0


@dataclass
class Runtime:
    counters: dict = field(default_factory=dict)
    usm: dict = field(default_factory=dict)
    replies: dict = field(default_factory=dict)
    hosts: dict = field(default_factory=dict)
    next_request: int = 1

    def count(self, name: str, n: int = 1) -> None:
        self.counters[name] = self.counters.get(name, 0) + n

    def clear_runtime(self) -> None:
        self.counters.clear()
        self.usm.clear()
        self.replies.clear()
        self.hosts.clear()


def runtime(owner) -> Runtime:
    rt = owner.__dict__.get("snmp")
    if rt is None:
        rt = owner.__dict__["snmp"] = Runtime()
    return rt


def peek(owner) -> Optional[Runtime]:
    return owner.__dict__.get("snmp")


def _config(owner):
    device = getattr(owner, "_device", None)
    return getattr(getattr(device, "config", None), "snmp", None)


def engine_id(owner) -> str:
    """800000090300 + the base MAC, as IOS builds it."""
    device = getattr(owner, "_device", None)
    mac = ""
    for iface in (device.interfaces.values() if device is not None else ()):
        mac = str(getattr(iface, "mac", "") or "").replace(":", "").replace(".", "").upper()
        if mac:
            break
    return "800000090300" + (mac or "000000000000")


def uptime_ticks(sim, owner) -> int:
    from simulator_core.l3 import ntp
    st = ntp.peek(owner)
    boot = getattr(st, "boot", None) or 0.0
    return max(0, int((sim.lab_time - boot) * 100))


# ---------------------------------------------------------------------------
# The MIB
# ---------------------------------------------------------------------------

def _if_type(name: str) -> int:
    low = name.lower()
    if low.startswith(("lo", "loopback")):
        return 24
    if low.startswith(("vl", "vlan")):
        return 53
    if low.startswith(("tu", "tunnel")):
        return 131
    return 6


def interfaces(device) -> list[tuple[int, str, object]]:
    """(ifIndex, name, interface) in the device's order."""
    return [(i, name, iface) for i, (name, iface) in enumerate(device.interfaces.items(), start=1)]


def if_index(device, name: str) -> Optional[int]:
    from simulator_core.naming import long_name
    want = long_name(name).lower()
    for i, n, _iface in interfaces(device):
        if long_name(n).lower() == want:
            return i
    return None


def _platform(device):
    from simulator_core import platforms
    from simulator_core.types import DeviceModel
    if device.model == DeviceModel.ROUTER:
        return platforms.router_platform(device)
    return platforms.switch_platform(device)


def mib(sim, owner) -> list[tuple[str, str, str]]:
    """Every object the agent answers for, in OID order: (oid, type, value)."""
    from simulator_core.naming import long_name
    from simulator_core.types import InterfaceState
    device = owner._device
    cfg = device.config.snmp
    plat = _platform(device)
    rows = [
        (SYS_DESCR, "STRING", plat.software),
        (SYS_OBJECT_ID, "OID", _SYS_OBJECT_IDS.get(plat.cdp_platform, "1.3.6.1.4.1.9.1.1")),
        (SYS_UPTIME, "Timeticks", str(uptime_ticks(sim, owner))),
        (SYS_CONTACT, "STRING", cfg.contact),
        (SYS_NAME, "STRING", device.hostname),
        (SYS_LOCATION, "STRING", cfg.location),
    ]
    ifs = interfaces(device)
    rows.append((IF_NUMBER, "INTEGER", str(len(ifs))))
    for col in sorted(IF_COLUMNS):
        for i, name, iface in ifs:
            up = getattr(iface, "admin_state", None) == InterfaceState.UP
            value = {
                1: ("INTEGER", str(i)),
                2: ("STRING", long_name(name)),
                3: ("INTEGER", str(_if_type(name))),
                7: ("INTEGER", "1" if up else "2"),
                8: ("INTEGER", "1" if getattr(iface, "oper_state", None) == InterfaceState.UP else "2"),
                11: ("Counter32", str(getattr(iface, "rx_frames", 0) or 0)),
                14: ("Counter32", str(getattr(iface, "crc_errors", 0) or 0)),
                17: ("Counter32", str(getattr(iface, "tx_frames", 0) or 0)),
            }[col]
            rows.append((f"{IF_ENTRY}.{col}.{i}", *value))
    return rows


def _known_object(oid: str) -> bool:
    """Is *oid* under an object the MIB defines (noSuchInstance rather than noSuchObject)?"""
    base = oid.rsplit(".", 1)[0]
    if base in {k.rsplit(".", 1)[0] for k in OBJECT_NAMES}:
        return True
    return any(under(oid, f"{IF_ENTRY}.{col}") for col in IF_COLUMNS)


# ---------------------------------------------------------------------------
# Views (VACM)
# ---------------------------------------------------------------------------

def in_view(cfg, view: str, oid: str) -> bool:
    """Is *oid* in view *view*?  "" is everything; an undefined view is nothing."""
    if not view:
        return True
    entries = cfg.views.get(view)
    if not entries:
        return False
    best, included = -1, False
    for subtree, inc in entries:
        sub = resolve(subtree) or subtree
        if under(oid, sub) and len(oid_key(sub)) > best:
            best, included = len(oid_key(sub)), inc
    return included


def _acl_permits(owner, name: str, pkt: IPv4Packet) -> bool:
    if not name:
        return True
    from simulator_core.l3 import acl
    st = acl.peek_state(owner)
    lst = st.lists.get(name) if st is not None else None
    if lst is None:
        return True
    permitted, ace = lst.evaluate(acl.flow_of(pkt))
    if ace is not None:
        ace.matches += 1
    return permitted


# ---------------------------------------------------------------------------
# The agent
# ---------------------------------------------------------------------------

def _send_ip(owner, pkt: IPv4Packet) -> None:
    if hasattr(owner, "_send_routed"):
        owner._send_routed(pkt)
    elif hasattr(owner, "_mgmt_send"):
        owner._mgmt_send(pkt)
    else:
        owner._send_packet(pkt)


def _reply(owner, pkt: IPv4Packet, msg: SNMPMessage) -> None:
    from simulator_core.l3 import tcp
    rt = runtime(owner)
    rt.count("out")
    rt.count("out_" + (msg.error_status or msg.pdu))
    tcp.send(owner, pkt.dst, pkt.src, msg, protocol=IPv4Packet.PROTOCOL_UDP)


def receive(sim, owner, pkt: IPv4Packet) -> None:
    """An SNMP message for this router or switch."""
    msg = pkt.snmp
    rt = runtime(owner)
    if msg.pdu in ("response", "report"):
        if msg.dst_port != SNMP_PORT:
            rt.replies[msg.request_id] = msg        # an inform acknowledged
        return
    if msg.dst_port != SNMP_PORT or msg.pdu not in ("get", "getnext", "set"):
        return
    cfg = _config(owner)
    if cfg is None or not cfg.enabled:
        from simulator_core.l3 import traceroute
        _send_ip(owner, traceroute.port_unreachable(pkt))   # no agent: nothing on 161
        return
    rt.count("in")
    rt.count("in_" + msg.pdu)
    rt.count("in_vars", len(varbinds_of(msg)))
    if msg.version in ("1", "2c"):
        community = cfg.communities.get(msg.community)
        if community is None:
            rt.count("bad_community")
            notify(sim, owner, "authentication")
            return
        if not _acl_permits(owner, community.acl, pkt):
            rt.count("bad_use")
            return
        if msg.pdu == "set" and not community.rw:
            rt.count("bad_use")
            reply = _process(sim, owner, msg, cfg, community.view, None, pkt)
        else:
            reply = _process(sim, owner, msg, cfg, community.view,
                             (community.view if community.rw else None), pkt)
        _reply(owner, pkt, reply)
        return
    if msg.version != "3":
        rt.count("bad_version")
        return
    _receive_v3(sim, owner, pkt, cfg, rt)


def _report(owner, pkt: IPv4Packet, msg: SNMPMessage, rt: Runtime, which: str) -> None:
    rt.usm[which] = rt.usm.get(which, 0) + 1
    _reply(owner, pkt, SNMPMessage(
        version="3", pdu="report", src_port=msg.dst_port, dst_port=msg.src_port,
        request_id=msg.request_id, user=msg.user, level="noauth", engine_id=engine_id(owner),
        varbinds=((USM_STATS[which], "Counter32", str(rt.usm[which])),)))


def _receive_v3(sim, owner, pkt: IPv4Packet, cfg, rt: Runtime) -> None:
    msg = pkt.snmp
    user = cfg.users.get(msg.user)
    if user is None:
        _report(owner, pkt, msg, rt, "unknown_user")
        return
    level = msg.level if msg.level in LEVELS else "noauth"
    if (level != "noauth" and not user.auth) or (level == "priv" and not user.priv):
        _report(owner, pkt, msg, rt, "unsupported")
        return
    if level != "noauth" and msg.auth != digest(user.auth_hash, msg):
        _report(owner, pkt, msg, rt, "wrong_digest")
        notify(sim, owner, "authentication")
        return
    if level == "priv" and msg.priv != digest(user.priv_hash, msg, "priv"):
        _report(owner, pkt, msg, rt, "decryption")
        return
    group = cfg.groups.get(user.group)
    allowed = (group is not None and LEVELS.index(level) >= LEVELS.index(group.level)
               and _acl_permits(owner, group.acl, pkt) and _acl_permits(owner, user.acl, pkt))
    if not allowed:
        # VACM: no access entry for this group at this level (RFC 3415).
        reply = SNMPMessage(version="3", pdu="response", src_port=msg.dst_port, dst_port=msg.src_port,
                            request_id=msg.request_id, user=msg.user, level=level,
                            engine_id=engine_id(owner), error_status="authorizationError",
                            varbinds=varbinds_of(msg))
    else:
        reply = _process(sim, owner, msg, cfg, group.read, group.write or None, pkt)
    _reply(owner, pkt, seal(reply, user.auth_hash, user.priv_hash))


def _process(sim, owner, msg: SNMPMessage, cfg, read_view: str, write_view: Optional[str],
             pkt: IPv4Packet) -> SNMPMessage:
    """Answer a Get, GetNext or Set (write_view None: no write access)."""
    v1 = msg.version == "1"
    request = varbinds_of(msg)[:MAX_VARBINDS]
    rows = mib(sim, owner)
    table = {oid: (typ, value) for oid, typ, value in rows}
    out: list = []
    error, index = "", 0

    def fail(status: str, i: int) -> None:
        nonlocal error, index
        if not error:
            error, index = status, i

    if msg.pdu == "get":
        for i, (oid, _t, _v) in enumerate(request, start=1):
            if not in_view(cfg, read_view, oid) or oid not in table:
                if v1:
                    fail("noSuchName", i)
                    out.append((oid, "NULL", ""))
                else:
                    kind = "noSuchInstance" if in_view(cfg, read_view, oid) and _known_object(oid) \
                        else "noSuchObject"
                    out.append((oid, kind, ""))
                continue
            out.append((oid, *table[oid]))
    elif msg.pdu == "getnext":
        for i, (oid, _t, _v) in enumerate(request, start=1):
            key = oid_key(oid)
            nxt = next((r for r in rows if oid_key(r[0]) > key and in_view(cfg, read_view, r[0])), None)
            if nxt is None:
                if v1:
                    fail("noSuchName", i)
                    out.append((oid, "NULL", ""))
                else:
                    out.append((oid, "endOfMibView", ""))
            else:
                out.append(nxt)
    else:   # set: checked in full first, then applied (a Set is all or nothing)
        for i, (oid, typ, value) in enumerate(request, start=1):
            if write_view is None or not in_view(cfg, write_view, oid):
                fail("noSuchName" if v1 else "noAccess", i)
            elif oid not in WRITABLE:
                fail("noSuchName" if v1 else ("notWritable" if oid in table else "noCreation"), i)
            elif typ != "STRING":
                fail("badValue" if v1 else "wrongType", i)
            elif not _valid(oid, value):
                fail("badValue" if v1 else "wrongValue", i)
        if not error:
            for oid, _typ, value in request:
                _apply(sim, owner, oid, value, pkt)
            rt = runtime(owner)
            rt.count("altered", len(request))
            table = {oid: (typ, value) for oid, typ, value in mib(sim, owner)}
        out = [(oid, *table.get(oid, (typ, value))) if not error else (oid, typ, value)
               for oid, typ, value in request]
    if error and v1 and msg.pdu != "set":
        out = list(request)     # v1: the request's varbinds come back with the error
    return SNMPMessage(version=msg.version, pdu="response", src_port=msg.dst_port, dst_port=msg.src_port,
                       request_id=msg.request_id, community=msg.community, user=msg.user,
                       level=msg.level, engine_id=engine_id(owner) if msg.version == "3" else "",
                       error_status=error, error_index=index, varbinds=tuple(out))


def _valid(oid: str, value: str) -> bool:
    if oid == SYS_NAME:
        import re
        return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,62}", value or ""))
    return len(value) <= 255 and "\n" not in value


def _apply(sim, owner, oid: str, value: str, pkt: IPv4Packet) -> None:
    device = owner._device
    if oid == SYS_NAME:
        device.hostname = value
    elif oid == SYS_CONTACT:
        device.config.snmp.contact = value
    elif oid == SYS_LOCATION:
        device.config.snmp.location = value
    device.config.config_modified = True
    sim.log_event(device.id, "SYS", 5, "CONFIG_I", f"Configured from {pkt.src} by snmp")


# ---------------------------------------------------------------------------
# Notifications (traps and informs)
# ---------------------------------------------------------------------------

def notify(sim, owner, kind: str, extra: tuple = ()) -> None:
    """Queue a notification of *kind* if the agent sends it (delivered as lab time passes)."""
    device = getattr(owner, "_device", None)
    cfg = _config(owner)
    if device is None or cfg is None or not cfg.hosts or kind not in cfg.traps:
        return
    sim.__dict__.setdefault("_snmp_outbox", []).append((device.id, kind, extra))


def on_log(sim, device_id: str, facility: str, mnemonic: str, message: str) -> None:
    """Notifications from syslog events (simulation.log_event)."""
    owner = sim._routers.get(device_id) or sim._switches.get(device_id)
    cfg = _config(owner) if owner is not None else None
    if cfg is None or not cfg.hosts or not cfg.traps:
        return
    # LINK-3-UPDOWN (the link) and LINK-5-CHANGED (shutdown / no shutdown).
    if facility == "LINK" and mnemonic in ("UPDOWN", "CHANGED") and message.startswith("Interface "):
        name = message[len("Interface "):].split(",", 1)[0]
        down = message.rstrip().endswith("down")
        index = if_index(owner._device, name)
        if index is None:
            return
        extra = ((f"{IF_ENTRY}.1.{index}", "INTEGER", str(index)),
                 (f"{IF_ENTRY}.2.{index}", "STRING", name),
                 (f"{IF_ENTRY}.3.{index}", "INTEGER", str(_if_type(name))))
        notify(sim, owner, "linkdown" if down else "linkup", extra)
    elif facility == "SYS" and mnemonic == "CONFIG_I":
        notify(sim, owner, "config", ((f"{CCM_SOURCE}.1", "INTEGER", "1"),
                                      (f"{CCM_DESTINATION}.1", "INTEGER", "3")))


def booted(sim, device_id: str) -> None:
    """The device has booted with its configuration: coldStart."""
    owner = sim._routers.get(device_id) or sim._switches.get(device_id)
    if owner is not None:
        notify(sim, owner, "coldstart")


def _trap_source(owner, cfg, dst: IPv4Address):
    from simulator_core.l3 import tcp
    if cfg.trap_source:
        from simulator_core.naming import long_name
        device = owner._device
        for name, iface in device.interfaces.items():
            if long_name(name).lower() == long_name(cfg.trap_source).lower():
                ip = getattr(iface, "ip_config", None)
                if ip is not None:
                    return ip.address
    src = tcp.source_for(owner, dst)
    return None if isinstance(src, str) else src


def build_notification(sim, owner, host, kind: str, extra: tuple, request_id: int,
                       src_port: int) -> Optional[SNMPMessage]:
    """The trap or inform *owner* sends to *host* (None: it cannot, e.g. an unknown v3 user)."""
    device = owner._device
    cfg = device.config.snmp
    uptime = str(uptime_ticks(sim, owner))
    if host.version == "1":
        if host.inform:
            return None
        sys_oid = mib(sim, owner)[1][2]
        enterprise = CONFIG_ENTERPRISE if kind == "config" else sys_oid
        return SNMPMessage(version="1", pdu="trap", src_port=src_port, dst_port=TRAP_PORT,
                           community=host.name, enterprise=enterprise,
                           generic_trap=GENERIC_TRAPS.get(kind, 6),
                           specific_trap=1 if kind == "config" else 0,
                           varbinds=((SYS_UPTIME, "Timeticks", uptime), *extra))
    varbinds = ((SYS_UPTIME, "Timeticks", uptime), (SNMP_TRAP_OID, "OID", TRAP_OIDS[kind]), *extra)
    pdu = "inform" if host.inform else "trap2"
    if host.version == "2c":
        return SNMPMessage(version="2c", pdu=pdu, src_port=src_port, dst_port=TRAP_PORT,
                           request_id=request_id, community=host.name, varbinds=varbinds)
    user = cfg.users.get(host.name)
    level = host.level or "noauth"
    if user is None or (level != "noauth" and not user.auth) or (level == "priv" and not user.priv):
        return None
    msg = SNMPMessage(version="3", pdu=pdu, src_port=src_port, dst_port=TRAP_PORT,
                      request_id=request_id, user=host.name, level=level,
                      engine_id=engine_id(owner), varbinds=varbinds)
    return seal(msg, user.auth_hash, user.priv_hash)


def deliver(sim) -> None:
    """Send the queued notifications (called as lab time passes, like syslog)."""
    outbox = sim.__dict__.get("_snmp_outbox")
    if not outbox:
        return
    sim.__dict__["_snmp_outbox"] = []
    from simulator_core.l3 import tcp
    sent = False
    for device_id, kind, extra in outbox:
        owner = sim._routers.get(device_id) or sim._switches.get(device_id)
        if owner is None or device_id in getattr(sim, "_offline", ()):
            continue
        cfg = owner._device.config.snmp
        rt = runtime(owner)
        for host in list(cfg.hosts):
            stats = rt.hosts.setdefault((host.address, host.inform), HostStats())
            try:
                dst = IPv4Address(host.address)
            except ValueError:
                continue
            request_id = rt.next_request
            rt.next_request += 1
            msg = build_notification(sim, owner, host, kind, extra, request_id,
                                     tcp.state(owner).allocate_port())
            if msg is None:
                stats.dropped += 1
                continue
            src = _trap_source(owner, cfg, dst)
            tries = 2 if host.inform else 1
            acked = False
            for _ in range(tries):
                rt.count("out")
                rt.count("out_" + msg.pdu)
                if tcp.send(owner, src, dst, msg, protocol=IPv4Packet.PROTOCOL_UDP) is None:
                    sent = True
                    if host.inform:
                        sim.run()
                        if rt.replies.pop(request_id, None) is not None:
                            acked = True
                            break
            if host.inform and not acked:
                stats.dropped += 1
            else:
                stats.sent += 1
    if sent:
        sim.run()

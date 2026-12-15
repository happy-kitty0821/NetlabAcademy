"""
SNMP agent commands (l3/snmp.py):

    Router(config)# snmp-server community PUBLIC [view V] ro|rw [ACL]
    Router(config)# snmp-server location Lab rack 3
    Router(config)# snmp-server contact noc@lab.local
    Router(config)# snmp-server view V iso included
    Router(config)# snmp-server group NMS v3 priv [read V] [write V] [notify V] [access ACL]
    Router(config)# snmp-server user ADMIN NMS v3 auth sha PASSWORD priv aes 128 PASSWORD
    Router(config)# snmp-server host 192.168.1.100 [traps|informs] version 2c PUBLIC
    Router(config)# snmp-server enable traps [snmp [authentication linkdown linkup coldstart warmstart]] [config]
    Router(config)# snmp-server trap-source Loopback0
    Router# show snmp [community | host | user | group | view | engineID]

v3 users are not in the running-config, and their passwords are kept only
as key hashes (as on IOS, where ``show snmp user`` never shows them).
"""

from __future__ import annotations

import re

from simulator_core.cli import arghelp as H
from simulator_core.cli.engine import CR, Cmd
from simulator_core.cli.fhrp import _walk
from simulator_core.device_config import SnmpCommunity, SnmpGroup, SnmpHost, SnmpUser
from simulator_core.l3 import snmp as S

_AUTH = [("md5", "Use HMAC MD5 algorithm for authentication"),
         ("sha", "Use HMAC SHA algorithm for authentication")]
_PRIV = [("3des", "Use 168 bit 3DES algorithm for encryption"),
         ("aes", "Use AES algorithm for encryption"),
         ("des", "Use 56 bit DES algorithm for encryption")]
_LEVELS = [("auth", "group using the authNoPriv Security Level"),
           ("noauth", "group using the noAuthNoPriv Security Level"),
           ("priv", "group using SNMPv3 authPriv security level")]
_TRAP_WORDS = [("authentication", "Enable authentication trap"),
               ("coldstart", "Enable coldStart trap"),
               ("linkdown", "Enable linkDown trap"),
               ("linkup", "Enable linkUp trap"),
               ("warmstart", "Enable warmStart trap")]
_NAME = re.compile(r"[A-Za-z0-9_.@-]{1,32}$")
MIN_PASSWORD = 8


def _name(w, label: str, help_str: str) -> str:
    tok = w.take([(label, help_str)])
    if tok is None or not _NAME.match(tok):
        raise w.bad()
    return tok


def _acl(w, tok: str) -> str:
    if tok.isdigit():
        if not 1 <= int(tok) <= 99:
            raise w.bad()
        return tok
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,31}", tok):
        raise w.bad()
    return tok


# ---------------------------------------------------------------------------
# Grammar
# ---------------------------------------------------------------------------

def community_walk(w, negate: bool) -> dict:
    name = w.take([("WORD", "SNMP community string")])
    if name is None or len(name) > 32:
        raise w.bad()
    if negate:
        w.rest("LINE", "Options") if w.i < len(w.tokens) else None
        return {"name": name}
    view, rw, acl = "", False, ""
    stage = 0                               # 0: view next, 1: ro/rw next, 2: an ACL next
    while True:
        choices = []
        if stage == 0:
            choices.append(("view", "Restrict this community to a named MIB view"))
        if stage <= 1:
            choices += [("RO", "Read-only access with this community string"),
                        ("RW", "Read-write access with this community string")]
        choices += [("<1-99>", "Std IP accesslist allowing access with this community string"),
                    ("WORD", "Access-list name"), CR]
        tok = w.take(choices)
        if tok is None:
            break
        word = H.pick(tok.lower(), [k.lower() for k, _ in choices if not k.startswith("<")
                                     and k not in ("WORD",)])
        if word == "view" and stage == 0:
            view = _name(w, "WORD", "MIB view to which this community has access")
            stage = 1
        elif word in ("ro", "rw") and stage <= 1:
            rw = word == "rw"
            stage = 2
        else:
            acl = _acl(w, tok)
            w.end()
            break
    return {"name": name, "view": view, "rw": rw, "acl": acl}


def text_walk(w, negate: bool, help_str: str) -> dict:
    if negate:
        if w.i < len(w.tokens):
            w.rest("LINE", help_str)
        return {"text": ""}
    text = w.rest("LINE", help_str)
    if len(text) > 255:
        raise w.stop("% String too long.")
    return {"text": text}


def view_walk(w, negate: bool) -> dict:
    name = _name(w, "WORD", "Name of the view")
    if negate:
        tok = w.take([("WORD", "MIB view family name or OID"), ("<cr>", "")])
        if tok is not None:
            w.end()
        return {"name": name, "oid": tok or ""}
    tok = w.take([("WORD", "MIB view family name or OID")])
    if tok is None or S.resolve(tok) is None:
        raise w.bad()
    kind = w.word([("excluded", "MIB family is excluded from the view"),
                   ("included", "MIB family is included in the view")])
    w.end()
    return {"name": name, "oid": tok, "included": kind == "included"}


def _version(w, help_v3: str) -> str:
    word = w.word([("v1", "group using the v1 security model"),
                   ("v2c", "group using the v2c security model"),
                   ("v3", help_v3)])
    if word != "v3":
        raise w.stop("% Only SNMPv3 groups and users are simulated; "
                     "use snmp-server community for v1 and v2c.")
    return word


def group_walk(w, negate: bool) -> dict:
    name = _name(w, "WORD", "Name of the group")
    _version(w, "group using the User Security Model (SNMPv3)")
    level = w.word(_LEVELS)
    if negate:
        w.end()
        return {"name": name}
    opts = {"read": "", "write": "", "notify": "", "access": ""}
    while True:
        words = [(k, h) for k, h in (("access", "specify an access-list associated with this group"),
                                     ("notify", "specify a notify view for the group"),
                                     ("read", "specify a read view for the group"),
                                     ("write", "specify a write view for the group")) if not opts[k]]
        word = w.word(words, cr=True)
        if word is None:
            break
        if word == "access":
            tok = w.take([("<1-99>", "Std IP accesslist allowing access"), ("WORD", "Access-list name")])
            opts["access"] = _acl(w, tok)
        else:
            opts[word] = _name(w, "WORD", f"{word} view name")
    return {"name": name, "level": level, **opts}


def user_walk(w, negate: bool) -> dict:
    name = _name(w, "WORD", "Name of the user")
    group = _name(w, "WORD", "Group to which the user belongs")
    _version(w, "user using the v3 security model")
    if negate:
        if w.i < len(w.tokens):
            w.rest("LINE", "Options")
        return {"name": name, "group": group}
    out = {"name": name, "group": group, "auth": "", "auth_pw": "", "priv": "", "priv_pw": "",
           "access": ""}
    word = w.word([("access", "specify an access-list associated with this group"),
                   ("auth", "authentication parameters for the user")], cr=True)
    if word == "auth":
        out["auth"] = w.word(_AUTH)
        out["auth_pw"] = w.take([("WORD", "authentication password for user")])
        word = w.word([("access", "specify an access-list associated with this group"),
                       ("priv", "encryption parameters for the user")], cr=True)
        if word == "priv":
            priv = w.word(_PRIV)
            if priv == "aes":
                bits = w.take([("128", "Use 128 bit AES algorithm for encryption"),
                               ("192", "Use 192 bit AES algorithm for encryption"),
                               ("256", "Use 256 bit AES algorithm for encryption")])
                if bits not in ("128", "192", "256"):
                    raise w.bad()
                priv = f"aes{bits}"
            out["priv"] = priv
            out["priv_pw"] = w.take([("WORD", "privacy password for user")])
            word = w.word([("access", "specify an access-list associated with this group")], cr=True)
    if word == "access":
        tok = w.take([("<1-99>", "Std IP accesslist allowing access"), ("WORD", "Access-list name")])
        out["access"] = _acl(w, tok)
        w.end()
    for key in ("auth_pw", "priv_pw"):
        if out[key] and len(out[key]) < MIN_PASSWORD:
            raise w.stop(f"% Password must be at least {MIN_PASSWORD} characters.")
    return out


def host_walk(w, negate: bool) -> dict:
    tok = w.take([("WORD", "IP address of SNMP notification host")])
    address = H.ip(tok or "")
    if address is None:
        raise w.bad()
    inform, version, level = False, "1", ""
    first = w.take([("WORD", "SNMPv1/v2c community string or SNMPv3 user name"),
                    ("informs", "Send Inform messages to this host"),
                    ("traps", "Send Trap messages to this host"),
                    ("version", "SNMP version to use for notification messages")]
                   + ([("<cr>", "")] if negate else []))
    if first is None:
        return {"address": str(address), "name": "", "inform": None}
    low = first.lower()
    if H.pick(low, ["informs", "traps"]) in ("informs", "traps") and len(low) >= 2:
        inform = H.pick(low, ["informs", "traps"]) == "informs"
        first = w.take([("WORD", "SNMPv1/v2c community string or SNMPv3 user name"),
                        ("version", "SNMP version to use for notification messages")])
        low = first.lower()
    if low == "version" or (len(low) >= 2 and "version".startswith(low)):
        version = w.word([("1", "Use SNMPv1"), ("2c", "Use SNMPv2c"), ("3", "Use SNMPv3")])
        if version == "3":
            level = w.word([("auth", "Use the SNMPv3 authNoPriv Security Level"),
                            ("noauth", "Use the SNMPv3 noAuthNoPriv Security Level"),
                            ("priv", "Use the SNMPv3 authPriv Security Level")])
        first = w.take([("WORD", "SNMPv1/v2c community string or SNMPv3 user name")])
    name = first
    if not name or len(name) > 32:
        raise w.bad()
    if w.i < len(w.tokens):
        w.rest("LINE", "Notification types")       # snmp, config, ...: all are sent
    if inform and version == "1" and not negate:
        raise w.stop("% SNMPv1 does not support informs")
    return {"address": str(address), "name": name, "inform": inform, "version": version,
            "level": level}


def traps_walk(w, negate: bool) -> dict:
    kinds: list[str] = []
    while True:
        word = w.word([("config", "Enable SNMP config traps"), ("snmp", "Enable SNMP traps")], cr=True)
        if word is None:
            break
        if word == "config":
            kinds.append("config")
            continue
        picked = []
        while True:
            sub = w.word(_TRAP_WORDS + [("config", "Enable SNMP config traps")], cr=True)
            if sub is None or sub == "config":
                if sub == "config":
                    kinds.append("config")
                break
            picked.append(sub)
        kinds += picked or ["authentication", "linkdown", "linkup", "coldstart", "warmstart"]
    return {"kinds": kinds or list(S.TRAP_KINDS)}


def source_walk(w, negate: bool, names: list[str]) -> dict:
    if negate:
        if w.i < len(w.tokens):
            w.rest("LINE", "Interface")
        return {}
    name = H.interface(w, names)
    w.end()
    return {"interface": name}


def show_snmp_walk(w) -> dict:
    choices = [("community", "show snmp communities"), ("engineID", "show local and remote SNMP engine IDs"),
               ("group", "show SNMPv3 groups"), ("host", "show snmp notification recipient(s)"),
               ("user", "show snmpv3 users"), ("view", "show snmp views")]
    tok = w.take(choices + [CR])
    if tok is None:
        return {"what": ""}
    words = {k.lower(): k for k, _ in choices}         # engineID is mixed case
    found = H.pick(tok, list(words))
    if found is None:
        raise w.bad()
    w.end()
    return {"what": words[found]}


# ---------------------------------------------------------------------------
# Trees (grafted in cli/trees.py)
# ---------------------------------------------------------------------------

def _leaf(keyword: str, help_str: str, walker, what: str, depth: int) -> Cmd:
    return Cmd(keyword, help_str,
               handler=lambda s, t: s._snmp_run(t, walker, depth, what),
               arg_help=lambda s, t, i: _walk(lambda w: walker(s, w), t, i, False))


def global_cmds(negate: bool) -> list[Cmd]:
    d = 3 if negate else 2
    n = negate
    return [Cmd("snmp-server", "Modify SNMP engine parameters", children=[
        _leaf("community", "Enable SNMP; set community string and access privs",
              lambda s, w, n=n: community_walk(w, n), "community", d),
        _leaf("contact", "Text for mib object sysContact",
              lambda s, w, n=n: text_walk(w, n, "identification of the contact person for this managed node"),
              "contact", d),
        Cmd("enable", "Enable SNMP Traps or Informs", children=[
            _leaf("traps", "Enable SNMP Traps", lambda s, w, n=n: traps_walk(w, n), "traps", d + 1),
        ]),
        _leaf("group", "Define a User Security Model group",
              lambda s, w, n=n: group_walk(w, n), "group", d),
        _leaf("host", "Specify hosts to receive SNMP notifications",
              lambda s, w, n=n: host_walk(w, n), "host", d),
        _leaf("location", "Text for mib object sysLocation",
              lambda s, w, n=n: text_walk(w, n, "The physical location of this node"), "location", d),
        _leaf("trap-source", "Assign an interface for the source address of all traps",
              lambda s, w, n=n: source_walk(w, n, s._ntp_iface_names()), "trap-source", d),
        _leaf("user", "Define a user who can access the SNMP engine",
              lambda s, w, n=n: user_walk(w, n), "user", d),
        _leaf("view", "Define an SNMPv2 MIB view", lambda s, w, n=n: view_walk(w, n), "view", d),
    ])]


def show_cmds() -> list[Cmd]:
    return [_leaf("snmp", "snmp statistics", lambda s, w: show_snmp_walk(w), "show", 2)]


def snmp_running_config(config) -> list[str]:
    """The snmp-server lines (after logging, as on IOS); users are never shown."""
    from simulator_core.naming import long_name
    snmp = config.snmp
    lines: list[str] = []
    for name, g in snmp.groups.items():
        line = f"snmp-server group {name} v3 {g.level}"
        for key in ("read", "write", "notify"):
            if getattr(g, key):
                line += f" {key} {getattr(g, key)}"
        if g.acl:
            line += f" access {g.acl}"
        lines.append(line)
    for name, entries in snmp.views.items():
        for oid, included in entries:
            lines.append(f"snmp-server view {name} {oid} {'included' if included else 'excluded'}")
    for name, c in snmp.communities.items():
        line = f"snmp-server community {name}" + (f" view {c.view}" if c.view else "")
        line += " RW" if c.rw else " RO"
        lines.append(line + (f" {c.acl}" if c.acl else ""))
    if snmp.trap_source:
        lines.append(f"snmp-server trap-source {long_name(snmp.trap_source)}")
    if snmp.location:
        lines.append(f"snmp-server location {snmp.location}")
    if snmp.contact:
        lines.append(f"snmp-server contact {snmp.contact}")
    snmp_kinds = [k for k in ("authentication", "linkdown", "linkup", "coldstart", "warmstart")
                  if k in snmp.traps]
    if snmp_kinds:
        lines.append("snmp-server enable traps snmp " + " ".join(snmp_kinds))
    if "config" in snmp.traps:
        lines.append("snmp-server enable traps config")
    for h in snmp.hosts:
        line = f"snmp-server host {h.address}" + (" informs" if h.inform else "")
        if h.version != "1":
            line += f" version {h.version}" + (f" {h.level}" if h.version == "3" else "")
        lines.append(f"{line} {h.name}")
    return lines


_SECRET_LINE = re.compile(r"(?i)^(\s*snmp-server\s+user\s+\S+\s+\S+\s+v3\s+.*?)\b(auth\s+\S+\s+)(\S+)"
                          r"((?:\s+priv\s+\S+(?:\s+(?:128|192|256))?\s+)(\S+))?")


def mask_snmp_passwords(line: str) -> str:
    """A v3 user's passwords, hidden (command history, accounting)."""
    m = _SECRET_LINE.match(line)
    if not m:
        return line
    out = m.group(1) + m.group(2) + "****"
    if m.group(4):
        out += m.group(4)[: len(m.group(4)) - len(m.group(5))] + "****"
    return out + line[m.end():]


# ---------------------------------------------------------------------------
# Handlers (mixed into CLISession)
# ---------------------------------------------------------------------------

class SnmpCommands:

    def _snmp_run(self, tokens: list[str], walker, depth: int, what: str) -> str:
        negate = tokens[0].lower() == "no"
        cmd = _walk(lambda w: walker(self, w), tokens, depth, True)
        if isinstance(cmd, str):
            return cmd
        if isinstance(cmd, list):
            return "% Incomplete command."
        config = self._get_config()
        owner = self._get_router() or self._get_switch()
        if config is None or owner is None:
            return "% Not supported on this device."
        snmp = config.snmp
        if what == "show":
            return self._snmp_show(owner, snmp, cmd["what"])
        if what == "community":
            if negate:
                snmp.communities.pop(cmd["name"], None)
            else:
                snmp.communities[cmd["name"]] = SnmpCommunity(view=cmd["view"], rw=cmd["rw"], acl=cmd["acl"])
        elif what in ("location", "contact"):
            setattr(snmp, what, "" if negate else cmd["text"])
        elif what == "view":
            if negate and not cmd["oid"]:
                entries = []                            # no snmp-server view V: the whole view
            else:
                entries = [e for e in snmp.views.get(cmd["name"], []) if e[0] != cmd["oid"]]
            if not negate:
                entries.append((cmd["oid"], cmd["included"]))
            if entries:
                snmp.views[cmd["name"]] = entries
            else:
                snmp.views.pop(cmd["name"], None)
        elif what == "group":
            if negate:
                snmp.groups.pop(cmd["name"], None)
            else:
                snmp.groups[cmd["name"]] = SnmpGroup(level=cmd["level"], read=cmd["read"], write=cmd["write"],
                                                     notify=cmd["notify"], acl=cmd["access"])
        elif what == "user":
            if negate:
                snmp.users.pop(cmd["name"], None)
                return ""
            snmp.users[cmd["name"]] = SnmpUser(
                group=cmd["group"], auth=cmd["auth"],
                auth_hash=S.key_hash(cmd["auth"], cmd["auth_pw"]) if cmd["auth"] else "",
                priv=cmd["priv"], priv_hash=S.key_hash(cmd["priv"], cmd["priv_pw"]) if cmd["priv"] else "",
                acl=cmd["access"])
        elif what == "host":
            def same(h):
                return h.address == cmd["address"] and (not cmd["name"] or h.name == cmd["name"]) \
                    and (cmd["inform"] is None or h.inform == cmd["inform"])
            kept = [h for h in snmp.hosts if not same(h)]
            if not negate:
                kept.append(SnmpHost(address=cmd["address"], name=cmd["name"], version=cmd["version"],
                                     level=cmd["level"], inform=cmd["inform"]))
            snmp.hosts = kept
        elif what == "traps":
            if negate:
                snmp.traps = [k for k in snmp.traps if k not in cmd["kinds"]]
            else:
                snmp.traps = [k for k in S.TRAP_KINDS if k in snmp.traps or k in cmd["kinds"]]
        elif what == "trap-source":
            snmp.trap_source = "" if negate else cmd["interface"]
        return ""

    # -- show ------------------------------------------------------------

    def _snmp_show(self, owner, snmp, what: str) -> str:
        if not snmp.enabled:
            return "%SNMP agent not enabled"
        if what == "engineID":
            return (f"Local SNMP engineID: {S.engine_id(owner)}\n"
                    "Remote Engine ID          IP-addr    Port")
        if what == "community":
            out = []
            for name in snmp.communities:
                out += [f"Community name: {name}", f"Community Index: {name}",
                        f"Community SecurityName: {name}", "storage-type: nonvolatile\t active", ""]
            return "\n".join(out).rstrip()
        if what == "user":
            out = []
            for name, u in snmp.users.items():
                out += [f"User name: {name}", f"Engine ID: {S.engine_id(owner)}",
                        "storage-type: nonvolatile\t active",
                        f"Authentication Protocol: {u.auth.upper() or 'None'}",
                        f"Privacy Protocol: {u.priv.upper().replace('AES', 'AES') or 'None'}",
                        f"Group-name: {u.group}", ""]
            return "\n".join(out).rstrip()
        if what == "group":
            out = []
            for name, g in snmp.groups.items():
                out += [f"groupname: {name:<33}security model:v3 {g.level}",
                        f"contextname: {'<no context specified>':<31}storage-type: nonvolatile",
                        f"readview : {g.read or 'v1default':<33}writeview: {g.write or '<no writeview specified>'}",
                        f"notifyview: {g.notify or '<no notifyview specified>'}",
                        "row status: active" + (f"\taccess-list: {g.acl}" if g.acl else ""), ""]
            return "\n".join(out).rstrip()
        if what == "view":
            return "\n".join(f"{name} {oid} - {'included' if inc else 'excluded'} nonvolatile active"
                             for name, entries in snmp.views.items() for oid, inc in entries)
        if what == "host":
            out = []
            for h in snmp.hosts:
                model = {"1": "v1", "2c": "v2c", "3": f"v3 {h.level}"}[h.version]
                out += [f"Notification host: {h.address}\tudp-port: {S.TRAP_PORT}\t"
                        f"type: {'inform' if h.inform else 'trap'}",
                        f"user: {h.name}\tsecurity model: {model}", ""]
            return "\n".join(out).rstrip()
        rt = S.runtime(owner)
        c = rt.counters.get
        out = [f"Chassis: {S.engine_id(owner)[-12:]}"]
        if snmp.contact:
            out.append(f"Contact: {snmp.contact}")
        if snmp.location:
            out.append(f"Location: {snmp.location}")
        out += [
            f"{c('in', 0)} SNMP packets input",
            f"    {c('bad_version', 0)} Bad SNMP version errors",
            f"    {c('bad_community', 0)} Unknown community name",
            f"    {c('bad_use', 0)} Illegal operation for community name supplied",
            "    0 Encoding errors",
            f"    {c('in_vars', 0)} Number of requested variables",
            f"    {c('altered', 0)} Number of altered variables",
            f"    {c('in_get', 0)} Get-request PDUs",
            f"    {c('in_getnext', 0)} Get-next PDUs",
            f"    {c('in_set', 0)} Set-request PDUs",
            "    0 Input queue packet drops (Maximum queue size 1000)",
            f"{c('out', 0)} SNMP packets output",
            "    0 Too big errors (Maximum packet size 1500)",
            f"    {c('out_noSuchName', 0)} No such name errors",
            f"    {c('out_badValue', 0)} Bad values errors",
            "    0 General errors",
            f"    {c('out_response', 0) + c('out_report', 0)} Response PDUs",
            f"    {c('out_trap', 0) + c('out_trap2', 0) + c('out_inform', 0)} Trap PDUs",
        ]
        if snmp.users or rt.usm:
            u = rt.usm.get
            out += ["", "SNMP USM statistics:",
                    f"    {u('unsupported', 0)} Unsupported security levels",
                    f"    {u('unknown_user', 0)} Unknown user names",
                    f"    {u('wrong_digest', 0)} Wrong digests",
                    f"    {u('decryption', 0)} Decryption errors"]
        if snmp.hosts:
            out += ["", "SNMP logging: enabled"]
            for h in snmp.hosts:
                st = rt.hosts.get((h.address, h.inform))
                sent, dropped = (st.sent, st.dropped) if st else (0, 0)
                out.append(f"    Logging to {h.address}.{S.TRAP_PORT}, 0/10, {sent} sent, {dropped} dropped.")
        else:
            out += ["", "SNMP logging: disabled"]
        return "\n".join(out)

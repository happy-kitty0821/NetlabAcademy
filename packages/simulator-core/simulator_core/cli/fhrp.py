"""
First hop redundancy commands (l3/fhrp.py)::

    interface ...
      standby version {1 | 2}
      standby [<grp>] ip [A.B.C.D [secondary]]
      standby [<grp>] ipv6 {autoconfig | FE80::x | X:X::X/len}
      standby [<grp>] priority <0-255>
      standby [<grp>] preempt [delay minimum <0-3600>]
      standby [<grp>] timers [msec] <hello> [msec] <hold>
      standby [<grp>] authentication {WORD | text WORD | md5 key-string WORD}
      standby [<grp>] name WORD
      standby [<grp>] track {<obj> [decrement <n>] | <interface> [<n>]}
      vrrp <grp> {ip | priority | preempt | timers advertise | authentication | track | description}
      vrrp <grp> address-family {ipv4 | ipv6}       (VRRPv3) -> (config-if-vrrp)#
        address ... | priority | preempt | timers advertise <msec> | track | description
      glbp <grp> {ip | priority | preempt | timers | load-balancing | weighting | authentication | name}
    track <1-1000> interface <interface> {line-protocol | ip routing}   -> (config-track)#
    fhrp version vrrp v3
    show standby [brief | <interface> [<grp>] [brief]]
    show vrrp [brief | all | interface <interface> [brief]]
    show glbp [brief | <interface> [<grp>] [brief]]
    show track [<1-1000>] [brief]

Each command's words are parsed by one walker, used both to run it and for
IOS ``?`` help at every position (cli/arghelp.py).  The VRRPv3 and track
sub-modes reuse ROUTER_CONFIG with ``current_router = ("vrrp", key)`` or
``("track", N)``, as RA guard policies do.
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv6Address
from typing import Optional

from simulator_core.cli import arghelp as H
from simulator_core.cli.engine import CR, CLIMode, Cmd, _invalid_at
from simulator_core.l3 import fhrp as F
from simulator_core.naming import long_name, short_name


class _Incomplete(Exception):
    pass


class _Walk(H.Walk):
    """A walk that also runs the command: at the end of the words, <cr> ends it."""

    def __init__(self, tokens: list[str], start: int, execute: bool) -> None:
        super().__init__(tokens, start)
        self.execute = execute

    def offer(self, choices):
        if self.i >= len(self.tokens):
            if self.execute:
                if CR in choices:
                    return None
                raise _Incomplete()
            raise H._Ask(choices)
        return self.tokens[self.i]

    def take(self, choices):
        tok = self.offer(choices)
        if tok is not None:
            self.i += 1
        return tok

    def end(self, choices=None) -> None:
        tok = self.offer(choices or [CR])
        if tok is None:
            return
        self.i += 1
        raise self.bad()

    def word(self, choices, cr: bool = False) -> Optional[str]:
        """A keyword among *choices* (full word), or None at the end when <cr> may end it."""
        tok = self.take(list(choices) + ([CR] if cr else []))
        if tok is None:
            return None
        found = H.pick(tok, [k for k, _ in choices if not k.startswith("<") and not k[:1].isupper()])
        if found is None:
            raise self.bad()
        return found

    def num(self, label: str, text: str, lo: int, hi: int, cr: bool = False) -> Optional[int]:
        tok = self.take([(label, text)] + ([CR] if cr else []))
        if tok is None:
            return None
        if not tok.isdigit() or not lo <= int(tok) <= hi:
            raise self.bad()
        return int(tok)

    def rest(self, label: str, text: str) -> str:
        """The rest of the line (a description)."""
        self.offer([(label, text)])
        words = self.tokens[self.i:]
        self.i = len(self.tokens)
        return " ".join(words)


def _walk(walker, tokens: list[str], start: int, execute: bool):
    w = _Walk(tokens, start, execute)
    try:
        result = walker(w)
    except H._Ask as ask:
        return ask.choices
    except H._Stop as stop:
        return str(stop)
    except _Incomplete:
        return "% Incomplete command."
    return result if execute else [CR]


def _iface_choices(names: list[str]) -> list:
    types = sorted({H._iface_type(n) for n in names})
    return [(t, H._IFACE_TYPE_HELP.get(t, f"{t} interface")) for t in types]


def _ip4(w: _Walk, tok: str) -> IPv4Address:
    addr = H.ip(tok)
    if addr is None:
        raise w.bad()
    return addr


def _ip6(text: str) -> Optional[IPv6Address]:
    try:
        return IPv6Address(text)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Grammar
# ---------------------------------------------------------------------------

_HSRP_GROUP_WORDS = [
    ("authentication", "Authentication"),
    ("ip", "Enable HSRP IPv4 and set the virtual IP address"),
    ("ipv6", "Enable HSRP IPv6"),
    ("name", "Redundancy name string"),
    ("preempt", "Overthrow lower priority Active routers"),
    ("priority", "Priority level"),
    ("timers", "Hello and hold timers"),
    ("track", "Priority tracking"),
]
_TRACK_HELP = ("<1-1000>", "Tracked object number")


def _preempt(w: _Walk, negate: bool) -> int:
    """``preempt [delay minimum <0-3600>]``: the delay (0 when none)."""
    if w.word([("delay", "Wait before preempting")], cr=True) is None:
        return 0
    if w.word([("minimum", "Delay at least this long")], cr=negate) is None:
        return 0
    delay = w.num("<0-3600>", "Number of seconds for minimum delay", 0, 3600, cr=negate)
    w.end()
    return delay or 0


def _timers(w: _Walk, hello_rng: tuple, hold_rng: tuple) -> tuple:
    """``[msec] <hello> [msec] <hold>``: (hello s, hold s, hello msec, hold msec)."""
    out = []
    for (lo, hi, text), (mlo, mhi) in zip((hello_rng, hold_rng), ((15, 999), (50, 3000))):
        tok = w.take([(f"<{lo}-{hi}>", text), ("msec", f"Specify {text.split()[0].lower()} interval in milliseconds")])
        if tok.isdigit():
            if not lo <= int(tok) <= hi:
                raise w.bad()
            out.append((float(tok), False))
        elif H.pick(tok, ["msec"]) == "msec":
            n = w.num(f"<{mlo}-{mhi}>", f"{text.split()[0]} interval in milliseconds", mlo, mhi)
            out.append((n / 1000.0, True))
        else:
            raise w.bad()
    w.end()
    return (out[0][0], out[1][0], out[0][1], out[1][1])


def _auth(w: _Walk, negate: bool, plain: bool = True) -> Optional[tuple]:
    choices = ([("WORD", "Plain text authentication string (8 chars max)")] if plain else []) + [
        ("md5", "Use MD5 authentication"), ("text", "Plain text authentication")]
    tok = w.take(choices + ([CR] if negate else []))
    if tok is None:
        return None
    kind = H.pick(tok, ["md5", "text"])
    if kind == "text":
        key = w.take([("WORD", "Plain text authentication string (8 chars max)")] + ([CR] if negate else []))
        w.end()
        return ("text", key or "")
    if kind == "md5":
        w.word([("key-string", "Set key string")])
        key = w.take([("WORD", "Key string (64 chars max)")] + ([CR] if negate else []))
        w.end()
        return ("md5", key or "")
    if not plain:
        raise w.bad()
    w.end()
    return ("plain", tok)


def _track(w: _Walk, negate: bool, names: list[str], legacy: bool, hi: int = 255) -> F.TrackRef:
    choices = [_TRACK_HELP]
    if legacy:
        choices += _iface_choices(names)
    tok = w.offer(choices)
    if tok.isdigit():
        w.i += 1
        if not 1 <= int(tok) <= 1000:
            raise w.bad()
        ref = F.TrackRef(obj=int(tok))
        if w.word([("decrement", "Priority decrement")], cr=True) is None:
            return ref
        ref.decrement = w.num(f"<1-{hi}>", "Decrement value", 1, hi, cr=negate)
        w.end()
        return ref
    if not legacy:
        raise H._Stop(_invalid_at(" ".join(w.tokens[:w.i + 1]), tok))
    name = H.interface(w, names)
    ref = F.TrackRef(iface=name)
    ref.decrement = w.num(f"<1-{hi}>", "Priority decrement", 1, hi, cr=True)
    w.end()
    return ref


def standby_walk(w: _Walk, negate: bool, max_group: int, names: list[str]) -> dict:
    top = [(f"<0-{max_group}>", "group number")] + _HSRP_GROUP_WORDS + [("version", "HSRP version")]
    tok = w.take(sorted(top) + ([CR] if negate else []))
    if tok is None:
        return {"op": "all"}
    group = 0
    explicit = False
    if tok.isdigit():
        if int(tok) > max_group:
            raise w.bad()
        group, explicit = int(tok), True
        tok = w.take(_HSRP_GROUP_WORDS + ([CR] if negate else []))
        if tok is None:
            return {"op": "group", "group": group}
    words = [k for k, _ in (_HSRP_GROUP_WORDS if explicit else top) if not k.startswith("<")]
    kw = H.pick(tok, words)
    if kw is None:
        raise w.bad()
    cmd = {"op": kw, "group": group}
    if kw == "version":
        cmd["value"] = w.num("<1-2>", "Version number", 1, 2, cr=negate)
        w.end()
    elif kw == "ip":
        tok = w.take([("A.B.C.D", "Virtual IP address"), CR])
        cmd["addr"] = None if tok is None else _ip4(w, tok)
        cmd["secondary"] = False
        if tok is not None:
            if w.word([("secondary", "Make this IP address a secondary virtual IP address")], cr=True):
                cmd["secondary"] = True
            w.end()
    elif kw == "ipv6":
        tok = w.take([("X:X:X:X::X", "IPv6 link-local address"),
                      ("X:X:X:X::X/<0-128>", "IPv6 prefix"),
                      ("autoconfig", "Obtain address using autoconfiguration")] + ([CR] if negate else []))
        if tok is None:
            cmd["v6"] = None
        elif H.pick(tok, ["autoconfig"]) == "autoconfig":
            cmd["v6"] = "autoconfig"
        else:
            addr, _, plen = tok.partition("/")
            a = _ip6(addr)
            if a is None or (plen and (not plen.isdigit() or int(plen) > 128)):
                raise w.bad()
            if not plen and not a.is_link_local:
                raise H._Stop("% Link-local address must be specified")
            cmd["v6"] = (a, int(plen)) if plen else a
        w.end()
    elif kw == "priority":
        cmd["value"] = w.num("<0-255>", "Priority value", 0, 255, cr=negate)
        w.end()
    elif kw == "preempt":
        cmd["delay"] = _preempt(w, negate)
    elif kw == "timers":
        cmd["timers"] = None if negate and w.i >= len(w.tokens) else _timers(
            w, (1, 254, "Hello interval in seconds"), (1, 255, "Hold time in seconds"))
    elif kw == "authentication":
        cmd["auth"] = _auth(w, negate)
    elif kw == "name":
        cmd["name"] = w.take([("WORD", "name string")] + ([CR] if negate else []))
        w.end()
    elif kw == "track":
        cmd["track"] = _track(w, negate, names, legacy=True)
    return cmd


def vrrp_walk(w: _Walk, negate: bool, v3: bool, names: list[str]) -> dict:
    group = w.num("<1-255>", "Group number", 1, 255, cr=False)
    if v3:
        choices = [("address-family", "Enter Address Family command mode")]
    else:
        choices = [("authentication", "Authentication string"),
                   ("description", "Group specific description"),
                   ("ip", "Enable Virtual Router Redundancy Protocol (VRRP) for IP"),
                   ("preempt", "Enable preemption of lower priority Master"),
                   ("priority", "Priority of this VRRP group"),
                   ("timers", "Set the VRRP timers"),
                   ("track", "Event Tracking")]
    kw = w.word(choices, cr=negate)
    if kw is None:
        return {"op": "group", "group": group}
    cmd = {"op": kw, "group": group}
    if kw == "address-family":
        fam = w.word([("ipv4", "IPv4 Address Family"), ("ipv6", "IPv6 Address Family")])
        cmd["family"] = 6 if fam == "ipv6" else 4
        w.end()
    elif kw == "description":
        cmd["text"] = None if negate and w.i >= len(w.tokens) else w.rest("LINE", "Up to 80 characters describing this group")
    elif kw == "ip":
        tok = w.take([("A.B.C.D", "VRRP group IP address")] + ([CR] if negate else []))
        cmd["addr"] = None if tok is None else _ip4(w, tok)
        cmd["secondary"] = False
        if tok is not None:
            if w.word([("secondary", "Specify an additional VRRP address for this group")], cr=True):
                cmd["secondary"] = True
            w.end()
    elif kw == "priority":
        cmd["value"] = w.num("<1-254>", "Priority level", 1, 254, cr=negate)
        w.end()
    elif kw == "preempt":
        cmd["delay"] = _preempt(w, negate)
    elif kw == "timers":
        w.word([("advertise", "Set the Advertisement timer")])
        if negate and w.i >= len(w.tokens):
            cmd["timers"] = None
        else:
            tok = w.take([("<1-255>", "Advertisement interval in seconds"),
                          ("msec", "Specify time in milliseconds")])
            if tok.isdigit() and 1 <= int(tok) <= 255:
                cmd["timers"] = (float(tok), 0.0, False, False)
            elif H.pick(tok, ["msec"]) == "msec":
                n = w.num("<50-999>", "Advertisement interval in milliseconds", 50, 999)
                cmd["timers"] = (n / 1000.0, 0.0, True, False)
            else:
                raise w.bad()
            w.end()
    elif kw == "authentication":
        cmd["auth"] = _auth(w, negate)
    elif kw == "track":
        cmd["track"] = _track(w, negate, names, legacy=False, hi=254)
    return cmd


def vrrp3_walk(w: _Walk, negate: bool, family: int, names: list[str]) -> dict:
    """The (config-if-vrrp)# commands."""
    kw = w.word([("address", "Primary or secondary address"),
                 ("description", "Group specific description"),
                 ("preempt", "Enable preemption of lower priority Master"),
                 ("priority", "Priority level"),
                 ("timers", "Set the timers"),
                 ("track", "Event Tracking")])
    cmd = {"op": kw}
    if kw == "address":
        if family == 6:
            tok = w.take([("X:X:X:X::X", "IPv6 link-local address"),
                          ("X:X:X:X::X/<0-128>", "IPv6 prefix")])
            addr, _, plen = tok.partition("/")
            a = _ip6(addr)
            if a is None or (plen and (not plen.isdigit() or int(plen) > 128)):
                raise w.bad()
            if plen:
                cmd["addr"], cmd["kind"] = (a, int(plen)), "global"
                w.end()
            else:
                if not a.is_link_local:
                    raise H._Stop("% Link-local address must be specified as primary")
                w.word([("primary", "Primary address")], cr=negate)
                cmd["addr"], cmd["kind"] = a, "primary"
                w.end()
        else:
            tok = w.take([("A.B.C.D", "IPv4 address")])
            cmd["addr"] = _ip4(w, tok)
            kind = w.word([("primary", "Primary address"), ("secondary", "Secondary address")], cr=True)
            cmd["kind"] = kind or "primary"
            w.end()
    elif kw == "description":
        cmd["text"] = None if negate and w.i >= len(w.tokens) else w.rest("LINE", "Up to 80 characters describing this group")
    elif kw == "priority":
        cmd["value"] = w.num("<1-254>", "Priority level", 1, 254, cr=negate)
        w.end()
    elif kw == "preempt":
        cmd["delay"] = _preempt(w, negate)
    elif kw == "timers":
        w.word([("advertise", "Set the advertisement timer")])
        if negate and w.i >= len(w.tokens):
            cmd["timers"] = None
        else:
            n = w.num("<100-40000>", "Advertisement interval in milliseconds", 100, 40000)
            cmd["timers"] = (n / 1000.0, 0.0, True, False)
            w.end()
    elif kw == "track":
        cmd["track"] = _track(w, negate, names, legacy=False, hi=254)
    return cmd


def glbp_walk(w: _Walk, negate: bool) -> dict:
    group = w.num("<0-1023>", "Group number", 0, 1023)
    kw = w.word([("authentication", "Authentication method"),
                 ("ip", "Enable group and set virtual IP address"),
                 ("load-balancing", "Load balancing method"),
                 ("name", "Redundancy name"),
                 ("preempt", "Overthrow lower priority designated routers"),
                 ("priority", "Priority level"),
                 ("timers", "Adjust GLBP timers"),
                 ("weighting", "Gateway weighting and tracking")], cr=negate)
    if kw is None:
        return {"op": "group", "group": group}
    cmd = {"op": kw, "group": group}
    if kw == "ip":
        tok = w.take([("A.B.C.D", "Virtual IP address"), CR])
        cmd["addr"] = None if tok is None else _ip4(w, tok)
        cmd["secondary"] = False
        if tok is not None:
            if w.word([("secondary", "Make this IP address a secondary virtual IP address")], cr=True):
                cmd["secondary"] = True
            w.end()
    elif kw == "priority":
        cmd["value"] = w.num("<1-255>", "Priority value", 1, 255, cr=negate)
        w.end()
    elif kw == "preempt":
        cmd["delay"] = _preempt(w, negate)
    elif kw == "timers":
        cmd["timers"] = None if negate and w.i >= len(w.tokens) else _timers(
            w, (1, 60, "Hello interval in seconds"), (1, 180, "Hold time in seconds"))
    elif kw == "load-balancing":
        cmd["value"] = w.word([("host-dependent", "Load balance equally, source MAC determines forwarder choice"),
                               ("round-robin", "Load balance equally using each forwarder in turn"),
                               ("weighted", "Load balance in proportion to forwarder weighting")], cr=negate)
        w.end()
    elif kw == "weighting":
        tok = w.take([("<1-254>", "Weighting maximum value"), ("track", "Interface tracking")]
                     + ([CR] if negate else []))
        if tok is None:
            cmd["max"] = None
        elif tok.isdigit():
            if not 1 <= int(tok) <= 254:
                raise w.bad()
            cmd["max"], cmd["lower"], cmd["upper"] = int(tok), None, None
            while True:
                kw2 = w.word([("lower", "Weighting lower threshold"), ("upper", "Weighting upper threshold")], cr=True)
                if kw2 is None:
                    break
                cmd[kw2] = w.num("<1-254>", f"Weighting {kw2} threshold", 1, 254)
        elif H.pick(tok, ["track"]) == "track":
            cmd["op"] = "weighting-track"
            cmd["track"] = _track(w, negate, [], legacy=False, hi=254)
        else:
            raise w.bad()
    elif kw == "authentication":
        cmd["auth"] = _auth(w, negate, plain=False)
    elif kw == "name":
        cmd["name"] = w.take([("WORD", "Redundancy name string")] + ([CR] if negate else []))
        w.end()
    return cmd


def track_walk(w: _Walk, negate: bool, names: list[str]) -> dict:
    num = w.num("<1-1000>", "Tracked object", 1, 1000)
    if negate:
        w.end()
        return {"number": num}
    w.word([("interface", "Select an interface to track")])
    name = H.interface(w, names)
    kind = w.word([("ip", "IP parameters"), ("line-protocol", "Track interface line-protocol")])
    if kind == "ip":
        w.word([("routing", "Track interface IP routing capability")])
        kind = "ip routing"
    w.end()
    return {"number": num, "interface": name, "kind": kind}


# ---------------------------------------------------------------------------
# Command trees
# ---------------------------------------------------------------------------

def _leaf(keyword: str, help_str: str, run, helper) -> Cmd:
    return Cmd(keyword, help_str, handler=run, arg_help=helper)


def iface_cmds(negate: bool, glbp: bool) -> list[Cmd]:
    n = negate
    cmds = [
        _leaf("standby", "HSRP interface configuration commands",
              lambda s, t, n=n: s._cmd_standby(t, n),
              lambda s, t, i, n=n: s._fhrp_help(t, i, "standby", n)),
        _leaf("vrrp", "VRRP Interface configuration commands",
              lambda s, t, n=n: s._cmd_vrrp(t, n),
              lambda s, t, i, n=n: s._fhrp_help(t, i, "vrrp", n)),
    ]
    if glbp:
        cmds.append(_leaf("glbp", "Gateway Load Balancing Protocol interface commands",
                          lambda s, t, n=n: s._cmd_glbp(t, n),
                          lambda s, t, i, n=n: s._fhrp_help(t, i, "glbp", n)))
    return cmds


def global_cmds(negate: bool, xe: bool) -> list[Cmd]:
    n = negate
    cmds = [_leaf("track", "Object tracking configuration commands",
                  lambda s, t, n=n: s._cmd_track(t, n),
                  lambda s, t, i, n=n: s._fhrp_help(t, i, "track", n))]
    if xe:
        cmds.append(Cmd("fhrp", "Configure First Hop Redundancy Protocol (FHRP)", children=[
            Cmd("version", "Configure version", children=[
                Cmd("vrrp", "VRRP version", children=[
                    Cmd("v3", "VRRP version 3", handler=lambda s, t, n=n: s._cmd_fhrp_version(n)),
                ]),
            ]),
        ]))
    return cmds


def show_cmds(glbp: bool) -> list[Cmd]:
    cmds = [
        _leaf("standby", "Hot standby protocol information",
              lambda s, t: s._cmd_show_fhrp(t, "standby"), lambda s, t, i: s._fhrp_show_help(t, i, "standby")),
        _leaf("vrrp", "VRRP information",
              lambda s, t: s._cmd_show_fhrp(t, "vrrp"), lambda s, t, i: s._fhrp_show_help(t, i, "vrrp")),
        _leaf("track", "Tracking information",
              lambda s, t: s._cmd_show_fhrp(t, "track"), lambda s, t, i: s._fhrp_show_help(t, i, "track")),
    ]
    if glbp:
        cmds.append(_leaf("glbp", "GLBP information",
                          lambda s, t: s._cmd_show_fhrp(t, "glbp"), lambda s, t, i: s._fhrp_show_help(t, i, "glbp")))
    return cmds


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------

_KEYWORD = {F.HSRP: "standby", F.VRRP: "vrrp", F.GLBP: "glbp"}


def _grp(g: F.Group) -> str:
    return "" if g.number == 0 and g.proto == F.HSRP else f" {g.number}"


def _timer_text(value: float, msec: bool) -> str:
    return f"msec {round(value * 1000)}" if msec else f"{value:g}"


def _auth_line(auth: tuple) -> str:
    kind, key = auth
    if kind == "md5":
        return f"authentication md5 key-string {key}"
    if kind == "text":
        return f"authentication text {key}"
    return f"authentication {key}"


def _track_line(ref: F.TrackRef) -> str:
    if ref.obj is not None:
        return f"track {ref.obj}" + (f" decrement {ref.decrement}" if ref.decrement is not None else "")
    return f"track {long_name(ref.iface)}" + (f" {ref.decrement}" if ref.decrement is not None else "")


def _preempt_line(g: F.Group) -> str:
    return "preempt" + (f" delay minimum {g.preempt_delay}" if g.preempt_delay else "")


def global_lines(owner) -> list[str]:
    st = F.peek(owner)
    if st is None:
        return []
    lines: list[str] = []
    for num in sorted(st.tracks):
        t = st.tracks[num]
        lines += [f"track {num} interface {long_name(t.interface)} {t.kind}", "!"]
    if st.vrrp_v3:
        lines += ["fhrp version vrrp v3", "!"]
    return lines


def iface_lines(owner, name: str) -> list[str]:
    st = F.peek(owner)
    if st is None:
        return []
    groups = sorted(st.on(name), key=lambda g: (F.PROTOCOLS.index(g.proto), g.number, g.family))
    lines: list[str] = []
    if st.hsrp_version.get(name) == 2:
        lines.append(" standby version 2")
    for g in groups:
        p = f" {_KEYWORD[g.proto]}{_grp(g)}"
        if g.proto == F.HSRP:
            if g.family == 6:
                if g.v6_autoconfig:
                    lines.append(f"{p} ipv6 autoconfig")
                elif g.vip is not None:
                    lines.append(f"{p} ipv6 {str(g.vip).upper()}")
                lines += [f"{p} ipv6 {str(a).upper()}/{n}" for a, n in g.v6_globals]
            else:
                if g.vip is not None or g.ip_enabled:
                    lines.append(f"{p} ip" + (f" {g.vip}" if g.vip is not None else ""))
                lines += [f"{p} ip {a} secondary" for a in g.secondary]
        elif g.proto == F.VRRP and g.version == 3:
            fam = "ipv6" if g.family == 6 else "ipv4"
            lines.append(f"{p} address-family {fam}")
            if g.description:
                lines.append(f"  description {g.description}")
            if g.vip is not None:
                lines.append(f"  address {str(g.vip).upper() if g.family == 6 else g.vip} primary")
            lines += [f"  address {a} secondary" for a in g.secondary]
            lines += [f"  address {str(a).upper()}/{n}" for a, n in g.v6_globals]
            if g.timers_cfg is not None:
                lines.append(f"  timers advertise {round(g.timers_cfg[0] * 1000)}")
            if g.priority_cfg is not None:
                lines.append(f"  priority {g.priority_cfg}")
            if g.preempt_cfg is False:
                lines.append("  no preempt")
            elif g.preempt_delay:
                lines.append(f"  {_preempt_line(g)}")
            lines += [f"  {_track_line(r)}" for r in g.tracks]
            lines.append("  exit-vrrp")
            continue
        elif g.proto == F.VRRP:
            if g.description:
                lines.append(f"{p} description {g.description}")
            if g.vip is not None:
                lines.append(f"{p} ip {g.vip}")
            lines += [f"{p} ip {a} secondary" for a in g.secondary]
        else:
            if g.vip is not None or g.ip_enabled:
                lines.append(f"{p} ip" + (f" {g.vip}" if g.vip is not None else ""))
            lines += [f"{p} ip {a} secondary" for a in g.secondary]
        if g.timers_cfg is not None:
            hello, hold, hm, om = g.timers_cfg
            if g.proto == F.VRRP:
                lines.append(f"{p} timers advertise {_timer_text(hello, hm)}")
            else:
                lines.append(f"{p} timers {_timer_text(hello, hm)} {_timer_text(hold, om)}")
        if g.priority_cfg is not None:
            lines.append(f"{p} priority {g.priority_cfg}")
        if g.proto == F.VRRP:
            if g.preempt_cfg is False:
                lines.append(f" no vrrp {g.number} preempt")
            elif g.preempt_delay:
                lines.append(f"{p} {_preempt_line(g)}")
        elif g.preempt:
            lines.append(f"{p} {_preempt_line(g)}")
        if g.proto == F.GLBP:
            if g.weighting_max != F.GLBP_WEIGHTING or g.lower is not None or g.upper is not None:
                lines.append(f"{p} weighting {g.weighting_max}"
                             + (f" lower {g.lower}" if g.lower is not None else "")
                             + (f" upper {g.upper}" if g.upper is not None else ""))
            if g.load_balancing != "round-robin":
                lines.append(f"{p} load-balancing {g.load_balancing}")
        if g.auth is not None:
            lines.append(f"{p} {_auth_line(g.auth)}")
        if g.name:
            lines.append(f"{p} name {g.name}")
        if g.proto == F.GLBP:
            lines += [f"{p} weighting {_track_line(r)}" for r in g.tracks]
        else:
            lines += [f"{p} {_track_line(r)}" for r in g.tracks]
    return lines



# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

def _hms(seconds: float) -> str:
    from simulator_core.cli.ospf import hms
    return hms(seconds)


def _secs(value: float) -> str:
    return f"{max(value, 0.0):.3f}"


class FhrpCommands:
    """HSRP, VRRP, GLBP and track commands (mixed into ``CLISession``)."""

    # ── helpers ─────────────────────────────────────────────────────────────

    def _fhrp_owner(self):
        return self._route_owner()

    def _fhrp_xe(self) -> bool:
        """IOS-XE (ISR 4331, ASR 1001-X, Catalyst 9000): VRRPv3 is available."""
        if self._is_router_device():
            return bool(self._router_platform().ios_xe)
        device = self.simulation.topology.devices.get(self.device_id)
        return bool(device is not None and device.supports_l3_routing)

    def _fhrp_glbp(self) -> bool:
        """GLBP runs on routers; Catalyst 9000 switches do not have it."""
        return self._is_router_device()

    def _fhrp_iface(self):
        device = self.simulation.topology.devices.get(self.device_id)
        return device.interfaces.get(self.current_iface or "") if device is not None else None

    def _fhrp_names(self) -> list[str]:
        device = self.simulation.topology.devices.get(self.device_id)
        return list(device.interfaces) if device is not None else []

    def _fhrp_l3_iface(self, tokens: list[str]) -> Optional[str]:
        """An error when the current interface cannot run a group (a switchport), else None."""
        iface = self._fhrp_iface()
        if iface is None:
            return "% No interface selected"
        if self._get_switch() is not None and not (iface.is_svi or iface.is_routed_port):
            return _invalid_at(tokens[0] if tokens[0] != "no" else " ".join(tokens[:2]),
                               tokens[0] if tokens[0] != "no" else tokens[1])
        if iface.is_loopback:
            return f"% {tokens[1] if tokens[0] == 'no' else tokens[0]} is not supported on loopback interfaces"
        return None

    def _fhrp_changed(self) -> None:
        self.simulation.run_fhrp(exchange=False)

    def _fhrp_start(self, tokens: list[str], negate: bool) -> int:
        return 2 if negate else 1

    def _fhrp_help(self, tokens: list[str], start: int, kind: str, negate: bool):
        names = self._fhrp_names()
        if kind == "standby":
            st = F.peek(self._fhrp_owner())
            version = st.hsrp_version.get(self.current_iface or "", 1) if st else 1
            return _walk(lambda w: standby_walk(w, negate, 4095 if version == 2 else 255, names),
                         tokens, start, False)
        if kind == "vrrp":
            st = F.peek(self._fhrp_owner())
            v3 = bool(st and st.vrrp_v3)
            return _walk(lambda w: vrrp_walk(w, negate, v3, names), tokens, start, False)
        if kind == "glbp":
            return _walk(lambda w: glbp_walk(w, negate), tokens, start, False)
        if kind == "vrrp3":
            fam = self.current_router[1][3]
            return _walk(lambda w: vrrp3_walk(w, negate, fam, names), tokens, start, False)
        return _walk(lambda w: track_walk(w, negate, names), tokens, start, False)

    def _fhrp_group(self, st: F.FhrpState, proto: str, number: int, family: Optional[int] = None,
                    create: bool = True):
        """The group on the current interface (an IPv4 group unless it exists as IPv6)."""
        name = self.current_iface
        g = None
        for fam in ((family,) if family else (4, 6)):
            g = st.find(proto, name, number, fam)
            if g is not None:
                break
        if g is None and create:
            fam = family or 4
            g = F.Group(proto=proto, number=number, iface=name, family=fam,
                        version=(2 if fam == 6 else st.hsrp_version.get(name, 1)) if proto == F.HSRP
                        else (3 if st.vrrp_v3 else 2) if proto == F.VRRP else 1)
            st.groups[g.key] = g
        return g

    def _fhrp_restart(self, owner, g: F.Group) -> None:
        """The group's addresses changed: it starts over (resigning first)."""
        sim = self.simulation
        t = sim.lab_time
        if g.state != F.INIT:
            st = F.state_of(owner)
            sim._fhrp_sent = False
            was = g.state
            F._set_state(sim, owner, st, g, F.INIT, t)
            if was in (F.ACTIVE, F.MASTER, F.STANDBY) or g.proto == F.GLBP:
                F._resign(sim, owner, g, t)
        F._reset(g)

    def _fhrp_remove(self, owner, st: F.FhrpState, g: F.Group) -> None:
        self._fhrp_restart(owner, g)
        st.groups.pop(g.key, None)

    def _fhrp_vip_check(self, owner, st: F.FhrpState, g: F.Group, addr: IPv4Address, proto_name: str):
        iface = self._fhrp_iface()
        if iface.ip_config is None or addr not in iface.ip_config.network:
            return "% Warning: address is not within a subnet on this interface"
        if proto_name != "VRRP" and addr == iface.ip_config.address:
            return "% Address cannot equal interface IP address."
        for other in st.on(self.current_iface):
            if other is not g and other.family == 4 and addr in other.virtual_addresses():
                return f"% Address {addr} in group {other.number} already assigned"
        return None

    def _fhrp_add_track(self, g: F.Group, ref: F.TrackRef, negate: bool) -> None:
        same = [r for r in g.tracks if (r.obj, r.iface) == (ref.obj, ref.iface)]
        for r in same:
            g.tracks.remove(r)
        if not negate:
            g.tracks.append(ref)

    # ── standby ─────────────────────────────────────────────────────────────

    def _cmd_standby(self, tokens: list[str], negate: bool) -> str:
        err = self._fhrp_l3_iface(tokens)
        if err:
            return err
        owner = self._fhrp_owner()
        st = F.state_of(owner)
        name = self.current_iface
        version = st.hsrp_version.get(name, 1)
        cmd = _walk(lambda w: standby_walk(w, negate, 4095 if version == 2 else 255, self._fhrp_names()),
                    tokens, self._fhrp_start(tokens, negate), True)
        if isinstance(cmd, str):
            return cmd
        op = cmd["op"]
        if op == "all":
            for g in [g for g in st.on(name) if g.proto == F.HSRP]:
                self._fhrp_remove(owner, st, g)
            st.hsrp_version.pop(name, None)
            self._fhrp_changed()
            return ""
        if op == "version":
            new = 1 if negate else cmd["value"]
            groups = [g for g in st.on(name) if g.proto == F.HSRP]
            if new == 1 and any(g.family == 6 for g in groups):
                return "% IPv6 groups require HSRP version 2"
            if new == 1 and any(g.number > 255 for g in groups):
                return "% Group numbers above 255 require HSRP version 2"
            if new != version:
                for g in groups:
                    self._fhrp_restart(owner, g)
                    if g.family == 4:
                        g.version = new
                if new == 2:
                    st.hsrp_version[name] = 2
                else:
                    st.hsrp_version.pop(name, None)
            self._fhrp_changed()
            return ""
        number = cmd["group"]
        if op == "group":
            g = self._fhrp_group(st, F.HSRP, number, create=False)
            if g is not None:
                self._fhrp_remove(owner, st, g)
                self._fhrp_changed()
            return ""
        if op == "ip":
            g4 = st.find(F.HSRP, name, number, 4)
            if st.find(F.HSRP, name, number, 6) is not None:
                return f"% Group {number} is an IPv6 group"
            if negate:
                if g4 is not None:
                    if cmd["addr"] is not None and cmd["addr"] in g4.secondary:
                        g4.secondary.remove(cmd["addr"])
                    else:
                        self._fhrp_restart(owner, g4)
                        g4.vip = None
                        g4.ip_enabled = False
                        g4.secondary.clear()
                self._fhrp_changed()
                return ""
            addr = cmd["addr"]
            if addr is not None:
                err = self._fhrp_vip_check(owner, st, g4, addr, "HSRP")
                if err:
                    return err
            g = self._fhrp_group(st, F.HSRP, number, family=4)
            g.ip_enabled = True
            if addr is not None:
                if cmd["secondary"]:
                    if addr not in g.secondary:
                        g.secondary.append(addr)
                elif addr != g.vip:
                    self._fhrp_restart(owner, g)
                    g.vip = addr
            self._fhrp_changed()
            return ""
        if op == "ipv6":
            if st.find(F.HSRP, name, number, 4) is not None and st.find(F.HSRP, name, number, 4).vip is not None:
                return f"% Group {number} is an IPv4 group"
            if version != 2:
                return "% HSRP version 2 is required for IPv6 groups"
            g = st.find(F.HSRP, name, number, 6)
            if negate:
                if g is not None:
                    v6 = cmd["v6"]
                    if isinstance(v6, tuple):
                        g.v6_globals = [x for x in g.v6_globals if x != v6]
                    else:
                        self._fhrp_remove(owner, st, g)
                self._fhrp_changed()
                return ""
            leftover = st.find(F.HSRP, name, number, 4)
            if leftover is not None and g is None:
                # Only options were set so far: the group becomes IPv6.
                st.groups.pop(leftover.key)
                leftover.family, leftover.version = 6, 2
                st.groups[leftover.key] = leftover
                g = leftover
            g = g or self._fhrp_group(st, F.HSRP, number, family=6)
            v6 = cmd["v6"]
            if v6 == "autoconfig":
                if not g.v6_autoconfig:
                    self._fhrp_restart(owner, g)
                g.v6_autoconfig, g.vip = True, F.hsrp_link_local(g)
            elif isinstance(v6, tuple):
                if v6 not in g.v6_globals:
                    g.v6_globals.append(v6)
                if g.vip is None:
                    g.v6_autoconfig, g.vip = True, F.hsrp_link_local(g)
            else:
                if g.vip != v6:
                    self._fhrp_restart(owner, g)
                g.v6_autoconfig, g.vip = False, v6
            self._fhrp_changed()
            return ""
        return self._fhrp_options(owner, st, F.HSRP, number, cmd, negate)

    def _fhrp_options(self, owner, st: F.FhrpState, proto: str, number: int, cmd: dict,
                      negate: bool, g: Optional[F.Group] = None) -> str:
        """priority, preempt, timers, authentication, name, track: the same for every protocol."""
        op = cmd["op"]
        if g is None:
            g = self._fhrp_group(st, proto, number, create=not negate)
        if g is None:
            return ""
        if op == "priority":
            g.priority_cfg = None if negate else cmd["value"]
        elif op == "preempt":
            if negate:
                g.preempt_cfg = False if proto == F.VRRP else None
                g.preempt_delay = 0
            else:
                g.preempt_cfg = True if proto != F.VRRP else None
                g.preempt_delay = cmd["delay"]
        elif op == "timers":
            if negate:
                g.timers_cfg = None
            else:
                t = cmd["timers"]
                if proto != F.VRRP and t[1] <= t[0]:
                    return "% Hold time must be greater than hello time"
                g.timers_cfg = t
        elif op == "authentication":
            g.auth = None if negate else cmd["auth"]
        elif op == "name":
            g.name = None if negate else cmd["name"]
        elif op == "description":
            g.description = None if negate else cmd["text"]
        elif op == "track":
            self._fhrp_add_track(g, cmd["track"], negate)
        self._fhrp_changed()
        return ""

    # ── vrrp ────────────────────────────────────────────────────────────────

    def _cmd_vrrp(self, tokens: list[str], negate: bool) -> str:
        err = self._fhrp_l3_iface(tokens)
        if err:
            return err
        owner = self._fhrp_owner()
        st = F.state_of(owner)
        name = self.current_iface
        cmd = _walk(lambda w: vrrp_walk(w, negate, st.vrrp_v3, self._fhrp_names()),
                    tokens, self._fhrp_start(tokens, negate), True)
        if isinstance(cmd, str):
            return cmd
        op, number = cmd["op"], cmd["group"]
        if op == "group":
            for g in [g for g in st.on(name) if g.proto == F.VRRP and g.number == number]:
                self._fhrp_remove(owner, st, g)
            self._fhrp_changed()
            return ""
        if op == "address-family":
            g = st.find(F.VRRP, name, number, cmd["family"])
            if negate:
                if g is not None:
                    self._fhrp_remove(owner, st, g)
                    self._fhrp_changed()
                return ""
            if g is None:
                g = F.Group(proto=F.VRRP, number=number, iface=name, family=cmd["family"], version=3)
                st.groups[g.key] = g
            self.mode = CLIMode.ROUTER_CONFIG
            self.current_router = ("vrrp", g.key)
            return ""
        if op == "ip":
            g = st.find(F.VRRP, name, number, 4)
            if negate:
                if g is not None:
                    if cmd["addr"] is not None and cmd["addr"] in g.secondary:
                        g.secondary.remove(cmd["addr"])
                    else:
                        self._fhrp_remove(owner, st, g)
                self._fhrp_changed()
                return ""
            addr = cmd["addr"]
            err = self._fhrp_vip_check(owner, st, g, addr, "VRRP")
            if err:
                return err
            g = g or self._fhrp_group(st, F.VRRP, number, family=4)
            if cmd["secondary"]:
                if addr not in g.secondary:
                    g.secondary.append(addr)
            elif addr != g.vip:
                self._fhrp_restart(owner, g)
                g.vip = addr
            self._fhrp_changed()
            return ""
        if op == "authentication" and not negate and cmd["auth"] and cmd["auth"][0] == "md5":
            return _invalid_at(" ".join(tokens), tokens[-2] if len(tokens) > 1 else tokens[-1])
        return self._fhrp_options(owner, st, F.VRRP, number, cmd, negate)

    def _cmd_fhrp_version(self, negate: bool) -> str:
        st = F.state_of(self._fhrp_owner())
        if negate:
            if any(g.proto == F.VRRP and g.version == 3 for g in st.groups.values()):
                return "% Please remove all VRRPv3 groups first"
            st.vrrp_v3 = False
            return ""
        if any(g.proto == F.VRRP and g.version == 2 for g in st.groups.values()):
            return "% Please remove all VRRPv2 groups first"
        st.vrrp_v3 = True
        return ""

    def _vrrp3_tree(self) -> list[Cmd]:
        def leaf(negate):
            return lambda s, t: s._cmd_vrrp3(t, negate)

        def helper(negate):
            return lambda s, t, i: s._fhrp_help(t, i, "vrrp3", negate)

        words = [("address", "Primary or secondary address"),
                 ("description", "Group specific description"),
                 ("preempt", "Enable preemption of lower priority Master"),
                 ("priority", "Priority level"),
                 ("timers", "Set the timers"),
                 ("track", "Event Tracking")]
        pos = [Cmd(k, h, handler=leaf(False), arg_help=self._vrrp3_arg_help(False, k)) for k, h in words]
        neg = [Cmd(k, h, handler=leaf(True), arg_help=self._vrrp3_arg_help(True, k)) for k, h in words]
        return pos + [
            Cmd("no", "Negate a command or set its defaults", children=neg),
            Cmd("exit-vrrp", "Exit from VRRP configuration mode", handler=lambda s, t: s._vrrp3_exit()),
        ]

    def _vrrp3_arg_help(self, negate: bool, keyword: str):
        def run(s, tokens, start):
            fam = s.current_router[1][3]
            # The walker starts at the keyword: hand it the line from there.
            return _walk(lambda w: vrrp3_walk(w, negate, fam, s._fhrp_names()), tokens, start - 1, False)
        return run

    def _vrrp3_exit(self) -> str:
        self.mode = CLIMode.IFACE_CONFIG
        self.current_router = None
        return ""

    def _cmd_vrrp3(self, tokens: list[str], negate: bool) -> str:
        owner = self._fhrp_owner()
        st = F.state_of(owner)
        key = self.current_router[1]
        g = st.groups.get(key)
        if g is None:
            return "% VRRP group not found"
        cmd = _walk(lambda w: vrrp3_walk(w, negate, g.family, self._fhrp_names()),
                    tokens, 1 if negate else 0, True)
        if isinstance(cmd, str):
            return cmd
        if cmd["op"] == "address":
            addr, kind = cmd["addr"], cmd["kind"]
            if g.family == 4:
                iface = self._fhrp_iface()
                if not negate and (iface.ip_config is None or addr not in iface.ip_config.network):
                    return "% Warning: address is not within a subnet on this interface"
                if kind == "secondary":
                    if negate:
                        g.secondary = [a for a in g.secondary if a != addr]
                    elif addr not in g.secondary:
                        g.secondary.append(addr)
                elif negate:
                    if g.vip == addr:
                        self._fhrp_restart(owner, g)
                        g.vip = None
                elif g.vip != addr:
                    self._fhrp_restart(owner, g)
                    g.vip = addr
            elif kind == "global":
                if negate:
                    g.v6_globals = [x for x in g.v6_globals if x != addr]
                elif addr not in g.v6_globals:
                    g.v6_globals.append(addr)
            elif negate:
                if g.vip == addr:
                    self._fhrp_restart(owner, g)
                    g.vip = None
            elif g.vip != addr:
                self._fhrp_restart(owner, g)
                g.vip = addr
            self._fhrp_changed()
            return ""
        return self._fhrp_options(owner, st, F.VRRP, g.number, cmd, negate, g=g)

    # ── glbp ────────────────────────────────────────────────────────────────

    def _cmd_glbp(self, tokens: list[str], negate: bool) -> str:
        err = self._fhrp_l3_iface(tokens)
        if err:
            return err
        owner = self._fhrp_owner()
        st = F.state_of(owner)
        name = self.current_iface
        cmd = _walk(lambda w: glbp_walk(w, negate), tokens, self._fhrp_start(tokens, negate), True)
        if isinstance(cmd, str):
            return cmd
        op, number = cmd["op"], cmd["group"]
        g = st.find(F.GLBP, name, number, 4)
        if op == "group":
            if g is not None:
                self._fhrp_remove(owner, st, g)
                self._fhrp_changed()
            return ""
        if op == "ip":
            if negate:
                if g is not None:
                    if cmd["addr"] is not None and cmd["addr"] in g.secondary:
                        g.secondary.remove(cmd["addr"])
                    else:
                        self._fhrp_restart(owner, g)
                        g.vip = None
                        g.ip_enabled = False
                        g.secondary.clear()
                self._fhrp_changed()
                return ""
            addr = cmd["addr"]
            if addr is not None:
                err = self._fhrp_vip_check(owner, st, g, addr, "GLBP")
                if err:
                    return err
            g = g or self._fhrp_group(st, F.GLBP, number, family=4)
            g.ip_enabled = True
            if addr is not None:
                if cmd["secondary"]:
                    if addr not in g.secondary:
                        g.secondary.append(addr)
                elif addr != g.vip:
                    self._fhrp_restart(owner, g)
                    g.vip = addr
            self._fhrp_changed()
            return ""
        if op == "load-balancing":
            g = g or self._fhrp_group(st, F.GLBP, number, family=4)
            g.load_balancing = "round-robin" if negate or cmd["value"] is None else cmd["value"]
            return ""
        if op == "weighting":
            g = g or self._fhrp_group(st, F.GLBP, number, family=4)
            if negate or cmd["max"] is None:
                g.weighting_max, g.lower, g.upper = F.GLBP_WEIGHTING, None, None
            else:
                lower, upper = cmd.get("lower"), cmd.get("upper")
                if lower is not None and lower >= cmd["max"]:
                    return "% Lower threshold must be less than maximum weighting"
                if upper is not None and (upper > cmd["max"] or (lower is not None and upper <= lower)):
                    return "% Upper threshold must be between the lower threshold and maximum weighting"
                g.weighting_max, g.lower, g.upper = cmd["max"], lower, upper
            self._fhrp_changed()
            return ""
        if op == "weighting-track":
            cmd = dict(cmd, op="track")
        return self._fhrp_options(owner, st, F.GLBP, number, cmd, negate)

    # ── track objects ───────────────────────────────────────────────────────

    def _cmd_track(self, tokens: list[str], negate: bool) -> str:
        owner = self._fhrp_owner()
        if owner is None:
            return _invalid_at(" ".join(tokens), tokens[1] if negate else tokens[0])
        st = F.state_of(owner)
        cmd = _walk(lambda w: track_walk(w, negate, self._fhrp_names()),
                    tokens, self._fhrp_start(tokens, negate), True)
        if isinstance(cmd, str):
            return cmd
        num = cmd["number"]
        if negate:
            st.tracks.pop(num, None)
            self._fhrp_changed()
            return ""
        old = st.tracks.get(num)
        if old is not None and (old.interface, old.kind) != (cmd["interface"], cmd["kind"]):
            return f"% Cannot change tracked object {num} - delete old config first"
        if old is None:
            st.tracks[num] = F.TrackObject(number=num, interface=cmd["interface"], kind=cmd["kind"])
        self.mode = CLIMode.ROUTER_CONFIG
        self.current_router = ("track", num)
        self._fhrp_changed()
        return ""

    def _track_tree(self) -> list[Cmd]:
        return [
            Cmd("exit", "Exit from tracking configuration mode", handler=lambda s, t: s._cmd_end(t)),
            Cmd("end", "Exit to privileged EXEC mode", handler=lambda s, t: s._cmd_end(t)),
        ]

    # ── show ────────────────────────────────────────────────────────────────

    def _fhrp_show_help(self, tokens: list[str], start: int, kind: str):
        return _walk(lambda w: self._show_walk(w, kind), tokens, start, False)

    def _show_walk(self, w: _Walk, kind: str) -> dict:
        names = self._fhrp_names()
        if kind == "track":
            tok = w.take([("<1-1000>", "Tracked object"), ("brief", "Brief information"), CR])
            if tok is None:
                return {}
            if tok.isdigit():
                if not 1 <= int(tok) <= 1000:
                    raise w.bad()
                brief = w.word([("brief", "Brief information")], cr=True)
                w.end()
                return {"number": int(tok), "brief": bool(brief)}
            if H.pick(tok, ["brief"]) != "brief":
                raise w.bad()
            w.end()
            return {"brief": True}
        choices = [("brief", "Brief output")]
        if kind == "vrrp":
            choices += [("all", "Include groups in disabled state"), ("interface", "VRRP interface status and configuration")]
        else:
            choices += _iface_choices(names)
        tok = w.offer(choices + [CR])
        if tok is None:
            return {}
        if kind == "vrrp":
            word = H.pick(tok, ["brief", "all", "interface"])
            w.i += 1
            if word is None:
                raise w.bad()
            if word == "interface":
                name = H.interface(w, names)
                brief = w.word([("brief", "Brief output")], cr=True)
                w.end()
                return {"iface": name, "brief": bool(brief)}
            w.end()
            return {"brief": word == "brief"}
        if H.pick(tok, ["brief"]) == "brief" and not tok[-1:].isdigit():
            w.i += 1
            w.end()
            return {"brief": True}
        name = H.interface(w, names)
        hi = 1023 if kind == "glbp" else 4095
        tok = w.take([(f"<0-{hi}>", "group number"), ("brief", "Brief output"), CR])
        out = {"iface": name}
        if tok is None:
            return out
        if tok.isdigit():
            if int(tok) > hi:
                raise w.bad()
            out["group"] = int(tok)
            tok = w.take([("brief", "Brief output"), CR])
            if tok is None:
                return out
        if H.pick(tok, ["brief"]) != "brief":
            raise w.bad()
        out["brief"] = True
        w.end()
        return out

    def _cmd_show_fhrp(self, tokens: list[str], kind: str) -> str:
        owner = self._fhrp_owner()
        if owner is None:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        cmd = _walk(lambda w: self._show_walk(w, kind), tokens, 2, True)
        if isinstance(cmd, str):
            return cmd
        st = F.peek(owner) or F.FhrpState()
        if kind == "track":
            return self._show_track(st, cmd)
        proto = {"standby": F.HSRP, "vrrp": F.VRRP, "glbp": F.GLBP}[kind]
        order = list(self._fhrp_names())
        groups = [g for g in st.groups.values() if g.proto == proto
                  and (cmd.get("iface") is None or g.iface == cmd["iface"])
                  and (cmd.get("group") is None or g.number == cmd["group"])]
        groups.sort(key=lambda g: (order.index(g.iface) if g.iface in order else 0, g.number, g.family))
        if proto == F.HSRP:
            return self._show_standby(owner, st, groups, cmd.get("brief", False))
        if proto == F.VRRP:
            return self._show_vrrp(owner, st, groups, cmd.get("brief", False))
        return self._show_glbp(owner, st, groups, cmd.get("brief", False))

    # HSRP ------------------------------------------------------------------

    def _peer_text(self, g: F.Group, addr, now: float) -> str:
        p = g.peers.get(addr)
        if p is None:
            return "unknown"
        return f"{_fmt(addr)}, priority {p.priority} (expires in {_secs(p.heard + p.hold - now)} sec)"

    def _show_standby(self, owner, st: F.FhrpState, groups: list, brief: bool) -> str:
        now = self.simulation.lab_time
        if brief:
            lines = ["                     P indicates configured to preempt.",
                     "                     |",
                     "Interface   Grp  Pri P State   Active          Standby         Virtual IP"]
            for g in groups:
                active, standby = _roles(owner, g, now)
                vip = _fmt(g.virtual_ip) if g.virtual_ip is not None else "unknown"
                lines.append(f"{short_name(g.iface):<12}{g.number:<5}{F.effective_priority(owner, st, g):<4}"
                             f"{'P' if g.preempt else ' '} {g.state:<8}{active:<15} {standby:<15} {vip}")
            return "\n".join(lines)
        blocks = []
        for g in groups:
            me = F.own_address(owner, g)
            vmac = F.virtual_mac(g)
            prio = F.effective_priority(owner, st, g)
            changes = "1 state change" if g.changes == 1 else f"{g.changes} state changes"
            lines = [f"{long_name(g.iface)} - Group {g.number}" + (" (version 2)" if g.version == 2 and g.family == 4 else ""),
                     f"  State is {g.state}",
                     f"    {changes}, last state change {_hms(now - g.since)}"]
            if g.family == 6:
                if g.virtual_ip is not None:
                    lines.append(f"  Link-Local Virtual IPv6 address is {_fmt(g.virtual_ip)}"
                                 + (" (impl auto EUI64)" if g.v6_autoconfig else " (conf)"))
                for a, n in g.v6_globals:
                    lines.append(f"    Virtual IPv6 address {_fmt(a)}/{n}")
            elif g.virtual_ip is not None:
                lines.append(f"  Virtual IP address is {g.virtual_ip}"
                             + ("" if g.vip is not None else " (learnt)"))
                lines += [f"    Secondary virtual IP address {a}" for a in g.secondary]
            else:
                lines.append("  Virtual IP address is not configured")
            lines += [f"  Active virtual MAC address is {_cmac(vmac) if g.state == F.ACTIVE or _active_addr(g, now) else 'unknown'}",
                      f"    Local virtual MAC address is {_cmac(vmac)} (v{g.version} {'IPv6 ' if g.family == 6 else ''}default)",
                      f"  Hello time {_tm(g.hello)}, hold time {_tm(g.hold)}"]
            if g.state in (F.SPEAK, F.STANDBY, F.ACTIVE) and g.last_tx is not None:
                lines.append(f"    Next hello sent in {_secs(g.last_tx + g.hello - now)} secs")
            if g.auth is not None:
                kind, key = g.auth
                lines.append(f"  Authentication {'MD5, key-string' if kind == 'md5' else 'text'}"
                             + ("" if kind == "md5" else f", string \"{key}\""))
            lines.append(f"  Preemption {'enabled' if g.preempt else 'disabled'}"
                         + (f", delay min {g.preempt_delay} secs" if g.preempt and g.preempt_delay else ""))
            active, standby = _roles(owner, g, now)
            if g.state == F.ACTIVE:
                lines.append("  Active router is local")
            else:
                addr = _active_addr(g, now)
                lines.append("  Active router is " + (self._peer_text(g, addr, now) if addr is not None else "unknown"))
                if addr is not None and g.version == 2:
                    lines.append(f"    MAC address is {_cmac(g.peers[addr].mac) if g.peers[addr].mac else 'unknown'}")
            if g.state == F.STANDBY:
                lines.append("  Standby router is local")
            else:
                addr = _standby_addr(g, now)
                lines.append("  Standby router is " + (self._peer_text(g, addr, now) if addr is not None else "unknown"))
            lines.append(f"  Priority {prio} (" + (f"configured {g.priority}" if g.priority_cfg is not None
                                                   else f"default {F.DEFAULT_PRIORITY}") + ")")
            lines += self._track_lines(owner, st, g)
            lines.append(f"  Group name is \"{g.name or f'hsrp-{short_name(g.iface)}-{g.number}'}\""
                         + ("" if g.name else " (default)"))
            blocks.append("\n".join(lines))
        return "\n".join(blocks)

    def _track_lines(self, owner, st: F.FhrpState, g: F.Group) -> list[str]:
        lines = []
        for ref in g.tracks:
            up = F._track_up(owner, st, ref)
            if ref.obj is not None:
                if ref.obj not in st.tracks:
                    lines.append(f"    Track object {ref.obj} (unconfigured)")
                else:
                    lines.append(f"    Track object {ref.obj} state {'Up' if up else 'Down'} decrement {ref.amount}")
            else:
                lines.append(f"    Track interface {long_name(ref.iface)} state {'Up' if up else 'Down'} decrement {ref.amount}")
        return lines

    # VRRP ------------------------------------------------------------------

    def _show_vrrp(self, owner, st: F.FhrpState, groups: list, brief: bool) -> str:
        now = self.simulation.lab_time
        v3 = any(g.version == 3 for g in groups)
        if brief:
            if v3:
                lines = ["  Interface          Grp  A-F Pri  Time Own Pre State   Master addr/Group addr"]
            else:
                lines = ["Interface          Grp Pri Time  Own Pre State   Master addr     Group addr"]
            for g in groups:
                prio = F.effective_priority(owner, st, g)
                master = _vrrp_master(owner, g, now)
                own = "Y" if F.is_owner(owner, g) else " "
                pre = "Y" if g.preempt else " "
                vip = _fmt(g.vip) if g.vip is not None else "unknown"
                if g.version == 3:
                    fam = "IPv6" if g.family == 6 else "IPv4"
                    lines.append(f"  {short_name(g.iface):<18}{g.number:>4} {fam} {prio:>3} {0:>5}  "
                                 f"{'Y' if own == 'Y' else 'N'}   {'Y' if pre == 'Y' else 'N'}  "
                                 f"{g.state.upper():<8}{master.replace(' (local)', '(local)')} {vip}")
                else:
                    down = int(F.master_down(g, prio) * 1000)
                    lines.append(f"{short_name(g.iface):<19}{g.number:<4}{prio:<4}{down:<6}{own:<4}{pre:<4}"
                                 f"{g.state:<8}{master.replace('(local)', ''):<16}{vip}")
            return "\n".join(lines)
        blocks = []
        for g in groups:
            prio = F.effective_priority(owner, st, g)
            master = _vrrp_master(owner, g, now)
            if g.version == 3:
                fam = "IPv6" if g.family == 6 else "IPv4"
                lines = [f"{long_name(g.iface)} - Group {g.number} - Address-Family {fam}"]
                if g.description:
                    lines.append(f"  Description is \"{g.description}\"")
                lines += [f"  State is {g.state.upper()}",
                          f"  State duration {_duration(now - g.since)}"]
                lines.append(f"  Virtual IP address is {_fmt(g.vip) if g.vip is not None else 'no address configured'}")
                lines += [f"  Virtual secondary IP addresses:", *[f"    {a}" for a in g.secondary]] if g.secondary else []
                lines += [f"  Virtual IPv6 address {_fmt(a)}/{n}" for a, n in g.v6_globals]
                lines += [f"  Virtual MAC address is {_cmac(F.virtual_mac(g)).upper()}",
                          f"  Advertise time {round(g.hello * 1000)} msec",
                          f"  Preemption {'enabled' if g.preempt else 'disabled'}"
                          + (f", delay minimum {g.preempt_delay} secs" if g.preempt and g.preempt_delay else ""),
                          f"  Priority is {prio}"]
                lines += self._track_lines(owner, st, g)
                lines.append(f"  Master Router is {master}" + (f", priority is {_master_prio(owner, st, g, now)}"
                                                               if master != "unknown" else ""))
                lines.append(f"  Master Advertisement interval is {round(g.hello * 1000)} msec")
                lines.append(f"  Master Down interval is {int(F.master_down(g, prio) * 1000)} msec"
                             if g.state != F.MASTER else "  Master Down interval is unknown")
            else:
                lines = [f"{long_name(g.iface)} - Group {g.number}"]
                if g.description:
                    lines.append(f"  {g.description}")
                lines += [f"  State is {g.state}",
                          f"  Virtual IP address is {g.vip if g.vip is not None else 'not configured'}"]
                lines += [f"  Virtual secondary IP addresses:", *[f"    {a}" for a in g.secondary]] if g.secondary else []
                lines += [f"  Virtual MAC address is {_cmac(F.virtual_mac(g))}",
                          f"  Advertisement interval is {g.hello:.3f} sec",
                          f"  Preemption {'enabled' if g.preempt else 'disabled'}"
                          + (f", delay min {g.preempt_delay} secs" if g.preempt and g.preempt_delay else ""),
                          f"  Priority is {prio}"]
                lines += self._track_lines(owner, st, g)
                if g.auth is not None:
                    lines.append(f"  Authentication text \"{g.auth[1]}\"")
                lines.append(f"  Master Router is {master}" + (f", priority is {_master_prio(owner, st, g, now)}"
                                                               if master != "unknown" else ""))
                lines.append(f"  Master Advertisement interval is {g.hello:.3f} sec")
                down = F.master_down(g, prio)
                expires = ""
                if g.state == F.BACKUP:
                    m = F._active_peer(g, now)
                    if m is not None:
                        expires = f" (expires in {_secs(m[1].heard + m[1].hold - now)} sec)"
                lines.append(f"  Master Down interval is {down:.3f} sec{expires}")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    # GLBP ------------------------------------------------------------------

    def _show_glbp(self, owner, st: F.FhrpState, groups: list, brief: bool) -> str:
        now = self.simulation.lab_time
        if brief:
            lines = ["Interface   Grp  Fwd Pri State    Address         Active router   Standby router"]
            for g in groups:
                active, standby = _roles(owner, g, now)
                vip = str(g.virtual_ip) if g.virtual_ip is not None else "unknown"
                lines.append(f"{short_name(g.iface):<12}{g.number:<5}{'-':<4}{F.effective_priority(owner, st, g):<4}"
                             f"{g.state:<9}{vip:<16}{active:<16}{standby}")
                for f in sorted(g.forwarders.values(), key=lambda f: f.number):
                    holder = _fwd_holder(owner, g, f)
                    lines.append(f"{short_name(g.iface):<12}{g.number:<5}{f.number:<4}{'-':<4}"
                                 f"{f.state:<9}{_cmac(F.virtual_mac(g, f.number)):<16}{holder:<16}-")
            return "\n".join(lines)
        blocks = []
        for g in groups:
            prio = F.effective_priority(owner, st, g)
            weight = F.effective_weighting(owner, st, g)
            changes = "1 state change" if g.changes == 1 else f"{g.changes} state changes"
            lines = [f"{long_name(g.iface)} - Group {g.number}",
                     f"  State is {g.state}",
                     f"    {changes}, last state change {_hms(now - g.since)}",
                     f"  Virtual IP address is {g.virtual_ip if g.virtual_ip is not None else 'not configured'}"]
            lines += [f"    Secondary virtual IP address {a}" for a in g.secondary]
            lines.append(f"  Hello time {_tm(g.hello)}, hold time {_tm(g.hold)}")
            if g.last_tx is not None and g.state != F.INIT:
                lines.append(f"    Next hello sent in {_secs(g.last_tx + g.hello - now)} secs")
            lines.append("  Redirect time 600 sec, forwarder time-out 14400 sec")
            if g.auth is not None:
                lines.append(f"  Authentication {'MD5, key-string' if g.auth[0] == 'md5' else 'text, string'} \"{g.auth[1]}\""
                             if g.auth[0] != "md5" else "  Authentication MD5, key-string")
            lines.append(f"  Preemption {'enabled' if g.preempt else 'disabled'}"
                         + (f", min delay {g.preempt_delay} sec" if g.preempt and g.preempt_delay else ""))
            active, standby = _roles(owner, g, now)
            lines.append("  Active is local" if g.state == F.ACTIVE else
                         "  Active is " + (self._peer_text(g, _active_addr(g, now), now)
                                           if _active_addr(g, now) is not None else "unknown"))
            lines.append("  Standby is local" if g.state == F.STANDBY else
                         "  Standby is " + (self._peer_text(g, _standby_addr(g, now), now)
                                            if _standby_addr(g, now) is not None else "unknown"))
            lines.append(f"  Priority {prio} (" + ("configured)" if g.priority_cfg is not None else "default)"))
            lines.append(f"  Weighting {weight} ({'configured ' + str(g.weighting_max) if g.weighting_max != F.GLBP_WEIGHTING else 'default 100'}), "
                         f"thresholds: lower {F.lower_threshold(g)}, upper {F.upper_threshold(g)}")
            lines += [l.replace("    Track object", "    Track object") for l in self._track_lines(owner, st, g)]
            lines.append(f"  Load balancing: {g.load_balancing}")
            me = F.own_address(owner, g)
            iface = self.simulation.topology.devices[self.device_id].interfaces.get(g.iface)
            members = [(iface.mac, me, True)] if iface is not None else []
            members += [(p.mac, a, False) for a, p in sorted(g.peers.items(), key=lambda kv: int(kv[0])) if p.mac]
            lines.append("  Group members:")
            lines += [f"    {_cmac(mac)} ({addr}){' local' if local else ''}" for mac, addr, local in members]
            fwds = sorted(g.forwarders.values(), key=lambda f: f.number)
            n_active = sum(1 for f in fwds if f.state == F.ACTIVE)
            lines.append(f"  There {'is' if len(fwds) == 1 else 'are'} {len(fwds)} forwarder{'s' if len(fwds) != 1 else ''} "
                         f"({n_active} active)")
            for f in fwds:
                fchanges = "1 state change" if f.changes == 1 else f"{f.changes} state changes"
                holder = _fwd_holder(owner, g, f)
                lines += [f"  Forwarder {f.number}",
                          f"    State is {f.state}"]
                if f.changes:
                    lines.append(f"      {fchanges}, last state change {_hms(now - f.since)}")
                lines += [f"    MAC address is {_cmac(F.virtual_mac(g, f.number))} "
                          f"({'default' if f.owner == me else 'learnt'})",
                          f"    Owner ID is {_cmac(f.owner_mac)}",
                          "    Redirection enabled",
                          f"    Preemption enabled, min delay {int(F.GLBP_FWD_PREEMPT)} sec",
                          f"    Active is {holder}" + (f", weighting {weight}" if holder == "local" else
                                                       "" if holder == "-" else
                                                       f" ({'primary' if str(f.owner) == holder else 'secondary'})")]
            blocks.append("\n".join(lines))
        return "\n".join(blocks)

    # Track -----------------------------------------------------------------

    def _show_track(self, st: F.FhrpState, cmd: dict) -> str:
        now = self.simulation.lab_time
        nums = sorted(st.tracks)
        if cmd.get("number") is not None:
            if cmd["number"] not in st.tracks:
                return ""
            nums = [cmd["number"]]
        if cmd.get("brief"):
            lines = ["Track Type        Instance                   Parameter        State Last Change"]
            for n in nums:
                t = st.tracks[n]
                state = "Up" if t.up else "Down"
                lines.append(f"{n:<6}{'interface':<12}{long_name(t.interface):<27}{t.kind:<17}{state:<6}"
                             f"{_hms(now - t.since)}")
            return "\n".join(lines)
        blocks = []
        for n in nums:
            t = st.tracks[n]
            state = "Up" if t.up else "Down"
            changes = "1 change" if t.changes == 1 else f"{t.changes} changes"
            what = "Line protocol" if t.kind == "line-protocol" else "IP routing"
            lines = [f"Track {n}", f"  Interface {long_name(t.interface)} {t.kind}",
                     f"  {what} is {state}", f"    {changes}, last change {_hms(now - t.since)}"]
            users = []
            for g in sorted(st.groups.values(), key=lambda g: (g.iface, g.proto, g.number)):
                if any(r.obj == n for r in g.tracks):
                    label = {F.HSRP: "HSRP", F.GLBP: "GLBP"}.get(g.proto, f"VRRPv{g.version}")
                    users.append(f"    {label} {long_name(g.iface)} {g.number}")
            if users:
                lines += ["  Tracked by:"] + users
            blocks.append("\n".join(lines))
        return "\n".join(blocks)


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------

def _fmt(addr) -> str:
    if isinstance(addr, IPv6Address):
        from simulator_core.l3.ipv6 import fmt
        return fmt(addr)
    return str(addr)


def _cmac(mac) -> str:
    from simulator_core.cli.helpers import _cisco_mac
    return _cisco_mac(mac)


def _tm(value: float) -> str:
    return f"{round(value * 1000)} msec" if value != int(value) else f"{int(value)} sec"


def _duration(seconds: float) -> str:
    s = max(seconds, 0.0)
    return f"{int(s // 60)} mins {s % 60:.3f} secs"


def _active_addr(g: F.Group, now: float):
    best = F._active_peer(g, now)
    return best[0] if best is not None else None


def _standby_addr(g: F.Group, now: float):
    found = [(F._prec(p.priority, a), a) for a, p in g.peers.items()
             if p.state == F.STANDBY and p.heard + p.hold > now]
    return max(found)[1] if found else None


def _roles(owner, g: F.Group, now: float) -> tuple[str, str]:
    if g.state == F.ACTIVE:
        active = "local"
    else:
        a = _active_addr(g, now)
        active = _fmt(a) if a is not None else "unknown"
    if g.state == F.STANDBY:
        standby = "local"
    else:
        s = _standby_addr(g, now)
        standby = _fmt(s) if s is not None else "unknown"
    return active, standby


def _vrrp_master(owner, g: F.Group, now: float) -> str:
    if g.state == F.MASTER:
        return f"{_fmt(F.own_address(owner, g))} (local)"
    m = F._active_peer(g, now)
    return _fmt(m[0]) if m is not None else "unknown"


def _master_prio(owner, st: F.FhrpState, g: F.Group, now: float) -> int:
    if g.state == F.MASTER:
        return F.effective_priority(owner, st, g)
    m = F._active_peer(g, now)
    return m[1].priority if m is not None else 0


def _fwd_holder(owner, g: F.Group, f: F.Forwarder) -> str:
    if f.state == F.ACTIVE:
        return "local"
    for a, p in sorted(g.peers.items(), key=lambda kv: int(kv[0])):
        if any(n == f.number and s == F.ACTIVE for n, s, _o, _m in p.forwarders):
            return _fmt(a)
    return "-"


__all__ = ["FhrpCommands", "iface_cmds", "global_cmds", "show_cmds", "global_lines", "iface_lines"]

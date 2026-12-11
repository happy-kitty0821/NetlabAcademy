"""
NAT commands on a router (the translation is l3/nat.py):

    (config-if)# ip nat inside | ip nat outside
    (config)# ip nat inside source static 192.168.1.10 203.0.113.10
    (config)# ip nat inside source static tcp 192.168.1.10 80 203.0.113.10 8080
    (config)# ip nat pool PUB 203.0.113.16 203.0.113.30 netmask 255.255.255.224
    (config)# ip nat pool PUB 203.0.113.16 203.0.113.30 prefix-length 27
    (config)# ip nat inside source list 1 pool PUB [overload]
    (config)# ip nat inside source list 1 interface Gi0/1 overload
    (config)# no ip nat ...                         (the same, removed)
    show ip nat translations [verbose], show ip nat statistics
    clear ip nat translation *, clear ip nat statistics
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
from typing import Optional

from simulator_core.cli import arghelp as H
from simulator_core.cli.engine import CR, ArgHelp, Cmd, _invalid_at
from simulator_core.cli.helpers import _join_iface_tokens, _match_iface
from simulator_core.l3 import nat as N
from simulator_core.naming import long_name

_INCOMPLETE = "% Incomplete command."


def _pick(token: str, words) -> Optional[str]:
    t = token.lower()
    if t in words:
        return t
    found = [w for w in words if w.startswith(t)]
    return found[0] if len(found) == 1 else None


def _ip(token: str) -> Optional[IPv4Address]:
    try:
        return IPv4Address(token)
    except ValueError:
        return None


def _port(token: str) -> Optional[int]:
    return int(token) if token.isdigit() and 1 <= int(token) <= 65535 else None


def _mask_prefix(mask: IPv4Address) -> Optional[int]:
    try:
        return IPv4Network(f"0.0.0.0/{mask}").prefixlen
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# ? help, word by word (the same grammar as the handlers below)
# ---------------------------------------------------------------------------

_OVERLOAD = ("overload", "Overload an address translation")


def _overload(w: H.Walk, cr: bool) -> None:
    tok = w.offer([_OVERLOAD] + ([CR] if cr else []))
    w.i += 1
    if H.pick(tok, ("overload",)) is None:
        raise w.bad()
    w.end()


def _need_ip(w: H.Walk, choice: tuple[str, str]) -> None:
    if H.ip(w.take([choice])) is None:
        raise w.bad()


def pool_help(tokens: list[str], start: int, negate: bool) -> ArgHelp:
    """``[no] ip nat pool ?``."""
    def walk(w: H.Walk) -> None:
        w.take([("WORD", "Pool name")])
        if negate:
            w.end()
        _need_ip(w, ("A.B.C.D", "Start IP address"))
        _need_ip(w, ("A.B.C.D", "End IP address"))
        kind = H.pick(w.take([("netmask", "Specify the network mask"),
                              ("prefix-length", "Specify the prefix length")]),
                      ("netmask", "prefix-length"))
        if kind is None:
            raise w.bad()
        if kind == "netmask":
            _need_ip(w, ("A.B.C.D", "Network mask"))
        else:
            tok = w.take([("<1-32>", "Prefix length")])
            if not (tok.isdigit() and 1 <= int(tok) <= 32):
                raise w.bad()
        w.end()
    return H.run(walk, tokens, start)


def source_list_help(session, tokens: list[str], start: int, negate: bool) -> ArgHelp:
    """``[no] ip nat inside source list ?``."""
    def walk(w: H.Walk) -> None:
        w.take([("<1-2699>", "Access list number for local addresses"),
                ("WORD", "Access list name for local addresses")])
        tok = w.take([("interface", "Specify interface for global address"),
                      ("pool", "Name pool of global addresses")] + ([CR] if negate else []))
        what = H.pick(tok, ("interface", "pool"))
        if what is None:
            raise w.bad()
        if what == "pool":
            w.take([("WORD", "Pool name for global addresses")])
            _overload(w, cr=True)
        device = session.simulation.topology.devices[session.device_id]
        H.interface(w, list(device.interfaces))
        # This simulator needs overload with an interface (PAT).
        _overload(w, cr=negate)
    return H.run(walk, tokens, start)


def static_help(tokens: list[str], start: int) -> ArgHelp:
    """``[no] ip nat inside source static ?``."""
    def walk(w: H.Walk) -> None:
        local = ("A.B.C.D", "Inside local IP address")
        glob = ("A.B.C.D", "Inside global IP address")
        tok = w.take([local, ("tcp", "Transmission Control Protocol"),
                      ("udp", "User Datagram Protocol")])
        proto = None if tok[:1].isdigit() else H.pick(tok, ("tcp", "udp"))
        if proto is not None:
            for choice in (local, ("<1-65535>", "Local UDP/TCP port"),
                           glob, ("<1-65535>", "Global UDP/TCP port")):
                value = w.take([choice])
                ok = H.ip(value) if choice[0] == "A.B.C.D" else _port(value)
                if ok is None:
                    raise w.bad()
            w.end()
        if H.ip(tok) is None:
            if H.pick(tok, ("network",)):
                raise w.stop("% Static network translation is not supported in this simulator.")
            raise w.bad()
        value = w.take([glob])
        if H.ip(value) is None:
            if H.pick(value, ("interface",)):
                raise w.stop("% Static translation to an interface address is not supported in this simulator.")
            raise w.bad()
        w.end()
    return H.run(walk, tokens, start)


# ---------------------------------------------------------------------------
# Command trees
# ---------------------------------------------------------------------------

def nat_global_cmd(negate: bool) -> Cmd:
    """``[no] ip nat ...`` in global configuration."""
    return Cmd("nat", "NAT configuration commands", children=[
        Cmd("pool", "Define pool of addresses",
            arg_help=lambda s, t, i: pool_help(t, i, negate),
            handler=lambda s, t: s._cmd_nat_pool(t, negate)),
        Cmd("inside", "Inside address translation", children=[
            Cmd("source", "Source address translation", children=[
                Cmd("list", "Specify access list describing local addresses",
                    arg_help=lambda s, t, i: source_list_help(s, t, i, negate),
                    handler=lambda s, t: s._cmd_nat_source_list(t, negate)),
                Cmd("static", "Specify static local->global mapping",
                    arg_help=lambda s, t, i: static_help(t, i),
                    handler=lambda s, t: s._cmd_nat_static(t, negate)),
            ]),
        ]),
        Cmd("outside", "Outside address translation",
            handler=lambda s, t: ("% ip nat outside source is not supported in this simulator: "
                                  "use ip nat inside source.")),
        Cmd("translation", "NAT translation entry configuration",
            handler=lambda s, t: ("% NAT timeouts are fixed in this simulator "
                                  "(ICMP 60 s, UDP 300 s, TCP 24 h).")),
    ])


def nat_iface_cmd(negate: bool) -> Cmd:
    """``[no] ip nat inside | outside`` in interface configuration."""
    return Cmd("nat", "NAT interface commands", children=[
        Cmd("inside", "Inside interface for address translation",
            handler=lambda s, t: s._cmd_nat_iface("inside", negate)),
        Cmd("outside", "Outside interface for address translation",
            handler=lambda s, t: s._cmd_nat_iface("outside", negate)),
    ])


def nat_show_cmd() -> Cmd:
    return Cmd("nat", "IP NAT information", children=[
        Cmd("translations", "Translation entries", args_hint="[verbose]",
            handler=lambda s, t: s._cmd_show_nat_translations(t)),
        Cmd("statistics", "Translation statistics",
            handler=lambda s, t: s._cmd_show_nat_statistics(t)),
    ])


def nat_clear_cmd() -> Cmd:
    return Cmd("nat", "Clear NAT", children=[
        Cmd("translation", "Clear dynamic translation entries", args_hint="*",
            handler=lambda s, t: s._cmd_clear_nat_translation(t)),
        Cmd("statistics", "Clear translation statistics",
            handler=lambda s, t: s._cmd_clear_nat_statistics(t)),
    ])


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------

def nat_iface_lines(owner, name: str) -> list[str]:
    st = N.peek_state(owner)
    if st is None:
        return []
    return ([" ip nat inside"] if name in st.inside else []) + \
           ([" ip nat outside"] if name in st.outside else [])


def nat_running_config(owner) -> list[str]:
    st = N.peek_state(owner)
    if st is None or not (st.pools or st.statics or st.dynamics):
        return []
    lines = ["!"]
    for p in st.pools.values():
        lines.append(f"ip nat pool {p.name} {p.start} {p.end} netmask {p.netmask}")
    lines += [r.config(long_name) for r in st.dynamics]
    lines += [r.config() for r in st.statics]
    return lines


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------

def _addr(ip, port) -> str:
    if ip is None:
        return "---"
    return f"{ip}:{port}" if port is not None else str(ip)


def _hms(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def _row(pro: str, a: str, b: str, c: str, d: str) -> str:
    return f"{pro:<4} {a:<21} {b:<21} {c:<21} {d}".rstrip()


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

class NatCommands:
    def _nat_state(self) -> Optional[N.NatState]:
        router = self._get_router()
        return N.state_of(router) if router is not None else None

    # -- interface ---------------------------------------------------------

    def _cmd_nat_iface(self, side: str, negate: bool) -> str:
        st = self._nat_state()
        targets = self.current_range or ([self.current_iface] if self.current_iface else [])
        if st is None or not targets:
            return ""
        for name in targets:
            if negate:
                getattr(st, side).discard(name)
            else:
                # A port is inside or outside, never both.
                st.inside.discard(name)
                st.outside.discard(name)
                getattr(st, side).add(name)
        return ""

    # -- pools ---------------------------------------------------------------

    def _cmd_nat_pool(self, tokens: list[str], negate: bool) -> str:
        st = self._nat_state()
        if st is None:
            return ""
        args = tokens[4:] if negate else tokens[3:]
        if not args:
            return _INCOMPLETE
        name = args[0]
        if negate:
            if name not in st.pools:
                return f"%Pool {name} not found"
            if any(r.pool == name for r in st.dynamics):
                return f"%Pool {name} in use, cannot destroy"
            del st.pools[name]
            return ""
        if len(args) < 5:
            return _INCOMPLETE
        start, end = _ip(args[1]), _ip(args[2])
        if start is None:
            return _invalid_at(" ".join(tokens[:4 + 1]), args[1])
        if end is None:
            return _invalid_at(" ".join(tokens[:4 + 2]), args[2])
        kind = _pick(args[3], ("netmask", "prefix-length"))
        if kind is None:
            return _invalid_at(" ".join(tokens[:4 + 3]), args[3])
        if kind == "netmask":
            mask = _ip(args[4])
            prefix = _mask_prefix(mask) if mask is not None else None
        else:
            prefix = int(args[4]) if args[4].isdigit() and 1 <= int(args[4]) <= 32 else None
        if prefix is None:
            return _invalid_at(" ".join(tokens[:4 + 4]), args[4])
        if len(args) > 5:
            return _invalid_at(" ".join(tokens[:4 + 5]), args[5])
        if int(end) < int(start):
            return "%End address less than starting address"
        if IPv4Network(f"{start}/{prefix}", strict=False) != IPv4Network(f"{end}/{prefix}", strict=False):
            return "%Start and end addresses on different subnets"
        st.pools[name] = N.Pool(name=name, start=start, end=end, prefix=prefix)
        return ""

    # -- ip nat inside source list ------------------------------------------

    def _cmd_nat_source_list(self, tokens: list[str], negate: bool) -> str:
        st = self._nat_state()
        if st is None:
            return ""
        base = 6 if negate else 5
        args = tokens[base:]
        if not args:
            return _INCOMPLETE
        acl = args[0]
        if negate:
            return "" if st.remove_dynamic(acl) else "%Dynamic mapping not found"
        if len(args) < 3:
            return _INCOMPLETE
        what = _pick(args[1], ("pool", "interface"))
        if what is None:
            return _invalid_at(" ".join(tokens[:base + 2]), args[1])
        rest = args[2:]
        if what == "pool":
            rule_kw = dict(pool=rest[0])
            rest = rest[1:]
        else:
            joined = _join_iface_tokens(rest, 0)
            device = self.simulation.topology.devices[self.device_id]
            found = _match_iface(joined[0], list(device.interfaces))
            if len(found) != 1:
                return _invalid_at(" ".join(tokens[:base + 3]), args[2])
            rule_kw = dict(interface=found[0])
            rest = joined[1:]
        overload = False
        if rest:
            if _pick(rest[0], ("overload",)) is None or len(rest) > 1:
                return _invalid_at(" ".join(tokens), rest[0])
            overload = True
        if what == "interface" and not overload:
            return _INCOMPLETE
        st.set_dynamic(N.DynamicRule(acl=acl, overload=overload, **rule_kw))
        return ""

    # -- ip nat inside source static ----------------------------------------

    def _cmd_nat_static(self, tokens: list[str], negate: bool) -> str:
        st = self._nat_state()
        if st is None:
            return ""
        base = 6 if negate else 5
        args = tokens[base:]
        if not args:
            return _INCOMPLETE
        proto = _pick(args[0], ("tcp", "udp")) if not args[0][:1].isdigit() else None
        if proto is not None:
            if len(args) < 5:
                return _INCOMPLETE
            local, lport, glob, gport = _ip(args[1]), _port(args[2]), _ip(args[3]), _port(args[4])
            for i, v in enumerate((local, lport, glob, gport), start=1):
                if v is None:
                    return _invalid_at(" ".join(tokens[:base + i + 1]), args[i])
            if len(args) > 5:
                return _invalid_at(" ".join(tokens), args[5])
            rule = N.StaticRule(local=local, global_=glob, protocol=proto,
                                local_port=lport, global_port=gport)
        else:
            if args[0][:1].isalpha():
                if _pick(args[0], ("network",)):
                    return "% Static network translation is not supported in this simulator."
                return _invalid_at(" ".join(tokens[:base + 1]), args[0])
            if len(args) < 2:
                return _INCOMPLETE
            local, glob = _ip(args[0]), _ip(args[1])
            if local is None:
                return _invalid_at(" ".join(tokens[:base + 1]), args[0])
            if glob is None:
                if _pick(args[1], ("interface",)):
                    return "% Static translation to an interface address is not supported in this simulator."
                return _invalid_at(" ".join(tokens[:base + 2]), args[1])
            if len(args) > 2:
                return _invalid_at(" ".join(tokens), args[2])
            rule = N.StaticRule(local=local, global_=glob)
        if negate:
            return "" if st.remove_static(rule) else "%Translation not found"
        error = st.add_static(rule)
        return error or ""

    # -- show ------------------------------------------------------------------

    def _cmd_show_nat_translations(self, tokens: list[str]) -> str:
        st = self._nat_state()
        if st is None:
            return "% NAT is only available on routers in this simulator."
        verbose = any(_pick(t, ("verbose",)) for t in tokens[4:])
        now = self.simulation.lab_time
        st.expire(now)
        rows = sorted(st.translations, key=lambda t: (not t.extended, int(t.inside_global),
                                                      t.global_port or 0))
        lines = [_row("Pro", "Inside global", "Inside local", "Outside local", "Outside global")]
        for t in rows:
            pro = t.protocol or "---"
            outside = _addr(t.outside, t.outside_port)
            lines.append(_row(pro, _addr(t.inside_global, t.global_port),
                              _addr(t.inside_local, t.local_port), outside, outside))
            if verbose:
                left = "never" if t.static else _hms(t.timeout - (now - t.last_used))
                timeout = "0" if t.static else str(int(t.timeout * 1000))
                flags = ", ".join(f for f, on in (("static", t.static),
                                                   ("extended", t.extended)) if on) or "none"
                lines.append(f"  create {_hms(now - t.created)}, use {_hms(now - t.last_used)}, "
                             f"timeout:{timeout}, left {left}")
                lines.append(f"  flags: {flags}")
        lines.append(f"Total number of translations: {len(rows)}")
        return "\n".join(lines)

    def _cmd_show_nat_statistics(self, tokens: list[str]) -> str:
        st = self._nat_state()
        if st is None:
            return "% NAT is only available on routers in this simulator."
        st.expire(self.simulation.lab_time)
        total = len(st.translations)
        static = sum(1 for t in st.translations if t.static)
        extended = sum(1 for t in st.translations if t.extended)
        lines = [f"Total active translations: {total} ({static} static, {total - static} dynamic; "
                 f"{extended} extended)",
                 "Outside interfaces:"]
        lines += [f"  {long_name(n)}" for n in sorted(st.outside)]
        lines.append("Inside interfaces: ")
        lines += [f"  {long_name(n)}" for n in sorted(st.inside)]
        lines += [f"Hits: {st.hits}  Misses: {st.misses}",
                  f"Expired translations: {st.expired}",
                  "Dynamic mappings:"]
        if st.dynamics:
            lines.append("-- Inside Source")
        for i, r in enumerate(st.dynamics, start=1):
            target = f"pool {r.pool}" if r.pool else f"interface {long_name(r.interface)}"
            if r.pool:
                pool = st.pools.get(r.pool)
                users = {t.inside_local for t in st.translations
                         if not t.static and pool is not None and t.inside_global in pool}
            else:
                users = {t.inside_local for t in st.translations
                         if not t.static and t.extended and t.inside_local not in
                         {s.local for s in st.statics}}
            lines.append(f"[Id: {i}] access-list {r.acl} {target} refcount {len(users)}")
            pool = st.pools.get(r.pool) if r.pool else None
            if pool is not None:
                addrs = pool.addresses()
                allocated = len({t.inside_global for t in st.translations
                                 if not t.static and t.inside_global in pool})
                pct = allocated * 100 // len(addrs) if addrs else 0
                lines += [f" pool {pool.name}: netmask {pool.netmask}",
                          f"\tstart {pool.start} end {pool.end}",
                          f"\ttype generic, total addresses {len(addrs)}, allocated {allocated} "
                          f"({pct}%), misses {st.pool_misses.get(pool.name, 0)}"]
        return "\n".join(lines)

    # -- clear -----------------------------------------------------------------

    def _cmd_clear_nat_translation(self, tokens: list[str]) -> str:
        st = self._nat_state()
        if st is None:
            return ""
        args = tokens[4:]
        if not args:
            return _INCOMPLETE
        if args != ["*"]:
            return '% Only "clear ip nat translation *" is supported in this simulator.'
        st.clear_dynamic()
        return ""

    def _cmd_clear_nat_statistics(self, tokens: list[str]) -> str:
        st = self._nat_state()
        if st is not None:
            st.clear_statistics()
        return ""

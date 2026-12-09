"""
Access-list commands (the filtering is l3/acl.py):

    (config)# access-list 10 permit 192.168.1.0 0.0.0.255
    (config)# access-list 10 remark Management hosts
    (config)# access-list 110 deny tcp any host 10.0.0.10 eq telnet log
    (config)# no access-list 110                     (deletes the whole list)
    (config)# ip access-list standard MGMT          -> (config-std-nacl)#
    (config)# ip access-list extended WEB           -> (config-ext-nacl)#
    (config-ext-nacl)# 15 permit tcp any any eq www
    (config-ext-nacl)# deny icmp any any echo
    (config-ext-nacl)# remark Block pings
    (config-ext-nacl)# no 15  |  no deny icmp any any echo
    (config)# ip access-list resequence WEB 100 10
    (config-if)# ip access-group WEB in | out
    show access-lists [<acl>], show ip access-lists [<acl>]
    clear access-list counters [<acl>], clear ip access-list counters [<acl>]
"""

from __future__ import annotations

from ipaddress import IPv4Address
from typing import Optional

from simulator_core.cli.engine import CLIMode, Cmd, _invalid_at
from simulator_core.l3 import acl as A

_INCOMPLETE = "% Incomplete command."

#: Extended-entry keywords IOS has that the simulator does not model.
_UNSUPPORTED = ("dscp", "precedence", "tos", "fragments", "time-range", "ttl",
                "option", "object-group", "reflect", "evaluate", "dynamic",
                "match-all", "match-any", "ack", "fin", "psh", "rst", "syn", "urg")


def _pick(token: str, words) -> Optional[str]:
    """The keyword *token* abbreviates (unique prefix, or an exact match)."""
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


class _Bad(Exception):
    """A parse error: the IOS message to print."""


# ---------------------------------------------------------------------------
# Entry parser
# ---------------------------------------------------------------------------

class _Parser:
    """Parses the words after permit / deny into an ``Ace``."""

    def __init__(self, tokens: list[str], start: int) -> None:
        self.tokens = tokens
        self.i = start

    def bad(self) -> _Bad:
        return _Bad(_invalid_at(" ".join(self.tokens[:self.i + 1]), self.tokens[self.i]))

    def peek(self) -> Optional[str]:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def take(self) -> str:
        tok = self.peek()
        if tok is None:
            raise _Bad(_INCOMPLETE)
        self.i += 1
        return tok

    def address(self, standard: bool) -> tuple[IPv4Address, IPv4Address]:
        tok = self.peek()
        if tok is None:
            raise _Bad(_INCOMPLETE)
        word = _pick(tok, ("any", "host"))
        if word == "any":
            self.i += 1
            return IPv4Address("0.0.0.0"), A.ANY_WILDCARD
        if word == "host":
            self.i += 1
            if self.peek() is None:
                raise _Bad(_INCOMPLETE)
            addr = _ip(self.peek())
            if addr is None:
                raise self.bad()
            self.i += 1
            return addr, A.HOST_WILDCARD
        addr = _ip(tok)
        if addr is None:
            raise self.bad()
        self.i += 1
        nxt = self.peek()
        wild = _ip(nxt) if nxt is not None else None
        if wild is None:
            if not standard:
                raise _Bad(_INCOMPLETE) if nxt is None else self.bad()
            return addr, A.HOST_WILDCARD          # standard: an address alone is a host
        self.i += 1
        return A.normalise(addr, wild), wild

    def port(self, protocol: int) -> int:
        tok = self.take()
        if tok.isdigit() and 0 <= int(tok) <= 65535:
            return int(tok)
        table = A.TCP_PORTS if protocol == 6 else A.UDP_PORTS
        name = _pick(tok, table)
        if name is None:
            self.i -= 1
            raise self.bad()
        return table[name]

    def ports(self, protocol: int) -> Optional[A.PortMatch]:
        tok = self.peek()
        if tok is None:
            return None
        op = _pick(tok, ("eq", "neq", "lt", "gt", "range"))
        if op is None:
            return None
        self.i += 1
        if op == "range":
            low, high = self.port(protocol), self.port(protocol)
            if low > high:
                self.i -= 1
                raise self.bad()
            return A.PortMatch("range", (low, high))
        first = [self.port(protocol)]
        while op in ("eq", "neq") and self.peek() is not None and len(first) < 10:
            tok = self.peek()
            table = A.TCP_PORTS if protocol == 6 else A.UDP_PORTS
            if tok.isdigit() and int(tok) <= 65535:
                first.append(int(tok))
            elif tok.lower() in table:
                first.append(table[tok.lower()])
            else:
                break
            self.i += 1
        return A.PortMatch(op, tuple(first))

    def unsupported(self) -> None:
        tok = self.peek()
        if tok is not None and len(tok) > 1 and any(u.startswith(tok.lower()) for u in _UNSUPPORTED):
            raise _Bad(f'% "{tok}" matching is not supported in this simulator.')

    def log(self, ace: A.Ace) -> None:
        self.unsupported()
        tok = self.peek()
        if tok is None:
            return
        word = _pick(tok, ("log", "log-input"))
        if tok.lower() == "log":
            word = "log"
        if word is None:
            raise self.bad()
        ace.log = word
        self.i += 1

    def finish(self) -> None:
        if self.peek() is not None:
            self.unsupported()
            raise self.bad()

    # -- whole entries ---------------------------------------------------------

    def standard(self, seq: int, action: str) -> A.Ace:
        src, wild = self.address(standard=True)
        ace = A.Ace(seq=seq, action=action, src=src, src_wild=wild)
        self.log(ace)
        self.finish()
        return ace

    def extended(self, seq: int, action: str) -> A.Ace:
        tok = self.take()
        if tok.isdigit():
            if int(tok) > 255:
                self.i -= 1
                raise self.bad()
            protocol: Optional[int] = int(tok) or None
        else:
            name = _pick(tok, ["ip"] + list(A.PROTOCOLS))
            if name is None:
                self.i -= 1
                raise self.bad()
            protocol = None if name == "ip" else A.PROTOCOLS[name]
        src, src_wild = self.address(standard=False)
        ace = A.Ace(seq=seq, action=action, src=src, src_wild=src_wild, protocol=protocol)
        if protocol in (6, 17):
            ace.src_ports = self.ports(protocol)
        ace.dst, ace.dst_wild = self.address(standard=False)
        if protocol in (6, 17):
            ace.dst_ports = self.ports(protocol)
        if protocol == 1 and self.peek() is not None:
            tok = self.peek()
            if tok.isdigit() and int(tok) <= 255:
                ace.icmp_type = int(tok)
                self.i += 1
                nxt = self.peek()
                if nxt is not None and nxt.isdigit() and int(nxt) <= 255:
                    ace.icmp_code = int(nxt)
                    self.i += 1
            elif not tok.lower().startswith("log"):
                name = _pick(tok, A.ICMP_TYPES)
                if name is not None:
                    ace.icmp_type, ace.icmp_code = A.ICMP_TYPES[name]
                    ace.icmp_name = name
                    self.i += 1
        if protocol == 6 and self.peek() is not None and _pick(self.peek(), ("established",)):
            ace.established = True
            self.i += 1
        self.log(ace)
        self.finish()
        return ace


def parse_entry(tokens: list[str], start: int, kind: str, seq: int, action: str) -> A.Ace:
    """Parse ``tokens[start:]`` (after permit / deny); raises _Bad."""
    p = _Parser(tokens, start)
    return p.standard(seq, action) if kind == "standard" else p.extended(seq, action)


# ---------------------------------------------------------------------------
# Command trees
# ---------------------------------------------------------------------------

def acl_global_cmds(negate: bool) -> list[Cmd]:
    """``access-list ...`` (top level of global configuration)."""
    if negate:
        return [Cmd("access-list", "Add an access list entry", args_hint="<1-199> | <1300-2699>",
                    handler=lambda s, t: s._cmd_no_access_list(t))]
    return [Cmd("access-list", "Add an access list entry",
                args_hint="<1-199> | <1300-2699> {permit | deny | remark} ...",
                handler=lambda s, t: s._cmd_access_list(t))]


def acl_ip_global_cmd(negate: bool) -> Cmd:
    """``ip access-list ...`` (under ``ip`` / ``no ip`` in global configuration)."""
    if negate:
        return Cmd("access-list", "Named access list", children=[
            Cmd("standard", "Standard Access List", args_hint="<1-99> | WORD",
                handler=lambda s, t: s._cmd_no_ip_access_list(t)),
            Cmd("extended", "Extended Access List", args_hint="<100-199> | WORD",
                handler=lambda s, t: s._cmd_no_ip_access_list(t)),
        ])
    return Cmd("access-list", "Named access list", children=[
        Cmd("standard", "Standard Access List", args_hint="<1-99> | <1300-1999> | WORD",
            handler=lambda s, t: s._cmd_ip_access_list(t, "standard")),
        Cmd("extended", "Extended Access List", args_hint="<100-199> | <2000-2699> | WORD",
            handler=lambda s, t: s._cmd_ip_access_list(t, "extended")),
        Cmd("resequence", "Resequence Access List", args_hint="<acl> <start> <increment>",
            handler=lambda s, t: s._cmd_acl_resequence(t)),
    ])


def acl_iface_cmd(negate: bool) -> Cmd:
    """``[no] ip access-group <acl> in | out`` in interface configuration."""
    return Cmd("access-group", "Specify access control for packets",
               args_hint="<1-199> | <1300-2699> | WORD  in | out",
               handler=lambda s, t: s._cmd_ip_access_group(t, negate))


def acl_show_cmd() -> Cmd:
    return Cmd("access-lists", "List access lists", args_hint="[<1-2699> | WORD]",
               handler=lambda s, t: s._cmd_show_access_lists(t))


def acl_clear_cmd() -> Cmd:
    return Cmd("access-list", "Clear access list statistical information", children=[
        Cmd("counters", "Clear access list counters", args_hint="[<1-2699> | WORD]",
            handler=lambda s, t: s._cmd_clear_acl_counters(t)),
    ])


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------

def _entry_lines(acl: A.AccessList, prefix: str) -> list[str]:
    lines: list[str] = []
    for e in acl.entries:
        lines += [f"{prefix}remark {r}" for r in e.remarks]
        lines.append(f"{prefix}{e.body(acl.standard)}")
    lines += [f"{prefix}remark {r}" for r in acl.trailing_remarks]
    return lines


def _sorted(st: A.AclState) -> list[A.AccessList]:
    return sorted(st.lists.values(), key=lambda a: (not a.numbered, int(a.name) if a.numbered else 0, a.name))


def acl_running_config(owner) -> list[str]:
    """Named lists as ``ip access-list`` blocks, then numbered ``access-list`` lines."""
    st = A.peek_state(owner)
    if st is None or not st.lists:
        return []
    lines: list[str] = []
    named = [a for a in _sorted(st) if not a.numbered]
    numbered = [a for a in _sorted(st) if a.numbered]
    if named:
        lines.append("!")
        for a in named:
            lines.append(f"ip access-list {a.kind} {a.name}")
            lines += _entry_lines(a, " ")
    if numbered:
        lines.append("!")
        for a in numbered:
            lines += _entry_lines(a, f"access-list {a.name} ")
    return lines


def acl_iface_lines(owner, name: str) -> list[str]:
    st = A.peek_state(owner)
    if st is None:
        return []
    return [f" ip access-group {acl} {d}" for d, acl in sorted(st.bindings.get(name, {}).items())]


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

class AclCommands:
    """Access-list configuration and show commands (mixed into ``CLISession``)."""

    current_acl: Optional[str] = None

    def _acl_owner(self):
        return self._get_router() or self._get_switch()

    def _acl_state(self) -> Optional[A.AclState]:
        owner = self._acl_owner()
        return A.state_of(owner) if owner is not None else None

    def _acl_prompt(self) -> str:
        st = self._acl_state()
        acl = st.lists.get(self.current_acl) if st is not None and self.current_acl else None
        return "(config-ext-nacl)#" if acl is not None and not acl.standard else "(config-std-nacl)#"

    # -- access-list <n> ... -------------------------------------------------

    def _cmd_access_list(self, tokens: list[str]) -> str:
        st = self._acl_state()
        if st is None:
            return _invalid_at("access-list", tokens[0])
        if len(tokens) < 3:
            return _INCOMPLETE
        name = tokens[1]
        kind = A.numbered_kind(name)
        if kind is None:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        action = _pick(tokens[2], ("permit", "deny", "remark", "dynamic"))
        if action is None:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        if action == "dynamic":
            return "% Dynamic access lists are not supported in this simulator."
        acl = st.lists.get(name)
        if action == "remark":
            text = " ".join(tokens[3:])
            if not text:
                return _INCOMPLETE
            if acl is None:
                acl = st.lists[name] = A.AccessList(name=name, kind=kind)
            acl.trailing_remarks.append(text[:100])
            return ""
        try:
            ace = parse_entry(tokens, 3, kind, 0, action)
        except _Bad as exc:
            return str(exc)
        if acl is None:
            acl = st.lists[name] = A.AccessList(name=name, kind=kind)
        ace.seq = acl.next_seq()
        acl.add(ace)
        return ""

    def _cmd_no_access_list(self, tokens: list[str]) -> str:
        # IOS: "no access-list 10" -- with or without the rest of an entry --
        # deletes the whole numbered list.
        st = self._acl_state()
        if st is None or len(tokens) < 3:
            return _INCOMPLETE if len(tokens) < 3 else ""
        if A.numbered_kind(tokens[2]) is None:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        st.lists.pop(tokens[2], None)
        return ""

    # -- ip access-list ----------------------------------------------------------

    def _cmd_ip_access_list(self, tokens: list[str], kind: str) -> str:
        st = self._acl_state()
        if st is None:
            return _invalid_at("ip access-list", tokens[1])
        if len(tokens) < 4:
            return _INCOMPLETE
        name = tokens[3]
        if len(tokens) > 4:
            return _invalid_at(" ".join(tokens[:5]), tokens[4])
        if name[:1].isdigit():
            if A.numbered_kind(name) != kind:
                return "% Invalid access list name."
        existing = st.lists.get(name)
        if existing is not None and existing.kind != kind:
            return f"% A named {existing.kind} IP access list with this name already exists"
        if existing is None:
            st.lists[name] = A.AccessList(name=name, kind=kind)
        self.mode = CLIMode.ACL_CONFIG
        self.current_acl = name
        return ""

    def _cmd_no_ip_access_list(self, tokens: list[str]) -> str:
        st = self._acl_state()
        if len(tokens) < 5:
            return _INCOMPLETE
        if st is not None:
            acl = st.lists.get(tokens[4])
            if acl is not None and acl.kind == tokens[3].lower():
                del st.lists[tokens[4]]
        return ""

    def _cmd_acl_resequence(self, tokens: list[str]) -> str:
        st = self._acl_state()
        if len(tokens) < 6:
            return _INCOMPLETE
        acl = st.lists.get(tokens[3]) if st is not None else None
        if acl is None:
            return f"% Access list {tokens[3]} does not exist"
        if not (tokens[4].isdigit() and tokens[5].isdigit()) or int(tokens[4]) < 1 or int(tokens[5]) < 1:
            bad = 4 if not tokens[4].isdigit() or int(tokens[4]) < 1 else 5
            return _invalid_at(" ".join(tokens[:bad + 1]), tokens[bad])
        acl.resequence(int(tokens[4]), int(tokens[5]))
        return ""

    # -- (config-std-nacl) / (config-ext-nacl) -----------------------------------

    def _acl_mode_tree(self) -> list[Cmd]:
        hint = "{permit | deny} ..."
        return [
            Cmd("permit", "Specify packets to forward", args_hint="...",
                handler=lambda s, t: s._acl_entry(t, None)),
            Cmd("deny", "Specify packets to reject", args_hint="...",
                handler=lambda s, t: s._acl_entry(t, None)),
            Cmd("remark", "Access list entry comment", args_hint="LINE",
                handler=lambda s, t: s._acl_remark(t)),
            Cmd("<1-2147483647>", "Sequence Number", args_hint=hint,
                arg=lambda tok: tok.isdigit() and 1 <= int(tok) <= 2147483647,
                handler=lambda s, t: s._acl_entry(t, int(t[0]))),
            Cmd("no", "Negate a command or set its defaults", args_hint="<seq> | {permit | deny} ...",
                handler=lambda s, t: s._acl_no(t)),
            Cmd("do", "To run exec commands in config mode", args_hint="<exec-command>",
                handler=lambda s, t: s._cmd_do(t)),
            Cmd("exit", "Exit from access-list configuration mode",
                handler=lambda s, t: s._cmd_end(t)),
            Cmd("end", "End and return to privileged EXEC", handler=lambda s, t: s._cmd_end(t)),
        ]

    def _current_acl(self) -> Optional[A.AccessList]:
        st = self._acl_state()
        if st is None or self.current_acl is None:
            return None
        return st.lists.setdefault(self.current_acl,
                                   A.AccessList(name=self.current_acl, kind="standard"))

    def _acl_entry(self, tokens: list[str], seq: Optional[int]) -> str:
        acl = self._current_acl()
        if acl is None:
            return ""
        at = 1 if seq is not None else 0
        if len(tokens) <= at:
            return _INCOMPLETE
        action = _pick(tokens[at], ("permit", "deny", "remark"))
        if action is None:
            return _invalid_at(" ".join(tokens[:at + 1]), tokens[at])
        if action == "remark":
            return self._acl_remark(tokens[at:])
        try:
            ace = parse_entry(tokens, at + 1, acl.kind, seq or acl.next_seq(), action)
        except _Bad as exc:
            return str(exc)
        return acl.add(ace) or ""

    def _acl_remark(self, tokens: list[str]) -> str:
        acl = self._current_acl()
        text = " ".join(tokens[1:])
        if not text:
            return _INCOMPLETE
        if acl is not None:
            acl.trailing_remarks.append(text[:100])
        return ""

    def _acl_no(self, tokens: list[str]) -> str:
        acl = self._current_acl()
        if acl is None:
            return ""
        if len(tokens) < 2:
            return _INCOMPLETE
        if tokens[1].isdigit():
            acl.remove_seq(int(tokens[1]))
            return ""
        action = _pick(tokens[1], ("permit", "deny", "remark"))
        if action is None:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        if action == "remark":
            text = " ".join(tokens[2:])
            for holder in [e.remarks for e in acl.entries] + [acl.trailing_remarks]:
                if text in holder:
                    holder.remove(text)
                    break
            return ""
        try:
            ace = parse_entry(tokens, 2, acl.kind, 0, action)
        except _Bad as exc:
            return str(exc)
        acl.remove_matching(ace)
        return ""

    # -- ip access-group -----------------------------------------------------------

    def _l3_capable_iface(self, name: str) -> bool:
        device = self.simulation.topology.devices[self.device_id]
        iface = device.interfaces.get(name)
        if iface is None:
            return False
        if self._get_router() is not None:
            return True
        return bool(device.supports_l3_routing and (iface.is_svi or iface.is_routed_port))

    def _cmd_ip_access_group(self, tokens: list[str], negate: bool) -> str:
        st = self._acl_state()
        args = tokens[3:] if negate else tokens[2:]
        targets = self.current_range or ([self.current_iface] if self.current_iface else [])
        if st is None or not targets:
            return ""
        if negate:
            # no ip access-group [<acl>] in | out
            direction = _pick(args[-1], ("in", "out")) if args else None
            if direction is None:
                return _INCOMPLETE if not args else _invalid_at(" ".join(tokens), tokens[-1])
            for name in targets:
                st.bind(name, direction, None)
            return ""
        if len(args) < 2:
            return _INCOMPLETE
        acl_name, direction = args[0], _pick(args[1], ("in", "out"))
        if direction is None:
            return _invalid_at(" ".join(tokens[:4]), tokens[3])
        if len(args) > 2:
            return _invalid_at(" ".join(tokens[:5]), tokens[4])
        if acl_name[:1].isdigit() and A.numbered_kind(acl_name) is None:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        for name in targets:
            if not self._l3_capable_iface(name):
                return ("% Access lists on switch ports are not supported in this simulator: "
                        "apply them to a routed port, an SVI or a router interface.")
        for name in targets:
            st.bind(name, direction, acl_name)
        return ""

    # -- show / clear ----------------------------------------------------------------

    def _cmd_show_access_lists(self, tokens: list[str]) -> str:
        st = A.peek_state(self._acl_owner())
        at = 3 if len(tokens) > 1 and tokens[1].lower() == "ip" else 2
        wanted = tokens[at] if len(tokens) > at else None
        if st is None:
            return ""
        lists = _sorted(st)
        if wanted is not None:
            lists = [a for a in lists if a.name == wanted]
        out: list[str] = []
        for a in lists:
            out.append(f"{'Standard' if a.standard else 'Extended'} IP access list {a.name}")
            for e in a.entries:
                body = e.body(a.standard, show=True)
                if a.standard and body.startswith("deny "):
                    body = "deny   " + body[5:]
                count = f" ({e.matches} match{'es' if e.matches != 1 else ''})" if e.matches else ""
                out.append(f"    {e.seq} {body}{count}")
        return "\n".join(out)

    def _cmd_clear_acl_counters(self, tokens: list[str]) -> str:
        st = A.peek_state(self._acl_owner())
        if st is None:
            return ""
        at = 4 if len(tokens) > 1 and tokens[1].lower() == "ip" else 3
        name = tokens[at] if len(tokens) > at else None
        if name is not None and name not in st.lists:
            return f"% Access list {name} does not exist"
        st.clear_counters(name)
        return ""

    def _acl_iface_summary(self, name: str) -> tuple[str, str]:
        """``show ip interface``: (outgoing, inbound) list names or 'not set'."""
        st = A.peek_state(self._acl_owner())
        out = st.binding(name, "out") if st is not None else None
        inn = st.binding(name, "in") if st is not None else None
        return (f"Outgoing access list is {out}" if out else "Outgoing access list is not set",
                f"Inbound  access list is {inn}" if inn else "Inbound  access list is not set")

"""
Prefix-list commands (the matching is l3/prefix_list.py):

    (config)# ip prefix-list LOOPS seq 5 permit 10.1.0.0/16 le 24
    (config)# ip prefix-list LOOPS deny 0.0.0.0/0 le 32
    (config)# ip prefix-list LOOPS description Lab loopbacks
    (config)# no ip prefix-list LOOPS seq 5   |   no ip prefix-list LOOPS
    show ip prefix-list [detail | summary] [<name>]
    clear ip prefix-list [<name>]
    (config)# ipv6 prefix-list V6 seq 5 permit 2001:DB8::/32 le 64
    show ipv6 prefix-list ..., clear ipv6 prefix-list ...   (the same, for IPv6)

On routers and multilayer switches (whoever keeps routes).
"""

from __future__ import annotations

from ipaddress import IPv4Network, IPv6Network
from typing import Optional

from simulator_core.cli.engine import Cmd, _invalid_at
from simulator_core.l3 import prefix_list as P

_INCOMPLETE = "% Incomplete command."


def _kw(token: str, word: str) -> bool:
    return bool(token) and word.startswith(token.lower())


def _num(token: str, low: int, high: int) -> Optional[int]:
    return int(token) if token.isdigit() and low <= int(token) <= high else None


def _prefix(token: str, v6: bool = False):
    """A.B.C.D/LEN (X:X::X/LEN); host bits are cleared, as IOS does."""
    if "/" not in token:
        return None
    try:
        return (IPv6Network if v6 else IPv4Network)(token, strict=False)
    except ValueError:
        return None


def _family(v6: bool) -> str:
    return "ipv6" if v6 else "ip"


def _parse_entry(tokens: list[str], i: int, v6: bool = False):
    """
    ``[seq N] {permit | deny} A.B.C.D/LEN [ge G] [le L]`` from tokens[i];
    returns (seq or None, action, network, ge, le) or an error string.
    """
    seq = None
    if i < len(tokens) and _kw(tokens[i], "seq") and len(tokens[i]) > 1:
        if i + 1 >= len(tokens):
            return _INCOMPLETE
        seq = _num(tokens[i + 1], 1, 4294967294)
        if seq is None:
            return _invalid_at(" ".join(tokens[:i + 2]), tokens[i + 1])
        i += 2
    if i >= len(tokens):
        return _INCOMPLETE
    if _kw(tokens[i], "permit"):
        action = "permit"
    elif _kw(tokens[i], "deny"):
        action = "deny"
    else:
        return _invalid_at(" ".join(tokens[:i + 1]), tokens[i])
    i += 1
    if i >= len(tokens):
        return _INCOMPLETE
    net = _prefix(tokens[i], v6)
    if net is None:
        return _invalid_at(" ".join(tokens[:i + 1]), tokens[i])
    i += 1
    ge = le = None
    while i < len(tokens):
        word = tokens[i]
        if _kw(word, "ge") and ge is None and le is None:
            key = "ge"
        elif _kw(word, "le") and le is None:
            key = "le"
        else:
            return _invalid_at(" ".join(tokens[:i + 1]), word)
        if i + 1 >= len(tokens):
            return _INCOMPLETE
        value = _num(tokens[i + 1], 1, 128 if v6 else 32)
        if value is None:
            return _invalid_at(" ".join(tokens[:i + 2]), tokens[i + 1])
        if key == "ge":
            ge = value
        else:
            le = value
        i += 2
    low = ge if ge is not None else le
    if low is not None and not (net.prefixlen < low and (ge is None or le is None or ge <= le)):
        shown = f"{str(net.network_address).upper()}/{net.prefixlen}" if v6 else str(net)
        return (f"% Invalid prefix range for {shown}, make sure: "
                f"len < ge-value <= le-value")
    return seq, action, net, ge, le


def _owner(session):
    return session._route_owner()


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def _cmd_ip_prefix_list(session, tokens: list[str], v6: bool = False) -> str:
    """ip[v6] prefix-list NAME {[seq N] permit|deny P/L [ge G] [le L] | description TEXT}"""
    owner = _owner(session)
    if owner is None:
        return _invalid_at(" ".join(tokens[:2]), tokens[1])
    if len(tokens) < 4:
        return _INCOMPLETE
    name = tokens[2]
    st = P.state_of(owner, v6)
    if _kw(tokens[3], "description") and len(tokens[3]) > 1:
        text = " ".join(tokens[4:])
        if not text:
            return _INCOMPLETE
        st.lists.setdefault(name, P.PrefixList(name=name)).description = text[:80]
        return ""
    parsed = _parse_entry(tokens, 3, v6)
    if isinstance(parsed, str):
        return parsed
    seq, action, net, ge, le = parsed
    pl = st.lists.setdefault(name, P.PrefixList(name=name))
    same = pl.find(action, net, ge, le)
    if same is not None and (seq is None or seq == same.seq):
        return ""
    if seq is None:
        seq = pl.next_seq()
    pl.add(P.PrefixEntry(seq=seq, action=action, network=net, ge=ge, le=le))
    return ""


def _cmd_no_ip_prefix_list(session, tokens: list[str], v6: bool = False) -> str:
    """no ip[v6] prefix-list NAME [seq N | description | [seq N] permit|deny P/L ...]"""
    owner = _owner(session)
    if owner is None:
        return ""
    if len(tokens) < 4:
        return _INCOMPLETE
    name = tokens[3]
    st = P.state_of(owner, v6)
    pl = st.lists.get(name)
    if len(tokens) == 4:
        st.lists.pop(name, None)
        return ""
    if pl is None:
        return ""
    if _kw(tokens[4], "description") and len(tokens[4]) > 1:
        pl.description = None
    elif _kw(tokens[4], "seq") and len(tokens) == 6:
        seq = _num(tokens[5], 1, 4294967294)
        if seq is None:
            return _invalid_at(" ".join(tokens), tokens[5])
        pl.entries = [e for e in pl.entries if e.seq != seq]
    else:
        parsed = _parse_entry(tokens, 4, v6)
        if isinstance(parsed, str):
            return parsed
        seq, action, net, ge, le = parsed
        entry = pl.find(action, net, ge, le)
        if entry is None or (seq is not None and entry.seq != seq):
            return ""
        pl.entries.remove(entry)
    if not pl.entries and pl.description is None:
        st.lists.pop(name, None)
    return ""


# ---------------------------------------------------------------------------
# Show and clear
# ---------------------------------------------------------------------------

def _cmd_show_ip_prefix_list(session, tokens: list[str], v6: bool = False) -> str:
    """show ip[v6] prefix-list [detail | summary] [NAME]"""
    owner = _owner(session)
    st = P.peek_state(owner, v6)
    family = _family(v6)
    args = tokens[3:]
    mode = None
    if args and _kw(args[0], "detail") and len(args[0]) > 1:
        mode, args = "detail", args[1:]
    elif args and _kw(args[0], "summary") and len(args[0]) > 1:
        mode, args = "summary", args[1:]
    if len(args) > 1:
        return _invalid_at(" ".join(tokens), args[1])
    if st is None or not st.lists:
        return ""
    names = sorted(st.lists)
    if args:
        if args[0] not in st.lists:
            return ""
        names = [args[0]]
    out: list[str] = []
    for name in names:
        pl = st.lists[name]
        if mode is None:
            out.append(f"{family} prefix-list {name}: {len(pl.entries)} entries")
            if pl.description:
                out.append(f"   Description: {pl.description}")
            out += [f"   {e.text()}" for e in pl.entries]
            continue
        out.append(f"{family} prefix-list {name}:")
        if pl.description:
            out.append(f"   Description: {pl.description}")
        seqs = f"{pl.entries[0].seq} - {pl.entries[-1].seq}" if pl.entries else "-"
        ranges = sum(1 for e in pl.entries if e.is_range)
        out.append(f"   count: {len(pl.entries)}, range entries: {ranges}, sequences: {seqs}")
        if mode == "detail":
            out += [f"   {e.text()} (hit count: {len(e.hits)})" for e in pl.entries]
    return "\n".join(out)


def _cmd_clear_ip_prefix_list(session, tokens: list[str], v6: bool = False) -> str:
    """clear ip[v6] prefix-list [NAME]: the hit counts start again."""
    st = P.peek_state(_owner(session), v6)
    if st is not None:
        st.clear_counters(tokens[3] if len(tokens) > 3 else None)
    return ""


# ---------------------------------------------------------------------------
# Command trees
# ---------------------------------------------------------------------------

def prefix_list_ip_cmd(negate: bool, v6: bool = False) -> Cmd:
    """``[no] ip[v6] prefix-list ...`` under ``ip`` / ``ipv6`` (and their no) in global configuration."""
    if negate:
        return Cmd("prefix-list", "Build a prefix list",
                   args_hint="<name> [seq <n> | description | [seq <n>] permit|deny <prefix>/<len> ...]",
                   handler=lambda s, t: _cmd_no_ip_prefix_list(s, t, v6))
    target = "<X:X:X:X::X/<0-128>>" if v6 else "<A.B.C.D/len>"
    return Cmd("prefix-list", "Build a prefix list",
               args_hint=f"<name> [seq <1-4294967294>] {{permit | deny}} {target} [ge <n>] [le <n>]"
                         " | <name> description <text>",
               handler=lambda s, t: _cmd_ip_prefix_list(s, t, v6))


def prefix_list_show_cmd(v6: bool = False) -> Cmd:
    return Cmd("prefix-list", f"List {'IPv6' if v6 else 'IP'} prefix lists",
               args_hint="[detail | summary] [<name>]",
               handler=lambda s, t: _cmd_show_ip_prefix_list(s, t, v6))


def prefix_list_clear_cmd(v6: bool = False) -> Cmd:
    return Cmd("prefix-list", f"Clear {'IPv6' if v6 else 'IP'} prefix list hit counters",
               args_hint="[<name>]", handler=lambda s, t: _cmd_clear_ip_prefix_list(s, t, v6))


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------

def prefix_list_running_config(owner, v6: bool = False) -> list[str]:
    st = P.peek_state(owner, v6)
    if st is None or not st.lists:
        return []
    family = _family(v6)
    lines = ["!"]
    for name in sorted(st.lists):
        pl = st.lists[name]
        if pl.description:
            lines.append(f"{family} prefix-list {name} description {pl.description}")
        lines += [f"{family} prefix-list {name} {e.text()}" for e in pl.entries]
    return lines

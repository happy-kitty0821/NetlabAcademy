"""
OSPF commands (the protocol is l3/ospf.py):

    (config)# router ospf 1
    (config-router)# router-id 1.1.1.1
    (config-router)# network 10.0.12.0 0.0.0.255 area 0
    (config-router)# passive-interface GigabitEthernet0/1
    (config-router)# area 1 stub no-summary
    (config-router)# area 0 authentication message-digest
    (config-router)# default-information originate always
    (config-router)# redistribute static subnets
    (config-router)# auto-cost reference-bandwidth 1000
    (config-if)# ip ospf 1 area 0
    (config-if)# ip ospf cost 10 | priority 0 | hello-interval 5 | dead-interval 20
    (config-if)# ip ospf network point-to-point
    (config-if)# ip ospf authentication message-digest
    (config-if)# ip ospf message-digest-key 1 md5 CISCO

    show ip ospf [neighbor [detail] | interface [brief | <if>] | database [...]]
    show ip protocols, show ip route ospf, clear ip ospf process
"""

from __future__ import annotations

from ipaddress import IPv4Address
from typing import Optional

from simulator_core.cli.engine import CLIMode, Cmd, _invalid_at
from simulator_core.cli.helpers import _join_iface_tokens, _match_iface
from simulator_core.l3 import ospf
from simulator_core.naming import long_name, short_name

_INCOMPLETE = "% Incomplete command."


def _kw(token: str, word: str) -> bool:
    return bool(token) and word.startswith(token.lower())


def _num(token: str, low: int, high: int) -> Optional[int]:
    return int(token) if token.isdigit() and low <= int(token) <= high else None


def _ip(token: str) -> Optional[IPv4Address]:
    try:
        return IPv4Address(token)
    except ValueError:
        return None


def hms(seconds: float) -> str:
    """IOS uptime: hh:mm:ss under a day, then 1d02h, then 1w2d."""
    s = max(0, int(seconds))
    if s < 86400:
        return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
    if s < 604800:
        return f"{s // 86400}d{s % 86400 // 3600:02d}h"
    return f"{s // 604800}w{s % 604800 // 86400}d"


# ---------------------------------------------------------------------------
# Command trees
# ---------------------------------------------------------------------------

def ospf_global_cmds(negate: bool) -> list[Cmd]:
    if negate:
        return [Cmd("router", "Enable a routing process", children=[
            Cmd("ospf", "Open Shortest Path First (OSPF)", args_hint="<1-65535>",
                handler=lambda s, t: s._cmd_no_router_ospf(t[3:])),
        ])]
    return [Cmd("router", "Enable a routing process", children=[
        Cmd("ospf", "Open Shortest Path First (OSPF)", args_hint="<1-65535>",
            handler=lambda s, t: s._cmd_router_ospf(t[2:])),
    ])]


_IF_KEYWORDS = [
    ("authentication", "Enable authentication", "[message-digest | null]"),
    ("authentication-key", "Authentication password (key)", "<key>"),
    ("cost", "Interface cost", "<1-65535>"),
    ("dead-interval", "Interval after which a neighbor is declared dead", "<1-65535>"),
    ("hello-interval", "Time between HELLO packets", "<1-65535>"),
    ("message-digest-key", "Message digest authentication password (key)", "<1-255> md5 <key>"),
    ("network", "Network type", "broadcast | point-to-point"),
    ("priority", "Router priority", "<0-255>"),
]


def ospf_iface_cmd(negate: bool) -> Cmd:
    """``[no] ip ospf ...`` in interface configuration."""
    return Cmd("ospf", "OSPF interface commands", args_hint="<1-65535> area <area-id>",
               fallback=True, handler=lambda s, t: s._cmd_ip_ospf(t, negate, None),
               children=[
                   Cmd(k, h, args_hint=a, handler=lambda s, t, k=k: s._cmd_ip_ospf(t, negate, k))
                   for k, h, a in _IF_KEYWORDS
               ])


def ospf_show_cmds() -> list[Cmd]:
    """``show ip ospf ...`` and ``show ip protocols``."""
    return [
        Cmd("ospf", "OSPF information", fallback=True,
            handler=lambda s, t: s._cmd_show_ip_ospf(t), children=[
                Cmd("neighbor", "Neighbor list", handler=lambda s, t: s._cmd_show_ospf_nbr(t, False),
                    children=[Cmd("detail", "detail of all neighbors",
                                  handler=lambda s, t: s._cmd_show_ospf_nbr(t, True))]),
                Cmd("interface", "Interface information", fallback=True,
                    handler=lambda s, t: s._cmd_show_ospf_iface(t), children=[
                        Cmd("brief", "Brief summary of OSPF interfaces",
                            handler=lambda s, t: s._cmd_show_ospf_iface_brief(t)),
                    ]),
                Cmd("database", "Database summary",
                    handler=lambda s, t: s._cmd_show_ospf_db(t, None), children=[
                        Cmd(k, h, handler=lambda s, t, k=k: s._cmd_show_ospf_db(t, k))
                        for k, h in (("router", "Router link states"),
                                     ("network", "Network link states"),
                                     ("summary", "Network summary link states"),
                                     ("asbr-summary", "ASBR summary link states"),
                                     ("external", "External link states"))
                    ]),
            ]),
        Cmd("protocols", "IP routing protocol process parameters and statistics",
            handler=lambda s, t: s._cmd_show_ip_protocols(t)),
    ]


def ospf_clear_cmd() -> Cmd:
    return Cmd("ospf", "OSPF clear commands", fallback=True,
               handler=lambda s, t: s._cmd_clear_ospf(t), children=[
                   Cmd("process", "Reset OSPF process", handler=lambda s, t: s._cmd_clear_ospf(t)),
               ])


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------

def ospf_iface_lines(owner, name: str) -> list[str]:
    """`` ip ospf ...`` lines of one interface."""
    st = owner.__dict__.get("ospf") if owner is not None else None
    cfg = st.iface_cfg.get(name) if st is not None else None
    if cfg is None:
        return []
    lines = []
    if cfg.auth is not None:
        lines.append(" ip ospf authentication" + {"md5": " message-digest", "null": " null",
                                                    "plain": ""}[cfg.auth])
    if cfg.auth_key:
        lines.append(f" ip ospf authentication-key {cfg.auth_key}")
    for key_id in sorted(cfg.md5_keys):
        lines.append(f" ip ospf message-digest-key {key_id} md5 {cfg.md5_keys[key_id]}")
    if cfg.network is not None:
        lines.append(f" ip ospf network {cfg.network}")
    if cfg.hello is not None:
        lines.append(f" ip ospf hello-interval {cfg.hello}")
    if cfg.dead is not None:
        lines.append(f" ip ospf dead-interval {cfg.dead}")
    if cfg.priority != 1:
        lines.append(f" ip ospf priority {cfg.priority}")
    if cfg.cost is not None:
        lines.append(f" ip ospf cost {cfg.cost}")
    if cfg.process is not None and cfg.area is not None:
        lines.append(f" ip ospf {cfg.process} area {ospf.area_text(cfg.area, cfg.area_dotted)}")
    return lines


def insert_iface_lines(block: list[str], extra: list[str]) -> list[str]:
    """Put the ``ip ospf`` lines after the interface's other ``ip`` lines."""
    if not extra:
        return block
    at = 1
    for i, line in enumerate(block):
        if line.startswith(" ip ") or line.startswith(" no ip address") or line.startswith(" encapsulation"):
            at = i + 1
    return block[:at] + extra + block[at:]


def ospf_running_config(owner) -> list[str]:
    """The ``router ospf`` blocks."""
    st = owner.__dict__.get("ospf") if owner is not None else None
    if st is None:
        return []
    lines: list[str] = []
    for pid in sorted(st.processes):
        p = st.processes[pid]
        lines += ["!", f"router ospf {pid}"]
        if p.router_id_cfg is not None:
            lines.append(f" router-id {p.router_id_cfg}")
        if not p.log_adj:
            lines.append(" no log-adjacency-changes")
        elif p.log_detail:
            lines.append(" log-adjacency-changes detail")
        if p.ref_bw != 100:
            lines.append(f" auto-cost reference-bandwidth {p.ref_bw}")
        for area in sorted(p.areas):
            a = p.areas[area]
            name = p.area_name(area)
            if a.auth is not None:
                lines.append(f" area {name} authentication" + (" message-digest" if a.auth == "md5" else ""))
            if a.stub:
                lines.append(f" area {name} stub" + (" no-summary" if a.no_summary else ""))
            if a.default_cost != 1:
                lines.append(f" area {name} default-cost {a.default_cost}")
        for kind in ("connected", "static"):
            r = p.redistribute.get(kind)
            if r is None:
                continue
            line = f" redistribute {kind}"
            if r.get("metric"):
                line += f" metric {r['metric']}"
            if r.get("metric_type") == 1:
                line += " metric-type 1"
            if r.get("subnets"):
                line += " subnets"
            lines.append(line)
        if p.passive_default:
            lines.append(" passive-interface default")
            lines += [f" no passive-interface {long_name(n)}" for n in sorted(p.nonpassive)]
        else:
            lines += [f" passive-interface {long_name(n)}" for n in sorted(p.passive)]
        for addr, wildcard, area, dotted in p.networks:
            lines.append(f" network {addr} {wildcard} area {ospf.area_text(area, dotted)}")
        if p.default_info is not None:
            di = p.default_info
            line = " default-information originate"
            if di.get("always"):
                line += " always"
            if di.get("metric"):
                line += f" metric {di['metric']}"
            if di.get("metric_type") == 1:
                line += " metric-type 1"
            lines.append(line)
        if p.max_paths != 4:
            lines.append(f" maximum-paths {p.max_paths}")
    return lines


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

class OspfCommands:
    """OSPF configuration and show commands (mixed into ``CLISession``)."""

    # -- helpers -----------------------------------------------------------

    def _ospf_owner(self):
        return self._route_owner()

    def _ospf_state(self) -> Optional[ospf.OSPFState]:
        owner = self._ospf_owner()
        return ospf.state_of(owner) if owner is not None else None

    def _ospf_proc(self) -> Optional[ospf.Process]:
        st = self._ospf_state()
        return st.processes.get(self.current_router) if st is not None else None

    def _ospf_iface_name(self, tokens: list[str], idx: int) -> Optional[str]:
        tokens = _join_iface_tokens(tokens, idx)
        if len(tokens) <= idx:
            return None
        device = self.simulation.topology.devices[self.device_id]
        found = _match_iface(tokens[idx], list(device.interfaces))
        return found[0] if len(found) == 1 else None

    # -- router ospf -------------------------------------------------------

    def _cmd_router_ospf(self, args: list[str]) -> str:
        if not args:
            return _INCOMPLETE
        pid = _num(args[0], 1, 65535)
        if pid is None:
            return _invalid_at(f"router ospf {args[0]}", args[0])
        owner = self._ospf_owner()
        if owner is None:
            return _invalid_at("router", "router")
        if not getattr(owner, "routing_enabled", True):
            return "% IP routing not enabled"
        st = ospf.state_of(owner)
        new = pid not in st.processes
        proc = st.processes.setdefault(pid, ospf.Process(pid=pid))
        self.mode = CLIMode.ROUTER_CONFIG
        self.current_router = pid
        if new:
            taken = [p.router_id for k, p in st.processes.items() if k != pid and p.router_id]
            if ospf.pick_router_id(owner, proc, taken) is None:
                return (f"%OSPF-4-NORTRID: OSPF process {pid} failed to allocate unique "
                        f"router-id and cannot start")
        return ""

    def _cmd_no_router_ospf(self, args: list[str]) -> str:
        if not args:
            return _INCOMPLETE
        pid = _num(args[0], 1, 65535)
        if pid is None:
            return _invalid_at(f"no router ospf {args[0]}", args[0])
        owner = self._ospf_owner()
        if owner is None:
            return ""
        ospf.remove_process(self.simulation, owner, pid)
        return ""

    def _ospf_router_tree(self) -> list[Cmd]:
        def on(fn):
            return lambda s, t: fn(s, t, True)

        def off(fn):
            return lambda s, t: fn(s, t, False)

        R = OspfCommands
        common = [
            Cmd("area", "OSPF area parameters",
                args_hint="<area-id> {stub [no-summary] | authentication [message-digest] | default-cost <n>}",
                handler=on(R._ospf_area)),
            Cmd("auto-cost", "Calculate OSPF interface cost according to bandwidth", children=[
                Cmd("reference-bandwidth", "Use reference bandwidth method to assign OSPF cost",
                    args_hint="<1-4294967>  (Mbits per second)", handler=on(R._ospf_ref_bw)),
            ]),
            Cmd("default-information", "Control distribution of default information", children=[
                Cmd("originate", "Distribute a default route",
                    args_hint="[always] [metric <0-16777214>] [metric-type <1-2>]",
                    handler=on(R._ospf_default_info)),
            ]),
            Cmd("log-adjacency-changes", "Log changes in adjacency state",
                handler=on(R._ospf_log_adj), children=[
                    Cmd("detail", "Log all state changes", handler=on(R._ospf_log_adj)),
                ]),
            Cmd("maximum-paths", "Forward packets over multiple paths",
                args_hint="<1-32>", handler=on(R._ospf_max_paths)),
            Cmd("network", "Enable routing on an IP network",
                args_hint="<A.B.C.D> <wildcard> area <area-id>", handler=on(R._ospf_network)),
            Cmd("passive-interface", "Suppress routing updates on an interface",
                args_hint="default | <interface>", handler=on(R._ospf_passive)),
            Cmd("redistribute", "Redistribute information from another routing protocol", children=[
                Cmd(k, h, args_hint="[metric <n>] [metric-type <1-2>] [subnets]",
                    handler=lambda s, t, k=k: s._ospf_redistribute(t, True, k))
                for k, h in (("connected", "Connected"), ("static", "Static routes"))
            ]),
            Cmd("router-id", "router-id for this OSPF process", args_hint="<A.B.C.D>",
                handler=on(R._ospf_router_id)),
        ]
        negated = [
            Cmd("area", "OSPF area parameters", args_hint="<area-id> ...", handler=off(R._ospf_area)),
            Cmd("auto-cost", "Calculate OSPF interface cost according to bandwidth",
                handler=off(R._ospf_ref_bw), children=[
                    Cmd("reference-bandwidth", "Use reference bandwidth method to assign OSPF cost",
                        handler=off(R._ospf_ref_bw)),
                ]),
            Cmd("default-information", "Control distribution of default information", children=[
                Cmd("originate", "Distribute a default route", handler=off(R._ospf_default_info)),
            ]),
            Cmd("log-adjacency-changes", "Log changes in adjacency state",
                handler=off(R._ospf_log_adj), children=[
                    Cmd("detail", "Log all state changes", handler=off(R._ospf_log_adj)),
                ]),
            Cmd("maximum-paths", "Forward packets over multiple paths", handler=off(R._ospf_max_paths)),
            Cmd("network", "Enable routing on an IP network",
                args_hint="<A.B.C.D> <wildcard> area <area-id>", handler=off(R._ospf_network)),
            Cmd("passive-interface", "Suppress routing updates on an interface",
                args_hint="default | <interface>", handler=off(R._ospf_passive)),
            Cmd("redistribute", "Redistribute information from another routing protocol", children=[
                Cmd(k, h, handler=lambda s, t, k=k: s._ospf_redistribute(t, False, k))
                for k, h in (("connected", "Connected"), ("static", "Static routes"))
            ]),
            Cmd("router-id", "router-id for this OSPF process", handler=off(R._ospf_router_id)),
        ]
        return common + [
            Cmd("no", "Negate a command or set its defaults", children=negated),
            Cmd("do", "To run exec commands in config mode", args_hint="<exec-command>",
                handler=lambda s, t: s._cmd_do(t)),
            Cmd("exit", "Exit from routing protocol configuration mode",
                handler=lambda s, t: s._cmd_end(t)),
            Cmd("end", "End and return to privileged EXEC", handler=lambda s, t: s._cmd_end(t)),
        ]

    @staticmethod
    def _args(tokens: list[str], on: bool, depth: int = 1) -> list[str]:
        return tokens[depth:] if on else tokens[depth + 1:]

    def _ospf_router_id(self, tokens: list[str], on: bool) -> str:
        proc = self._ospf_proc()
        if proc is None:
            return ""
        if not on:
            proc.router_id_cfg = None
            return ""
        args = self._args(tokens, on)
        if not args:
            return _INCOMPLETE
        rid = _ip(args[0])
        if rid is None:
            return _invalid_at(" ".join(tokens[:2]), args[0])
        st = self._ospf_state()
        for pid, other in st.processes.items():
            if pid != proc.pid and rid in (other.router_id, other.router_id_cfg):
                return f"% OSPF: Router-id {rid} is in use by ospf process {pid}"
        proc.router_id_cfg = rid
        if proc.router_id is not None and proc.router_id != rid and proc.neighbor_count():
            return '% OSPF: Reload or use "clear ip ospf process" command, for this to take effect'
        return ""

    def _ospf_network(self, tokens: list[str], on: bool) -> str:
        proc = self._ospf_proc()
        args = self._args(tokens, on)
        if len(args) < 4:
            return _INCOMPLETE
        addr, wildcard = _ip(args[0]), _ip(args[1])
        if addr is None:
            return _invalid_at(" ".join(tokens[:len(tokens) - len(args) + 1]), args[0])
        if wildcard is None:
            return _invalid_at(" ".join(tokens[:len(tokens) - len(args) + 2]), args[1])
        if not _kw(args[2], "area"):
            return _invalid_at(" ".join(tokens[:len(tokens) - len(args) + 3]), args[2])
        area = ospf.parse_area(args[3])
        if area is None:
            return _invalid_at(" ".join(tokens), args[3])
        dotted = "." in args[3]
        if proc is None:
            return ""
        same = [n for n in proc.networks if n[0] == addr and n[1] == wildcard]
        if on:
            if same:
                if same[0][2] == area:
                    return ""
                return (f'% OSPF: "network {addr} {wildcard}" is already configured in area '
                        f"{ospf.area_text(same[0][2], same[0][3])}")
            proc.networks.append((addr, wildcard, area, dotted))
            proc.area_dotted.setdefault(area, dotted)
            return ""
        if not same:
            return ""
        if same[0][2] != area:
            return "% OSPF: Specified area is not configured"
        proc.networks.remove(same[0])
        return ""

    def _ospf_passive(self, tokens: list[str], on: bool) -> str:
        proc = self._ospf_proc()
        args = self._args(tokens, on)
        if not args:
            return _INCOMPLETE
        if proc is None:
            return ""
        if _kw(args[0], "default") and len(args) == 1:
            proc.passive_default = on
            proc.passive.clear()
            proc.nonpassive.clear()
            return ""
        idx = len(tokens) - len(args)
        name = self._ospf_iface_name(tokens, idx)
        if name is None:
            return _invalid_at(" ".join(tokens), args[0])
        if proc.passive_default:
            (proc.nonpassive.discard if on else proc.nonpassive.add)(name)
        else:
            (proc.passive.add if on else proc.passive.discard)(name)
        return ""

    def _ospf_ref_bw(self, tokens: list[str], on: bool) -> str:
        proc = self._ospf_proc()
        if proc is None:
            return ""
        if not on:
            proc.ref_bw = 100
            return ""
        args = tokens[2:]
        if not args:
            return _INCOMPLETE
        value = _num(args[0], 1, 4294967)
        if value is None:
            return _invalid_at(" ".join(tokens), args[0])
        proc.ref_bw = value
        return ("% OSPF: Reference bandwidth is changed.\n"
                "        Please ensure reference bandwidth is consistent across all routers.")

    def _ospf_area(self, tokens: list[str], on: bool) -> str:
        proc = self._ospf_proc()
        args = self._args(tokens, on)
        if len(args) < 2:
            return _INCOMPLETE
        area = ospf.parse_area(args[0])
        if area is None:
            return _invalid_at(" ".join(tokens[:len(tokens) - len(args) + 1]), args[0])
        if proc is None:
            return ""
        cfg = proc.areas.setdefault(area, ospf.AreaCfg())
        proc.area_dotted.setdefault(area, "." in args[0])
        what, rest = args[1], args[2:]
        if _kw(what, "stub"):
            if area == 0 and on:
                return "% OSPF: Backbone can not be configured as stub area"
            if rest and not _kw(rest[0], "no-summary"):
                return _invalid_at(" ".join(tokens), rest[0])
            if on:
                cfg.stub = True
                cfg.no_summary = cfg.no_summary or bool(rest)
            elif rest:
                cfg.no_summary = False
            else:
                cfg.stub = cfg.no_summary = False
        elif _kw(what, "authentication") and len(what) > 1:
            if rest and not _kw(rest[0], "message-digest"):
                return _invalid_at(" ".join(tokens), rest[0])
            cfg.auth = ("md5" if rest else "plain") if on else None
        elif _kw(what, "default-cost") and len(what) > 1:
            if on:
                cost = _num(rest[0], 0, 16777215) if rest else None
                if cost is None:
                    return _INCOMPLETE if not rest else _invalid_at(" ".join(tokens), rest[0])
                cfg.default_cost = cost
            else:
                cfg.default_cost = 1
        else:
            return _invalid_at(" ".join(tokens[:len(tokens) - len(args) + 2]), what)
        if cfg == ospf.AreaCfg():
            proc.areas.pop(area, None)
        return ""

    def _metric_opts(self, tokens: list[str], args: list[str], allow: tuple) -> object:
        opts: dict = {}
        i = 0
        while i < len(args):
            tok = args[i]
            if "always" in allow and _kw(tok, "always"):
                opts["always"] = True
            elif "subnets" in allow and _kw(tok, "subnets"):
                opts["subnets"] = True
            elif _kw(tok, "metric-type") and len(tok) > 6:
                if i + 1 >= len(args):
                    return _INCOMPLETE
                value = _num(args[i + 1], 1, 2)
                if value is None:
                    return _invalid_at(" ".join(tokens), args[i + 1])
                opts["metric_type"] = value
                i += 1
            elif _kw(tok, "metric"):
                if i + 1 >= len(args):
                    return _INCOMPLETE
                value = _num(args[i + 1], 0, 16777214)
                if value is None:
                    return _invalid_at(" ".join(tokens), args[i + 1])
                opts["metric"] = value
                i += 1
            else:
                return _invalid_at(" ".join(tokens), tok)
            i += 1
        return opts

    def _ospf_default_info(self, tokens: list[str], on: bool) -> str:
        proc = self._ospf_proc()
        if proc is None:
            return ""
        if not on:
            proc.default_info = None
            return ""
        opts = self._metric_opts(tokens, tokens[2:], ("always",))
        if isinstance(opts, str):
            return opts
        proc.default_info = opts
        return ""

    def _ospf_redistribute(self, tokens: list[str], on: bool, kind: str) -> str:
        proc = self._ospf_proc()
        if proc is None:
            return ""
        if not on:
            proc.redistribute.pop(kind, None)
            return ""
        opts = self._metric_opts(tokens, tokens[2:], ("subnets",))
        if isinstance(opts, str):
            return opts
        proc.redistribute[kind] = opts
        if not opts.get("subnets"):
            return "% Only classful networks will be redistributed"
        return ""

    def _ospf_max_paths(self, tokens: list[str], on: bool) -> str:
        proc = self._ospf_proc()
        if proc is None:
            return ""
        if not on:
            proc.max_paths = 4
            return ""
        if len(tokens) < 2:
            return _INCOMPLETE
        value = _num(tokens[1], 1, 32)
        if value is None:
            return _invalid_at(" ".join(tokens), tokens[1])
        proc.max_paths = value
        return ""

    def _ospf_log_adj(self, tokens: list[str], on: bool) -> str:
        proc = self._ospf_proc()
        if proc is None:
            return ""
        detail = len(tokens) > (1 if on else 2)
        if on:
            proc.log_adj = True
            proc.log_detail = proc.log_detail or detail
        elif detail:
            proc.log_detail = False
        else:
            proc.log_adj = proc.log_detail = False
        return ""

    # -- interface ---------------------------------------------------------

    def _cmd_ip_ospf(self, tokens: list[str], negate: bool, keyword: Optional[str]) -> str:
        owner = self._ospf_owner()
        name = self.current_iface
        if owner is None or name is None:
            return _invalid_at(" ".join(tokens), tokens[-1])
        st = ospf.state_of(owner)
        cfg = st.cfg(name)
        base = 3 if negate else 2
        if keyword is None:
            args = tokens[base:]
            if not args:
                return _INCOMPLETE
            pid = _num(args[0], 1, 65535)
            if pid is None:
                return _invalid_at(" ".join(tokens[:base + 1]), args[0])
            if negate:
                cfg.process = cfg.area = None
                self._ospf_tidy(st, name)
                return ""
            if len(args) < 3 or not _kw(args[1], "area"):
                return _INCOMPLETE if len(args) < 2 else _invalid_at(" ".join(tokens[:base + 2]), args[1])
            area = ospf.parse_area(args[2])
            if area is None:
                return _invalid_at(" ".join(tokens), args[2])
            if not getattr(owner, "routing_enabled", True):
                return "% IP routing not enabled"
            st.processes.setdefault(pid, ospf.Process(pid=pid))
            cfg.process, cfg.area, cfg.area_dotted = pid, area, "." in args[2]
            return ""
        args = tokens[base + 1:]
        line = " ".join(tokens)
        if negate:
            if keyword == "authentication":
                cfg.auth = None
            elif keyword == "authentication-key":
                cfg.auth_key = None
            elif keyword == "cost":
                cfg.cost = None
            elif keyword == "dead-interval":
                cfg.dead = None
            elif keyword == "hello-interval":
                cfg.hello = None
            elif keyword == "message-digest-key":
                key_id = _num(args[0], 1, 255) if args else None
                if key_id is None:
                    return _INCOMPLETE if not args else _invalid_at(line, args[0])
                cfg.md5_keys.pop(key_id, None)
            elif keyword == "network":
                cfg.network = None
            elif keyword == "priority":
                cfg.priority = 1
            self._ospf_tidy(st, name)
            return ""
        if keyword == "authentication":
            if not args:
                cfg.auth = "plain"
            elif _kw(args[0], "message-digest"):
                cfg.auth = "md5"
            elif _kw(args[0], "null"):
                cfg.auth = "null"
            else:
                return _invalid_at(line, args[0])
            return ""
        if not args:
            return _INCOMPLETE
        if keyword == "authentication-key":
            key = args[-1]
            cfg.auth_key = key[:8]
            if len(key) > 8:
                return "% OSPF: Warning: The password/key will be truncated to 8 characters"
            return ""
        if keyword == "message-digest-key":
            key_id = _num(args[0], 1, 255)
            if key_id is None:
                return _invalid_at(line, args[0])
            if len(args) < 3 or not _kw(args[1], "md5"):
                return _INCOMPLETE if len(args) < 2 else _invalid_at(line, args[1])
            cfg.md5_keys[key_id] = args[-1][:16]
            return ""
        if keyword == "network":
            if _kw(args[0], "point-to-point"):
                cfg.network = "point-to-point"
            elif _kw(args[0], "broadcast"):
                cfg.network = "broadcast"
            else:
                return _invalid_at(line, args[0])
            return ""
        limits = {"cost": (1, 65535), "dead-interval": (1, 65535),
                  "hello-interval": (1, 65535), "priority": (0, 255)}
        low, high = limits[keyword]
        value = _num(args[0], low, high)
        if value is None:
            return _invalid_at(line, args[0])
        setattr(cfg, {"cost": "cost", "dead-interval": "dead", "hello-interval": "hello",
                      "priority": "priority"}[keyword], value)
        return ""

    @staticmethod
    def _ospf_tidy(st: ospf.OSPFState, name: str) -> None:
        cfg = st.iface_cfg.get(name)
        if cfg is not None and cfg.is_default():
            del st.iface_cfg[name]

    # -- clear -------------------------------------------------------------

    def _cmd_clear_ospf(self, tokens: list[str]) -> str:
        args = tokens[3:]
        pid = None
        if args and args[0].isdigit():
            pid = int(args[0])
            args = args[1:]
        if not args:
            return _INCOMPLETE
        if not _kw(args[0], "process"):
            return _invalid_at(" ".join(tokens), args[0])
        owner = self._ospf_owner()
        if owner is None or not ospf.has_ospf(owner):
            return ""
        self._ospf_clear_pid = pid
        self.pending_input = "ospf_clear"
        return ""

    def _ospf_clear_confirm(self, value: str) -> str:
        self.pending_input = None
        if not value or not "yes".startswith(value.lower()):
            return ""
        owner = self._ospf_owner()
        st = ospf.state_of(owner)
        pid = getattr(self, "_ospf_clear_pid", None)
        for k in sorted(st.processes):
            if pid is None or k == pid:
                ospf.reset_process(self.simulation, owner, st.processes[k])
        self.simulation.run_ospf(exchange=False)
        return ""

    # -- show --------------------------------------------------------------

    def _ospf_procs(self) -> list[ospf.Process]:
        owner = self._ospf_owner()
        if owner is None or not ospf.has_ospf(owner):
            return []
        st = ospf.state_of(owner)
        return [st.processes[k] for k in sorted(st.processes)]

    def _nbr_role(self, oi: ospf.OspfIface, nbr: ospf.Neighbor) -> str:
        if oi.kind == ospf.P2P:
            return "  -"
        if nbr.ip == oi.dr:
            return "DR"
        if nbr.ip == oi.bdr:
            return "BDR"
        return "DROTHER"

    def _cmd_show_ospf_nbr(self, tokens: list[str], detail: bool) -> str:
        now = self.simulation.lab_time
        lines: list[str] = []
        if not detail:
            rows = []
            for proc in self._ospf_procs():
                for oi in sorted(proc.ifaces.values(), key=lambda o: o.name):
                    for nbr in sorted(oi.neighbors.values(), key=lambda n: n.rid, reverse=True):
                        dead = hms(oi.dead - (now - nbr.last_heard))
                        state = f"{nbr.state}/{self._nbr_role(oi, nbr)}"
                        rows.append(f"{str(nbr.rid):<15} {nbr.priority:>3}   {state:<15} {dead:<11} "
                                    f"{str(nbr.ip):<15} {long_name(oi.name)}")
            if not rows:
                return ""
            return "\n".join(["", "Neighbor ID     Pri   State           Dead Time   Address         Interface"]
                             + rows)
        for proc in self._ospf_procs():
            for oi in sorted(proc.ifaces.values(), key=lambda o: o.name):
                for nbr in sorted(oi.neighbors.values(), key=lambda n: n.rid):
                    lines += [
                        f" Neighbor {nbr.rid}, interface address {nbr.ip}",
                        f"    In the area {proc.area_name(oi.area)} via interface {long_name(oi.name)}",
                        f"    Neighbor priority is {nbr.priority}, State is {nbr.state}",
                        f"    DR is {nbr.dr} BDR is {nbr.bdr}",
                        "    Options is 0x12 in Hello (E-bit, L-bit)" if not proc.area_cfg(oi.area).stub
                        else "    Options is 0x10 in Hello (L-bit)",
                        f"    Dead timer due in {hms(oi.dead - (now - nbr.last_heard))}",
                        f"    Neighbor is up for {hms(now - nbr.since)}",
                        "    Index 1/1/1, retransmission queue length 0, number of retransmission 0",
                        "",
                    ]
        return "\n".join(lines).rstrip("\n")

    def _cmd_show_ospf_iface_brief(self, tokens: list[str]) -> str:
        rows = []
        state_word = {"WAITING": "WAIT", "DROTHER": "DROTH", "LOOPBACK": "LOOP"}
        for proc in self._ospf_procs():
            for oi in sorted(proc.ifaces.values(), key=lambda o: o.name):
                full = sum(1 for n in oi.neighbors.values() if n.state == ospf.FULL)
                addr = f"{oi.addr}/{oi.network.prefixlen}"
                rows.append(f"{short_name(oi.name):<12} {proc.pid:<5} {proc.area_name(oi.area):<15} "
                            f"{addr:<18} {oi.cost:<5} {state_word.get(oi.state, oi.state):<5} "
                            f"{full}/{len(oi.neighbors)}")
        if not rows:
            return ""
        return "\n".join(["Interface    PID   Area            IP Address/Mask    Cost  State Nbrs F/C"]
                         + rows)

    def _cmd_show_ospf_iface(self, tokens: list[str]) -> str:
        device = self.simulation.topology.devices[self.device_id]
        args = tokens[4:]
        names = None
        if args:
            name = self._ospf_iface_name(tokens, 4)
            if name is None:
                return _invalid_at(" ".join(tokens), args[0])
            names = [name]
        procs = self._ospf_procs()
        blocks = []
        targets = names or sorted({n for p in procs for n in p.ifaces})
        for name in targets:
            proc = next((p for p in procs if name in p.ifaces), None)
            iface = device.interfaces[name]
            from simulator_core.cli.helpers import _status_words
            status, proto = _status_words(iface)
            head = f"{long_name(name)} is {status}, line protocol is {proto}"
            if proc is None:
                blocks.append(f"{head}\n  OSPF not enabled on this interface")
                continue
            blocks.append(self._ospf_iface_block(proc, proc.ifaces[name], head))
        return "\n".join(blocks)

    def _ospf_iface_block(self, proc: ospf.Process, oi: ospf.OspfIface, head: str) -> str:
        now = self.simulation.lab_time
        st = self._ospf_state()
        cfg = st.iface_cfg.get(oi.name)
        via = ("Interface Enable" if cfg is not None and cfg.process == proc.pid
               else "Network Statement")
        lines = [
            head,
            f"  Internet Address {oi.addr}/{oi.network.prefixlen}, Area {proc.area_name(oi.area)}, "
            f"Attached via {via}",
            f"  Process ID {proc.pid}, Router ID {proc.router_id}, Network Type {oi.kind}, Cost: {oi.cost}",
            "  Topology-MTID    Cost    Disabled    Shutdown      Topology Name",
            f"        0           {oi.cost:<9} no          no            Base",
        ]
        if oi.kind == ospf.LOOPBACK:
            lines.append("  Loopback interface is treated as a stub Host")
            return "\n".join(lines)
        state = {"DROTHER": "DROTHER", "WAITING": "WAITING", "P2P": "POINT_TO_POINT"}.get(oi.state, oi.state)
        lines.append(f"  Transmit Delay is 1 sec, State {state}" +
                     (f", Priority {oi.priority}" if oi.kind == ospf.BROADCAST else ""))
        if oi.kind == ospf.BROADCAST:
            def rid_of(ip):
                if ip == oi.addr:
                    return proc.router_id
                return next((n.rid for n in oi.neighbors.values() if n.ip == ip), ip)
            if oi.dr != ospf.ZERO:
                lines.append(f"  Designated Router (ID) {rid_of(oi.dr)}, Interface address {oi.dr}")
            else:
                lines.append("  No designated router on this network")
            if oi.bdr != ospf.ZERO:
                lines.append(f"  Backup Designated router (ID) {rid_of(oi.bdr)}, Interface address {oi.bdr}")
            else:
                lines.append("  No backup designated router on this network")
        lines.append(f"  Timer intervals configured, Hello {oi.hello}, Dead {oi.dead}, "
                     f"Wait {oi.dead}, Retransmit 5")
        lines.append(f"    oob-resync timeout {oi.dead}")
        if oi.passive:
            lines.append("    No Hellos (Passive interface)")
        else:
            due = oi.hello if oi.last_tx is None else oi.hello - ((now - oi.last_tx) % oi.hello)
            lines.append(f"    Hello due in {hms(due)}")
        lines += ["  Supports Link-local Signaling (LLS)", "  Cisco NSF helper support enabled",
                  "  IETF NSF helper support enabled", "  Index 1/1/1, flood queue length 0",
                  "  Next 0x0(0)/0x0(0)/0x0(0)", "  Last flood scan length is 1, maximum is 1",
                  "  Last flood scan time is 0 msec, maximum is 0 msec"]
        adjacent = [n for n in oi.neighbors.values() if n.state == ospf.FULL]
        lines.append(f"  Neighbor Count is {len(oi.neighbors)}, Adjacent neighbor count is {len(adjacent)}")
        for n in sorted(adjacent, key=lambda n: n.rid):
            role = {"DR": "  (Designated Router)", "BDR": "  (Backup Designated Router)"}.get(
                self._nbr_role(oi, n), "")
            lines.append(f"    Adjacent with neighbor {n.rid}{role}")
        lines.append("  Suppress hello for 0 neighbor(s)")
        auth_type, _key, key_id = ospf.auth_of(st, proc, oi.name, oi.area)
        if auth_type == 1:
            lines.append("  Simple password authentication enabled")
        elif auth_type == 2:
            lines.append("  Cryptographic authentication enabled")
            if key_id:
                lines.append(f"    Youngest key id is {key_id}")
        return "\n".join(lines)

    def _cmd_show_ip_ospf(self, tokens: list[str]) -> str:
        args = tokens[3:]
        procs = self._ospf_procs()
        if args:
            if not args[0].isdigit():
                return _invalid_at(" ".join(tokens), args[0])
            procs = [p for p in procs if p.pid == int(args[0])]
        now = self.simulation.lab_time
        out: list[str] = []
        for p in procs:
            if p.router_id is None:
                out.append(f' Routing Process "ospf {p.pid}" is not running (no router ID)')
                continue
            areas = sorted({oi.area for oi in p.ifaces.values()} | set(p.areas))
            stub = sum(1 for a in areas if p.area_cfg(a).stub)
            ext = len(p.db.get("external", []))
            lines = [
                f' Routing Process "ospf {p.pid}" with ID {p.router_id}',
                f" Start time: {hms(p.started_at or 0)}, Time elapsed: {hms(now - (p.started_at or 0))}",
                " Supports only single TOS(TOS0) routes",
                " Supports opaque LSA",
                " Supports Link-local Signaling (LLS)",
                " Supports area transit capability",
                " Supports NSSA (compatible with RFC 3101)",
                " Event-log enabled, Maximum number of events: 1000, Mode: cyclic",
            ]
            if p.is_abr:
                lines.append(" It is an area border router")
            if p.is_asbr:
                lines.append(" It is an autonomous system boundary router")
                lines.append(" Redistributing External Routes from,")
                for kind in ("connected", "static"):
                    r = p.redistribute.get(kind)
                    if r is not None:
                        lines.append(f"    {kind}" + (", includes subnets in redistribution"
                                                      if r.get("subnets") else ""))
            lines += [
                " Router is not originating router-LSAs with maximum metric",
                " Initial SPF schedule delay 5000 msecs",
                " Minimum hold time between two consecutive SPFs 10000 msecs",
                " Maximum wait time between two consecutive SPFs 10000 msecs",
                " Incremental-SPF disabled",
                " Minimum LSA interval 5 secs",
                " Minimum LSA arrival 1000 msecs",
                " LSA group pacing timer 240 secs",
                " Interface flood pacing timer 33 msecs",
                " Retransmission pacing timer 66 msecs",
                f" Number of external LSA {ext}. Checksum Sum 0x{sum(e['checksum'] for e in p.db.get('external', [])):06X}",
                " Number of opaque AS LSA 0. Checksum Sum 0x000000",
                " Number of DCbitless external and opaque AS LSA 0",
                " Number of DoNotAge external and opaque AS LSA 0",
                f" Number of areas in this router is {len(areas)}. {len(areas) - stub} normal {stub} stub 0 nssa",
                " Number of areas transit capable is 0",
                " External flood list length 0",
                " IETF NSF helper support enabled",
                " Cisco NSF helper support enabled",
                f" Reference bandwidth unit is {p.ref_bw} mbps",
            ]
            for a in areas:
                cfg = p.area_cfg(a)
                ifs = [oi for oi in p.ifaces.values() if oi.area == a]
                loops = sum(1 for oi in ifs if oi.kind == ospf.LOOPBACK)
                adb = p.db.get("areas", {}).get(a, {})
                count = sum(len(adb.get(k, [])) for k in ("router", "network", "summary", "asbr"))
                checksum = sum(r["checksum"] for k in ("router", "network", "summary", "asbr")
                               for r in adb.get(k, []))
                lines.append(f"    Area BACKBONE({p.area_name(a)})" if a == 0 else f"    Area {p.area_name(a)}")
                lines.append(f"        Number of interfaces in this area is {len(ifs)}"
                             + (f" ({loops} loopback)" if loops else ""))
                if cfg.stub:
                    lines.append("        It is a stub area" + (", no summary LSA in this area"
                                                                  if cfg.no_summary else ""))
                    if p.is_abr:
                        lines.append(f"          generates stub default route with cost {cfg.default_cost}")
                lines.append({"plain": "        Area has simple password authentication",
                              "md5": "        Area has message digest authentication"}.get(
                                  cfg.auth, "        Area has no authentication"))
                if p.last_spf is not None:
                    lines.append(f"        SPF algorithm last executed {hms(now - p.last_spf)} ago")
                lines += [f"        SPF algorithm executed {p.spf_runs} times",
                          "        Area ranges are",
                          f"        Number of LSA {count}. Checksum Sum 0x{checksum:06X}",
                          "        Number of opaque link LSA 0. Checksum Sum 0x000000",
                          "        Number of DCbitless LSA 0",
                          "        Number of indication LSA 0",
                          "        Number of DoNotAge LSA 0",
                          "        Flood list length 0", ""]
            out.append("\n".join(lines))
        return "\n".join(out).rstrip("\n")

    def _cmd_show_ospf_db(self, tokens: list[str], kind: Optional[str]) -> str:
        out: list[str] = []
        for p in self._ospf_procs():
            if p.router_id is None:
                continue
            out += ["", f"            OSPF Router with ID ({p.router_id}) (Process ID {p.pid})"]
            areas = p.db.get("areas", {})
            sections = (("router", "Router Link States", "Link count"),
                        ("network", "Net Link States", ""),
                        ("summary", "Summary Net Link States", ""),
                        ("asbr", "Summary ASB Link States", ""))
            for a in sorted(areas):
                for key, title, extra in sections:
                    want = {"asbr-summary": "asbr"}.get(kind, kind)
                    rows = areas[a].get(key, [])
                    if (want is None and not rows) or (want is not None and want != key):
                        continue
                    out += ["", f"                {title} (Area {p.area_name(a)})", ""]
                    if want is None:
                        out.append(f"Link ID         ADV Router      Age         Seq#       Checksum {extra}".rstrip())
                        for r in rows:
                            tail = f" {r['links']}" if key == "router" else ""
                            out.append(f"{str(r['id']):<16}{str(r['adv']):<16}{r['age']:<12}"
                                       f"0x{r['seq']:08X} 0x{r['checksum']:06X}{tail}")
                    else:
                        for r in rows:
                            out += self._lsa_detail(key, r)
            ext = p.db.get("external", [])
            if (kind is None and ext) or kind == "external":
                out += ["", "                Type-5 AS External Link States", ""]
                if kind is None:
                    out.append("Link ID         ADV Router      Age         Seq#       Checksum Tag")
                    for r in ext:
                        out.append(f"{str(r['id']):<16}{str(r['adv']):<16}{r['age']:<12}"
                                   f"0x{r['seq']:08X} 0x{r['checksum']:06X} 0")
                else:
                    for r in ext:
                        out += self._lsa_detail("external", r)
        return "\n".join(out)

    @staticmethod
    def _lsa_detail(key: str, r: dict) -> list[str]:
        ls_type = {"router": "Router Links", "network": "Network Links",
                   "summary": "Summary Links(Network)", "asbr": "Summary Links(AS Boundary Router)",
                   "external": "AS External Link"}[key]
        lines = [f"  LS age: {r['age']}",
                 "  Options: (No TOS-capability, DC)",
                 f"  LS Type: {ls_type}",
                 f"  Link State ID: {r['id']}" + (" (Network address)" if key in ("summary", "external") else
                                                   " (address of Designated Router)" if key == "network" else ""),
                 f"  Advertising Router: {r['adv']}",
                 f"  LS Seq Number: {r['seq']:08X}",
                 f"  Checksum: 0x{r['checksum']:X}"]
        if key == "router":
            lsa = r["lsa"]
            if lsa.get("abr"):
                lines.append("  Area Border Router")
            if lsa.get("asbr"):
                lines.append("  AS Boundary Router")
            lines += [f"  Number of Links: {r['links']}", ""]
            for link in lsa["links"]:
                if link[0] == "stub":
                    lines += ["    Link connected to: a Stub Network",
                              f"     (Link ID) Network/subnet number: {link[1].network_address}",
                              f"     (Link Data) Network Mask: {link[1].netmask}"]
                elif link[0] == "transit":
                    lines += ["    Link connected to: a Transit Network",
                              f"     (Link ID) Designated Router address: {link[1]}",
                              f"     (Link Data) Router Interface address: {link[2]}"]
                else:
                    lines += ["    Link connected to: another Router (point-to-point)",
                              f"     (Link ID) Neighboring Router ID: {link[1]}",
                              f"     (Link Data) Router Interface address: {link[2]}"]
                lines += ["      Number of MTID metrics: 0", f"       TOS 0 Metrics: {link[3] if link[0] != 'stub' else link[2]}", ""]
        elif key == "network":
            lines += [f"  Network Mask: /{bin(int(r['mask'])).count('1')}"]
            lines += [f"        Attached Router: {rid}" for rid in r["attached"]] + [""]
        elif key in ("summary", "asbr"):
            if key == "summary":
                lines.append(f"  Network Mask: /{bin(int(r['mask'])).count('1')}")
            lines += ["        MTID: 0 ", f"        Metric: {r['metric']} ", ""]
        else:
            lines += [f"  Network Mask: /{bin(int(r['mask'])).count('1')}",
                      f"        Metric Type: {r['type']} (Larger than any link state path)"
                      if r["type"] == 2 else "        Metric Type: 1 (Comparable directly to link state metric)",
                      "        MTID: 0 ", f"        Metric: {r['metric']} ",
                      "        Forward Address: 0.0.0.0", "        External Route Tag: 0", ""]
        return lines

    def _cmd_show_ip_protocols(self, tokens: list[str]) -> str:
        procs = self._ospf_procs()
        if not procs:
            return ""
        now = self.simulation.lab_time
        owner = self._ospf_owner()
        st = ospf.state_of(owner)
        out = ["*** IP Routing is NSF aware ***", ""]
        for p in procs:
            areas = sorted({oi.area for oi in p.ifaces.values()} | set(p.areas))
            stub = sum(1 for a in areas if p.area_cfg(a).stub)
            out += [f'Routing Protocol is "ospf {p.pid}"',
                    "  Outgoing update filter list for all interfaces is not set",
                    "  Incoming update filter list for all interfaces is not set",
                    f"  Router ID {p.router_id or '0.0.0.0'}"]
            if p.is_abr:
                out.append("  It is an area border router")
            if p.is_asbr:
                out.append("  It is an autonomous system boundary router")
                out.append("  Redistributing External Routes from,")
                for kind in ("connected", "static"):
                    r = p.redistribute.get(kind)
                    if r is not None:
                        out.append(f"    {kind}" + (", includes subnets in redistribution"
                                                    if r.get("subnets") else ""))
            out += [f"  Number of areas in this router is {len(areas)}. "
                    f"{len(areas) - stub} normal {stub} stub 0 nssa",
                    f"  Maximum path: {p.max_paths}",
                    "  Routing for Networks:"]
            out += [f"    {a} {w} area {ospf.area_text(ar, d)}" for a, w, ar, d in p.networks]
            explicit: dict = {}
            for name, cfg in sorted(st.iface_cfg.items()):
                if cfg.process == p.pid and cfg.area is not None:
                    explicit.setdefault(cfg.area, []).append(name)
            for area, names in sorted(explicit.items()):
                out.append(f"  Routing on Interfaces Configured Explicitly (Area {p.area_name(area)}):")
                out += [f"    {long_name(n)}" for n in names]
            passive = sorted(n for n, oi in p.ifaces.items() if oi.passive)
            if passive:
                out.append("  Passive Interface(s):")
                out += [f"    {long_name(n)}" for n in passive]
            out += ["  Routing Information Sources:",
                    "    Gateway         Distance      Last Update"]
            from simulator_core.l3.routing import RouteSource
            sources: dict = {}
            for r in owner.routing_table.routes:
                if r.source == RouteSource.OSPF and r.ospf_process == p.pid and r.origin is not None:
                    sources[r.origin] = max(sources.get(r.origin, 0), r.installed_at)
            for rid, when in sorted(sources.items()):
                out.append(f"    {str(rid):<15} {110:>8}      {hms(now - when)}")
            out += ["  Distance: (default is 110)", ""]
        return "\n".join(out).rstrip("\n")

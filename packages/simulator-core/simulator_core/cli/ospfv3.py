"""
OSPFv3 commands (the protocol is l3/ospfv3.py):

    (config)# ipv6 router ospf 1
    (config-rtr)# router-id 1.1.1.1
    (config-rtr)# passive-interface Loopback0 | default
    (config-rtr)# area 1 stub [no-summary] | area 1 default-cost 10
    (config-rtr)# area 1 nssa [no-summary] [default-information-originate ...] [no-redistribution]
    (config-rtr)# area 1 range 2001:DB8:1::/48 [advertise | not-advertise] [cost <n>]
    (config-rtr)# area 1 virtual-link 3.3.3.3 [hello-interval <n>] [dead-interval <n>]
    (config-rtr)# area 1 filter-list prefix <name> {in | out}
    (config-rtr)# default-information originate [always] [metric <n>] [metric-type <1-2>]
    (config-rtr)# redistribute {connected | static} [metric <n>] [metric-type <1-2>]
    (config-rtr)# summary-prefix 2001:DB8:100::/40 [not-advertise] [tag <n>]
    (config-rtr)# [no] discard-route [internal] [external]
    (config-rtr)# distribute-list prefix-list <name> {in [<if>] | out [connected | static]}
    (config-rtr)# auto-cost reference-bandwidth 1000
    (config-rtr)# maximum-paths 2, log-adjacency-changes [detail]
    (config-if)# ipv6 ospf 1 area 0
    (config-if)# ipv6 ospf cost 10 | priority 0 | hello-interval 5 | dead-interval 20
    (config-if)# ipv6 ospf network point-to-point | broadcast, ipv6 ospf mtu-ignore

    show ipv6 ospf [<pid>] | neighbor [detail] | interface [brief | <if>] | database
    show ipv6 ospf virtual-links
    show ipv6 protocols, show ipv6 route ospf, clear ipv6 ospf [<pid>] process

Virtual links take no authentication here (IPsec on IOS), as areas take none.

The router-mode settings are the same as OSPFv2's, so those handlers
(cli/ospf.py) run against the OSPFv3 process.
"""

from __future__ import annotations

from ipaddress import IPv6Network
from typing import Optional

from simulator_core.cli.engine import CLIMode, Cmd, _invalid_at
from simulator_core.cli.ospf import OspfCommands, _kw, _num, hms
from simulator_core.l3 import ospf as V2
from simulator_core.l3 import ospfv3
from simulator_core.naming import long_name, short_name

_INCOMPLETE = "% Incomplete command."
_NOT_ENABLED = "% IPv6 routing not enabled"


# ---------------------------------------------------------------------------
# Command trees (grafted under the ipv6 commands in cli/ipv6.py)
# ---------------------------------------------------------------------------

def ospfv3_router_cmd(negate: bool) -> Cmd:
    """``[no] ipv6 router ospf <pid>``."""
    return Cmd("router", "Enable an IPV6 routing process", children=[
        Cmd("ospf", "Open Shortest Path First (OSPF)", args_hint="<1-65535>",
            handler=lambda s, t: s._cmd_ipv6_router_ospf(t, negate)),
    ])


_IF_KEYWORDS = [
    ("cost", "Interface cost", "<1-65535>"),
    ("dead-interval", "Interval after which a neighbor is declared dead", "<1-65535>"),
    ("hello-interval", "Time between HELLO packets", "<1-65535>"),
    ("mtu-ignore", "Ignores the MTU in DBD packets", ""),
    ("network", "Network type", "broadcast | point-to-point"),
    ("priority", "Router priority", "<0-255>"),
]


def ospfv3_iface_cmd(negate: bool) -> Cmd:
    """``[no] ipv6 ospf ...`` in interface configuration."""
    return Cmd("ospf", "OSPF interface commands", args_hint="<1-65535> area <area-id>",
               fallback=True, handler=lambda s, t: s._cmd_ipv6_ospf(t, negate, None),
               children=[
                   Cmd(k, h, args_hint=a, handler=lambda s, t, k=k: s._cmd_ipv6_ospf(t, negate, k))
                   for k, h, a in _IF_KEYWORDS
               ])


def ospfv3_show_cmds() -> list[Cmd]:
    """``show ipv6 ospf ...`` and ``show ipv6 protocols``."""
    return [
        Cmd("ospf", "OSPF information", fallback=True, args_hint="[<1-65535>]",
            handler=lambda s, t: s._cmd_show_ipv6_ospf(t), children=[
                Cmd("neighbor", "Neighbor list", handler=lambda s, t: s._cmd_show_ospfv3_nbr(t, False),
                    children=[Cmd("detail", "detail of all neighbors",
                                  handler=lambda s, t: s._cmd_show_ospfv3_nbr(t, True))]),
                Cmd("interface", "Interface information", fallback=True,
                    handler=lambda s, t: s._cmd_show_ospfv3_iface(t), children=[
                        Cmd("brief", "Brief summary of OSPF interfaces",
                            handler=lambda s, t: s._cmd_show_ospfv3_iface_brief(t)),
                    ]),
                Cmd("database", "Database summary", handler=lambda s, t: s._cmd_show_ospfv3_db(t)),
                Cmd("virtual-links", "Virtual link information",
                    handler=lambda s, t: s._cmd_show_ospfv3_vlinks(t)),
            ]),
        Cmd("protocols", "IPv6 Routing Protocols", handler=lambda s, t: s._cmd_show_ipv6_protocols(t)),
    ]


def ospfv3_clear_cmd() -> Cmd:
    return Cmd("ospf", "OSPF clear commands", fallback=True, args_hint="[<1-65535>] process",
               handler=lambda s, t: s._cmd_clear_ospfv3(t), children=[
                   Cmd("process", "Reset OSPF process", handler=lambda s, t: s._cmd_clear_ospfv3(t)),
               ])


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------

def ospfv3_iface_lines(owner, name: str) -> list[str]:
    """`` ipv6 ospf ...`` lines of one interface."""
    st = owner.__dict__.get("ospfv3") if owner is not None else None
    cfg = st.iface_cfg.get(name) if st is not None else None
    if cfg is None:
        return []
    lines = []
    if cfg.network is not None:
        lines.append(f" ipv6 ospf network {cfg.network}")
    if cfg.hello is not None:
        lines.append(f" ipv6 ospf hello-interval {cfg.hello}")
    if cfg.dead is not None:
        lines.append(f" ipv6 ospf dead-interval {cfg.dead}")
    if cfg.priority != 1:
        lines.append(f" ipv6 ospf priority {cfg.priority}")
    if cfg.cost is not None:
        lines.append(f" ipv6 ospf cost {cfg.cost}")
    if cfg.mtu_ignore:
        lines.append(" ipv6 ospf mtu-ignore")
    if cfg.process is not None and cfg.area is not None:
        lines.append(f" ipv6 ospf {cfg.process} area {V2.area_text(cfg.area, cfg.area_dotted)}")
    return lines


def ospfv3_running_config(owner) -> list[str]:
    """The ``ipv6 router ospf`` blocks (after the ``ipv6 route`` lines)."""
    st = owner.__dict__.get("ospfv3") if owner is not None else None
    if st is None:
        return []
    lines: list[str] = []
    for pid in sorted(st.processes):
        p = st.processes[pid]
        lines += ["!", f"ipv6 router ospf {pid}"]
        if p.router_id_cfg is not None:
            lines.append(f" router-id {p.router_id_cfg}")
        if not p.log_adj:
            lines.append(" no log-adjacency-changes")
        elif p.log_detail:
            lines.append(" log-adjacency-changes detail")
        if p.ref_bw != 100:
            lines.append(f" auto-cost reference-bandwidth {p.ref_bw}")
        if not (p.discard_internal or p.discard_external):
            lines.append(" no discard-route")
        elif not p.discard_internal:
            lines.append(" no discard-route internal")
        elif not p.discard_external:
            lines.append(" no discard-route external")
        for area in sorted(p.areas):
            a = p.areas[area]
            name = p.area_name(area)
            if a.stub:
                lines.append(f" area {name} stub" + (" no-summary" if a.no_summary else ""))
            if a.nssa:
                line = f" area {name} nssa"
                if a.nssa_no_redist:
                    line += " no-redistribution"
                if a.nssa_default is not None:
                    line += " default-information-originate"
                    if a.nssa_default.get("metric") is not None:
                        line += f" metric {a.nssa_default['metric']}"
                    if a.nssa_default.get("metric_type") == 1:
                        line += " metric-type 1"
                if a.no_summary:
                    line += " no-summary"
                lines.append(line)
            if a.default_cost != 1:
                lines.append(f" area {name} default-cost {a.default_cost}")
            for net in sorted(a.ranges, key=lambda n: (int(n.network_address), n.prefixlen)):
                r = a.ranges[net]
                lines.append(f" area {name} range {_v6(net)}"
                             + ("" if r.get("advertise", True) else " not-advertise")
                             + (f" cost {r['cost']}" if r.get("cost") is not None else ""))
            if a.filter_in:
                lines.append(f" area {name} filter-list prefix {a.filter_in} in")
            if a.filter_out:
                lines.append(f" area {name} filter-list prefix {a.filter_out} out")
        for (transit, rid), vl in sorted(p.vlinks.items()):
            line = f" area {p.area_name(transit)} virtual-link {rid}"
            if vl.hello != 10:
                line += f" hello-interval {vl.hello}"
            if vl.dead != 4 * vl.hello:
                line += f" dead-interval {vl.dead}"
            lines.append(line)
        if p.passive_default:
            lines.append(" passive-interface default")
            lines += [f" no passive-interface {long_name(n)}" for n in sorted(p.nonpassive)]
        else:
            lines += [f" passive-interface {long_name(n)}" for n in sorted(p.passive)]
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
        for kind in ("connected", "static"):
            r = p.redistribute.get(kind)
            if r is None:
                continue
            line = f" redistribute {kind}"
            if r.get("metric"):
                line += f" metric {r['metric']}"
            if r.get("metric_type") == 1:
                line += " metric-type 1"
            lines.append(line)
        for net in sorted(p.summary_addrs, key=lambda n: (int(n.network_address), n.prefixlen)):
            sa = p.summary_addrs[net]
            lines.append(f" summary-prefix {_v6(net)}"
                         + ("" if sa.get("advertise", True) else " not-advertise")
                         + (f" tag {sa['tag']}" if sa.get("tag") else ""))
        for key, (_kind, name) in sorted(p.dist_in.items()):
            lines.append(f" distribute-list prefix-list {name} in" + (f" {long_name(key)}" if key else ""))
        for key, (_kind, name) in sorted(p.dist_out.items()):
            lines.append(f" distribute-list prefix-list {name} out" + (f" {key}" if key else ""))
        if p.max_paths != 4:
            lines.append(f" maximum-paths {p.max_paths}")
    return lines


def _v6(net) -> str:
    """A prefix as IOS prints it: 2001:DB8:1::/48."""
    return f"{str(net.network_address).upper()}/{net.prefixlen}"


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

class Ospfv3Commands:
    """OSPFv3 configuration and show commands (mixed into ``CLISession``)."""

    # -- helpers -----------------------------------------------------------

    def _ospfv3_owner(self):
        stack = self._ipv6_stack()
        return stack.owner if stack is not None and stack.is_router else None

    def _ospfv3_proc(self) -> Optional[V2.Process]:
        cur = self.current_router
        owner = self._ospfv3_owner()
        if not isinstance(cur, tuple) or owner is None:
            return None
        return ospfv3.state_of(owner).processes.get(cur[1])

    def _ospfv3_procs(self) -> list[V2.Process]:
        owner = self._ospfv3_owner()
        if owner is None or not ospfv3.has_ospf(owner):
            return []
        st = ospfv3.state_of(owner)
        return [st.processes[k] for k in sorted(st.processes)]

    @staticmethod
    def _no_router_id(pid: int) -> str:
        return (f"%OSPFv3-4-NORTRID: Process OSPFv3-{pid}-IPv6 could not pick a router-id,\n"
                f"please configure manually")

    # -- ipv6 router ospf --------------------------------------------------

    def _cmd_ipv6_router_ospf(self, tokens: list[str], negate: bool) -> str:
        args = tokens[4:] if negate else tokens[3:]
        if not args:
            return _INCOMPLETE
        pid = _num(args[0], 1, 65535)
        if pid is None:
            return _invalid_at(" ".join(tokens), args[0])
        owner = self._ospfv3_owner()
        if owner is None:
            return _invalid_at(" ".join(tokens), tokens[1 if negate else 0])
        if negate:
            ospfv3.remove_process(self.simulation, owner, pid)
            return ""
        if not owner.ipv6.unicast_routing:
            return _NOT_ENABLED
        st = ospfv3.state_of(owner)
        new = pid not in st.processes
        proc = st.processes.setdefault(pid, V2.Process(pid=pid))
        self.mode = CLIMode.ROUTER_CONFIG
        self.current_router = ("v3", pid)
        if new:
            taken = [p.router_id for k, p in st.processes.items() if k != pid and p.router_id]
            if V2.pick_router_id(owner, proc, taken) is None:
                return self._no_router_id(pid)
        return ""

    def _ospfv3_router_tree(self) -> list[Cmd]:
        R = OspfCommands

        def on(fn):
            return lambda s, t: s._ospfv3_run(fn, t, True)

        def off(fn):
            return lambda s, t: s._ospfv3_run(fn, t, False)

        def area(on_):
            # The OSPFv2 handler, but ranges are IPv6 prefixes and virtual
            # links take no authentication (IPsec on IOS).
            def run(s, t):
                args = t[1:] if on_ else t[2:]
                if len(args) >= 2 and _kw(args[1], "range"):
                    return s._ospfv3_run(Ospfv3Commands._ospfv3_area_range, t, on_)
                if len(args) >= 2 and _kw(args[1], "virtual-link") and len(args[1]) > 1:
                    for w in args[3:]:
                        if len(w) > 1 and any(k.startswith(w.lower()) for k in
                                              ("authentication", "authentication-key",
                                               "message-digest-key")):
                            return _invalid_at(" ".join(t), w)
                return s._ospfv3_run(R._ospf_area, t, on_)
            return run

        def redistribute(on_, kind):
            return lambda s, t: s._ospfv3_run(
                lambda self, tk, o: self._ospfv3_redistribute(tk, o, kind), t, on_)

        V3 = Ospfv3Commands
        common = [
            Cmd("area", "OSPF area parameters",
                args_hint="<area-id> {stub [no-summary] | nssa [...] | default-cost <n> | "
                          "range <X:X::X/len> [...] | virtual-link <A.B.C.D> [...] | "
                          "filter-list prefix <name> {in | out}}", handler=area(True)),
            Cmd("discard-route", "Enable or disable discard-route installation",
                args_hint="[internal] [external]", handler=on(R._ospf_discard)),
            Cmd("distribute-list", "Filter networks in routing updates",
                args_hint="prefix-list <name> {in [<interface>] | out [connected | static]}",
                handler=on(V3._ospfv3_distribute)),
            Cmd("redistribute", "Redistribute IPv6 prefixes from another routing protocol", children=[
                Cmd("connected", "Connected", args_hint="[metric <0-16777214>] [metric-type <1-2>]",
                    handler=redistribute(True, "connected")),
                Cmd("static", "Static routes", args_hint="[metric <0-16777214>] [metric-type <1-2>]",
                    handler=redistribute(True, "static")),
            ]),
            Cmd("summary-prefix", "Configure IPv6 summary prefix",
                args_hint="<X:X:X:X::X/<0-128>> [not-advertise] [tag <n>]",
                handler=on(V3._ospfv3_summary)),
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
            Cmd("passive-interface", "Suppress routing updates on an interface",
                args_hint="default | <interface>", handler=on(R._ospf_passive)),
            Cmd("router-id", "router-id for this OSPF process", args_hint="<A.B.C.D>",
                handler=on(R._ospf_router_id)),
        ]
        negated = [
            Cmd("area", "OSPF area parameters", args_hint="<area-id> ...", handler=area(False)),
            Cmd("discard-route", "Enable or disable discard-route installation",
                args_hint="[internal] [external]", handler=off(R._ospf_discard)),
            Cmd("distribute-list", "Filter networks in routing updates",
                handler=off(V3._ospfv3_distribute)),
            Cmd("redistribute", "Redistribute IPv6 prefixes from another routing protocol", children=[
                Cmd("connected", "Connected", handler=redistribute(False, "connected")),
                Cmd("static", "Static routes", handler=redistribute(False, "static")),
            ]),
            Cmd("summary-prefix", "Configure IPv6 summary prefix", handler=off(V3._ospfv3_summary)),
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
            Cmd("passive-interface", "Suppress routing updates on an interface",
                args_hint="default | <interface>", handler=off(R._ospf_passive)),
            Cmd("router-id", "router-id for this OSPF process", handler=off(R._ospf_router_id)),
        ]
        return common + [
            Cmd("no", "Negate a command or set its defaults", children=negated),
            Cmd("do", "To run exec commands in config mode", args_hint="<exec-command>",
                handler=lambda s, t: s._cmd_do(t)),
            Cmd("exit", "Exit from IPv6 routing protocol configuration mode",
                handler=lambda s, t: s._cmd_end(t)),
            Cmd("end", "End and return to privileged EXEC", handler=lambda s, t: s._cmd_end(t)),
        ]

    def _ospfv3_run(self, handler, tokens: list[str], on: bool) -> str:
        """
        Run an OSPFv2 router-mode handler (cli/ospf.py) against this
        OSPFv3 process: for the call, the session's OSPF state and process
        are the OSPFv3 ones.  OSPFv3 areas have no "authentication" here
        (that is IPsec on IOS), so it is refused.
        """
        owner = self._ospfv3_owner()
        proc = self._ospfv3_proc()
        if owner is None or proc is None:
            return ""
        args = tokens[1:] if on else tokens[2:]
        if handler is OspfCommands._ospf_area and len(args) > 1 and _kw(args[1], "authentication"):
            return _invalid_at(" ".join(tokens), args[1])
        st = ospfv3.state_of(owner)
        self._ospf_state = lambda: st
        self._ospf_proc = lambda: proc
        try:
            out = handler(self, tokens, on)
        finally:
            del self._ospf_state
            del self._ospf_proc
        return out.replace("% OSPF:", "% OSPFv3:").replace("clear ip ospf", "clear ipv6 ospf")

    def _ospfv3_area_range(self, tokens: list[str], on: bool) -> str:
        """[no] area N range X:X::X/len [advertise | not-advertise] [cost n]"""
        from simulator_core.l3 import ipv6 as V6
        proc = self._ospf_proc()
        args = self._args(tokens, on)
        area = V2.parse_area(args[0]) if args else None
        if area is None:
            return _invalid_at(" ".join(tokens[:len(tokens) - len(args) + 1]), args[0])
        if len(args) < 3:
            return _INCOMPLETE
        parsed = V6.parse_prefixed(args[2])
        if parsed is None:
            return _invalid_at(" ".join(tokens), args[2])
        net = IPv6Network(f"{parsed[0]}/{parsed[1]}", strict=False)
        rest = args[3:]
        advertise, cost = True, None
        i = 0
        while i < len(rest):
            if _kw(rest[i], "not-advertise") and len(rest[i]) > 1:
                advertise = False
            elif _kw(rest[i], "advertise"):
                advertise = True
            elif _kw(rest[i], "cost"):
                if i + 1 >= len(rest):
                    return _INCOMPLETE
                cost = _num(rest[i + 1], 0, 16777215)
                if cost is None:
                    return _invalid_at(" ".join(tokens), rest[i + 1])
                i += 1
            else:
                return _invalid_at(" ".join(tokens), rest[i])
            i += 1
        cfg = proc.areas.setdefault(area, V2.AreaCfg())
        proc.area_dotted.setdefault(area, "." in args[0])
        if on:
            cfg.ranges[net] = {"advertise": advertise, "cost": cost}
        elif cost is not None and net in cfg.ranges and len(rest) == 2:
            cfg.ranges[net]["cost"] = None          # no area N range ... cost n
        else:
            cfg.ranges.pop(net, None)
        if cfg == V2.AreaCfg():
            proc.areas.pop(area, None)
        return ""

    def _ospfv3_summary(self, tokens: list[str], on: bool) -> str:
        """[no] summary-prefix X:X::X/len [not-advertise] [tag n]"""
        from simulator_core.l3 import ipv6 as V6
        proc = self._ospf_proc()
        args = self._args(tokens, on)
        if not args:
            return _INCOMPLETE
        parsed = V6.parse_prefixed(args[0])
        if parsed is None:
            return _invalid_at(" ".join(tokens), args[0])
        net = IPv6Network(f"{parsed[0]}/{parsed[1]}", strict=False)
        advertise, tag = True, 0
        i = 1
        while i < len(args):
            if _kw(args[i], "not-advertise"):
                advertise = False
            elif _kw(args[i], "tag"):
                if i + 1 >= len(args):
                    return _INCOMPLETE
                value = _num(args[i + 1], 0, 4294967295)
                if value is None:
                    return _invalid_at(" ".join(tokens), args[i + 1])
                tag = value
                i += 1
            else:
                return _invalid_at(" ".join(tokens), args[i])
            i += 1
        if on:
            proc.summary_addrs[net] = {"advertise": advertise, "tag": tag}
        else:
            proc.summary_addrs.pop(net, None)
        return ""

    def _ospfv3_distribute(self, tokens: list[str], on: bool) -> str:
        """[no] distribute-list prefix-list NAME {in [<if>] | out [connected | static]}"""
        args = self._args(tokens, on)
        if not args:
            return _INCOMPLETE
        word = args[0].lower()
        if len(word) > 1 and "route-map".startswith(word):
            return "% Route maps are not supported in this simulator; use a prefix list."
        if not (len(word) > 2 and "prefix-list".startswith(word)):
            return _invalid_at(" ".join(tokens), args[0])
        return OspfCommands._ospf_distribute(self, tokens, on)

    def _ospfv3_redistribute(self, tokens: list[str], on: bool, kind: str) -> str:
        """[no] redistribute {connected | static} [metric n] [metric-type 1|2]"""
        proc = self._ospf_proc()
        if not on:
            proc.redistribute.pop(kind, None)
            return ""
        opts = self._metric_opts(tokens, tokens[2:], ())
        if isinstance(opts, str):
            return opts
        proc.redistribute[kind] = opts
        return ""

    # -- interface ---------------------------------------------------------

    def _cmd_ipv6_ospf(self, tokens: list[str], negate: bool, keyword: Optional[str]) -> str:
        owner = self._ospfv3_owner()
        name = self.current_iface
        if owner is None or name is None:
            return _invalid_at(" ".join(tokens), tokens[-1])
        st = ospfv3.state_of(owner)
        cfg = st.cfg(name)
        base = 3 if negate else 2
        line = " ".join(tokens)
        if keyword is None:
            args = tokens[base:]
            if not args:
                return _INCOMPLETE
            pid = _num(args[0], 1, 65535)
            if pid is None:
                return _invalid_at(" ".join(tokens[:base + 1]), args[0])
            if negate:
                if cfg.process == pid:
                    cfg.process = cfg.area = None
                self._ospfv3_tidy(st, name)
                return ""
            if len(args) < 3 or not _kw(args[1], "area"):
                return _INCOMPLETE if len(args) < 2 else _invalid_at(" ".join(tokens[:base + 2]), args[1])
            area = V2.parse_area(args[2])
            if area is None or len(args) > 3:
                return _invalid_at(line, args[2] if area is None else args[3])
            if not owner.ipv6.unicast_routing:
                self._ospfv3_tidy(st, name)
                return _NOT_ENABLED
            # The process is created if need be; without a router ID it waits
            # for one (NORTRID is reported by "ipv6 router ospf", so a saved
            # configuration, whose router block comes after the interfaces,
            # loads quietly).
            proc = st.processes.setdefault(pid, V2.Process(pid=pid))
            cfg.process, cfg.area, cfg.area_dotted = pid, area, "." in args[2]
            proc.area_dotted.setdefault(area, "." in args[2])
            return ""
        args = tokens[base + 1:]
        if keyword == "mtu-ignore":
            if args:
                return _invalid_at(line, args[0])
            cfg.mtu_ignore = not negate
            self._ospfv3_tidy(st, name)
            return ""
        if negate:
            if keyword == "network":
                cfg.network = None
            elif keyword == "priority":
                cfg.priority = 1
            else:
                setattr(cfg, {"cost": "cost", "dead-interval": "dead",
                              "hello-interval": "hello"}[keyword], None)
            self._ospfv3_tidy(st, name)
            return ""
        if not args:
            return _INCOMPLETE
        if keyword == "network":
            if _kw(args[0], "point-to-point"):
                cfg.network = "point-to-point"
            elif _kw(args[0], "broadcast"):
                cfg.network = "broadcast"
            else:
                return _invalid_at(line, args[0])
            return ""
        low, high = (0, 255) if keyword == "priority" else (1, 65535)
        value = _num(args[0], low, high)
        if value is None or len(args) > 1:
            return _invalid_at(line, args[0] if value is None else args[1])
        setattr(cfg, {"cost": "cost", "dead-interval": "dead", "hello-interval": "hello",
                      "priority": "priority"}[keyword], value)
        return ""

    @staticmethod
    def _ospfv3_tidy(st, name: str) -> None:
        cfg = st.iface_cfg.get(name)
        if cfg is not None and cfg.is_default():
            del st.iface_cfg[name]

    # -- clear -------------------------------------------------------------

    def _cmd_clear_ospfv3(self, tokens: list[str]) -> str:
        args = tokens[3:]
        pid = None
        if args and args[0].isdigit():
            pid = int(args[0])
            args = args[1:]
        if not args:
            return _INCOMPLETE
        if not _kw(args[0], "process"):
            return _invalid_at(" ".join(tokens), args[0])
        owner = self._ospfv3_owner()
        if owner is None or not ospfv3.has_ospf(owner):
            return ""
        self._ospfv3_clear_pid = pid
        self.pending_input = "ospfv3_clear"
        return ""

    def _ospfv3_clear_confirm(self, value: str) -> str:
        self.pending_input = None
        if not value or not "yes".startswith(value.lower()):
            return ""
        owner = self._ospfv3_owner()
        if owner is None:
            return ""
        st = ospfv3.state_of(owner)
        pid = getattr(self, "_ospfv3_clear_pid", None)
        for k in sorted(st.processes):
            if pid is None or k == pid:
                ospfv3.reset_process(self.simulation, owner, st.processes[k])
        self.simulation.run_ospf(exchange=False)
        return ""

    # -- show --------------------------------------------------------------

    @staticmethod
    def _ospfv3_head(p: V2.Process) -> list[str]:
        return ["", f"            OSPFv3 Router with ID ({p.router_id}) (Process ID {p.pid})"]

    @staticmethod
    def _ospfv3_role(oi, nbr) -> str:
        if oi.kind in (V2.P2P, V2.VIRTUAL):
            return "  -"
        if nbr.rid == oi.dr:
            return "DR"
        if nbr.rid == oi.bdr:
            return "BDR"
        return "DROTHER"

    def _cmd_show_ospfv3_nbr(self, tokens: list[str], detail: bool) -> str:
        from simulator_core.l3 import ipv6 as V6
        now = self.simulation.lab_time
        out: list[str] = []
        for p in self._ospfv3_procs():
            if p.router_id is None:
                continue
            out += self._ospfv3_head(p) + [""]
            if not detail:
                out.append("Neighbor ID     Pri   State           Dead Time   Interface ID    Interface")
            for oi in sorted(p.ifaces.values(), key=lambda o: o.name):
                for nbr in sorted(oi.neighbors.values(), key=lambda n: n.rid, reverse=not detail):
                    dead = hms(oi.dead - (now - nbr.last_heard))
                    if not detail:
                        state = f"{nbr.state}/{self._ospfv3_role(oi, nbr)}"
                        out.append(f"{str(nbr.rid):<15} {nbr.priority:>3}   {state:<15} {dead:<11} "
                                   f"{nbr.iface_id:<15} {long_name(oi.name)}")
                        continue
                    out += [
                        f" Neighbor {nbr.rid}",
                        f"    In the area {p.area_name(oi.area)} via interface {long_name(oi.name)}",
                        f"    Neighbor: interface-id {nbr.iface_id}, link-local address {V6.fmt(nbr.ll)}",
                        f"    Neighbor priority is {nbr.priority}, State is {nbr.state}",
                        f"    DR is {nbr.dr} BDR is {nbr.bdr}",
                        "    Options is 0x000019 in Hello (V6-Bit, N-Bit, R-Bit)"
                        if p.area_cfg(oi.area).nssa
                        else "    Options is 0x000013 in Hello (V6-Bit, E-Bit, R-Bit)"
                        if not p.area_cfg(oi.area).stub
                        else "    Options is 0x000011 in Hello (V6-Bit, R-Bit)",
                        f"    Dead timer due in {dead}",
                        f"    Neighbor is up for {hms(now - nbr.since)}",
                        "    Index 1/1/1, retransmission queue length 0, number of retransmission 0",
                        "",
                    ]
        return "\n".join(out).rstrip("\n")

    def _cmd_show_ospfv3_iface_brief(self, tokens: list[str]) -> str:
        rows = []
        state_word = {"WAITING": "WAIT", "DROTHER": "DROTH", "LOOPBACK": "LOOP"}
        for p in self._ospfv3_procs():
            for oi in sorted(p.ifaces.values(), key=lambda o: o.name):
                full = sum(1 for n in oi.neighbors.values() if n.state == V2.FULL)
                rows.append(f"{short_name(oi.name):<12} {p.pid:<5} {p.area_name(oi.area):<15} "
                            f"{oi.iface_id:<10} {oi.cost:<5} {state_word.get(oi.state, oi.state):<5} "
                            f"{full}/{len(oi.neighbors)}")
        if not rows:
            return ""
        return "\n".join(["Interface    PID   Area            Intf ID    Cost  State Nbrs F/C"] + rows)

    def _cmd_show_ospfv3_iface(self, tokens: list[str]) -> str:
        from simulator_core.cli.helpers import _status_words
        device = self.simulation.topology.devices[self.device_id]
        args = tokens[4:]
        procs = self._ospfv3_procs()
        if args:
            vl = next((n for p in procs for n in p.ifaces if n.upper() == args[0].upper()
                       and n.startswith("OSPFv3_VL")), None) if len(args) == 1 else None
            name = vl or self._ospf_iface_name(tokens, 4)
            if name is None:
                if args[0].upper().startswith("OSPFV3_VL") and len(args) == 1:
                    return ""
                return _invalid_at(" ".join(tokens), args[0])
            targets = [name]
        else:
            targets = sorted({n for p in procs for n in p.ifaces})
        blocks = []
        for name in targets:
            proc = next((p for p in procs if name in p.ifaces), None)
            if name not in device.interfaces:
                # A virtual link (OSPFv3_VLn): up while it has a transit path.
                if proc is not None:
                    blocks.append(self._ospfv3_iface_block(
                        proc, proc.ifaces[name], f"{name} is up, line protocol is up"))
                continue
            status, proto = _status_words(device.interfaces[name])
            head = f"{long_name(name)} is {status}, line protocol is {proto}"
            if proc is None:
                blocks.append(f"{head}\n  OSPFv3 not enabled on this interface")
                continue
            blocks.append(self._ospfv3_iface_block(proc, proc.ifaces[name], head))
        return "\n".join(blocks)

    def _ospfv3_iface_block(self, p: V2.Process, oi, head: str) -> str:
        from simulator_core.l3 import ipv6 as V6
        now = self.simulation.lab_time
        lines = [
            head,
            f"  Interface ID {oi.iface_id}" if oi.kind == V2.VIRTUAL else
            f"  Link Local Address {V6.fmt(oi.ll)}, Interface ID {oi.iface_id}",
            f"  Area {p.area_name(oi.area)}, Process ID {p.pid}, Instance ID 0, Router ID {p.router_id}",
            f"  Network Type {oi.kind}, Cost: {oi.cost}",
        ]
        if oi.kind == V2.LOOPBACK:
            lines.append("  Loopback interface is treated as a stub Host")
            return "\n".join(lines)
        state = {"P2P": "POINT_TO_POINT"}.get(oi.state, oi.state)
        lines.append(f"  Transmit Delay is 1 sec, State {state}"
                     + (f", Priority {oi.priority}" if oi.kind == V2.BROADCAST else ""))
        if oi.kind == V2.BROADCAST:
            def local(rid):
                if rid == oi.addr:
                    return oi.ll
                nbr = oi.neighbors.get(rid)
                return nbr.ll if nbr is not None else None
            for role, rid, none in (("Designated Router", oi.dr, "  No designated router on this network"),
                                    ("Backup Designated router", oi.bdr,
                                     "  No backup designated router on this network")):
                ll = local(rid) if rid != V2.ZERO else None
                lines.append(f"  {role} (ID) {rid}, local address {V6.fmt(ll)}" if ll is not None
                             else none)
        lines.append(f"  Timer intervals configured, Hello {oi.hello}, Dead {oi.dead}, "
                     f"Wait {oi.dead}, Retransmit 5")
        if oi.passive:
            lines.append("    No Hellos (Passive interface)")
        else:
            due = oi.hello if oi.last_tx is None else oi.hello - ((now - oi.last_tx) % oi.hello)
            lines.append(f"    Hello due in {hms(due)}")
        lines += ["  Graceful restart helper support enabled", "  Index 1/1/1, flood queue length 0",
                  "  Next 0x0(0)/0x0(0)/0x0(0)", "  Last flood scan length is 1, maximum is 1",
                  "  Last flood scan time is 0 msec, maximum is 0 msec"]
        adjacent = [n for n in oi.neighbors.values() if n.state == V2.FULL]
        lines.append(f"  Neighbor Count is {len(oi.neighbors)}, Adjacent neighbor count is {len(adjacent)}")
        for n in sorted(adjacent, key=lambda n: n.rid):
            role = {"DR": "  (Designated Router)", "BDR": "  (Backup Designated Router)"}.get(
                self._ospfv3_role(oi, n), "")
            lines.append(f"    Adjacent with neighbor {n.rid}{role}")
        lines.append("  Suppress hello for 0 neighbor(s)")
        return "\n".join(lines)

    def _cmd_show_ipv6_ospf(self, tokens: list[str]) -> str:
        args = tokens[3:]
        procs = self._ospfv3_procs()
        if args:
            if not args[0].isdigit():
                return _invalid_at(" ".join(tokens), args[0])
            procs = [p for p in procs if p.pid == int(args[0])]
        now = self.simulation.lab_time
        out: list[str] = []
        for p in procs:
            if p.router_id is None:
                out.append(f' Routing Process "ospfv3 {p.pid}" is not running (no router ID)')
                continue
            areas = sorted({oi.area for oi in p.ifaces.values()} | set(p.areas))
            stub = sum(1 for a in areas if p.area_cfg(a).stub)
            nssa = sum(1 for a in areas if p.area_cfg(a).nssa)
            lines = [f" OSPFv3 {p.pid} address-family ipv6",
                     f" Router ID {p.router_id}"]
            if p.is_abr:
                lines.append(" It is an area border router")
            if p.is_asbr:
                lines.append(" It is an autonomous system boundary router")
            lines += [
                " Event-log enabled, Maximum number of events: 1000, Mode: cyclic",
                " Router is not originating router-LSAs with maximum metric",
                " Initial SPF schedule delay 5000 msecs",
                " Minimum hold time between two consecutive SPFs 10000 msecs",
                " Maximum wait time between two consecutive SPFs 10000 msecs",
                " Minimum LSA interval 5 secs",
                " Minimum LSA arrival 1000 msecs",
                " LSA group pacing timer 240 secs",
                " Interface flood pacing timer 33 msecs",
                " Retransmission pacing timer 66 msecs",
                f" Number of external LSA {len(p.db.get('external', []))}. "
                f"Checksum Sum 0x{sum(e['meta'][2] for e in p.db.get('external', [])):06X}",
                f" Number of areas in this router is {len(areas)}. {len(areas) - stub - nssa} normal "
                f"{stub} stub {nssa} nssa",
                f" Reference bandwidth unit is {p.ref_bw} mbps",
                " Relay willingness value is 128",
                " Pushback timer value is 2000 msecs",
                " Relay acknowledgement timer value is 1000 msecs",
                " LSA cache Disabled : current count 0, maximum 1000",
                " ACK cache Disabled : current count 0, maximum 1000",
                " Selective Peering is not enabled",
                " Hello requests and responses will be sent multicast",
            ]
            for a in areas:
                cfg = p.area_cfg(a)
                ifs = [oi for oi in p.ifaces.values() if oi.area == a]
                adb = p.db.get("areas", {}).get(a, {})
                rows = [r for k in ("router", "network", "link", "prefix", "inter", "nssa")
                        for r in adb.get(k, [])]
                lines.append(f"    Area BACKBONE({p.area_name(a)})" if a == 0 else f"    Area {p.area_name(a)}")
                lines.append(f"        Number of interfaces in this area is {len(ifs)}")
                if cfg.stub:
                    lines.append("        It is a stub area" + (", no summary LSA in this area"
                                                                  if cfg.no_summary else ""))
                    if p.is_abr:
                        lines.append(f"          generates stub default route with cost {cfg.default_cost}")
                if cfg.nssa:
                    lines.append("        It is a NSSA area" + (", no summary LSA in this area"
                                                                 if cfg.no_summary else ""))
                    if a in p.translates:
                        lines.append("        Perform type-7/type-5 LSA translation")
                    if p.is_abr and cfg.nssa_default is not None:
                        lines.append("        generates NSSA default route")
                if p.last_spf is not None:
                    lines.append(f"        SPF algorithm executed {p.spf_runs} times")
                lines += [f"        Number of LSA {len(rows)}. "
                          f"Checksum Sum 0x{sum(r['meta'][2] for r in rows):06X}",
                          "        Number of DCbitless LSA 0",
                          "        Number of indication LSA 0",
                          "        Number of DoNotAge LSA 0",
                          "        Flood list length 0"]
                if cfg.ranges:
                    lines.append("        Area ranges are")
                    for net in sorted(cfg.ranges, key=lambda n: (int(n.network_address), n.prefixlen)):
                        r = cfg.ranges[net]
                        active = p.discards.get(net)
                        state = f"Active({active[1]})" if active is not None else "Passive"
                        lines.append(f"           {_v6(net)} {state} "
                                     + ("Advertise" if r.get("advertise", True) else "DoNotAdvertise"))
                lines.append("")
            out.append("\n".join(lines))
        return "\n".join(out).rstrip("\n")

    def _cmd_show_ospfv3_db(self, tokens: list[str]) -> str:
        from simulator_core.l3 import ipv6 as V6
        if len(tokens) > 4:
            return _invalid_at(" ".join(tokens), tokens[4])
        out: list[str] = []
        for p in self._ospfv3_procs():
            if p.router_id is None:
                continue
            out += self._ospfv3_head(p)
            for a, adb in sorted(p.db.get("areas", {}).items()):
                area = p.area_name(a)

                def section(title, header, rows):
                    if rows:
                        out.extend(["", f"                {title} (Area {area})", "", header, *rows])

                section("Router Link States",
                        "ADV Router      Age         Seq#        Fragment ID  Link count  Bits",
                        [f"{str(r['adv']):<15} {r['meta'][0]:<11} 0x{r['meta'][1]:08X}  0            "
                         f"{r['links']:<11} {r['bits']}" for r in adb["router"]])
                section("Net Link States",
                        "ADV Router      Age         Seq#        Link ID    Rtr count",
                        [f"{str(r['adv']):<15} {r['meta'][0]:<11} 0x{r['meta'][1]:08X}  {r['id']:<10} "
                         f"{len(r['attached'])}" for r in adb["network"]])
                section("Inter Area Prefix Link States",
                        "ADV Router      Age         Seq#        Prefix",
                        [f"{str(r['adv']):<15} {r['meta'][0]:<11} 0x{r['meta'][1]:08X}  "
                         f"{V6.fmt(r['prefix'].network_address)}/{r['prefix'].prefixlen}"
                         for r in adb["inter"]])
                section("Type-7 AS External Link States",
                        "ADV Router      Age         Seq#        Prefix",
                        [f"{str(r['adv']):<15} {r['meta'][0]:<11} 0x{r['meta'][1]:08X}  "
                         f"{V6.fmt(r['prefix'].network_address)}/{r['prefix'].prefixlen}"
                         for r in adb.get("nssa", [])])
                section("Link (Type-8) Link States",
                        "ADV Router      Age         Seq#        Link ID    Interface",
                        [f"{str(r['adv']):<15} {r['meta'][0]:<11} 0x{r['meta'][1]:08X}  {r['id']:<10} "
                         f"{short_name(r['iface'])}" for r in adb["link"]])
                section("Intra Area Prefix Link States",
                        "ADV Router      Age         Seq#        Link ID    Ref-lstype  Ref-LSID",
                        [f"{str(r['adv']):<15} {r['meta'][0]:<11} 0x{r['meta'][1]:08X}  {r['id']:<10} "
                         f"{r['ref']:<11} {r['ref_id']}" for r in adb["prefix"]])
            ext = p.db.get("external", [])
            if ext:
                out += ["", "                Type-5 AS External Link States", "",
                        "ADV Router      Age         Seq#        Prefix"]
                out += [f"{str(r['adv']):<15} {r['meta'][0]:<11} 0x{r['meta'][1]:08X}  "
                        f"{V6.fmt(r['prefix'].network_address)}/{r['prefix'].prefixlen}" for r in ext]
        return "\n".join(out)

    def _cmd_show_ospfv3_vlinks(self, tokens: list[str]) -> str:
        """show ipv6 ospf virtual-links"""
        from simulator_core.l3 import ipv6 as V6
        now = self.simulation.lab_time
        stack = self._ipv6_stack()
        out: list[str] = []
        for p in self._ospfv3_procs():
            for key in sorted(p.vlinks):
                transit, rid = key
                cfg = p.vlinks[key]
                oi = next((o for o in p.ifaces.values() if o.vlink == key), None)
                nbr = next(iter(oi.neighbors.values()), None) if oi is not None else None
                name = ospfv3.vl_name(p, key)
                out.append(f"Virtual Link {name} to router {rid} is {'up' if oi is not None else 'down'}")
                if oi is not None:
                    out.append(f"  Interface ID {oi.iface_id}, IPv6 address {V6.fmt(oi.peer_addr)}")
                out += ["  Run as demand circuit", "  DoNotAge LSA allowed."]
                via = ""
                if oi is not None and stack is not None:
                    hop = stack.route(oi.peer_addr)
                    if hop is not None:
                        via = f", via interface {long_name(hop[0])}, Cost of using {oi.cost}"
                out.append(f"  Transit area {p.area_name(transit)}{via}")
                if oi is None:
                    out += [f"  Timer intervals configured, Hello {cfg.hello}, Dead {cfg.dead}, "
                            f"Wait {cfg.dead}, Retransmit 5", ""]
                    continue
                out += ["  Transmit Delay is 1 sec, State POINT_TO_POINT,",
                        f"  Timer intervals configured, Hello {oi.hello}, Dead {oi.dead}, "
                        f"Wait {oi.dead}, Retransmit 5"]
                due = oi.hello if oi.last_tx is None else oi.hello - ((now - oi.last_tx) % oi.hello)
                out.append(f"    Hello due in {hms(due)}")
                if nbr is not None:
                    out.append(f"    Adjacency State {nbr.state}"
                               + (" (Hello suppressed)" if nbr.state == V2.FULL else ""))
                out += ["    Index 1/1/1, retransmission queue length 0, number of retransmission 0", ""]
        return "\n".join(out).rstrip("\n")

    def _cmd_show_ipv6_protocols(self, tokens: list[str]) -> str:
        stack = self._ipv6_stack()
        if stack is None or not stack.is_router:
            return "% IPv6 routing tables are shown on routers and multilayer switches."
        owner = stack.owner
        out = ['IPv6 Routing Protocol is "connected"', 'IPv6 Routing Protocol is "application"',
               'IPv6 Routing Protocol is "ND"']
        st = owner.__dict__.get("ospfv3")
        for pid in sorted(st.processes) if st is not None else []:
            p = st.processes[pid]
            areas = sorted({oi.area for oi in p.ifaces.values()} | set(p.areas))
            stub = sum(1 for a in areas if p.area_cfg(a).stub)
            nssa = sum(1 for a in areas if p.area_cfg(a).nssa)
            out += [f'IPv6 Routing Protocol is "ospf {pid}"',
                    f"  Router ID {p.router_id or '0.0.0.0'}"]
            if p.is_abr:
                out.append("  Area border router")
            if p.is_asbr:
                out.append("  Autonomous system boundary router")
            out.append(f"  Number of areas: {len(areas) - stub - nssa} normal, {stub} stub, {nssa} nssa")
            by_area: dict = {}
            for name, cfg in sorted(st.iface_cfg.items()):
                if cfg.process == pid and cfg.area is not None:
                    by_area.setdefault(cfg.area, []).append(name)
            for area, names in sorted(by_area.items()):
                out.append(f"  Interfaces (Area {p.area_name(area)}):")
                out += [f"    {long_name(n)}" for n in names]
            out.append("  Redistribution:")
            kinds = [k for k in ("connected", "static") if k in p.redistribute]
            out += [f"    Redistributing protocol {k}" for k in kinds] or ["    None"]
            if p.dist_in.get(""):
                out.append(f"  Incoming update filter list for all interfaces is (prefix-list) "
                           f"{p.dist_in[''][1]}")
            for key, spec in sorted(p.dist_in.items()):
                if key:
                    out.append(f"  Incoming update filter list for {long_name(key)} is "
                               f"(prefix-list) {spec[1]}")
            if p.dist_out.get(""):
                out.append(f"  Outgoing update filter list for all interfaces is (prefix-list) "
                           f"{p.dist_out[''][1]}")
        if stack.static_routes:
            out.append('IPv6 Routing Protocol is "static"')
        return "\n".join(out)

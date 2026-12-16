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
    (config-router)# area 2 nssa [no-summary] [default-information-originate] [no-redistribution]
    (config-router)# area 1 range 10.1.0.0 255.255.0.0 [not-advertise] [cost 10]
    (config-router)# area 1 virtual-link 3.3.3.3 [hello-interval 5] [authentication message-digest]
    (config-router)# area 1 filter-list prefix NAME in | out
    (config-router)# summary-address 172.16.0.0 255.255.0.0 [not-advertise]
    (config-router)# [no] discard-route [internal] [external], [no] compatible rfc1583
    (config-router)# distribute-list {10 | prefix NAME} in [<if>] | out [connected | static]
    (config-if)# ip ospf 1 area 0
    (config-if)# ip ospf cost 10 | priority 0 | hello-interval 5 | dead-interval 20
    (config-if)# ip ospf network point-to-point
    (config-if)# ip ospf authentication message-digest
    (config-if)# ip ospf message-digest-key 1 md5 CISCO
    (config-if)# ip ospf mtu-ignore, mtu 1600, ip mtu 1400

    show ip ospf [neighbor [detail] | interface [brief | <if> | OSPF_VL0] | virtual-links
                 | database [... | nssa-external]]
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
    ("mtu-ignore", "Ignores the MTU in DBD packets", ""),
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
                                     ("external", "External link states"),
                                     ("nssa-external", "NSSA External link states"))
                    ]),
                Cmd("virtual-links", "Virtual link information",
                    handler=lambda s, t: s._cmd_show_ospf_vlinks(t)),
            ]),
        Cmd("protocols", "IP routing protocol process parameters and statistics",
            handler=lambda s, t: s._cmd_show_ip_protocols(t)),
    ]


def _iface_mtu(session, tokens: list[str], negate: bool, ip: bool) -> str:
    """[no] mtu <64-9216>  |  [no] ip mtu <68-mtu>  (interface configuration)"""
    device = session.simulation.topology.devices.get(session.device_id)
    iface = device.interfaces.get(session.current_iface or "") if device is not None else None
    if iface is None:
        return ""
    if negate:
        if ip:
            iface.ip_mtu = None
        else:
            iface.mtu = 1500
            if iface.ip_mtu is not None and iface.ip_mtu > 1500:
                iface.ip_mtu = None
            if getattr(iface, "ipv6_mtu", None) is not None and iface.ipv6_mtu > 1500:
                iface.ipv6_mtu = None
        return ""
    args = tokens[2:] if ip else tokens[1:]
    if not args:
        return _INCOMPLETE
    if ip:
        value = _num(args[0], 68, iface.mtu)
        if value is None:
            if args[0].isdigit() and int(args[0]) > iface.mtu:
                return f"% Interface {long_name(iface.name)} IP MTU can not be larger than its MTU ({iface.mtu})"
            return _invalid_at(" ".join(tokens), args[0])
        iface.ip_mtu = None if value == iface.mtu else value
        return ""
    value = _num(args[0], 64, 9216)
    if value is None:
        return _invalid_at(" ".join(tokens), args[0])
    iface.mtu = value
    if iface.ip_mtu is not None and iface.ip_mtu > value:
        iface.ip_mtu = None
    if getattr(iface, "ipv6_mtu", None) is not None and iface.ipv6_mtu > value:
        iface.ipv6_mtu = None
    return ""


def mtu_iface_cmds(negate: bool) -> tuple[Cmd, Cmd]:
    """(``mtu``, ``ip mtu``) in interface configuration (routers, multilayer switches)."""
    hint = "" if negate else "<64-9216>"
    return (Cmd("mtu", "Set the interface Maximum Transmission Unit (MTU)", args_hint=hint,
                handler=lambda s, t: _iface_mtu(s, t, negate, False)),
            Cmd("mtu", "Set IP Maximum Transmission Unit", args_hint="" if negate else "<68-9216>",
                handler=lambda s, t: _iface_mtu(s, t, negate, True)))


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
    if cfg.mtu_ignore:
        lines.append(" ip ospf mtu-ignore")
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
        if not p.rfc1583:
            lines.append(" no compatible rfc1583")
        if not (p.discard_internal or p.discard_external):
            lines.append(" no discard-route")
        elif not p.discard_internal:
            lines.append(" no discard-route internal")
        elif not p.discard_external:
            lines.append(" no discard-route external")
        for area in sorted(p.areas):
            a = p.areas[area]
            name = p.area_name(area)
            if a.auth is not None:
                lines.append(f" area {name} authentication" + (" message-digest" if a.auth == "md5" else ""))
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
                lines.append(f" area {name} range {net.network_address} {net.netmask}"
                             + ("" if r.get("advertise", True) else " not-advertise")
                             + (f" cost {r['cost']}" if r.get("cost") is not None else ""))
            if a.filter_in:
                lines.append(f" area {name} filter-list prefix {a.filter_in} in")
            if a.filter_out:
                lines.append(f" area {name} filter-list prefix {a.filter_out} out")
        for (transit, rid), vl in sorted(p.vlinks.items()):
            base = f" area {p.area_name(transit)} virtual-link {rid}"
            line = base
            if vl.hello != 10:
                line += f" hello-interval {vl.hello}"
            if vl.dead != 4 * vl.hello:
                line += f" dead-interval {vl.dead}"
            if vl.auth is not None:
                line += " authentication" + {"md5": " message-digest", "null": " null", "plain": ""}[vl.auth]
            lines.append(line)
            if vl.auth_key:
                lines.append(f"{base} authentication-key {vl.auth_key}")
            for key_id in sorted(vl.md5_keys):
                lines.append(f"{base} message-digest-key {key_id} md5 {vl.md5_keys[key_id]}")
        for net in sorted(p.summary_addrs, key=lambda n: (int(n.network_address), n.prefixlen)):
            sa = p.summary_addrs[net]
            lines.append(f" summary-address {net.network_address} {net.netmask}"
                         + ("" if sa.get("advertise", True) else " not-advertise")
                         + (f" tag {sa['tag']}" if sa.get("tag") else ""))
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
        for key, (kind, name) in sorted(p.dist_in.items()):
            what = f"prefix {name}" if kind == "prefix" else name
            lines.append(f" distribute-list {what} in" + (f" {long_name(key)}" if key else ""))
        for key, (kind, name) in sorted(p.dist_out.items()):
            what = f"prefix {name}" if kind == "prefix" else name
            lines.append(f" distribute-list {what} out" + (f" {key}" if key else ""))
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
                args_hint="<area-id> {stub [no-summary] | nssa [no-summary] [default-information-originate]"
                          " [no-redistribution] | range <A.B.C.D> <mask> [advertise | not-advertise]"
                          " [cost <n>] | virtual-link <router-id> [hello-interval <n>] [dead-interval <n>]"
                          " [authentication ...] | filter-list prefix <name> {in | out}"
                          " | authentication [message-digest] | default-cost <n>}",
                handler=on(R._ospf_area)),
            Cmd("compatible", "OSPF compatibility list", children=[
                Cmd("rfc1583", "compatible with RFC 1583", handler=on(R._ospf_rfc1583)),
            ]),
            Cmd("discard-route", "Enable or disable discard-route installation",
                args_hint="[internal] [external]", handler=on(R._ospf_discard)),
            Cmd("distribute-list", "Filter networks in routing updates",
                args_hint="{<access-list> | prefix <name>} {in [<interface>] | out [connected | static]}",
                handler=on(R._ospf_distribute)),
            Cmd("summary-address", "Configure IP address summaries",
                args_hint="<A.B.C.D> <mask> [not-advertise] [tag <n>]", handler=on(R._ospf_summary)),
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
            Cmd("compatible", "OSPF compatibility list", children=[
                Cmd("rfc1583", "compatible with RFC 1583", handler=off(R._ospf_rfc1583)),
            ]),
            Cmd("discard-route", "Enable or disable discard-route installation",
                args_hint="[internal] [external]", handler=off(R._ospf_discard)),
            Cmd("distribute-list", "Filter networks in routing updates",
                args_hint="{<access-list> | prefix <name>} {in [<interface>] | out [connected | static]}",
                handler=off(R._ospf_distribute)),
            Cmd("summary-address", "Configure IP address summaries",
                args_hint="<A.B.C.D> <mask>", handler=off(R._ospf_summary)),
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
        name = proc.area_name(area)
        transit = any(k[0] == area for k in proc.vlinks)
        out = ""
        if _kw(what, "stub"):
            if area == 0 and on:
                return "% OSPF: Backbone can not be configured as stub area"
            if on and cfg.nssa:
                return f"% OSPF: Area {name} is already configured as NSSA"
            if on and transit:
                return f"% OSPF: Area {name} is a transit area for a virtual link, it can not be a stub area"
            if rest and not _kw(rest[0], "no-summary"):
                return _invalid_at(" ".join(tokens), rest[0])
            if on:
                cfg.stub = True
                cfg.no_summary = cfg.no_summary or bool(rest)
            elif rest:
                cfg.no_summary = False
            else:
                cfg.stub = cfg.no_summary = False
        elif _kw(what, "nssa"):
            out = self._ospf_area_nssa(tokens, cfg, area, name, rest, on, transit)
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
        elif _kw(what, "range"):
            out = self._ospf_area_range(tokens, cfg, rest, on)
        elif _kw(what, "filter-list"):
            if len(rest) < 3:
                return _INCOMPLETE
            if not _kw(rest[0], "prefix"):
                return _invalid_at(" ".join(tokens), rest[0])
            if _kw(rest[2], "in"):
                cfg.filter_in = rest[1] if on else None
            elif _kw(rest[2], "out"):
                cfg.filter_out = rest[1] if on else None
            else:
                return _invalid_at(" ".join(tokens), rest[2])
        elif _kw(what, "virtual-link"):
            out = self._ospf_vlink(tokens, proc, cfg, area, name, rest, on)
        else:
            return _invalid_at(" ".join(tokens[:len(tokens) - len(args) + 2]), what)
        if cfg == ospf.AreaCfg():
            proc.areas.pop(area, None)
        return out

    def _ospf_area_nssa(self, tokens, cfg, area, name, rest, on, transit) -> str:
        """area N nssa [no-summary] [default-information-originate [metric n] [metric-type n]] [no-redistribution]"""
        if area == 0 and on:
            return "% OSPF: Backbone can not be configured as NSSA area"
        if on and cfg.stub:
            return f"% OSPF: Area {name} is already configured as stub"
        if on and transit:
            return f"% OSPF: Area {name} is a transit area for a virtual link, it can not be an NSSA"
        no_summary = no_redist = False
        dio = None
        i = 0
        while i < len(rest):
            tok = rest[i].lower()
            if tok.startswith("no-s") and "no-summary".startswith(tok):
                no_summary = True
            elif tok.startswith("no-r") and "no-redistribution".startswith(tok):
                no_redist = True
            elif _kw(tok, "default-information-originate"):
                dio = {}
                while i + 1 < len(rest) and _kw(rest[i + 1], "metric-type" if "-" in rest[i + 1] else "metric"):
                    word = rest[i + 1].lower()
                    if i + 2 >= len(rest):
                        return _INCOMPLETE
                    if "-" in word:
                        value = _num(rest[i + 2], 1, 2)
                        key = "metric_type"
                    else:
                        value = _num(rest[i + 2], 0, 16777214)
                        key = "metric"
                    if value is None:
                        return _invalid_at(" ".join(tokens), rest[i + 2])
                    dio[key] = value
                    i += 2
            else:
                return _invalid_at(" ".join(tokens), rest[i])
            i += 1
        if on:
            cfg.nssa = True
            cfg.no_summary = cfg.no_summary or no_summary
            cfg.nssa_no_redist = cfg.nssa_no_redist or no_redist
            if dio is not None:
                cfg.nssa_default = dio
            return ""
        if not rest:
            cfg.nssa = cfg.no_summary = cfg.nssa_no_redist = False
            cfg.nssa_default = None
            return ""
        if no_summary:
            cfg.no_summary = False
        if no_redist:
            cfg.nssa_no_redist = False
        if dio is not None:
            cfg.nssa_default = None
        return ""

    def _ospf_area_range(self, tokens, cfg, rest, on) -> str:
        """area N range A.B.C.D M.M.M.M [advertise | not-advertise] [cost n]"""
        from ipaddress import IPv4Network
        from simulator_core.cli.helpers import _mask_prefix
        if len(rest) < 2:
            return _INCOMPLETE
        addr, mask = _ip(rest[0]), _ip(rest[1])
        if addr is None:
            return _invalid_at(" ".join(tokens), rest[0])
        plen = _mask_prefix(int(mask)) if mask is not None else None
        if plen is None:
            return _invalid_at(" ".join(tokens), rest[1])
        net = IPv4Network(f"{addr}/{plen}", strict=False)
        advertise, cost = True, None
        i = 2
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
        if on:
            cfg.ranges[net] = {"advertise": advertise, "cost": cost}
        elif cost is not None and net in cfg.ranges and len(rest) == 4:
            cfg.ranges[net]["cost"] = None          # no area N range ... cost n
        else:
            cfg.ranges.pop(net, None)
        return ""

    def _ospf_vlink(self, tokens, proc, cfg, area, name, rest, on) -> str:
        """area T virtual-link RID [hello-interval n] [dead-interval n] [authentication ...] [keys]"""
        if not rest:
            return _INCOMPLETE
        rid = _ip(rest[0])
        if rid is None:
            return _invalid_at(" ".join(tokens), rest[0])
        if area == 0:
            return "% OSPF: Backbone area cannot be configured as transit area"
        if on and (cfg.stub or cfg.nssa):
            return f"% OSPF: Area {name} is a stub or nssa so virtual links are not allowed"
        key = (area, rid)
        opts = rest[1:]
        vl = proc.vlinks.get(key)
        if not on:
            if not opts or vl is None:
                proc.vlinks.pop(key, None)
                return ""
        else:
            vl = vl or ospf.VLinkCfg()
        i = 0
        while i < len(opts):
            tok = opts[i].lower()
            arg = opts[i + 1] if i + 1 < len(opts) else None
            if tok.startswith("authentication-") and "authentication-key".startswith(tok):
                if on and arg is None:
                    return _INCOMPLETE
                vl.auth_key = arg[:8] if on else None
                i += 1 if on else 0
            elif len(tok) > 1 and "authentication".startswith(tok):
                if arg is not None and _kw(arg, "message-digest") and len(arg) > 1:
                    mode = "md5"
                    i += 1
                elif arg is not None and _kw(arg, "null"):
                    mode = "null"
                    i += 1
                else:
                    mode = "plain"
                vl.auth = mode if on else None
            elif _kw(tok, "message-digest-key") and len(tok) > 1:
                key_id = _num(arg, 1, 255) if arg is not None else None
                if key_id is None:
                    return _INCOMPLETE if arg is None else _invalid_at(" ".join(tokens), arg)
                if on:
                    if i + 3 >= len(opts) or not _kw(opts[i + 2], "md5"):
                        return _INCOMPLETE
                    vl.md5_keys[key_id] = opts[i + 3][:16]
                    i += 3
                else:
                    vl.md5_keys.pop(key_id, None)
                    i += 1
            elif tok in ("hello-interval", "dead-interval", "retransmit-interval", "transmit-delay") \
                    or any(w.startswith(tok) and len(tok) > 1 for w in
                           ("hello-interval", "dead-interval", "retransmit-interval", "transmit-delay")):
                word = next(w for w in ("hello-interval", "dead-interval", "retransmit-interval",
                                        "transmit-delay") if w.startswith(tok))
                if on:
                    value = _num(arg, 1, 8192) if arg is not None else None
                    if value is None:
                        return _INCOMPLETE if arg is None else _invalid_at(" ".join(tokens), arg)
                    if word == "hello-interval":
                        if vl.dead == 4 * vl.hello:
                            vl.dead = 4 * value
                        vl.hello = value
                    elif word == "dead-interval":
                        vl.dead = value
                    i += 1
                elif word == "hello-interval":
                    vl.hello = 10
                elif word == "dead-interval":
                    vl.dead = 4 * vl.hello
            else:
                return _invalid_at(" ".join(tokens), opts[i])
            i += 1
        proc.vlinks[key] = vl
        return ""

    def _ospf_summary(self, tokens: list[str], on: bool) -> str:
        """[no] summary-address A.B.C.D M.M.M.M [not-advertise] [tag n]"""
        from ipaddress import IPv4Network
        from simulator_core.cli.helpers import _mask_prefix
        proc = self._ospf_proc()
        args = self._args(tokens, on)
        if len(args) < 2:
            return _INCOMPLETE
        addr, mask = _ip(args[0]), _ip(args[1])
        if addr is None:
            return _invalid_at(" ".join(tokens), args[0])
        plen = _mask_prefix(int(mask)) if mask is not None else None
        if plen is None:
            return _invalid_at(" ".join(tokens), args[1])
        net = IPv4Network(f"{addr}/{plen}", strict=False)
        advertise, tag = True, 0
        i = 2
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
        if proc is None:
            return ""
        if on:
            proc.summary_addrs[net] = {"advertise": advertise, "tag": tag}
        else:
            proc.summary_addrs.pop(net, None)
        return ""

    def _ospf_discard(self, tokens: list[str], on: bool) -> str:
        """[no] discard-route [internal] [external]"""
        proc = self._ospf_proc()
        args = self._args(tokens, on)
        kinds = set()
        for tok in args:
            if _kw(tok, "internal"):
                kinds.add("internal")
            elif _kw(tok, "external"):
                kinds.add("external")
            elif not tok.isdigit():               # an administrative distance: accepted
                return _invalid_at(" ".join(tokens), tok)
        if proc is None:
            return ""
        for kind in kinds or {"internal", "external"}:
            setattr(proc, f"discard_{kind}", on)
        return ""

    def _ospf_rfc1583(self, tokens: list[str], on: bool) -> str:
        """[no] compatible rfc1583: summary cost from the cheapest (RFC 1583) or dearest component."""
        proc = self._ospf_proc()
        if proc is not None:
            proc.rfc1583 = on
        return ""

    def _ospf_distribute(self, tokens: list[str], on: bool) -> str:
        """
        [no] distribute-list {<acl> | prefix <name>} in [<interface>]
        [no] distribute-list {<acl> | prefix <name>} out [connected | static]
        """
        proc = self._ospf_proc()
        args = self._args(tokens, on)
        if not args:
            return _INCOMPLETE
        start = len(tokens) - len(args)
        if args[0].lower() in ("prefix", "prefix-list") or (len(args[0]) > 2 and "prefix".startswith(args[0].lower())):
            if len(args) < 2:
                return _INCOMPLETE
            spec, rest, at = ("prefix", args[1]), args[2:], start + 2
        elif _kw(args[0], "route-map") and len(args[0]) > 1 and not args[0][:1].isdigit():
            return "% Route maps are not supported in this simulator; use an access list or a prefix list."
        elif _kw(args[0], "gateway") and len(args[0]) > 1 and not args[0][:1].isdigit():
            return "% Gateway filtering is not supported in this simulator."
        else:
            spec, rest, at = ("acl", args[0]), args[1:], start + 1
        if not rest:
            return _INCOMPLETE
        if _kw(rest[0], "in"):
            table = proc.dist_in if proc is not None else {}
            key = ""
            if len(rest) > 1:
                key = self._ospf_iface_name(tokens, at + 1)
                if key is None:
                    return _invalid_at(" ".join(tokens), rest[1])
        elif _kw(rest[0], "out"):
            table = proc.dist_out if proc is not None else {}
            key = ""
            if len(rest) > 1:
                if _kw(rest[1], "connected"):
                    key = "connected"
                elif _kw(rest[1], "static"):
                    key = "static"
                else:
                    return _invalid_at(" ".join(tokens), rest[1])
                if len(rest) > 2:
                    return _invalid_at(" ".join(tokens), rest[2])
        else:
            return _invalid_at(" ".join(tokens), rest[0])
        if on:
            table[key] = spec
        elif table.get(key) == spec:
            table.pop(key)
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
            elif keyword == "mtu-ignore":
                cfg.mtu_ignore = False
            self._ospf_tidy(st, name)
            return ""
        if keyword == "mtu-ignore":
            cfg.mtu_ignore = True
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
        if oi.kind in (ospf.P2P, ospf.VIRTUAL):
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
                        "    Options is 0x12 in Hello (E-bit, L-bit)" if proc.area_cfg(oi.area).normal
                        else "    Options is 0x18 in Hello (N-bit, L-bit)" if proc.area_cfg(oi.area).nssa
                        else "    Options is 0x10 in Hello (L-bit)",
                        f"    Dead timer due in {hms(oi.dead - (now - nbr.last_heard))}",
                        f"    Neighbor is up for {hms(now - nbr.since)}",
                        "    Index 1/1/1, retransmission queue length 0, number of retransmission 0",
                        "",
                    ]
        return "\n".join(lines).rstrip("\n")

    def _cmd_show_ospf_vlinks(self, tokens: list[str]) -> str:
        """show ip ospf virtual-links"""
        now = self.simulation.lab_time
        owner = self._ospf_owner()
        out: list[str] = []
        for proc in self._ospf_procs():
            for key in sorted(proc.vlinks):
                transit, rid = key
                cfg = proc.vlinks[key]
                oi = next((o for o in proc.ifaces.values() if o.vlink == key), None)
                nbr = next(iter(oi.neighbors.values()), None) if oi is not None else None
                name = ospf.vl_name(proc, key)
                out.append(f"Virtual Link {name} to router {rid} is {'up' if oi is not None else 'down'}")
                out += ["  Run as demand circuit", "  DoNotAge LSA allowed."]
                via = ""
                if oi is not None and oi.peer_addr is not None:
                    route = owner.routing_table.lookup(oi.peer_addr)
                    if route is not None and route.outgoing_interface:
                        via = f", via interface {long_name(route.outgoing_interface)}"
                out.append(f"  Transit area {proc.area_name(transit)}{via}")
                if oi is None:
                    out.append(f"  Timer intervals configured, Hello {cfg.hello}, Dead {cfg.dead}, "
                               f"Wait {cfg.dead}, Retransmit 5")
                    out.append("")
                    continue
                out += [" Topology-MTID    Cost    Disabled     Shutdown      Topology Name",
                        f"        0           {oi.cost:<9} no          no            Base",
                        "  Transmit Delay is 1 sec, State POINT_TO_POINT,",
                        f"  Timer intervals configured, Hello {oi.hello}, Dead {oi.dead}, "
                        f"Wait {oi.dead}, Retransmit 5"]
                due = oi.hello if oi.last_tx is None else oi.hello - ((now - oi.last_tx) % oi.hello)
                out.append(f"    Hello due in {hms(due)}")
                if nbr is not None:
                    out.append(f"    Adjacency State {nbr.state}"
                               + (" (Hello suppressed)" if nbr.state == ospf.FULL else ""))
                out += ["    Index 1/1/1, retransmission queue length 0, number of retransmission 0", ""]
        return "\n".join(out).rstrip("\n")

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
        procs = self._ospf_procs()
        if args:
            vl = args[0].upper()
            if vl.startswith("OSPF_VL") and len(args) == 1:
                name = vl if any(vl in p.ifaces for p in procs) else None
                if name is None:
                    return ""
            else:
                name = self._ospf_iface_name(tokens, 4)
            if name is None:
                return _invalid_at(" ".join(tokens), args[0])
            names = [name]
        blocks = []
        targets = names or sorted({n for p in procs for n in p.ifaces})
        for name in targets:
            proc = next((p for p in procs if name in p.ifaces), None)
            iface = device.interfaces.get(name)
            if iface is None:
                # A virtual link (OSPF_VLn): up while it has a transit path.
                if proc is not None:
                    blocks.append(self._ospf_iface_block(proc, proc.ifaces[name],
                                                         f"{name} is up, line protocol is up"))
                continue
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
        if oi.kind == ospf.VIRTUAL:
            auth_type, _key, key_id = ospf.vl_auth(proc, oi.vlink)
        else:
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
            nssa = sum(1 for a in areas if p.area_cfg(a).nssa)
            transit = len({k[0] for k in p.vlinks})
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
                f" Number of areas in this router is {len(areas)}. {len(areas) - stub - nssa} normal "
                f"{stub} stub {nssa} nssa",
                f" Number of areas transit capable is {transit}",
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
                count = sum(len(adb.get(k, [])) for k in ("router", "network", "summary", "asbr", "nssa"))
                checksum = sum(r["checksum"] for k in ("router", "network", "summary", "asbr", "nssa")
                               for r in adb.get(k, []))
                lines.append(f"    Area BACKBONE({p.area_name(a)})" if a == 0 else f"    Area {p.area_name(a)}")
                lines.append(f"        Number of interfaces in this area is {len(ifs)}"
                             + (f" ({loops} loopback)" if loops else ""))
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
                        lines.append(f"        generates NSSA default route with Type "
                                     f"{cfg.nssa_default.get('metric_type') or 2}, metric "
                                     f"{cfg.nssa_default.get('metric') or 1}")
                    if p.is_abr and cfg.no_summary:
                        lines.append(f"          generates NSSA default route with cost {cfg.default_cost}")
                lines.append({"plain": "        Area has simple password authentication",
                              "md5": "        Area has message digest authentication"}.get(
                                  cfg.auth, "        Area has no authentication"))
                if p.last_spf is not None:
                    lines.append(f"        SPF algorithm last executed {hms(now - p.last_spf)} ago")
                lines += [f"        SPF algorithm executed {p.spf_runs} times",
                          "        Area ranges are"]
                for net in sorted(cfg.ranges, key=lambda n: (int(n.network_address), n.prefixlen)):
                    word, cost = ("Active", p.discards[net][1]) if net in p.discards else ("Passive", 0)
                    lines.append(f"           {net} {word}({cost}) "
                                 + ("Advertise" if cfg.ranges[net].get("advertise", True) else "DoNotAdvertise"))
                lines += [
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
                        ("asbr", "Summary ASB Link States", ""),
                        ("nssa", "Type-7 AS External Link States", "Tag"))
            for a in sorted(areas):
                for key, title, extra in sections:
                    want = {"asbr-summary": "asbr", "nssa-external": "nssa"}.get(kind, kind)
                    rows = areas[a].get(key, [])
                    if (want is None and not rows) or (want is not None and want != key):
                        continue
                    out += ["", f"                {title} (Area {p.area_name(a)})", ""]
                    if want is None:
                        out.append(f"Link ID         ADV Router      Age         Seq#       Checksum {extra}".rstrip())
                        for r in rows:
                            tail = f" {r['links']}" if key == "router" else " 0" if key == "nssa" else ""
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
                   "external": "AS External Link", "nssa": "AS External Link"}[key]
        lines = [f"  LS age: {r['age']}",
                 "  Options: (No TOS-capability, Type 7/5 translation, DC)" if key == "nssa"
                 else "  Options: (No TOS-capability, DC)",
                 f"  LS Type: {ls_type}",
                 f"  Link State ID: {r['id']}" + (" (External Network Number )" if key == "nssa" else
                                                   " (Network address)" if key in ("summary", "external") else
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
            if lsa.get("vlink"):
                lines.append("  Virtual Link Endpoint")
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
                elif link[0] == "virtual":
                    lines += ["    Link connected to: a Virtual Link",
                              f"     (Link ID) Neighboring Router ID: {link[1]}",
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
            nssa = sum(1 for a in areas if p.area_cfg(a).nssa)

            def flist(spec):
                return "not set" if spec is None else (f"(prefix-list) {spec[1]}" if spec[0] == "prefix"
                                                       else spec[1])

            out += [f'Routing Protocol is "ospf {p.pid}"',
                    f"  Outgoing update filter list for all interfaces is {flist(p.dist_out.get(''))}"]
            out += [f"    Redistributed {k} filtered by {flist(v)}"
                    for k, v in sorted(p.dist_out.items()) if k]
            out.append(f"  Incoming update filter list for all interfaces is {flist(p.dist_in.get(''))}")
            out += [f"    {long_name(k)} filtered by {flist(v)}" for k, v in sorted(p.dist_in.items()) if k]
            out.append(f"  Router ID {p.router_id or '0.0.0.0'}")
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
                    f"{len(areas) - stub - nssa} normal {stub} stub {nssa} nssa",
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

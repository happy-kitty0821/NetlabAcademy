"""
IPv6 commands (the protocol is l3/ipv6.py):

    (config)# [no] ipv6 unicast-routing
    (config-if)# ipv6 address 2001:DB8:1::1/64 | 2001:DB8:1::/64 eui-64
    (config-if)# ipv6 address FE80::1 link-local | ipv6 address autoconfig
    (config-if)# ipv6 enable | ipv6 nd ra suppress [all]     (and the no forms)
    show ipv6 interface [brief | <interface>], show ipv6 neighbors,
    show ipv6 route, clear ipv6 neighbors
    ping [ipv6] <address>            (a link-local address asks for the
                                      output interface, as on IOS)
    PC: ipv6config <address>/<len> [<gateway>] | ipv6config autoconfig |
        ipv6config /clear; ipconfig shows the IPv6 addresses too
"""

from __future__ import annotations

from ipaddress import IPv6Address, IPv6Network
from typing import Optional

from simulator_core.cli.engine import Cmd, _invalid_at
from simulator_core.cli.helpers import _cisco_mac, _join_iface_tokens, _match_iface
from simulator_core.l3 import ipv6 as V6
from simulator_core.naming import long_name, short_name
from simulator_core.types import InterfaceState

_INCOMPLETE = "% Incomplete command."


# ---------------------------------------------------------------------------
# Command trees
# ---------------------------------------------------------------------------

def ipv6_global_cmd(negate: bool) -> Cmd:
    """``[no] ipv6 unicast-routing``."""
    return Cmd("ipv6", "Global IPv6 configuration commands", children=[
        Cmd("unicast-routing", "Enable unicast routing",
            handler=lambda s, t: s._cmd_ipv6_unicast_routing(not negate)),
    ])


def ipv6_iface_cmd(negate: bool) -> Cmd:
    """``[no] ipv6 address ... | enable | nd ra suppress`` on an interface."""
    return Cmd("ipv6", "IPv6 interface subcommands", children=[
        Cmd("address", "Configure IPv6 address on interface",
            args_hint="<X:X:X:X::X/<0-128>> [eui-64] | <X:X:X:X::X> link-local | autoconfig",
            handler=lambda s, t: s._cmd_ipv6_address(t, negate)),
        Cmd("enable", "Enable IPv6 on interface",
            handler=lambda s, t: s._cmd_ipv6_enable(not negate)),
        Cmd("nd", "IPv6 interface Neighbor Discovery subcommands", children=[
            Cmd("ra", "Router Advertisement control", children=[
                Cmd("suppress", "Suppress IPv6 Router Advertisements", args_hint="[all]",
                    handler=lambda s, t: s._cmd_ipv6_ra_suppress(t, negate)),
            ]),
        ]),
    ])


def ipv6_show_cmd() -> Cmd:
    return Cmd("ipv6", "IPv6 information", children=[
        Cmd("interface", "IPv6 interface status and configuration", fallback=True,
            args_hint="[brief | <interface>]",
            handler=lambda s, t: s._cmd_show_ipv6_interface(t),
            children=[Cmd("brief", "Brief summary of IPv6 status and configuration",
                          handler=lambda s, t: s._cmd_show_ipv6_interface_brief(t))]),
        Cmd("neighbors", "Show IPv6 neighbor cache entries",
            handler=lambda s, t: s._cmd_show_ipv6_neighbors(t)),
        Cmd("route", "Show IPv6 route table entries",
            handler=lambda s, t: s._cmd_show_ipv6_route(t)),
    ])


def ipv6_clear_cmd() -> Cmd:
    return Cmd("ipv6", "IPv6", children=[
        Cmd("neighbors", "Clear IPv6 neighbor discovery cache",
            handler=lambda s, t: s._cmd_clear_ipv6_neighbors(t)),
    ])


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------

def ipv6_iface_lines(iface) -> list[str]:
    lines: list[str] = []
    if iface.ipv6_link_local:
        lines.append(f" ipv6 address {V6.fmt(IPv6Address(iface.ipv6_link_local))} link-local")
    if iface.ipv6_autoconfig:
        lines.append(" ipv6 address autoconfig")
    for text, plen, eui in iface.ipv6_addresses:
        lines.append(f" ipv6 address {V6.fmt(IPv6Address(text))}/{plen}" + (" eui-64" if eui else ""))
    if iface.ipv6_enable:
        lines.append(" ipv6 enable")
    if iface.ipv6_ra_suppress:
        lines.append(" ipv6 nd ra suppress" + (" all" if iface.ipv6_ra_suppress == "all" else ""))
    return lines


def ipv6_global_lines(router) -> list[str]:
    stack = getattr(router, "ipv6", None) if router is not None else None
    return ["ipv6 unicast-routing", "!"] if stack is not None and stack.unicast_routing else []


_ROUTE_CODES = [
    "Codes: C - Connected, L - Local, S - Static, U - Per-user Static route",
    "       B - BGP, R - RIP, H - NHRP, I1 - ISIS L1",
    "       I2 - ISIS L2, IA - ISIS interarea, IS - ISIS summary, D - EIGRP",
    "       EX - EIGRP external, ND - ND Default, NDp - ND Prefix, DCE - Destination",
    "       NDr - Redirect, O - OSPF Intra, OI - OSPF Inter, OE1 - OSPF ext 1",
    "       OE2 - OSPF ext 2, ON1 - OSPF NSSA ext 1, ON2 - OSPF NSSA ext 2",
    "       a - Application",
]


def _status(iface) -> tuple[str, str]:
    if iface.admin_state == InterfaceState.DOWN:
        return "administratively down", "down"
    up = iface.oper_state == InterfaceState.UP
    return ("up", "up") if up else ("down", "down")


class Ipv6Commands:
    """IPv6 commands (mixed into ``CLISession``)."""

    # ── helpers ─────────────────────────────────────────────────────────────

    def _ipv6_stack(self):
        try:
            return self.simulation.get_host(self.device_id).ipv6
        except KeyError:
            pass
        router = self._get_router()
        return getattr(router, "ipv6", None) if router is not None else None

    def _ipv6_changed(self) -> None:
        self._refresh_l3()
        self.simulation.run()

    # ── configuration ───────────────────────────────────────────────────────

    def _cmd_ipv6_unicast_routing(self, enabled: bool) -> str:
        stack = self._ipv6_stack()
        if stack is None or not stack.is_router:
            return "% IPv6 routing is only available on routers in this simulator."
        stack.unicast_routing = enabled
        if not enabled:
            stack.routes._routes = [r for r in stack.routes._routes if r.code != "S"]
        self._ipv6_changed()
        return ""

    def _cmd_ipv6_address(self, tokens: list[str], negate: bool) -> str:
        # tokens: [no] ipv6 address <args...>
        args = tokens[3:] if negate else tokens[2:]
        iface = self._get_current_iface()
        if iface is None:
            return "% No interface selected."
        if not args:
            if negate:
                iface.ipv6_addresses = []
                iface.ipv6_link_local = None
                iface.ipv6_autoconfig = False
                iface.ipv6_slaac = []
                self._ipv6_changed()
                return ""
            return _INCOMPLETE
        word = args[0].lower()
        shown = " ".join(tokens[: len(tokens) - len(args) + 1])
        if "autoconfig".startswith(word) and len(word) >= 2:
            iface.ipv6_autoconfig = not negate
            if negate:
                iface.ipv6_slaac = []
                stack = self._ipv6_stack()
                if stack is not None:
                    stack._solicited.discard(iface.name)
            self._ipv6_changed()
            return ""
        if len(args) > 1 and "link-local".startswith(args[1].lower()):
            addr = V6.parse_address(args[0])
            if addr is None:
                return _invalid_at(shown, args[0])
            if not V6.is_link_local(addr):
                return "% Invalid link-local address"
            if negate:
                if iface.ipv6_link_local and IPv6Address(iface.ipv6_link_local) == addr:
                    iface.ipv6_link_local = None
            else:
                iface.ipv6_link_local = str(addr)
            self._ipv6_changed()
            return ""
        parsed = V6.parse_prefixed(args[0])
        if parsed is None:
            if V6.parse_address(args[0]) is not None:
                return _INCOMPLETE if len(args) == 1 else _invalid_at(" ".join(tokens), args[-1])
            return _invalid_at(shown, args[0])
        addr, plen = parsed
        eui = False
        if len(args) > 1:
            if "eui-64".startswith(args[1].lower()) and len(args[1]) >= 2:
                eui = True
            else:
                return _invalid_at(" ".join(tokens), args[1])
        if len(args) > 2:
            return _invalid_at(" ".join(tokens), args[2])
        net = IPv6Network(f"{addr}/{plen}", strict=False)
        text = str(net.network_address) if eui else str(addr)
        entry = (text, plen, eui)
        if negate:
            iface.ipv6_addresses = [e for e in iface.ipv6_addresses
                                    if not (IPv6Address(e[0]) == IPv6Address(text)
                                            and e[1] == plen and e[2] == eui)]
            self._ipv6_changed()
            return ""
        if (addr.is_multicast or addr.is_unspecified or addr.is_loopback
                or (not eui and V6.is_link_local(addr))):
            return "% Invalid address" if not V6.is_link_local(addr) else \
                "% Use 'ipv6 address <address> link-local' for a link-local address"
        if eui and plen > 64:
            return "% EUI-64 needs a prefix length of 64 or less"
        if plen == 0:
            return _invalid_at(shown, args[0])
        device = self.simulation.topology.devices[self.device_id]
        for other_name, other in device.interfaces.items():
            if other is iface:
                continue
            for a in V6.global_addresses(other):
                if a.network.overlaps(net):
                    return f"% {V6.fmt(net.network_address)}/{plen} overlaps with {long_name(other_name)}"
        if entry not in iface.ipv6_addresses:
            iface.ipv6_addresses = iface.ipv6_addresses + [entry]
        self._ipv6_changed()
        return ""

    def _cmd_ipv6_enable(self, enabled: bool) -> str:
        iface = self._get_current_iface()
        if iface is None:
            return "% No interface selected."
        iface.ipv6_enable = enabled
        self._ipv6_changed()
        return ""

    def _cmd_ipv6_ra_suppress(self, tokens: list[str], negate: bool) -> str:
        iface = self._get_current_iface()
        if iface is None:
            return "% No interface selected."
        rest = [t.lower() for t in tokens[(5 if negate else 4):]]
        if rest and not "all".startswith(rest[0]):
            return _invalid_at(" ".join(tokens), tokens[-1])
        iface.ipv6_ra_suppress = "" if negate else ("all" if rest else "ra")
        self._ipv6_changed()
        return ""

    # ── show ────────────────────────────────────────────────────────────────

    def _ipv6_ifaces(self):
        device = self.simulation.topology.devices[self.device_id]
        from simulator_core.cli.helpers import _display_order
        names = _display_order(device)
        return [(n, device.interfaces[n]) for n in names]

    def _addr_text(self, stack, name: str, addr: IPv6Address) -> str:
        dup = stack is not None and (name, addr) in stack.duplicates
        return V6.fmt(addr) + (" [DUP]" if dup else "")

    def _cmd_show_ipv6_interface_brief(self, tokens: list[str]) -> str:
        stack = self._ipv6_stack()
        lines = []
        for name, iface in self._ipv6_ifaces():
            status, proto = _status(iface)
            lines.append(f"{long_name(name):<23}[{status}/{proto}]")
            addrs = V6.own_addresses(iface)
            if not addrs:
                lines.append("    unassigned")
            for a in addrs:
                lines.append(f"    {self._addr_text(stack, name, a)}")
        return "\n".join(lines)

    def _cmd_show_ipv6_interface(self, tokens: list[str]) -> str:
        rest = tokens[3:]
        device = self.simulation.topology.devices[self.device_id]
        if rest:
            rest = _join_iface_tokens(tokens, 3)[3:]
            found = _match_iface(rest[0], list(device.interfaces))
            if len(found) != 1:
                return _invalid_at(" ".join(tokens[:4]), tokens[3])
            chosen = [(found[0], device.interfaces[found[0]])]
        else:
            chosen = [(n, i) for n, i in self._ipv6_ifaces() if V6.is_active(i)]
        return "\n".join(self._ipv6_iface_detail(n, i) for n, i in chosen)

    def _ipv6_iface_detail(self, name: str, iface) -> str:
        stack = self._ipv6_stack()
        status, proto = _status(iface)
        head = f"{long_name(name)} is {status}, line protocol is {proto}"
        ll = V6.link_local(iface)
        if ll is None:
            return head + "\n  IPv6 is disabled"
        routing = stack is not None and stack.is_router and stack.unicast_routing
        lines = [head,
                 f"  IPv6 is enabled, link-local address is {self._addr_text(stack, name, ll)} ",
                 "  No Virtual link-local address(es):"]
        globals_ = V6.global_addresses(iface)
        if globals_:
            lines.append("  Global unicast address(es):")
            for a in globals_:
                flags = []
                if a.kind:
                    flags.append(a.kind)
                if stack is not None and (name, a.address) in stack.duplicates:
                    flags.append("DUP")
                suffix = f" [{'/'.join(flags)}]" if flags else ""
                lines.append(f"    {V6.fmt(a.address)}, subnet is "
                             f"{V6.fmt(a.network.network_address)}/{a.prefix_len}{suffix}")
                if "CAL" in a.kind:
                    lines.append("      valid lifetime 2591998 preferred lifetime 604798")
        else:
            lines.append("  No global unicast address is configured")
        groups = [V6.ALL_NODES] + ([V6.ALL_ROUTERS] if routing else [])
        for a in V6.own_addresses(iface):
            g = V6.solicited_node(a)
            if g not in groups:
                groups.append(g)
        lines.append("  Joined group address(es):")
        lines += [f"    {V6.fmt(g)}" for g in groups]
        lines += [
            "  MTU is 1500 bytes",
            "  ICMP error messages limited to one every 100 milliseconds",
            "  ICMP redirects are enabled",
            "  ICMP unreachables are sent",
            "  ND DAD is enabled, number of DAD attempts: 1",
            "  ND reachable time is 30000 milliseconds (using 30000)",
        ]
        if routing and not iface.is_loopback:
            lines += [
                "  ND advertised reachable time is 0 (unspecified)",
                "  ND advertised retransmit interval is 0 (unspecified)",
            ]
            if iface.ipv6_ra_suppress:
                lines.append("  ND RAs are suppressed (periodic)" if iface.ipv6_ra_suppress == "ra"
                             else "  ND RAs are suppressed (all)")
            else:
                lines += ["  ND router advertisements are sent every 200 seconds",
                          "  ND router advertisements live for 1800 seconds"]
            lines += ["  ND advertised default router preference is Medium",
                      "  Hosts use stateless autoconfig for addresses."]
        elif iface.ipv6_autoconfig:
            lines.append("  Default router is learned from router advertisements")
        return "\n".join(lines)

    def _cmd_show_ipv6_neighbors(self, tokens: list[str]) -> str:
        stack = self._ipv6_stack()
        lines = ["IPv6 Address                              Age Link-layer Addr State Interface"]
        if stack is None:
            return lines[0]
        now = self.simulation.lab_time
        for (name, addr), nbr in sorted(stack.neighbors.items(),
                                        key=lambda kv: (kv[0][0], int(kv[0][1]))):
            age = int((now - nbr.since) // 60)
            lines.append(f"{V6.fmt(addr):<41}{age:>4} {_cisco_mac(nbr.mac):<15} "
                         f"{nbr.state:<5} {short_name(name)}")
        return "\n".join(lines)

    def _cmd_show_ipv6_route(self, tokens: list[str]) -> str:
        stack = self._ipv6_stack()
        if stack is None or not stack.is_router:
            return "% IPv6 routing tables are shown on routers."
        routes = stack.routes.routes
        lines = [f"IPv6 Routing Table - default - {len(routes)} entries", *_ROUTE_CODES]
        for r in routes:
            lines.append(f"{r.code:<4}{V6.fmt(r.network.network_address)}/{r.network.prefixlen} "
                         f"[{r.distance}/{r.metric}]")
            if r.code == "C":
                lines.append(f"     via {long_name(r.interface)}, directly connected")
            elif r.code == "L":
                lines.append(f"     via {long_name(r.interface) if r.interface != 'Null0' else 'Null0'}, receive")
            else:
                via = V6.fmt(r.next_hop) if r.next_hop is not None else long_name(r.interface)
                lines.append(f"     via {via}")
        return "\n".join(lines)

    def _cmd_clear_ipv6_neighbors(self, tokens: list[str]) -> str:
        stack = self._ipv6_stack()
        if stack is not None:
            stack.clear_neighbors()
        return ""

    # ── ping ────────────────────────────────────────────────────────────────

    def _ping_ipv6(self, dst: IPv6Address, repeat: int, iface_hint: Optional[str] = None) -> str:
        stack = self._ipv6_stack()
        if stack is None:
            return "% IPv6 is not available on this device type."
        if V6.is_link_local(dst) and iface_hint is None:
            if not stack.is_router:
                iface_hint = next(n for n, _ in stack._ifaces())
            else:
                self.pending_input = "ping6_iface"
                self._ping6_pending = (dst, repeat)
                return ""
        result = stack.ping(dst, count=repeat, iface_hint=iface_hint)
        self.simulation.run()
        stack.finish_ping(result)
        replied = {r.sequence for r in result.results if r.success}
        lines = [
            "Type escape sequence to abort.",
            f"Sending {result.sent}, 100-byte ICMP Echos to {V6.fmt(dst)}, timeout is 2 seconds:",
            "".join("!" if seq in replied else "." for seq in range(result.sent)),
        ]
        pct = int(result.received / result.sent * 100) if result.sent else 0
        summary = f"Success rate is {pct} percent ({result.received}/{result.sent})"
        rtts = [r.rtt_ticks for r in result.results if r.success and r.rtt_ticks is not None]
        if rtts:
            summary += f", round-trip min/avg/max = {min(rtts)}/{sum(rtts)//len(rtts)}/{max(rtts)} ticks"
        lines.append(summary)
        if result.received == 0:
            reason = next((r.drop_reason for r in result.results if r.drop_reason), None)
            if reason:
                lines.append(f"% {reason}")
        return "\n".join(lines)

    def _cmd_ping_ipv6(self, tokens: list[str]) -> Optional[str]:
        """
        ``ping ipv6 <address>`` or ``ping <IPv6 address>``; None when the
        target is not IPv6 (then it is an IPv4 ping).
        """
        args = tokens[1:]
        explicit = bool(args) and len(args[0]) >= 3 and "ipv6".startswith(args[0].lower())
        if explicit:
            args = args[1:]
            if not args:
                return "% Incomplete command."
        dst = V6.parse_address(args[0]) if args else None
        if dst is None:
            return f"% Unrecognized host or address, or protocol not running." if explicit else None
        repeat = 5
        for i, tok in enumerate(args):
            if tok.lower() in ("repeat", "-n") and i + 1 < len(args):
                try:
                    repeat = max(1, min(100, int(args[i + 1])))
                except ValueError:
                    pass
        return self._ping_ipv6(dst, repeat)

    def _ping6_output_interface(self, value: str) -> str:
        self.pending_input = None
        dst, repeat = getattr(self, "_ping6_pending", (None, 5))
        self._ping6_pending = None
        if dst is None:
            return ""
        device = self.simulation.topology.devices[self.device_id]
        found = _match_iface(value.strip(), list(device.interfaces)) if value.strip() else []
        if len(found) != 1:
            return "% Invalid interface. Use full interface name without spaces (e.g. Serial0/1)"
        return self._ping_ipv6(dst, repeat, found[0])

    # ── PC: ipv6config ──────────────────────────────────────────────────────

    def _cmd_ipv6config(self, tokens: list[str]) -> str:
        """
        ipv6config                                   show the IPv6 settings
        ipv6config <address>/<len> [<gateway>]      set a static address
        ipv6config autoconfig                        SLAAC from router advertisements
        ipv6config /clear                            no IPv6 address
        """
        host = self.simulation.get_host(self.device_id)
        iface = host._primary_interface()
        stack = host.ipv6
        if len(tokens) == 1:
            return self._ipconfig_ipv6_lines(iface, stack, header=True)
        word = tokens[1].lower()
        if word in ("autoconfig", "auto", "/auto"):
            iface.ipv6_addresses = []
            iface.ipv6_gateway = None
            iface.ipv6_autoconfig = True
            stack._solicited.discard(iface.name)
            self._ipv6_changed()
            return self._ipconfig_ipv6_lines(iface, stack, header=True)
        if word in ("/clear", "clear", "/release"):
            iface.ipv6_addresses = []
            iface.ipv6_gateway = None
            iface.ipv6_autoconfig = False
            iface.ipv6_slaac = []
            stack.ra_router.pop(iface.name, None)
            self._ipv6_changed()
            return ""
        parsed = V6.parse_prefixed(tokens[1])
        if parsed is None:
            return ("% Usage: ipv6config <address>/<prefix-length> [<gateway>] | "
                    "ipv6config autoconfig | ipv6config /clear")
        addr, plen = parsed
        if addr.is_multicast or addr.is_unspecified or addr.is_loopback or V6.is_link_local(addr) \
                or not 1 <= plen <= 128:
            return f"Not a valid host address - {tokens[1]}"
        gateway = None
        if len(tokens) > 2:
            gateway = V6.parse_address(tokens[2])
            if gateway is None or gateway.is_multicast or gateway.is_unspecified:
                return f"Not a valid gateway address - {tokens[2]}"
        iface.ipv6_addresses = [(str(addr), plen, False)]
        iface.ipv6_autoconfig = False
        iface.ipv6_slaac = []
        stack.ra_router.pop(iface.name, None)
        iface.ipv6_gateway = str(gateway) if gateway is not None else None
        self._ipv6_changed()
        return ""

    def _ipconfig_ipv6_tail(self, iface) -> list[str]:
        """``ipconfig``'s IPv6 lines, when the PC uses IPv6."""
        if not V6.is_active(iface):
            return []
        try:
            stack = self.simulation.get_host(self.device_id).ipv6
        except KeyError:
            return []
        return self._ipconfig_ipv6_lines(iface, stack).split("\n") + [""]

    def _ipconfig_ipv6_lines(self, iface, stack, header: bool = False) -> str:
        ll = V6.link_local(iface)
        lines = ["", f"{iface.name} Connection:(default port)", ""] if header else []
        lines.append(f"   Link-local IPv6 Address.........: {V6.fmt(ll) if ll else '::'}")
        globals_ = V6.global_addresses(iface)
        if globals_:
            for a in globals_:
                lines.append(f"   IPv6 Address....................: {V6.fmt(a.address)}/{a.prefix_len}")
        else:
            lines.append("   IPv6 Address....................: ::")
        gw = stack.gateway(iface) if stack is not None else None
        lines.append(f"   IPv6 Default Gateway............: {V6.fmt(gw) if gw else '::'}")
        mode = "automatic (SLAAC)" if iface.ipv6_autoconfig else "static" if iface.ipv6_addresses else "off"
        lines.append(f"   IPv6 Configuration..............: {mode}")
        if header:
            lines.append("")
        return "\n".join(lines)

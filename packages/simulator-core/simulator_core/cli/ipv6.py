"""
IPv6 commands (the protocol is l3/ipv6.py):

    (config)# [no] ipv6 unicast-routing
    (config)# [no] ipv6 route <prefix> {<next-hop> | <interface> [<next-hop>]} [<distance>]
    (config-if)# ipv6 address 2001:DB8:1::1/64 | 2001:DB8:1::/64 eui-64
    (config-if)# ipv6 address FE80::1 link-local | ipv6 address autoconfig
    (config-if)# ipv6 enable | ipv6 nd ra suppress [all]     (and the no forms)
    (config-if)# ipv6 mtu <1280-mtu>
    (config)# ipv6 route <prefix> Null0                      (a discard route)
    show ipv6 interface [brief | <interface>], show ipv6 neighbors,
    show ipv6 route [static | <address> | <prefix>], show ipv6 static,
    clear ipv6 neighbors
    ping [ipv6] <address>            (a link-local address asks for the
                                      output interface, as on IOS)
    traceroute [ipv6] <address>      (cli/traceroute.py; tracert on a PC)
    OSPFv3: ipv6 router ospf, ipv6 ospf ..., show ipv6 ospf ...,
    show ipv6 route ospf, show ipv6 protocols   (cli/ospfv3.py)

Routers and multilayer switches (on SVIs and routed ports) take these.
    PC: ipv6config <address>/<len> [<gateway>] | ipv6config autoconfig |
        ipv6config /clear; ipconfig shows the IPv6 addresses too
"""

from __future__ import annotations

from ipaddress import IPv6Address, IPv6Network
from typing import Optional

from simulator_core.cli.engine import Cmd, _invalid_at
from simulator_core.cli.helpers import _cisco_mac, _join_iface_tokens, _match_iface
from simulator_core.cli.ospfv3 import (ospfv3_clear_cmd, ospfv3_iface_cmd, ospfv3_router_cmd,
                                       ospfv3_show_cmds)
from simulator_core.l3 import ipv6 as V6
from simulator_core.naming import long_name, short_name
from simulator_core.types import InterfaceState

_INCOMPLETE = "% Incomplete command."


# ---------------------------------------------------------------------------
# Command trees
# ---------------------------------------------------------------------------

def ipv6_global_cmd(negate: bool) -> Cmd:
    """``[no] ipv6 unicast-routing``, ``[no] ipv6 route ...``, ``[no] ipv6 host ...``."""
    from simulator_core.cli.names import ipv6_host_cmd
    return Cmd("ipv6", "Global IPv6 configuration commands", children=[
        ipv6_host_cmd(negate),
        Cmd("route", "Configure static routes",
            args_hint="<X:X:X:X::X/<0-128>> {<X:X:X:X::X> | <interface> [<X:X:X:X::X>]} [<1-254>]",
            handler=lambda s, t: s._cmd_ipv6_route(t, negate)),
        ospfv3_router_cmd(negate),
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
        Cmd("mtu", "Set IPv6 Maximum Transmission Unit", args_hint="" if negate else "<1280-9216>",
            handler=lambda s, t: _ipv6_mtu(s, t, negate)),
        ospfv3_iface_cmd(negate),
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
        *ospfv3_show_cmds(),
        Cmd("route", "Show IPv6 route table entries", fallback=True,
            args_hint="[static | ospf | <X:X:X:X::X> | <X:X:X:X::X/<0-128>>]",
            handler=lambda s, t: s._cmd_show_ipv6_route(t),
            children=[Cmd("static", "Static routes",
                          handler=lambda s, t: s._cmd_show_ipv6_route(t, codes=("S",))),
                      Cmd("ospf", "Open Shortest Path First (OSPFv3)",
                          handler=lambda s, t: s._cmd_show_ipv6_route(
                              t, codes=("O", "OI", "OE1", "OE2", "ON1", "ON2")))]),
        Cmd("static", "Show static routes",
            handler=lambda s, t: s._cmd_show_ipv6_static(t)),
    ])


def _ipv6_mtu(session, tokens: list[str], negate: bool) -> str:
    """[no] ipv6 mtu <1280-mtu>: the largest IPv6 packet on the interface."""
    device = session.simulation.topology.devices.get(session.device_id)
    iface = device.interfaces.get(session.current_iface or "") if device is not None else None
    if iface is None:
        return ""
    if negate:
        iface.ipv6_mtu = None
        return ""
    args = tokens[2:]
    if not args:
        return _INCOMPLETE
    if not args[0].isdigit() or int(args[0]) < 1280:
        return _invalid_at(" ".join(tokens), args[0])
    if len(args) > 1:
        return _invalid_at(" ".join(tokens), args[1])
    value = int(args[0])
    if value > iface.mtu:
        return f"% Interface {long_name(iface.name)} IPv6 MTU can not be larger than its MTU ({iface.mtu})"
    iface.ipv6_mtu = None if value == iface.mtu else value
    return ""


def ipv6_clear_cmd() -> Cmd:
    return Cmd("ipv6", "IPv6", children=[
        Cmd("neighbors", "Clear IPv6 neighbor discovery cache",
            handler=lambda s, t: s._cmd_clear_ipv6_neighbors(t)),
        ospfv3_clear_cmd(),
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
    if getattr(iface, "ipv6_mtu", None):
        lines.append(f" ipv6 mtu {iface.ipv6_mtu}")
    if iface.ipv6_ra_suppress:
        lines.append(" ipv6 nd ra suppress" + (" all" if iface.ipv6_ra_suppress == "all" else ""))
    return lines


def ipv6_global_lines(router) -> list[str]:
    stack = getattr(router, "ipv6", None) if router is not None else None
    return ["ipv6 unicast-routing", "!"] if stack is not None and stack.unicast_routing else []


def ipv6_route_lines(owner) -> list[str]:
    """``ipv6 route`` lines, as configured (after the ``ip route`` lines)."""
    stack = getattr(owner, "ipv6", None) if owner is not None else None
    if stack is None or not stack.static_routes:
        return []
    lines = []
    for r in stack.static_routes:
        parts = [f"{V6.fmt(r.prefix.network_address)}/{r.prefix.prefixlen}"]
        if r.interface:
            parts.append(long_name(r.interface))
        if r.next_hop is not None:
            parts.append(V6.fmt(r.next_hop))
        if r.distance != V6.STATIC_DISTANCE:
            parts.append(str(r.distance))
        lines.append("ipv6 route " + " ".join(parts))
    return ["!"] + lines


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
        owner = self._get_router() or self._get_switch()
        return getattr(owner, "ipv6", None) if owner is not None else None

    def _ipv6_l2_port(self, iface) -> bool:
        """A multilayer switch's switchport: IPv6 belongs on its SVI instead."""
        return (self._get_switch() is not None
                and not (iface.is_svi or iface.is_routed_port or iface.is_loopback))

    def _ipv6_changed(self) -> None:
        self._refresh_l3()
        self.simulation.run()

    # ── configuration ───────────────────────────────────────────────────────

    def _cmd_ipv6_unicast_routing(self, enabled: bool) -> str:
        stack = self._ipv6_stack()
        if stack is None or not stack.is_router:
            return "% IPv6 routing is only available on routers and multilayer switches."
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
        if not negate and self._ipv6_l2_port(iface):
            return "% IPv6 addresses may not be configured on L2 links."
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
        if enabled and self._ipv6_l2_port(iface):
            return "% IPv6 addresses may not be configured on L2 links."
        iface.ipv6_enable = enabled
        self._ipv6_changed()
        return ""

    def _cmd_ipv6_route(self, tokens: list[str], negate: bool) -> str:
        """[no] ipv6 route <prefix> {<next-hop> | <interface> [<next-hop>]} [<distance>]"""
        args = tokens[3:] if negate else tokens[2:]
        typed = " ".join(tokens)
        stack = self._ipv6_stack()
        if stack is None or not stack.is_router:
            return "% IPv6 routing is only available on routers and multilayer switches."
        if not args:
            return _INCOMPLETE
        parsed = V6.parse_prefixed(args[0])
        if parsed is None:
            return _invalid_at(" ".join(tokens[: len(tokens) - len(args) + 1]), args[0])
        prefix = IPv6Network(f"{parsed[0]}/{parsed[1]}", strict=False)
        rest = _join_iface_tokens(args, 1)[1:]
        device = self.simulation.topology.devices[self.device_id]
        iface_name: Optional[str] = None
        next_hop: Optional[IPv6Address] = None
        i = 0
        if rest:
            next_hop = V6.parse_address(rest[0])
            if next_hop is None and rest[0].lower() in ("null0", "null"):
                # A discard route: what it covers is dropped (no next hop).
                if rest[0].lower() == "null" and not (len(rest) > 1 and rest[1] == "0"):
                    return _invalid_at(typed, rest[0])
                iface_name = V6.NULL0
                rest = rest[1:] if rest[0].lower() == "null" else rest
            elif next_hop is None:
                found = _match_iface(rest[0], list(device.interfaces))
                if len(found) != 1:
                    return _invalid_at(typed, rest[0])
                iface_name = found[0]
                if len(rest) > 1 and V6.parse_address(rest[1]) is not None:
                    next_hop = V6.parse_address(rest[1])
                    i = 1
            i += 1
        distance = V6.STATIC_DISTANCE
        if i < len(rest):
            if not (rest[i].isdigit() and 1 <= int(rest[i]) <= 254):
                return _invalid_at(typed, rest[i])
            distance = int(rest[i])
            i += 1
        if i < len(rest):
            return _invalid_at(typed, rest[i])
        if negate:
            if iface_name is None and next_hop is None:
                stack.static_routes = [r for r in stack.static_routes if r.prefix != prefix]
            else:
                gone = V6.StaticRoute6(prefix, iface_name, next_hop)
                stack.static_routes = [r for r in stack.static_routes if not r.same_path(gone)]
            self._ipv6_changed()
            return ""
        if iface_name is None and next_hop is None:
            return _INCOMPLETE
        if next_hop is not None:
            if next_hop.is_multicast or next_hop.is_unspecified or next_hop.is_loopback:
                return "% Invalid next hop address"
            if V6.is_link_local(next_hop) and iface_name is None:
                return "% Interface has to be specified for a link-local nexthop"
            # A link-local address belongs to one link: only the exit
            # interface's own one is "this router".
            mine = (V6.own_addresses(device.interfaces[iface_name]) if V6.is_link_local(next_hop)
                    else [a for _, own in stack._ifaces() for a in V6.own_addresses(own)])
            if next_hop in mine:
                return "% Invalid next hop address (it's this router)"
        route = V6.StaticRoute6(prefix, iface_name, next_hop, distance)
        routes = list(stack.static_routes)
        same = next((k for k, r in enumerate(routes) if r.same_path(route)), None)
        if same is None:
            routes.append(route)
        else:
            routes[same] = route
        stack.static_routes = routes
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
            lines.append(f"{long_name(name):<22} [{status}/{proto}]")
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
            f"  MTU is {iface.ipv6_mtu or iface.mtu} bytes",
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

    @staticmethod
    def _ipv6_route_groups(stack) -> list[tuple]:
        """(network, code, [routes]): equal-cost paths share one entry."""
        groups: list[tuple] = []
        for r in stack.routes.routes:
            if groups and groups[-1][0] == r.network and groups[-1][1] == r.code:
                groups[-1][2].append(r)
            else:
                groups.append((r.network, r.code, [r]))
        return groups

    @staticmethod
    def _ipv6_via(r) -> str:
        """The "via" text of one path in show ipv6 route."""
        iface = long_name(r.interface) if r.interface not in ("", "Null0") else r.interface
        if r.code == "C":
            return f"{iface}, directly connected"
        if r.code == "L":
            return f"{iface}, receive"
        if r.interface and r.next_hop is not None:
            return f"{V6.fmt(r.next_hop)}, {iface}"
        if r.interface:
            return f"{iface}, directly connected"
        return V6.fmt(r.next_hop)

    def _cmd_show_ipv6_route(self, tokens: list[str], codes: Optional[tuple] = None) -> str:
        stack = self._ipv6_stack()
        if stack is None or not stack.is_router:
            return "% IPv6 routing tables are shown on routers and multilayer switches."
        if codes is None and len(tokens) > 3:
            return self._show_ipv6_route_entry(stack, tokens)
        groups = self._ipv6_route_groups(stack)
        lines = [f"IPv6 Routing Table - default - {len(groups)} entries", *_ROUTE_CODES]
        for net, code, paths in groups:
            if codes is not None and code not in codes:
                continue
            lines.append(f"{code:<4}{V6.fmt(net.network_address)}/{net.prefixlen} "
                         f"[{paths[0].distance}/{paths[0].metric}]")
            lines += [f"     via {self._ipv6_via(r)}" for r in paths]
        return "\n".join(lines)

    def _show_ipv6_route_entry(self, stack, tokens: list[str]) -> str:
        """show ipv6 route <address> (longest match) | <prefix> (exact)."""
        arg = tokens[3]
        if len(tokens) > 4:
            return _invalid_at(" ".join(tokens), tokens[4])
        groups = self._ipv6_route_groups(stack)
        parsed = V6.parse_prefixed(arg)
        if parsed is not None:
            net = IPv6Network(f"{parsed[0]}/{parsed[1]}", strict=False)
            match = next((g for g in groups if g[0] == net), None)
        else:
            addr = V6.parse_address(arg)
            if addr is None:
                return _invalid_at(" ".join(tokens), arg)
            best = stack.routes.lookup(addr)
            match = next((g for g in groups if best is not None
                          and g[0] == best.network and g[1] == best.code), None)
        if match is None:
            return "% Route not found"
        net, code, paths = match
        known = {"C": "connected", "L": "connected", "S": "static"}.get(code, f"ospf {paths[0].process}")
        kind = {"L": ", type receive", "O": ", type intra area", "OI": ", type inter area",
                "OE1": ", type extern 1", "OE2": ", type extern 2"}.get(code, "")
        lines = [f"Routing entry for {V6.fmt(net.network_address)}/{net.prefixlen}",
                 f'  Known via "{known}", distance {paths[0].distance}, metric {paths[0].metric}{kind}',
                 f"  Route count is {len(paths)}/{len(paths)}, share count 0",
                 "  Routing paths:"]
        for r in paths:
            if code == "C" or (code == "S" and r.interface and r.next_hop is None):
                lines.append(f"    directly connected via {long_name(r.interface)}")
            elif code == "L":
                lines.append(f"    receive via {self._ipv6_via(r).split(',')[0]}")
            elif r.interface:
                lines.append(f"    {V6.fmt(r.next_hop)}, {long_name(r.interface)}")
            else:
                lines.append(f"    {V6.fmt(r.next_hop)}")
        return "\n".join(lines)

    def _cmd_show_ipv6_static(self, tokens: list[str]) -> str:
        stack = self._ipv6_stack()
        if stack is None or not stack.is_router:
            return "% IPv6 routing tables are shown on routers and multilayer switches."
        lines = ["IPv6 Static routes Table - default",
                 "Codes: * - installed in RIB, u/m - Unicast/Multicast only",
                 "       U - Per-user Static route",
                 "       N - ANCP Static route",
                 "       B - BFD Static route",
                 "       O - SRL Static route"]
        installed = {(r.network, r.interface or None, r.next_hop, r.distance)
                     for r in stack.routes.routes if r.code == "S"}
        for r in stack.static_routes:
            mark = "*" if (r.prefix, r.interface, r.next_hop, r.distance) in installed else " "
            via = ", ".join(part for part in (
                V6.fmt(r.next_hop) if r.next_hop is not None else "",
                long_name(r.interface) if r.interface else "") if part)
            lines.append(f"{mark}   {V6.fmt(r.prefix.network_address)}/{r.prefix.prefixlen} "
                         f"via {via}, distance {r.distance}")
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
        unreachable = {r.sequence for r in result.results if r.unreachable}
        lines = [
            "Type escape sequence to abort.",
            f"Sending {result.sent}, 100-byte ICMP Echos to {V6.fmt(dst)}, timeout is 2 seconds:",
            "".join("!" if seq in replied else "U" if seq in unreachable else "."
                    for seq in range(result.sent)),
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
        ``ping ipv6 <address | name>`` or ``ping <IPv6 address>``; None when
        the target is not IPv6 (then it is an IPv4 ping, or one by name).
        """
        args = tokens[1:]
        explicit = bool(args) and len(args[0]) >= 3 and "ipv6".startswith(args[0].lower())
        if explicit:
            args = args[1:]
            if not args:
                return "% Incomplete command."
        dst = V6.parse_address(args[0]) if args else None
        translated = ""
        if dst is None:
            if not explicit:
                return None
            translated, dst = self._lookup_name(args[0], ("AAAA",))
            if dst is None:
                return f"{translated}% Unrecognized host or address, or protocol not running."
            translated += "\n"
        repeat = 5
        for i, tok in enumerate(args):
            if tok.lower() in ("repeat", "-n") and i + 1 < len(args):
                try:
                    repeat = max(1, min(100, int(args[i + 1])))
                except ValueError:
                    pass
        return translated + self._ping_ipv6(dst, repeat)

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

    # ── traceroute (called from cli/traceroute.py) ─────────────────────────

    def _traceroute_ipv6(self, dst: IPv6Address, probes: int, ttl_min: int, ttl_max: int) -> str:
        from simulator_core.l3 import traceroute6
        stack = self._ipv6_stack()
        if stack is None:
            return "% IPv6 is not available on this device type."
        return traceroute6.ios_traceroute(self.simulation, stack.trace, stack.trace_send, dst,
                                          probes=probes, ttl_min=ttl_min, ttl_max=ttl_max)

    def _tracert_ipv6(self, dst: IPv6Address, max_hops: int) -> str:
        from simulator_core.l3 import traceroute6
        stack = self._ipv6_stack()
        return traceroute6.windows_tracert(self.simulation, stack.trace, stack.trace_send, dst,
                                           max_hops=max_hops)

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
            iface.ipv6_dns_server = None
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
        if iface.ipv6_dns_server:
            lines.append(f"   IPv6 DNS Server.................: {iface.ipv6_dns_server.upper()}")
        mode = "automatic (SLAAC)" if iface.ipv6_autoconfig else "static" if iface.ipv6_addresses else "off"
        lines.append(f"   IPv6 Configuration..............: {mode}")
        if header:
            lines.append("")
        return "\n".join(lines)

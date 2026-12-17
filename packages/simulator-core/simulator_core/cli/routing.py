"""
IP routing and reachability: static routes, default gateway,
``ping``, PC ``ipconfig``, ``show ip route`` and ``show arp``.
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
from typing import Optional

from simulator_core.types import InterfaceState
from simulator_core.cli.engine import _invalid_at
from simulator_core.cli.helpers import (
    _cisco_mac,
    _is_valid_host_address,
    _join_iface_tokens,
    _long_name,
    _mask_prefix,
    _match_iface,
    _parse_ipv4,
)


class RoutingCommands:
    """IP routing and reachability: static routes, default gateway, (mixed into ``CLISession``)."""

    def _cmd_ipconfig(self, tokens: list[str]) -> str:
        """
        ipconfig                              -- show the PC's address
        ipconfig <ip> <mask>|/<len> [<gw>]    -- set it (Packet Tracer syntax)
        """
        device = self.simulation.topology.devices[self.device_id]
        iface = next((i for i in device.interfaces.values()
                      if not (i.is_loopback or i.is_svi or i.is_subinterface)), None)
        if iface is None:
            return "% This device has no network interface."
        if len(tokens) > 1 and tokens[1].startswith("/"):
            option = tokens[1].lower()
            if option == "/dns":
                return self._ipconfig_dns(tokens, iface)
            if option not in ("/all", "/renew", "/release"):
                return _invalid_at(" ".join(tokens[:2]), tokens[1])
            return self._cmd_ipconfig_dhcp(option, iface)
        if len(tokens) == 1:
            cfg = iface.ip_config
            addr = str(cfg.address) if cfg else "0.0.0.0"
            mask = str(IPv4Network(f"0.0.0.0/{cfg.prefix_length}").netmask) if cfg else "0.0.0.0"
            return "\n".join([
                "",
                f"{iface.name} Connection:(default port)",
                "",
                f"   {self._ipconfig_label(self.simulation.get_host(self.device_id))}: {addr}",
                f"   Subnet Mask.....................: {mask}",
                f"   Default Gateway.................: {iface.default_gateway or '0.0.0.0'}",
                "",
            ] + self._ipconfig_ipv6_tail(iface))
        args = tokens[1:]
        ip_str, sep, plen = args[0].partition("/")
        try:
            ip = IPv4Address(ip_str)
        except ValueError:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        if sep:
            if not plen.isdigit() or not 0 < int(plen) <= 32:
                return _invalid_at(" ".join(tokens[:2]), tokens[1])
            prefix, rest = int(plen), args[1:]
        else:
            if len(args) < 2:
                return "% Incomplete command.\nUsage: ipconfig <ip-address> <subnet-mask> [<default-gateway>]"
            try:
                prefix = _mask_prefix(int(IPv4Address(args[1])))
            except ValueError:
                return _invalid_at(" ".join(tokens[:3]), tokens[2])
            if prefix is None:
                return f"% Bad mask {args[1]} for address {ip}"
            rest = args[2:]
        if not _is_valid_host_address(ip):
            return f"Not a valid host address - {ip}"
        gateway = None
        if rest:
            try:
                gateway = str(IPv4Address(rest[0]))
            except ValueError:
                return _invalid_at(" ".join(tokens), rest[0])
        iface.set_ip(f"{ip}/{prefix}")
        if gateway:
            iface.set_gateway(gateway)
        self.simulation.get_host(self.device_id).use_static_address()
        self._refresh_l3()
        return ""

    def _parse_network_and_mask(self, net_str: str, mask_str: str):
        """
        Parse a network + dotted-mask pair, return IPv4Network or None.
        The mask must be contiguous and the network must have no host bits
        set (IOS: "%Inconsistent address and mask").
        """
        from ipaddress import IPv4Address, IPv4Network
        try:
            prefix = _mask_prefix(int(IPv4Address(mask_str)))
            if prefix is None:
                return None
            return IPv4Network(f"{net_str}/{prefix}", strict=True)
        except Exception:
            return None

    def _cmd_ip_route(self, tokens: list[str]) -> str:
        # ip route <network> <mask> {<next-hop> | <interface> [<next-hop>]}
        if len(tokens) < 5:
            return "% Incomplete command.\nUsage: ip route <network> <mask> {<next-hop> | <interface> [<next-hop>]}"
        tokens = _join_iface_tokens(tokens, 4)
        net_str, mask_str = tokens[2], tokens[3]
        network = self._parse_network_and_mask(net_str, mask_str)
        if network is None:
            return "%Inconsistent address and mask"
        router = self._route_owner()
        if router is None:
            return "% ip route is only available on router devices."
        from ipaddress import IPv4Address
        next_hop = None
        exit_iface = None
        try:
            next_hop = IPv4Address(tokens[4])
        except ValueError:
            if tokens[4].lower() in ("null0", "nu0") or (
                    "null".startswith(tokens[4].lower()) and len(tokens) > 5 and tokens[5] == "0"):
                # The discard interface: matching packets are dropped.
                router.routing_table.add_static_route(network, None, "", exit_interface="Null0")
                router.routing_table.resolve_static_routes()
                return ""
            device = self.simulation.topology.devices[self.device_id]
            found = _match_iface(tokens[4], list(device.interfaces))
            if len(found) != 1:
                return _invalid_at(" ".join(tokens[:5]), tokens[4])
            exit_iface = found[0]
            if len(tokens) > 5:
                try:
                    next_hop = IPv4Address(tokens[5])
                except ValueError:
                    return _invalid_at(" ".join(tokens[:6]), tokens[5])
        # Outgoing interfaces are resolved from the connected routes.  As on
        # IOS, a static route that cannot be resolved yet is kept in the
        # configuration but not installed until it can be.
        router.routing_table.add_static_route(network, next_hop, "", exit_interface=exit_iface)
        router.routing_table.resolve_static_routes()
        return ""

    def _cmd_no_ip_route(self, tokens: list[str]) -> str:
        # tokens: ['no', 'ip', 'route', '<network>', '<mask>']
        if len(tokens) < 5:
            return "% Incomplete command.\nUsage: no ip route <network> <mask> <next-hop>"
        net_str, mask_str = tokens[3], tokens[4]
        network = self._parse_network_and_mask(net_str, mask_str)
        if network is None:
            return f"% Invalid network or mask: {net_str} {mask_str}"
        router = self._route_owner()
        if router is None:
            return "% ip route is only available on router devices."
        if not router.routing_table.remove_static_route(network):
            return f"% Route {network} not found."
        return ""

    def _route_owner(self):
        """The router, or a multilayer switch (Catalyst 9500): whoever keeps routes."""
        router = self._get_router()
        if router is not None:
            return router
        device = self.simulation.topology.devices.get(self.device_id)
        if device is not None and device.supports_l3_routing:
            try:
                return self.simulation.get_switch(self.device_id)
            except KeyError:
                return None
        return None

    def _cmd_ip_routing(self, tokens: list[str], on: bool) -> str:
        """
        [no] ip routing.  A router always routes; a multilayer switch routes
        between its SVIs only with "ip routing" (off at first, as in labs).
        """
        device = self.simulation.topology.devices.get(self.device_id)
        if device is None or self._get_router() is not None:
            return ""
        if not device.supports_l3_routing:
            return "% IP routing is not supported on this switch."
        device.config.ip_routing = on
        if not on:
            # IOS removes the routing processes with "no ip routing".
            from simulator_core.l3 import ospf
            switch = self._route_owner()
            if switch is not None and ospf.has_ospf(switch):
                for pid in sorted(ospf.state_of(switch).processes):
                    ospf.remove_process(self.simulation, switch, pid)
        return ""

    def _cmd_ip_default_gateway(self, tokens: list[str]) -> str:
        """ip default-gateway <ip-address>"""
        if len(tokens) < 3:
            return "% Incomplete command."
        from ipaddress import IPv4Address
        try:
            IPv4Address(tokens[2])
        except ValueError:
            return f"% Invalid IP address: {tokens[2]!r}"
        config = self._get_config()
        if config:
            config.ip_default_gateway = tokens[2]
        return ""

    def _cmd_no_ip_default_gateway(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config:
            config.ip_default_gateway = ""
        return ""

    def _ipconfig_dns(self, tokens: list[str], iface) -> str:
        """ipconfig /dns <address> sets the PC's IPv4 or IPv6 DNS server; "none" clears both."""
        if len(tokens) < 3:
            return "% Incomplete command.\nUsage: ipconfig /dns <dns-server> | none"
        if tokens[2].lower() == "none":
            iface.dns_server = iface.ipv6_dns_server = None
            return ""
        from simulator_core.l3.ipv6 import parse_address
        address6 = parse_address(tokens[2])
        if address6 is not None and not (address6.is_multicast or address6.is_unspecified):
            iface.ipv6_dns_server = str(address6)
            return ""
        try:
            iface.dns_server = str(IPv4Address(tokens[2]))
        except ValueError:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        return ""

    def _address_types(self) -> tuple[str, ...]:
        """
        The addresses this PC can use, best first: as on Windows, IPv6 goes
        before IPv4 when the PC has a global IPv6 address.
        """
        from simulator_core.l3.ipv6 import global_addresses
        iface = self.simulation.get_host(self.device_id)._primary_interface()
        ipv6 = ("AAAA",) if global_addresses(iface) else ()
        return ipv6 + (("A",) if iface.ip_config is not None or not ipv6 else ())

    def _resolve(self, name: str, types: tuple[str, ...] = ("A",)):
        """
        Look *name* up with the PC's DNS servers, the next one if a server
        does not answer.  Returns (lookup, address): the first address of
        *types*, or None when the name did not resolve.
        """
        host = self.simulation.get_host(self.device_id)
        for server in host.dns_servers() or [None]:
            for qtype in types:
                lookup = host.dns_lookup(name, qtype, server)
                if lookup.state == "pending":
                    self.simulation.run()
                if lookup.state != "answered":
                    break
                if lookup.address is not None or lookup.rcode != "NOERROR":
                    return lookup, lookup.address
            else:
                break                   # answered: no address of these types
        return lookup, None

    def _lookup_name(self, name: str, types: Optional[tuple[str, ...]] = None):
        """(the line printed while asking the DNS server, address or None), on any device."""
        if not self._is_host():
            return self._ios_resolve(name, types or ("A", "AAAA"))
        lookup, address = self._resolve(name, types or self._address_types())
        if address is None:
            return "", None
        from simulator_core.l3.dns_server import fmt
        return f'Translating "{name}"...domain server ({fmt(lookup.server)}) [OK]\n', address

    def _cmd_nslookup(self, tokens: list[str]) -> str:
        from simulator_core.cli.nslookup import nslookup
        return nslookup(self, tokens)

    def _cmd_curl(self, tokens: list[str]) -> str:
        from simulator_core.cli.web import curl
        return curl(self, tokens)

    def _cmd_ping(self, tokens: list[str]) -> str:
        if len(tokens) < 2:
            return "% Incomplete command.\nUsage: ping <ip-address> [repeat <count>]"
        types = None
        if self._is_host():
            # Windows: "-4" and "-6" choose the address of a name.
            for option, wanted in (("-4", ("A",)), ("-6", ("AAAA",))):
                if option in tokens[1:]:
                    tokens, types = [t for t in tokens if t != option], wanted
        elif tokens[1].lower() == "ip" and len(tokens) > 2:
            tokens, types = [tokens[0]] + tokens[2:], ("A",)
        if len(tokens) < 2:
            return "% Incomplete command.\nUsage: ping <ip-address> [repeat <count>]"
        ipv6 = self._cmd_ping_ipv6(tokens)          # cli/ipv6.py
        if ipv6 is not None:
            return ipv6
        target = tokens[1]
        repeat = 5
        for i, tok in enumerate(tokens):
            # IOS "repeat <n>"; a PC also takes Windows' "-n <n>".
            if tok.lower() in ("repeat", "-n") and i + 1 < len(tokens):
                try:
                    repeat = max(1, min(100, int(tokens[i + 1])))
                except ValueError:
                    pass
        translated = ""
        address = _parse_ipv4(target)
        if address is not None:
            target = str(address)
        else:
            # A name: the host table (IOS) or the DNS server first.
            translated, address = self._lookup_name(target, types)
            if address is None:
                return f"{translated}% Unrecognized host or address, or protocol not running."
            if address.version == 6:
                return f"{translated}\n{self._ping_ipv6(address, repeat)}"
            target = str(address)

        from simulator_core.exceptions import ConfigurationError
        pinger = None
        try:
            pinger = self.simulation.get_host(self.device_id)
        except KeyError:
            pinger = self._get_router() or self._get_switch()
        if pinger is None:
            return "% Ping is not supported on this device type."
        try:
            result = pinger.ping(target, count=repeat)
        except ConfigurationError as exc:
            return f"% {exc}"
        self.simulation.run()

        # One character per echo, in sequence order: '!' reply, '.' timeout.
        replied = {r.sequence for r in result.results if r.success}
        prohibited = {r.sequence for r in result.results if getattr(r, "unreachable", False)}
        lines = [
            f"{translated}\nType escape sequence to abort.",
            f"Sending {result.sent}, 100-byte ICMP Echos to {target}, timeout is 2 seconds:",
            "".join("!" if seq in replied else "U" if seq in prohibited else "."
                    for seq in range(result.sent)),
        ]
        pct = int(result.received / result.sent * 100) if result.sent else 0
        summary = f"Success rate is {pct} percent ({result.received}/{result.sent})"
        if result.received:
            rtts = [r.rtt_ticks for r in result.results if r.success and r.rtt_ticks is not None]
            if rtts:
                summary += f", round-trip min/avg/max = {min(rtts)}/{sum(rtts)//len(rtts)}/{max(rtts)} ticks"
        lines.append(summary)
        if result.received == 0:
            # An access list's answer explains the 'U's better than the
            # ARP wait that may have cost the first echo.
            reason = next(
                (r.drop_reason for r in result.results
                 if r.drop_reason and getattr(r, "unreachable", False)),
                next((r.drop_reason for r in result.results if r.drop_reason), None),
            )
            from simulator_core.devices.router import DROP_ARP_PENDING
            if reason == DROP_ARP_PENDING:
                # The ARP request was never answered, so nothing was sent.
                reason = ("no ARP reply from the next hop - check its address, "
                          "cabling and that its interface is up")
            if reason:
                lines.append(f"% {reason}")
        return "\n".join(lines)

    def _cmd_show_ip_route(self, tokens: list[str]) -> str:
        """
        show ip route [static | connected | <address>]

        IOS layout: L (local /32) routes alongside each connected network,
        classful "is subnetted" / "is variably subnetted" headers, entries in
        address order, full interface names.
        """
        router = self._route_owner()
        if router is None:
            return "% show ip route is only available on router devices."
        if not getattr(router, "routing_enabled", True):
            # A multilayer switch without "ip routing" is a host: IOS shows
            # its default gateway instead of a routing table.
            gw = self._get_config().ip_default_gateway
            return "\n".join([
                f"Default gateway is {gw or 'not set'}",
                "",
                "Host               Gateway           Last Use    Total Uses  Interface",
                "ICMP redirect cache is empty",
            ])
        from ipaddress import IPv4Address as _Addr, IPv4Network as _Net
        from simulator_core.l3.routing import RouteSource

        device = self.simulation.topology.devices[self.device_id]
        args = tokens[3:]
        rt = router.routing_table

        if args and args[0][:1].isdigit():
            try:
                return self._show_ip_route_entry(rt, _Addr(args[0]))
            except ValueError:
                return _invalid_at(" ".join(tokens[:4]), args[0])

        # (network, code, description) for every displayed route
        entries: list[tuple] = []
        for r in rt.routes:
            if r.source == RouteSource.CONNECTED:
                iface = device.interfaces.get(r.outgoing_interface)
                long = _long_name(r.outgoing_interface)
                entries.append((r.network, "C", f"is directly connected, {long}"))
                if iface is not None and iface.ip_config is not None:
                    entries.append((_Net(f"{iface.ip_config.address}/32"), "L",
                                    f"is directly connected, {long}"))
            elif r.source == RouteSource.STATIC:
                code = "S*" if r.network.prefixlen == 0 else "S"
                if r.next_hop is None:
                    desc = f"is directly connected, {_long_name(r.outgoing_interface)}"
                elif r.exit_interface:
                    desc = f"[1/0] via {r.next_hop}, {_long_name(r.exit_interface)}"
                else:
                    desc = f"[1/0] via {r.next_hop}"
                entries.append((r.network, code, desc))
            elif r.source == RouteSource.DHCP:
                entries.append((r.network, "S*", f"[{r.metric}/0] via {r.next_hop}"))
        entries += self._ospf_route_entries(rt)

        if args:
            word = args[0].lower()
            if "static".startswith(word):
                entries = [e for e in entries if e[1].startswith("S")]
            elif "connected".startswith(word):
                entries = [e for e in entries if e[1] in ("C", "L")]
            elif "ospf".startswith(word) and self._ospf_capable():
                entries = [e for e in entries if e[1].startswith("O")]
            else:
                return _invalid_at(" ".join(tokens[:4]), args[0])

        default = next((r for r in rt.routes if r.network.prefixlen == 0), None)
        if default is not None and default.next_hop is not None:
            gw_line = f"Gateway of last resort is {default.next_hop} to network 0.0.0.0"
        elif default is not None:
            gw_line = "Gateway of last resort is 0.0.0.0 to network 0.0.0.0"
        else:
            gw_line = "Gateway of last resort is not set"
        # IOS prints the whole legend whatever the table holds.
        codes = [
            "Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP",
            "       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area ",
            "       N1 - OSPF NSSA external type 1, N2 - OSPF NSSA external type 2",
            "       E1 - OSPF external type 1, E2 - OSPF external type 2",
            "       i - IS-IS, su - IS-IS summary, L1 - IS-IS level-1, L2 - IS-IS level-2",
            "       ia - IS-IS inter area, * - candidate default, U - per-user static route",
            "       o - ODR, P - periodic downloaded static route, H - NHRP, l - LISP",
            "       + - replicated route, % - next hop override",
        ]
        lines = codes + [
            "",
            gw_line,
            "",
        ]

        def classful(net) -> Optional[int]:
            first = int(net.network_address) >> 24
            return 8 if first < 128 else 16 if first < 192 else 24 if first < 224 else None

        groups: dict = {}
        for net, code, desc in sorted(entries, key=lambda e: (int(e[0].network_address), e[0].prefixlen)):
            bits = classful(net)
            if bits is None or net.prefixlen < bits:
                groups.setdefault((net, None), []).append((net, code, desc))
            else:
                major = _Net(f"{net.network_address}/{bits}", strict=False)
                groups.setdefault((major, bits), []).append((net, code, desc))

        for (key, bits), items in sorted(groups.items(), key=lambda kv: int(kv[0][0].network_address)):
            subnetted = bits is not None and any(n.prefixlen > bits for n, _, _ in items)
            if subnetted:
                masks = {n.prefixlen for n, _, _ in items}
                if len(masks) == 1:
                    lines.append(f"      {key.network_address}/{masks.pop()} is subnetted, {len(items)} subnets")
                else:
                    lines.append(f"      {key} is variably subnetted, {len(items)} subnets, {len(masks)} masks")
                for net, code, desc in items:
                    head = f"{code:<9}{net} "
                    lines.append(head + desc.replace("\x00", " " * len(head)))
            else:
                for net, code, desc in items:
                    head = f"{code:<6}{net} "
                    lines.append(head + desc.replace("\x00", " " * len(head)))
        return "\n".join(lines)

    def _ospf_route_entries(self, rt) -> list[tuple]:
        """(network, code, description) of OSPF routes; equal-cost paths share one entry."""
        from simulator_core.cli.ospf import hms
        from simulator_core.l3.routing import RouteSource
        now = self.simulation.lab_time
        by_net: dict = {}
        for r in rt.routes:
            if r.source == RouteSource.OSPF:
                by_net.setdefault(r.network, []).append(r)
        out = []
        for net, routes in by_net.items():
            code = routes[0].ospf_type
            if net.prefixlen == 0:
                code = "O*" + code[2:]
            if routes[0].outgoing_interface == "Null0":
                # A summary's discard route (area range / summary-address).
                out.append((net, "O", f"is a summary, {hms(now - routes[0].installed_at)}, Null0"))
                continue
            paths = [f"[110/{r.ospf_cost}] via {r.next_hop}, {hms(now - r.installed_at)}, "
                     f"{_long_name(r.outgoing_interface)}" for r in routes]
            out.append((net, code, "\n\x00".join(paths)))
        return out

    def _show_ip_route_entry(self, rt, address) -> str:
        """show ip route <address>: the best matching route in detail."""
        from simulator_core.l3.routing import RouteSource
        route = rt.lookup(address)
        if route is None:
            return "% Network not in table"
        lines = [f"Routing entry for {route.network}"]
        if route.source == RouteSource.CONNECTED:
            lines += [
                '  Known via "connected", distance 0, metric 0 (connected, via interface)',
                "  Routing Descriptor Blocks:",
                f"  * directly connected, via {_long_name(route.outgoing_interface)}",
                "      Route metric is 0, traffic share count is 1",
            ]
        elif route.source == RouteSource.OSPF:
            from simulator_core.cli.ospf import hms
            now = self.simulation.lab_time
            kind = {"O": "intra area", "O IA": "inter area", "O E1": "extern 1",
                    "O E2": "extern 2", "O N1": "NSSA extern 1",
                    "O N2": "NSSA extern 2"}.get(route.ospf_type, "intra area")
            paths = [r for r in rt.routes
                     if r.network == route.network and r.source == RouteSource.OSPF]
            lines += [
                f'  Known via "ospf {route.ospf_process}", distance 110, '
                f"metric {route.ospf_cost}, type {kind}",
                f"  Last update from {route.next_hop} on {_long_name(route.outgoing_interface)}, "
                f"{hms(now - route.installed_at)} ago",
                "  Routing Descriptor Blocks:",
            ]
            if route.outgoing_interface == "Null0":
                lines[2] = "  Last update from 0.0.0.0 on Null0"
                lines += ["  * directly connected, via Null0",
                          f"      Route metric is {route.ospf_cost}, traffic share count is 1"]
                paths = []
            for i, r in enumerate(paths):
                lines += [
                    f"  {'*' if i == 0 else ' '} {r.next_hop}, from {r.origin}, "
                    f"{hms(now - r.installed_at)} ago, via {_long_name(r.outgoing_interface)}",
                    f"      Route metric is {r.ospf_cost}, traffic share count is 1",
                ]
        else:
            via = (f"  * {route.next_hop}" if route.next_hop is not None
                   else f"  * directly connected, via {_long_name(route.outgoing_interface)}")
            lines += [
                f'  Known via "static", distance {254 if route.source == RouteSource.DHCP else 1}, metric 0',
                "  Routing Descriptor Blocks:",
                via,
                "      Route metric is 0, traffic share count is 1",
            ]
        return "\n".join(lines)

    def _cmd_arp(self, tokens: list[str]) -> str:
        """PC ``arp -a``: the ARP cache, Windows layout."""
        if len(tokens) < 2 or tokens[1].lower() not in ("-a", "/a", "-g", "/g"):
            return "Usage: arp -a    (show the ARP cache)"
        host = self.simulation.get_host(self.device_id)
        cache = host.arp_cache
        if not cache:
            return "No ARP Entries Found"
        lines = ["  Internet Address      Physical Address      Type"]
        for ip, mac in sorted(cache.items()):
            lines.append(f"  {str(ip):<22}{_cisco_mac(mac):<22}dynamic")
        return "\n".join(lines)

    def _cmd_show_arp(self, tokens: list[str]) -> str:
        router = self._get_router()
        if router is not None:
            return self._show_router_arp(router.arp_cache)
        switch = self._get_switch()
        if switch is not None:
            return self._show_router_arp(switch.mgmt_arp_cache)
        try:
            host = self.simulation.get_host(self.device_id)
        except KeyError:
            return "% show arp is not supported on this device."

        cache = host.arp_cache
        lines = ["Protocol  Address          Age (min)  Hardware Addr         Type   Interface"]
        if not cache:
            lines.append("(ARP cache is empty)")
        else:
            iface_name = list(self.simulation.topology.devices[self.device_id].interfaces.keys())[0]
            for ip, mac in cache.items():
                lines.append(f"Internet  {str(ip):<16} -          {_cisco_mac(mac)}   ARPA   {iface_name}")
        return "\n".join(lines)

    def _show_router_arp(self, arp_cache: dict) -> str:
        """
        IOS-style router ARP table: the router's own interface addresses
        (age "-") followed by learned neighbours, each on the interface
        whose connected subnet contains it.
        """
        device = self.simulation.topology.devices[self.device_id]
        router = self._get_router()
        rows = []
        own_ips = set()
        for name, iface in device.interfaces.items():
            if (iface.ip_config and iface.admin_state == InterfaceState.UP
                    and iface.oper_state == InterfaceState.UP):
                own_ips.add(iface.ip_config.address)
                rows.append((iface.ip_config.address, "-", iface.mac, name))
        for ip, mac in arp_cache.items():
            if ip in own_ips:
                continue
            iface_name = next(
                (n for n, i in device.interfaces.items()
                 if i.ip_config and ip in i.ip_config.network),
                None,
            )
            if iface_name is None and router is not None:
                # Learned by proxy ARP / exit-interface routing
                route = router.routing_table.lookup(ip)
                iface_name = route.outgoing_interface if route else ""
            rows.append((ip, "0", mac, iface_name or ""))
        lines = ["Protocol  Address          Age (min)  Hardware Addr   Type   Interface"]
        for ip, age, mac, name in sorted(rows, key=lambda r: int(r[0])):
            lines.append(
                f"Internet  {str(ip):<16} {age:>9}   {_cisco_mac(mac)}  ARPA   {_long_name(name)}"
            )
        return "\n".join(lines)

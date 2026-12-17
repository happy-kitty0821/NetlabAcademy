"""
DHCP: the router's DHCP server (``ip dhcp pool``, ``ip dhcp
excluded-address``, ``service dhcp``), the relay agent (``ip
helper-address``), their show/clear commands, and the PC's DHCP client
(``ipconfig /renew``, ``/release``, ``/all``).
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
from typing import Optional

from simulator_core.cli.dhcp_snooping import _relay_global_tree, _snooping_global_tree
from simulator_core.cli.engine import CLIMode, Cmd, _invalid_at
from simulator_core.cli.helpers import _cisco_mac, _mask_prefix
from simulator_core.l3.dhcp import DHCPPool, client_id, lab_clock

_NOT_ROUTER = "% DHCP server and relay are supported on routers only."
#: The IOS answer to an L3 command on a multilayer switch's Layer 2 port.
L2_LINK = "% IP addresses may not be configured on L2 links."


def _ip(tok: str) -> Optional[IPv4Address]:
    try:
        return IPv4Address(tok)
    except ValueError:
        return None


def _ip_dhcp_global_tree(negate: bool) -> Cmd:
    """``[no] ip dhcp pool|excluded-address`` (global configuration)."""
    if negate:
        return Cmd("dhcp", "Configure DHCP server and relay parameters", children=[
            Cmd("pool", "Configure DHCP address pools", args_hint="WORD",
                handler=lambda s, t: s._cmd_no_dhcp_pool(t)),
            Cmd("excluded-address", "Prevent DHCP from assigning certain addresses",
                args_hint="<low-address> [<high-address>]",
                handler=lambda s, t: s._cmd_dhcp_excluded(t, negate=True)),
            _relay_global_tree(negate=True),
            _snooping_global_tree(negate=True),
        ])
    return Cmd("dhcp", "Configure DHCP server and relay parameters", children=[
        Cmd("pool", "Configure DHCP address pools", args_hint="WORD",
            handler=lambda s, t: s._cmd_dhcp_pool(t)),
        Cmd("excluded-address", "Prevent DHCP from assigning certain addresses",
            args_hint="<low-address> [<high-address>]",
            handler=lambda s, t: s._cmd_dhcp_excluded(t, negate=False)),
        _relay_global_tree(negate=False),
        _snooping_global_tree(negate=False),
    ])


def _service_dhcp_cmd(enabled: bool) -> Cmd:
    return Cmd("dhcp", "Enable DHCP server and relay agent",
               handler=lambda s, t: s._cmd_service_dhcp(enabled))


def _helper_cmd(negate: bool) -> Cmd:
    return Cmd("helper-address", "Specify a destination address for UDP broadcasts",
               args_hint="<A.B.C.D>",
               handler=lambda s, t: s._cmd_helper_address(t, negate))


def _show_ip_dhcp_tree() -> Cmd:
    from simulator_core.cli.dhcp_snooping import _show_snooping_tree
    return Cmd("dhcp", "Show items in the DHCP database", children=[
        _show_snooping_tree(),
        Cmd("binding", "DHCP address bindings",
            handler=lambda s, t: s._cmd_show_dhcp_binding(t)),
        Cmd("pool", "DHCP pools information", args_hint="[WORD]",
            handler=lambda s, t: s._cmd_show_dhcp_pool(t)),
        Cmd("conflict", "DHCP address conflicts",
            handler=lambda s, t: s._cmd_show_dhcp_conflict(t)),
        Cmd("server", "Miscellaneous DHCP server information", children=[
            Cmd("statistics", "DHCP server statistics",
                handler=lambda s, t: s._cmd_show_dhcp_statistics(t)),
        ]),
    ])


def _clear_ip_dhcp_tree() -> Cmd:
    from simulator_core.cli.dhcp_snooping import _clear_snooping_tree
    return Cmd("dhcp", "Delete items from the DHCP database", children=[
        _clear_snooping_tree(),
        Cmd("binding", "DHCP address bindings", args_hint="{* | <A.B.C.D>}",
            handler=lambda s, t: s._cmd_clear_dhcp(t, "binding")),
        Cmd("conflict", "DHCP address conflicts", args_hint="{* | <A.B.C.D>}",
            handler=lambda s, t: s._cmd_clear_dhcp(t, "conflict")),
    ])


class DhcpCommands:
    """DHCP server, relay and client commands (mixed into ``CLISession``)."""

    # ------------------------------------------------------------------
    # (dhcp-config)# mode
    # ------------------------------------------------------------------

    def _dhcp_pool_tree(self) -> list[Cmd]:
        def opt(keyword, help_str, hint, handler):
            return Cmd(keyword, help_str, args_hint=hint, handler=handler)

        settings = [
            opt("network", "Network number and mask", "<network-number> [<mask> | /<prefix>]",
                lambda s, t: s._cmd_pool_network(t)),
            opt("default-router", "Default routers", "<A.B.C.D> [<A.B.C.D> ...]",
                lambda s, t: s._cmd_pool_addresses(t, "default_routers")),
            opt("dns-server", "DNS servers", "<A.B.C.D> [<A.B.C.D> ...]",
                lambda s, t: s._cmd_pool_addresses(t, "dns_servers")),
            opt("domain-name", "Domain name", "WORD",
                lambda s, t: s._cmd_pool_domain(t)),
            opt("lease", "Address lease time", "{<days> [<hours>] [<minutes>] | infinite}",
                lambda s, t: s._cmd_pool_lease(t)),
            Cmd("option", "Raw DHCP options", children=[
                Cmd("150", "TFTP servers for IP phones (call server)", children=[
                    Cmd("ip", "Option value is an IP address", args_hint="<A.B.C.D> [<A.B.C.D> ...]",
                        handler=lambda s, t: s._cmd_pool_option150(t)),
                ]),
            ]),
        ]
        negated = [
            Cmd("network", "Network number and mask",
                handler=lambda s, t: s._cmd_pool_clear("network")),
            Cmd("default-router", "Default routers",
                handler=lambda s, t: s._cmd_pool_clear("default_routers")),
            Cmd("dns-server", "DNS servers",
                handler=lambda s, t: s._cmd_pool_clear("dns_servers")),
            Cmd("domain-name", "Domain name",
                handler=lambda s, t: s._cmd_pool_clear("domain_name")),
            Cmd("lease", "Address lease time",
                handler=lambda s, t: s._cmd_pool_clear("lease")),
            Cmd("option", "Raw DHCP options", children=[
                Cmd("150", "TFTP servers for IP phones",
                    handler=lambda s, t: s._cmd_pool_clear("tftp_servers")),
            ]),
        ]
        return settings + [
            Cmd("no", "Negate a command or set its defaults", children=negated),
            Cmd("do", "To run exec commands in config mode", args_hint="<exec-command>",
                handler=lambda s, t: s._cmd_do(t)),
            Cmd("exit", "Exit from DHCP pool configuration mode",
                handler=lambda s, t: s._cmd_end(t)),
            Cmd("end", "End and return to privileged EXEC",
                handler=lambda s, t: s._cmd_end(t)),
        ]

    def _dhcp_owner(self):
        """The router, or the multilayer switch, whose DHCP server this CLI configures."""
        router = self._get_router()
        if router is not None:
            return router
        return self._get_switch() if self._is_l3_switch() else None

    def _current_pool(self) -> Optional[DHCPPool]:
        router = self._dhcp_owner()
        if router is None or self.current_pool is None:
            return None
        return router.dhcp.pools.get(self.current_pool)

    def _cmd_dhcp_pool(self, tokens: list[str]) -> str:
        router = self._dhcp_owner()
        if router is None:
            return _NOT_ROUTER
        if len(tokens) < 4:
            return "% Incomplete command."
        router.dhcp.pool(tokens[3])
        self.mode = CLIMode.DHCP_CONFIG
        self.current_pool = tokens[3]
        return ""

    def _cmd_no_dhcp_pool(self, tokens: list[str]) -> str:
        router = self._dhcp_owner()
        if router is None:
            return _NOT_ROUTER
        if len(tokens) < 5:
            return "% Incomplete command."
        if not router.dhcp.remove_pool(tokens[4]):
            return f"%DHCP pool {tokens[4]} not found"
        return ""

    def _cmd_dhcp_excluded(self, tokens: list[str], negate: bool) -> str:
        router = self._dhcp_owner()
        if router is None:
            return _NOT_ROUTER
        base = 4 if negate else 3
        args = tokens[base:]
        if not args:
            return "% Incomplete command."
        low = _ip(args[0])
        if low is None:
            return _invalid_at(" ".join(tokens[:base + 1]), args[0])
        high = low
        if len(args) > 1:
            high = _ip(args[1])
            if high is None:
                return _invalid_at(" ".join(tokens[:base + 2]), args[1])
        if high < low:
            return f"% Invalid IP address range {low} - {high}"
        if negate:
            router.dhcp.unexclude(low, high)
        else:
            router.dhcp.exclude(low, high)
        return ""

    def _cmd_service_dhcp(self, enabled: bool) -> str:
        router = self._dhcp_owner()
        if router is None:
            return "" if enabled else _NOT_ROUTER
        router.dhcp.enabled = enabled
        return ""

    def _cmd_pool_network(self, tokens: list[str]) -> str:
        pool = self._current_pool()
        if pool is None:
            return "% No DHCP pool selected."
        if len(tokens) < 2:
            return "% Incomplete command."
        net_str, sep, plen = tokens[1].partition("/")
        if _ip(net_str) is None:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        if sep:
            if not plen.isdigit() or not 0 < int(plen) <= 30:
                return _invalid_at(" ".join(tokens[:2]), tokens[1])
            prefix = int(plen)
        elif len(tokens) > 2:
            mask = _ip(tokens[2])
            prefix = _mask_prefix(int(mask)) if mask is not None else None
            if prefix is None or not 0 < prefix <= 30:
                return f"% Invalid mask {tokens[2]}"
        else:
            # IOS: without a mask the classful mask of the network is used.
            first = int(net_str.split(".")[0])
            prefix = 8 if first < 128 else 16 if first < 192 else 24
        network = IPv4Network(f"{net_str}/{prefix}", strict=False)
        router = self._dhcp_owner()
        for other in router.dhcp.pools.values():
            if other is not pool and other.network == network:
                return f"% {network.network_address} / {network.netmask} is already in use by pool {other.name}"
        pool.network = network
        return ""

    def _cmd_pool_addresses(self, tokens: list[str], attr: str) -> str:
        pool = self._current_pool()
        if pool is None:
            return "% No DHCP pool selected."
        if len(tokens) < 2:
            return "% Incomplete command."
        addresses = []
        for i, tok in enumerate(tokens[1:9], start=1):
            ip = _ip(tok)
            if ip is None:
                return _invalid_at(" ".join(tokens[:i + 1]), tok)
            addresses.append(ip)
        setattr(pool, attr, addresses)
        return ""

    def _cmd_pool_option150(self, tokens: list[str]) -> str:
        """option 150 ip <A.B.C.D> [...]: the TFTP (call) servers for IP phones."""
        pool = self._current_pool()
        if pool is None:
            return "% No DHCP pool selected."
        if len(tokens) < 4:
            return "% Incomplete command."
        addresses = []
        for i, tok in enumerate(tokens[3:11], start=3):
            ip = _ip(tok)
            if ip is None:
                return _invalid_at(" ".join(tokens[:i + 1]), tok)
            addresses.append(ip)
        pool.tftp_servers = addresses
        return ""

    def _cmd_pool_domain(self, tokens: list[str]) -> str:
        pool = self._current_pool()
        if pool is None:
            return "% No DHCP pool selected."
        if len(tokens) < 2:
            return "% Incomplete command."
        pool.domain_name = tokens[1]
        return ""

    def _cmd_pool_lease(self, tokens: list[str]) -> str:
        pool = self._current_pool()
        if pool is None:
            return "% No DHCP pool selected."
        if len(tokens) < 2:
            return "% Incomplete command."
        if "infinite".startswith(tokens[1].lower()) and not tokens[1].isdigit():
            pool.lease, pool.lease_config = None, "infinite"
            return ""
        limits = (365, 23, 59)
        values = []
        for i, tok in enumerate(tokens[1:4]):
            if not tok.isdigit() or int(tok) > limits[i]:
                return _invalid_at(" ".join(tokens[:i + 2]), tok)
            values.append(int(tok))
        days, hours, minutes = (values + [0, 0])[:3]
        seconds = ((days * 24 + hours) * 60 + minutes) * 60
        if seconds == 0:
            return "% A lease of zero is not allowed."
        pool.lease, pool.lease_config = seconds, tuple(values)
        return ""

    def _cmd_pool_clear(self, attr: str) -> str:
        pool = self._current_pool()
        if pool is None:
            return "% No DHCP pool selected."
        defaults = DHCPPool(name=pool.name)
        if attr == "lease":
            pool.lease, pool.lease_config = defaults.lease, None
        else:
            setattr(pool, attr, getattr(defaults, attr))
        return ""

    # ------------------------------------------------------------------
    # ip helper-address (interface)
    # ------------------------------------------------------------------

    def _cmd_helper_address(self, tokens: list[str], negate: bool) -> str:
        iface = self._get_current_iface()
        if self._get_router() is None:
            # A multilayer switch relays from its SVIs and routed ports.
            if not self._is_l3_switch():
                return _NOT_ROUTER
            if iface is not None and iface.is_physical_switchport:
                return L2_LINK
        if iface is None:
            return "% No interface selected."
        args = tokens[3:] if negate else tokens[2:]
        if not args:
            if negate:
                iface.helper_addresses = []
                return ""
            return "% Incomplete command."
        ip = _ip(args[0])
        if ip is None:
            return _invalid_at(" ".join(tokens), args[0])
        if negate:
            if str(ip) in iface.helper_addresses:
                iface.helper_addresses.remove(str(ip))
        elif str(ip) not in iface.helper_addresses:
            iface.helper_addresses.append(str(ip))
        return ""

    # ------------------------------------------------------------------
    # show / clear
    # ------------------------------------------------------------------

    def _dhcp_server(self):
        router = self._dhcp_owner()
        if router is None:
            return None
        router.dhcp.expire(self.simulation.lab_time)
        return router.dhcp

    def _cmd_show_dhcp_binding(self, tokens: list[str]) -> str:
        server = self._dhcp_server()
        if server is None:
            return _NOT_ROUTER
        lines = [
            "Bindings from all pools not associated with VRF:",
            "IP address          Client-ID/              Lease expiration        Type",
            "                    Hardware address/",
            "                    User name",
        ]
        for ip in sorted(server.bindings):
            b = server.bindings[ip]
            lines.append(f"{str(ip):<20}{client_id(b.mac):<24}{lab_clock(b.expires):<24}Automatic")
        return "\n".join(lines)

    def _cmd_show_dhcp_pool(self, tokens: list[str]) -> str:
        server = self._dhcp_server()
        if server is None:
            return _NOT_ROUTER
        pools = list(server.pools.values())
        if len(tokens) > 4:
            pools = [p for p in pools if p.name == tokens[4]]
            if not pools:
                return f"%DHCP pool {tokens[4]} not found"
        out: list[str] = []
        for pool in pools:
            out += ["", f"Pool {pool.name} :",
                    " Utilization mark (high/low)    : 100 / 0",
                    " Subnet size (first/next)       : 0 / 0 "]
            if pool.network is None:
                out += [" Total addresses                : 0",
                        " Leased addresses               : 0",
                        " Pending event                  : none",
                        " 0 subnet is currently in the pool"]
                continue
            hosts = list(pool.network.hosts())
            total = len(hosts)
            excluded = sum(1 for h in hosts if server.is_excluded(h))
            leased = server.leased_in(pool)
            nxt = server.next_free(pool)
            index = str(nxt) if nxt is not None else "0.0.0.0"
            rng = f"{str(hosts[0]):<16} - {hosts[-1]}"
            out += [f" Total addresses                : {total}",
                    f" Leased addresses               : {leased}",
                    f" Excluded addresses             : {excluded}",
                    " Pending event                  : none",
                    " 1 subnet is currently in the pool :",
                    " Current index        IP address range                    Leased/Excluded/Total",
                    f" {index:<20} {rng:<35} {leased:<5} / {excluded:<5} / {total}"]
        return "\n".join(out)

    def _cmd_show_dhcp_conflict(self, tokens: list[str]) -> str:
        server = self._dhcp_server()
        if server is None:
            return _NOT_ROUTER
        lines = ["IP address        Detection method   Detection time          VRF"]
        for ip in sorted(server.conflicts):
            c = server.conflicts[ip]
            lines.append(f"{str(ip):<18}{c.method:<19}{lab_clock(c.detected)}")
        return "\n".join(lines)

    def _cmd_show_dhcp_statistics(self, tokens: list[str]) -> str:
        server = self._dhcp_server()
        if server is None:
            return _NOT_ROUTER
        lines = [
            f"Memory usage         {20000 + 512 * len(server.bindings)}",
            f"Address pools        {len(server.pools)}",
            "Database agents      0",
            f"Automatic bindings   {len(server.bindings)}",
            "Manual bindings      0",
            "Expired bindings     0",
            "Malformed messages   0",
            "Secure arp entries   0",
            "",
            "Message              Received",
            "BOOTREQUEST          0",
        ]
        lines += [f"{name:<21}{count}" for name, count in server.received.items()]
        lines += ["", "Message              Sent", "BOOTREPLY            0"]
        lines += [f"{name:<21}{count}" for name, count in server.sent.items()]
        return "\n".join(lines)

    def _cmd_clear_dhcp(self, tokens: list[str], what: str) -> str:
        server = self._dhcp_server()
        if server is None:
            return _NOT_ROUTER
        if len(tokens) < 5:
            return "% Incomplete command."
        target = None
        if tokens[4] != "*":
            target = _ip(tokens[4])
            if target is None:
                return _invalid_at(" ".join(tokens[:5]), tokens[4])
        if what == "binding":
            server.clear_bindings(target)
        else:
            server.clear_conflicts(target)
        return ""

    # ------------------------------------------------------------------
    # PC: ipconfig /renew, /release, /all
    # ------------------------------------------------------------------

    def _cmd_ipconfig_dhcp(self, option: str, iface) -> str:
        host = self.simulation.get_host(self.device_id)
        if option == "/all":
            return self._ipconfig_all(host, iface)
        if option == "/release":
            if not host.dhcp_release():
                return ("The operation failed as no adapter is in the state "
                        "permissible for this operation.")
            self.simulation.run()
            self._refresh_l3()
            return self._ipconfig_summary(iface)
        exchange = host.dhcp_obtain()
        self._refresh_l3()
        if exchange.state != "bound":
            return "DHCP request failed. "
        return self._ipconfig_summary(iface)

    @staticmethod
    def _ipconfig_summary(iface) -> str:
        cfg = iface.ip_config
        addr = str(cfg.address) if cfg else "0.0.0.0"
        mask = str(cfg.network.netmask) if cfg else "0.0.0.0"
        return "\n".join([
            "",
            f"   IP Address......................: {addr}",
            f"   Subnet Mask.....................: {mask}",
            f"   Default Gateway.................: {iface.default_gateway or '0.0.0.0'}",
            "",
        ])

    @staticmethod
    def _ipconfig_label(host) -> str:
        """Windows names an address the PC gave itself (169.254.x.x) differently."""
        return ("Autoconfiguration IPv4 Address.." if host.autoconfigured
                else "IPv4 Address....................")

    def _ipconfig_all(self, host, iface) -> str:
        cfg = iface.ip_config
        lease = host.dhcp_lease
        lines = [
            "",
            f"{iface.name} Connection:(default port)",
            "",
            f"   Connection-specific DNS Suffix..: {lease.domain_name if lease else ''}",
            f"   Physical Address................: {_cisco_mac(iface.mac.value).upper()}",
            f"   DHCP Enabled....................: {'Yes' if host.dhcp_enabled else 'No'}",
            f"   {self._ipconfig_label(host)}: {cfg.address if cfg else '0.0.0.0'}",
            f"   Subnet Mask.....................: {cfg.network.netmask if cfg else '0.0.0.0'}",
            f"   Default Gateway.................: {iface.default_gateway or '0.0.0.0'}",
        ]
        if lease is not None:
            expires = None if lease.lease_time is None else lease.obtained + lease.lease_time
            lines += [
                f"   DHCP Server.....................: {lease.server}",
                f"   Lease Obtained..................: {lab_clock(lease.obtained)}",
                f"   Lease Expires...................: {lab_clock(expires)}",
            ]
        if iface.dns_server:
            dns = iface.dns_server
        else:
            dns = ", ".join(str(d) for d in lease.dns_servers) if lease else ""
        if iface.ipv6_dns_server:
            dns = ", ".join(x for x in (dns, iface.ipv6_dns_server.upper()) if x)
        lines.append(f"   DNS Servers.....................: {dns or '0.0.0.0'}")
        lines.append("")
        return "\n".join(lines)


def dhcp_running_config(router) -> list[str]:
    """The DHCP lines of the running-config (router or multilayer switch), in IOS order."""
    server = router.dhcp
    lines: list[str] = []
    if not server.enabled:
        lines.append("no service dhcp")
    if server.relay_trust_all:
        lines.append("ip dhcp relay information trust-all")
    for low, high in server.excluded:
        lines.append(f"ip dhcp excluded-address {low}" + (f" {high}" if high != low else ""))
    if lines:
        lines.append("!")
    for pool in server.pools.values():
        lines.append(f"ip dhcp pool {pool.name}")
        if pool.network is not None:
            lines.append(f" network {pool.network.network_address} {pool.network.netmask}")
        if pool.default_routers:
            lines.append(" default-router " + " ".join(str(a) for a in pool.default_routers))
        if pool.dns_servers:
            lines.append(" dns-server " + " ".join(str(a) for a in pool.dns_servers))
        if pool.domain_name:
            lines.append(f" domain-name {pool.domain_name}")
        if pool.tftp_servers:
            lines.append(" option 150 ip " + " ".join(str(a) for a in pool.tftp_servers))
        if pool.lease_config == "infinite":
            lines.append(" lease infinite")
        elif pool.lease_config is not None:
            lines.append(" lease " + " ".join(str(v) for v in pool.lease_config))
        lines.append("!")
    return lines

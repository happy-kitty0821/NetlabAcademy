"""
Host names on routers and switches, mixed into ``CLISession``.

    ip host <name> <address> [<address> ...]        no ip host <name> [<address>]
    ipv6 host <name> <X:X::X> [<X:X::X> ...]        no ipv6 host <name> [<X:X::X>]
    ip name-server <address> [<address> ...]        no ip name-server [<address> ...]
    no ip domain-name
    show hosts

``ping`` and ``traceroute`` take a name: one given with ``ip host``, else
one the DNS servers know.  Name servers can have IPv4 or IPv6 addresses; a
plain ``ping <name>`` uses the IPv4 address of a name if it has one, ``ping
ipv6 <name>`` its IPv6 address.  A router also uses the DNS servers and domain
name its DHCP leases bring (``ip address dhcp``).
"""

from __future__ import annotations

import re
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Optional, Union

from simulator_core.cli.engine import Cmd, _invalid_at
from simulator_core.cli.helpers import _parse_ipv4
from simulator_core.l3 import dns_client
from simulator_core.l3.dns_server import fmt
from simulator_core.l3.ipv6 import parse_address as _parse_ipv6

#: Most name servers and addresses per host that IOS takes.
MAX_NAME_SERVERS = 6
MAX_HOST_ADDRESSES = 8

UNRECOGNIZED = "% Unrecognized host or address, or protocol not running."

_HOST_NAME = re.compile(r"^[A-Za-z0-9_]([A-Za-z0-9_.-]*[A-Za-z0-9_])?$")


def _is_name(token: str) -> bool:
    return bool(_HOST_NAME.match(token)) and _parse_ipv4(token) is None


def name_global_cmds(negate: bool) -> list[Cmd]:
    """``ip host`` and ``ip name-server`` (and their ``no`` forms), under ``ip``."""
    if negate:
        return [
            Cmd("host", "Remove an entry from the IP hostname table",
                args_hint="<name> [<address>]", handler=lambda s, t: s._cmd_no_ip_host(t)),
            Cmd("name-server", "Remove the address of a name server",
                args_hint="[<address> ...]", handler=lambda s, t: s._cmd_no_ip_name_server(t)),
            Cmd("domain-name", "Remove the default domain name",
                handler=lambda s, t: s._cmd_no_ip_domain_name(t)),
        ]
    return [
        Cmd("host", "Add an entry to the ip hostname table",
            args_hint="<name> <address> [<address> ...]",
            handler=lambda s, t: s._cmd_ip_host(t)),
        Cmd("name-server", "Specify address of name server to use",
            args_hint="<address> [<address> ...]",
            handler=lambda s, t: s._cmd_ip_name_server(t)),
    ]


def ipv6_host_cmd(negate: bool) -> Cmd:
    """``[no] ipv6 host``, under ``ipv6``."""
    if negate:
        return Cmd("host", "Remove a static host entry", args_hint="<name> [<X:X:X:X::X>]",
                   handler=lambda s, t: s._cmd_no_ip_host(t, v6=True))
    return Cmd("host", "Configure static hostnames",
               args_hint="<name> <X:X:X:X::X> [<X:X:X:X::X> ...]",
               handler=lambda s, t: s._cmd_ip_host(t, v6=True))


def show_hosts_cmd() -> Cmd:
    return Cmd("hosts", "IP domain-name, lookup style, nameservers, and host table",
               handler=lambda s, t: s._cmd_show_hosts(t))


class NameCommands:
    """Host names and name servers (mixed into ``CLISession``)."""

    # -- configuration -------------------------------------------------------

    def _addresses(self, tokens: list[str], start: int, versions: tuple[int, ...] = (4,)):
        """The addresses from *tokens[start:]*, or IOS's error message."""
        found = []
        for i in range(start, len(tokens)):
            address = _parse_ipv4(tokens[i]) if 4 in versions else None
            if address is None and 6 in versions:
                address = _parse_ipv6(tokens[i])
                if address is not None and (address.is_multicast or address.is_unspecified):
                    address = None
            if address is None:
                return _invalid_at(" ".join(tokens[:i + 1]), tokens[i])
            if fmt(address) not in found:
                found.append(fmt(address))
        return found

    @staticmethod
    def _host_key(config, name: str, v6: bool = False) -> Optional[str]:
        """*name* as it is written in the host table (names ignore case)."""
        table = config.ipv6_hosts if v6 else config.ip_hosts
        return next((n for n in table if n.lower() == name.lower()), None)

    def _cmd_ip_host(self, tokens: list[str], v6: bool = False) -> str:
        if len(tokens) < 4:
            if len(tokens) == 3 and not _is_name(tokens[2]):
                return _invalid_at(" ".join(tokens), tokens[2])
            return "% Incomplete command."
        if not _is_name(tokens[2]):
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        addresses = self._addresses(tokens, 3, (6,) if v6 else (4,))
        if isinstance(addresses, str):
            return addresses
        if len(addresses) > MAX_HOST_ADDRESSES:
            return f"% A host can have at most {MAX_HOST_ADDRESSES} addresses"
        config = self._get_config()
        table = config.ipv6_hosts if v6 else config.ip_hosts
        table.pop(self._host_key(config, tokens[2], v6), None)
        table[tokens[2]] = addresses
        return ""

    def _cmd_no_ip_host(self, tokens: list[str], v6: bool = False) -> str:
        # tokens: ['no', 'ip', 'host', '<name>', ['<address>' ...]]
        if len(tokens) < 4:
            return "% Incomplete command."
        addresses = self._addresses(tokens, 4, (6,) if v6 else (4,))
        if isinstance(addresses, str):
            return addresses
        config = self._get_config()
        table = config.ipv6_hosts if v6 else config.ip_hosts
        key = self._host_key(config, tokens[3], v6)
        if key is None:
            return ""
        left = [a for a in table[key] if a not in addresses] if addresses else []
        if left:
            table[key] = left
        else:
            del table[key]
        return ""

    def _cmd_ip_name_server(self, tokens: list[str]) -> str:
        if len(tokens) < 3:
            return "% Incomplete command."
        addresses = self._addresses(tokens, 2, (4, 6))
        if isinstance(addresses, str):
            return addresses
        config = self._get_config()
        servers = config.name_servers + [a for a in addresses if a not in config.name_servers]
        if len(servers) > MAX_NAME_SERVERS:
            return f"% At most {MAX_NAME_SERVERS} name servers can be configured"
        config.name_servers = servers
        return ""

    def _cmd_no_ip_name_server(self, tokens: list[str]) -> str:
        addresses = self._addresses(tokens, 3, (4, 6))
        if isinstance(addresses, str):
            return addresses
        config = self._get_config()
        config.name_servers = ([a for a in config.name_servers if a not in addresses]
                               if addresses else [])
        return ""

    def _cmd_no_ip_domain_name(self, tokens: list[str]) -> str:
        self._get_config().ip_domain_name = ""
        return ""

    # -- lookups -------------------------------------------------------------

    def _dhcp_leases(self) -> list:
        router = self._get_router()
        return [lease for _name, lease in router.dhcp_clients.leases()] if router else []

    def _name_servers(self) -> list[Union[IPv4Address, IPv6Address]]:
        servers = [ip_address(a) for a in self._get_config().name_servers]
        for lease in self._dhcp_leases():
            servers += [a for a in lease.dns_servers if a not in servers]
        return servers

    def _default_domain(self) -> str:
        return (self._get_config().ip_domain_name
                or next((x.domain_name for x in self._dhcp_leases() if x.domain_name), ""))

    def _ios_resolve(self, name: str, types: tuple[str, ...] = ("A",)
                     ) -> tuple[str, Optional[Union[IPv4Address, IPv6Address]]]:
        """
        The address of host *name* for an IOS command (the first of *types*
        it has: "A", "AAAA"), and the line IOS prints while it asks a DNS
        server ("" for a name in the host table).
        """
        config = self._get_config()
        for qtype in types:
            key = self._host_key(config, name, qtype == "AAAA")
            if key is not None:
                table = config.ipv6_hosts if qtype == "AAAA" else config.ip_hosts
                return "", ip_address(table[key][0])
        servers = self._name_servers()
        proto = self._get_router() or self._get_switch()
        if config.no_ip_domain_lookup or not servers or proto is None or not _is_name(name):
            return "", None
        # A name without a dot is looked up in the default domain first.
        names = [name]
        domain = self._default_domain()
        if domain and "." not in name:
            names.insert(0, f"{name}.{domain}")
        asked = f'Translating "{name}"...domain server'
        for server in servers:
            asked += f" ({fmt(server)})"
            for full in names:
                for qtype in types:
                    answer = dns_client.query(self.simulation, proto, server, full, qtype)
                    if answer is None or answer.rcode != "NOERROR":
                        break
                    address = dns_client.address_in(answer)
                    if address is not None:
                        return f"{asked} [OK]\n", address
                if answer is None:
                    break               # no answer: try the next server
            else:
                break                   # the server answered: no such name
        return f"{asked}\n", None

    # -- show hosts ----------------------------------------------------------

    def _cmd_show_hosts(self, tokens: list[str]) -> str:
        config = self._get_config()
        domain = self._default_domain()
        servers = ", ".join(fmt(a) for a in self._name_servers()) or "255.255.255.255"
        style = "static mappings" if config.no_ip_domain_lookup else "domain service"
        lines = [
            f"Default domain is {domain or 'not set'}",
            f"Name/address lookup uses {style}",
            f"Name servers are {servers}",
            "",
            "Codes: UN - unknown, EX - expired, OK - OK, ?? - revalidate",
            "       temp - temporary, perm - permanent",
            "       NA - Not Applicable None - Not defined",
            "",
            "Host                      Port  Flags      Age Type   Address(es)",
        ]

        def row(name: str, flags: str, age: int, addresses: list[str], kind: str = "IP") -> None:
            head = f"{name:<25} None  {flags:<11} {age:<3} {kind:<5} "
            lines.append(head + addresses[0])
            lines.extend(" " * len(head) + a for a in addresses[1:])

        for name, addresses in config.ip_hosts.items():
            row(name, "(perm, OK)", 0, addresses)
        for name, addresses in config.ipv6_hosts.items():
            row(name, "(perm, OK)", 0, addresses, "IPv6")
        proto = self._get_router() or self._get_switch()
        state = dns_client.resolver(proto) if proto is not None else dns_client.IOSResolver()
        for learned, v6 in ((state.learned, False), (state.learned6, True)):
            for name, (address, when) in learned.items():
                if self._host_key(config, name, v6) is None:
                    row(name, "(temp, OK)", int((self.simulation.lab_time - when) // 3600),
                        [fmt(address)], "IPv6" if v6 else "IP")
        return "\n".join(lines)

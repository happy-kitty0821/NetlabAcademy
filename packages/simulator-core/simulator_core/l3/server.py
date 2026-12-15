"""
simulator_core.l3.server
~~~~~~~~~~~~~~~~~~~~~~~~
The services of the Server appliance: a DHCP server, a DNS server, a
syslog server, TACACS+ / RADIUS (l3/aaa_server.py), TFTP / FTP
(l3/file_server.py) and an SNMP manager (l3/snmp_manager.py).  They are configured from the web app's Services panel
(not from a CLI, as on a real Windows or Linux server) and run on the
server's single interface.

- DHCP answers clients on the server's own subnet (broadcast) and
  requests relayed by a router's ``ip helper-address`` (unicast, with
  giaddr picking the pool).  It reuses the IOS DHCP engine in l3/dhcp.py;
  each pool's optional start address and maximum number of users become
  excluded ranges, and its optional TFTP server is option 150, where IP
  phones find their call server (CUCM).
- DNS answers A-record queries from its records; an unknown name gets
  NXDOMAIN.
- Syslog stores what routers and switches send to it with ``logging host``.

The packet handling lives in devices/host.py; this module holds the
configuration and the state.

No host I/O, no socket imports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from typing import Any, Optional

from simulator_core.l3.dhcp import DHCPPool, DHCPServer

#: How many syslog messages the server keeps (oldest dropped first).
MAX_SYSLOG_ENTRIES = 500

_NAME_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")
_POOL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")


@dataclass
class DHCPPoolRange:
    """Which part of a pool's network the server hands out."""
    start: Optional[IPv4Address] = None
    max_users: Optional[int] = None


@dataclass
class SyslogRecord:
    """One message the syslog server received."""
    seq: int
    received: float            # lab time
    source: IPv4Address
    hostname: str
    severity: int
    text: str


class ServerServices:
    """DHCP, DNS and syslog on one Server appliance."""

    def __init__(self) -> None:
        self.dhcp = DHCPServer()
        self.dhcp.enabled = False
        self.dhcp_ranges: dict[str, DHCPPoolRange] = {}
        self.dns_enabled: bool = False
        #: A records: lower-case name -> address.
        self.dns_records: dict[str, IPv4Address] = {}
        self.dns_queries: int = 0
        self.syslog_enabled: bool = False
        self.syslog: list[SyslogRecord] = []
        self._syslog_seq: int = 0
        # TACACS+ and RADIUS (l3/aaa_server.py)
        from simulator_core.l3.aaa_server import AAAService
        self.aaa = AAAService()
        # TFTP and FTP (l3/file_server.py)
        from simulator_core.l3.file_server import FileService
        self.files = FileService()
        # SNMP polls and the trap receiver (l3/snmp_manager.py)
        from simulator_core.l3.snmp_manager import SnmpManager
        self.snmp = SnmpManager()

    # ------------------------------------------------------------------
    # DNS / syslog
    # ------------------------------------------------------------------

    def resolve(self, name: str) -> Optional[IPv4Address]:
        return self.dns_records.get(name.strip().rstrip(".").lower())

    def store_syslog(self, source: IPv4Address, hostname: str, severity: int,
                     text: str, now: float) -> None:
        self._syslog_seq += 1
        self.syslog.append(SyslogRecord(seq=self._syslog_seq, received=now, source=source,
                                        hostname=hostname, severity=severity, text=text))
        if len(self.syslog) > MAX_SYSLOG_ENTRIES:
            del self.syslog[: len(self.syslog) - MAX_SYSLOG_ENTRIES]

    def clear_syslog(self) -> None:
        self.syslog.clear()

    # ------------------------------------------------------------------
    # Configuration from the Services panel
    # ------------------------------------------------------------------

    def configure(self, data: dict[str, Any]) -> None:
        """
        Replace the configuration with *data* (the Services panel's form,
        see ``to_dict``).  Raises ValueError, naming the field, when a value
        is invalid; nothing changes then.
        """
        dhcp = data.get("dhcp") or {}
        dns = data.get("dns") or {}
        syslog = data.get("syslog") or {}
        pools, ranges = _parse_pools(dhcp.get("pools") or [])
        records = _parse_records(dns.get("records") or [])
        import copy
        # Validate before anything changes (the AAA settings included).
        if "files" in data:
            copy.deepcopy(self.files).configure(data.get("files") or {})
        if "snmp" in data:
            copy.deepcopy(self.snmp).configure(data.get("snmp") or {})
        if "aaa" in data:
            self.aaa.configure(data.get("aaa") or {})     # validates first; raises before changes
        if "files" in data:
            self.files.configure(data.get("files") or {})
        if "snmp" in data:
            self.snmp.configure(data.get("snmp") or {})

        self.dhcp.enabled = bool(dhcp.get("enabled"))
        for name in [n for n in self.dhcp.pools if n not in pools]:
            self.dhcp.remove_pool(name)
        for name, pool in pools.items():
            old = self.dhcp.pools.get(name)
            if old is not None and old.network != pool.network:
                self.dhcp.remove_pool(name)   # moved: its leases are gone
            self.dhcp.pools[name] = pool
        self.dhcp_ranges = ranges
        self.dhcp.excluded = _exclusions(pools, ranges)
        self.dns_enabled = bool(dns.get("enabled"))
        self.dns_records = records
        self.syslog_enabled = bool(syslog.get("enabled"))

    def to_dict(self, now: float) -> dict[str, Any]:
        """Configuration and state for the Services panel."""
        self.dhcp.expire(now)
        pools = []
        for name in sorted(self.dhcp.pools):
            pool = self.dhcp.pools[name]
            rng = self.dhcp_ranges.get(name, DHCPPoolRange())
            pools.append({
                "name": name,
                "network": str(pool.network.network_address) if pool.network else "",
                "mask": str(pool.network.netmask) if pool.network else "",
                "default_router": str(pool.default_routers[0]) if pool.default_routers else "",
                "dns_server": str(pool.dns_servers[0]) if pool.dns_servers else "",
                "domain_name": pool.domain_name,
                "tftp_server": str(pool.tftp_servers[0]) if pool.tftp_servers else "",
                "start": str(rng.start) if rng.start else "",
                "max_users": rng.max_users,
                "leased": self.dhcp.leased_in(pool),
            })
        return {
            "dhcp": {
                "enabled": self.dhcp.enabled,
                "pools": pools,
                "bindings": [
                    {"ip": str(b.ip), "mac": b.mac, "pool": b.pool,
                     "expires_in": None if b.expires is None else max(0, int(b.expires - now))}
                    for b in sorted(self.dhcp.bindings.values(), key=lambda b: b.ip)
                ],
            },
            "dns": {
                "enabled": self.dns_enabled,
                "records": [{"name": n, "address": str(a)}
                            for n, a in sorted(self.dns_records.items())],
                "queries": self.dns_queries,
            },
            "aaa": self.aaa.to_dict(),
            "files": self.files.to_dict(),
            "snmp": self.snmp.to_dict(),
            "syslog": {
                "enabled": self.syslog_enabled,
                "entries": [
                    {"seq": r.seq, "received": r.received, "source": str(r.source),
                     "hostname": r.hostname, "severity": r.severity, "text": r.text}
                    for r in self.syslog
                ],
            },
        }


# ---------------------------------------------------------------------------
# Parsing the panel's form
# ---------------------------------------------------------------------------

def _ip(value: Any, field_name: str, required: bool = False) -> Optional[IPv4Address]:
    text = str(value or "").strip()
    if not text:
        if required:
            raise ValueError(f"{field_name} is required.")
        return None
    try:
        return IPv4Address(text)
    except ValueError:
        raise ValueError(f"{field_name}: {text!r} is not an IPv4 address.") from None


def _parse_pools(items: list[dict[str, Any]]) -> tuple[dict[str, DHCPPool], dict[str, DHCPPoolRange]]:
    pools: dict[str, DHCPPool] = {}
    ranges: dict[str, DHCPPoolRange] = {}
    for item in items:
        name = str(item.get("name") or "").strip()
        if not _POOL_RE.match(name):
            raise ValueError("Pool name: use 1-32 letters, digits, '.', '_' or '-'.")
        if name in pools:
            raise ValueError(f"Pool {name}: the name is used twice.")
        label = f"Pool {name}"
        network = _ip(item.get("network"), f"{label} network", required=True)
        mask = _ip(item.get("mask"), f"{label} subnet mask", required=True)
        # Any address in the subnet will do (172.16.10.1 255.255.248.0 is
        # the pool for 172.16.8.0/21); only the mask has to be a real one.
        try:
            net = IPv4Network(f"{network}/{mask}", strict=False)
        except ValueError:
            raise ValueError(f"{label}: {mask} is not a valid subnet mask.") from None
        if net.prefixlen > 30:
            raise ValueError(f"{label}: the network is too small for clients.")
        for other in pools.values():
            if other.network.overlaps(net):
                raise ValueError(f"{label} ({net}) overlaps pool {other.name} "
                                 f"({other.network}).")
        router = _ip(item.get("default_router"), f"{label} default gateway")
        if router is not None and router not in net:
            raise ValueError(f"{label}: default gateway {router} is not in {net}.")
        dns = _ip(item.get("dns_server"), f"{label} DNS server")
        # Option 150: where IP phones find their call server (CUCM).
        tftp = _ip(item.get("tftp_server"), f"{label} TFTP server")
        domain = str(item.get("domain_name") or "").strip().lower()
        if domain and not _NAME_RE.match(domain):
            raise ValueError(f"{label}: {domain!r} is not a valid domain name.")
        start = _ip(item.get("start"), f"{label} start address")
        if start is not None and (start not in net or start in (net.network_address,
                                                                 net.broadcast_address)):
            raise ValueError(f"{label}: start address {start} is not a host address in {net}.")
        max_users = item.get("max_users")
        if max_users in ("", None):
            max_users = None
        else:
            try:
                max_users = int(max_users)
            except (TypeError, ValueError):
                raise ValueError(f"{label}: maximum users must be a number.") from None
            if max_users < 1:
                raise ValueError(f"{label}: maximum users must be at least 1.")
        pools[name] = DHCPPool(
            name=name, network=net,
            default_routers=[router] if router else [],
            dns_servers=[dns] if dns else [],
            domain_name=domain,
            tftp_servers=[tftp] if tftp else [],
        )
        ranges[name] = DHCPPoolRange(start=start, max_users=max_users)
    return pools, ranges


def _parse_records(items: list[dict[str, Any]]) -> dict[str, IPv4Address]:
    records: dict[str, IPv4Address] = {}
    for item in items:
        name = str(item.get("name") or "").strip().rstrip(".").lower()
        if not _NAME_RE.match(name):
            raise ValueError(f"DNS record {name or '(empty)'!r}: not a valid host name "
                             "(letters, digits and '-', separated by dots).")
        if name in records:
            raise ValueError(f"DNS record {name}: the name is used twice.")
        records[name] = _ip(item.get("address"), f"DNS record {name} address", required=True)
    return records


def _exclusions(pools: dict[str, DHCPPool],
                ranges: dict[str, DHCPPoolRange]) -> list[tuple[IPv4Address, IPv4Address]]:
    """Each pool hands out from its start address, at most max_users addresses."""
    excluded = []
    for name, pool in pools.items():
        rng = ranges.get(name, DHCPPoolRange())
        hosts_first = pool.network.network_address + 1
        hosts_last = pool.network.broadcast_address - 1
        first = rng.start or hosts_first
        if first > hosts_first:
            excluded.append((hosts_first, first - 1))
        if rng.max_users is not None:
            last = int(first) + rng.max_users - 1
            if last < int(hosts_last):
                excluded.append((IPv4Address(last + 1), hosts_last))
    return excluded

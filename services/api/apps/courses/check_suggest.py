"""
apps.courses.check_suggest
~~~~~~~~~~~~~~~~~~~~~~~~~~
Suggest automatic checks from a solution lab.

The instructor finishes a copy of the starting lab (the solution) and saves
it.  ``suggest(starter, solution)`` starts both, the way the checks see a
student's lab, and compares them device by device; what the solution adds
becomes a list of checks for the instructor to pick from:

  addresses      a PC's address and gateway, or that it uses DHCP
  VLANs          new VLANs, their names and access ports
  interfaces     trunks, shut-down ports, interface addresses
  routing        static routes
  spanning tree  a switch made the root of a VLAN
  configuration  other new configuration (hostname, DHCP pools, lines...)
                 with password values left out
  connectivity   pings between PCs that work in the solution but not in
                 the starting lab
  access lists   for each list the solution applies to a port: packets
                 built from its entries that it permits or denies, where
                 the starting lab answers differently
  NAT            for a router the solution sets up NAT on: which inside
                 hosts are translated (and to what) on their way to an
                 outside address
  redundancy     each HSRP, VRRP or GLBP group the solution runs: the
                 role the device settles in (active, standby, master...)

Devices are matched by their id (a copy of a lab keeps them), then by
hostname.  Suggestions are cleaned like any check, and those the
assignment already has are left out.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from rest_framework import serializers

from apps.labs.services import simulation_adapter as adapter

from . import checks as lab_checks

MAX_SUGGESTIONS = lab_checks.MAX_CHECKS
MAX_PINGS = 10
_DEFAULT_VLANS = {1, 1002, 1003, 1004, 1005}
# A password word, or an snmp-server host line (its last word is the
# community or v3 user, so the pattern stops after the address).
_SECRET = re.compile(r"\b(password|secret|key-string|key|community)\b|^\s*snmp-server\s+host\b", re.IGNORECASE)
_SNMP_HOST = re.compile(r"^snmp-server\s+host\s+\S+", re.IGNORECASE)
# Top-level lines that are not the student's work, or that other
# suggestions already cover.
_SKIP_TOP = re.compile(
    r"^(building configuration|current configuration|version |service timestamps|"
    r"logging buffered|end$|interface |vlan \d|ip route |ipv6 route |spanning-tree (vlan|mode pvst|extend)|"
    r"hostname |line (con|vty|aux)|no ip address|boot-start|boot-end|"
    r"access-list |ip access-list |ip nat |!)", re.IGNORECASE)


class _Lab:
    """A started lab and what the suggestions read from it."""

    def __init__(self, canvas: dict | None):
        self.session = None
        self.devices: dict[str, Any] = {}
        self.hostnames = {d["id"]: d["hostname"] for d in lab_checks.canvas_devices(canvas)}
        if canvas and (canvas.get("nodes") or []):
            self.session = lab_checks.boot_for_checks(canvas)
            self.devices = self.session.simulation.topology.devices
        self._cache: dict[tuple[str, str], str] = {}

    def run(self, device_id: str, command: str) -> str:
        key = (device_id, command)
        if key not in self._cache:
            self._cache[key] = (adapter.run_device_command(self.session, device_id, command)
                                if self.session and device_id in self.devices else "")
        return self._cache[key]

    def iface_facts(self, device_id: str) -> dict[str, dict[str, Any]]:
        device = self.devices.get(device_id)
        if device is None:
            return {}
        facts = {}
        for name, iface in device.interfaces.items():
            facts[lab_checks.iface_key(name)] = {
                "name": lab_checks.iface_name(name),
                "status": lab_checks._iface_status(iface),
                "mode": lab_checks._iface_mode(device, iface),
                "vlan": iface.vlan,
                "ip": str(iface.ip_config) if iface.ip_config else "",
                "gateway": iface.default_gateway or "",
                "ipv6": _ipv6_configured(iface),
                "ipv6_gateway": iface.ipv6_gateway or "",
                "ipv6_auto": bool(iface.ipv6_autoconfig),
                "ipv6_slaac": [a for a, _ in iface.ipv6_slaac],
            }
        return facts

    def vlans(self, device_id: str) -> dict[int, str]:
        device = self.devices.get(device_id)
        if device is None or device.model.value != "switch":
            return {}
        return self.session.simulation.get_switch(device_id).vlans

    def is_root(self, device_id: str, vid: int) -> bool:
        return "This bridge is the root" in self.run(device_id, f"show spanning-tree vlan {vid}")

    def static_routes(self, device_id: str) -> set[tuple[str, str]]:
        return {(r["prefix"], r["next_hop"]) for r in lab_checks._routes(self.run(device_id, "show ip route"))
                if r["source"] == "static"}

    def static_routes6(self, device_id: str) -> set[tuple[str, str]]:
        """Installed IPv6 static routes: (prefix, next hop or "")."""
        from simulator_core.l3 import ipv6 as V6
        sim = self.session.simulation if self.session is not None else None
        owner = (sim._routers.get(device_id) or sim._switches.get(device_id)) if sim else None
        stack = getattr(owner, "ipv6", None)
        if stack is None:
            return set()
        return {(f"{V6.fmt(r.network.network_address)}/{r.network.prefixlen}",
                 V6.fmt(r.next_hop) if r.next_hop is not None else "")
                for r in stack.routes.routes if r.code == "S"}

    def ra_guarded(self, device_id: str) -> set[str]:
        """The switch ports where RA guard drops router advertisements."""
        from simulator_core.l2 import raguard as RG
        sim = self.session.simulation if self.session is not None else None
        st = RG.peek(sim._switches.get(device_id)) if sim is not None else None
        return {lab_checks.iface_name(p) for p in st.attached if st.blocks(p)} if st is not None else set()

    def fhrp_roles(self, device_id: str) -> dict[tuple, tuple[str, str]]:
        """(port, protocol, group, ipv6) → (role, virtual address) for groups that have settled."""
        from simulator_core.l3 import fhrp as F
        from simulator_core.l3 import ipv6 as V6
        sim = self.session.simulation if self.session is not None else None
        owner = (sim._routers.get(device_id) or sim._switches.get(device_id)) if sim else None
        st = F.peek(owner) if owner is not None else None
        out = {}
        for g in (st.groups.values() if st is not None else ()):
            role = {"Active": "active", "Standby": "standby", "Master": "master", "Backup": "backup",
                    "Listen": "listen"}.get(g.state)
            if g.proto == F.GLBP and role == "listen" and any(
                    f.state == F.ACTIVE for f in g.forwarders.values()):
                role = "avf"
            if role is None or (role == "listen" and g.proto != F.GLBP):
                continue
            vip = g.virtual_ip
            text = "" if vip is None else V6.fmt(vip) if g.family == 6 else str(vip)
            out[(lab_checks.iface_name(g.iface), g.proto, g.number, g.family == 6)] = (role, text)
        return out

    def ospf_routes6(self, device_id: str) -> list[dict[str, str]]:
        """Installed OSPFv3 routes, as checks._routes gives IPv4 ones: prefix and source."""
        from simulator_core.l3 import ipv6 as V6
        sim = self.session.simulation if self.session is not None else None
        owner = (sim._routers.get(device_id) or sim._switches.get(device_id)) if sim else None
        stack = getattr(owner, "ipv6", None)
        if stack is None:
            return []
        sources = {"O": "ospf_intra", "OI": "ospf_inter", "OE1": "ospf_external", "OE2": "ospf_external",
                   "ON1": "ospf_nssa", "ON2": "ospf_nssa"}
        seen, out = set(), []
        for r in stack.routes.routes:
            prefix = f"{V6.fmt(r.network.network_address)}/{r.network.prefixlen}"
            if r.code in sources and prefix not in seen:
                seen.add(prefix)
                out.append({"prefix": prefix, "source": sources[r.code]})
        return out

    def sections(self, device_id: str) -> list[tuple[str, list[str]]]:
        return lab_checks.config_sections(self.run(device_id, "show running-config"))

    def host(self, device_id: str):
        return self.session.simulation.get_host(device_id)


def _ipv6_configured(iface) -> list[tuple[str, bool]]:
    """An interface's configured IPv6 addresses: (address/len or prefix/64, eui-64)."""
    from simulator_core.l3 import ipv6 as V6
    from ipaddress import IPv6Address
    return [(f"{V6.fmt(IPv6Address(t))}/{p}", eui) for t, p, eui in iface.ipv6_addresses]


def _ipv6_suggestions(s_id: str, model: str, after: dict, before: dict) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    for key, f in after.items():
        old = set(before.get(key, {}).get("ipv6") or [])
        for address, eui in f.get("ipv6") or []:
            if (address, eui) in old:
                continue
            if model == "host" and not eui:
                check = {"kind": "address", "device": s_id, "address": address,
                         "gateway": f.get("ipv6_gateway") or ""}
            else:
                check = {"kind": "ipv6_address", "device": s_id, "address": address, "eui64": eui}
                if model != "host":
                    check["interface"] = f["name"]
            out.append(("IPv6", check))
        # A PC on SLAAC: an EUI-64 address in each prefix it built one from.
        if model == "host" and f.get("ipv6_auto") and not before.get(key, {}).get("ipv6_auto"):
            for address in f.get("ipv6_slaac") or []:
                prefix = ipaddress.IPv6Network(f"{address}/64", strict=False)
                from simulator_core.l3 import ipv6 as V6
                out.append(("IPv6", {"kind": "ipv6_address", "device": s_id, "eui64": True,
                                     "address": f"{V6.fmt(prefix.network_address)}/64"}))
    return out


def _match_devices(starter: _Lab, solution: _Lab, starter_models: dict[str, str]) -> dict[str, str]:
    """Starter device id → solution device id (same id, else same hostname)."""
    by_name = {name.lower(): dev_id for dev_id, name in solution.hostnames.items()}
    mapping = {}
    for dev_id, name in starter.hostnames.items():
        if dev_id in solution.devices:
            mapping[dev_id] = dev_id
        elif name.lower() in by_name and by_name[name.lower()] in solution.devices:
            mapping[dev_id] = by_name[name.lower()]
    return {k: v for k, v in mapping.items()
            if solution.devices[v].model.value == starter_models.get(k)}


def _secret_pattern(line: str) -> str:
    """"enable secret 5 $1$..." → "^enable secret\\b" (the value is the student's own)."""
    if _SNMP_HOST.match(line):
        return "^" + r"\s+".join(re.escape(w) for w in line.split()[:3]) + r"\b"
    words = line.split()
    for i, word in enumerate(words):
        if _SECRET.fullmatch(word):
            return "^" + r"\s+".join(re.escape(w) for w in words[: i + 1]) + r"\b"
    return "^" + re.escape(line)


def _config_check(device: str, lines: list[str], section: str = "") -> dict[str, Any] | None:
    """A config check for *lines* (patterns when a password is among them)."""
    lines = lines[: lab_checks.MAX_LINES]
    if not lines:
        return None
    check: dict[str, Any] = {"kind": "config", "device": device}
    if any(_SECRET.search(l) for l in lines):
        check["match"] = "regex"
        check["line"] = "\n".join(_secret_pattern(l) if _SECRET.search(l) else "^" + re.escape(l) + "$"
                                  for l in lines)
    else:
        check["line"] = "\n".join(lines)
    if section:
        check["section"] = section
    return check


def _device_suggestions(starter: _Lab, solution: _Lab, s_id: str, t_id: str, model: str):
    """(category, raw check) pairs for one device."""
    out: list[tuple[str, dict]] = []
    if model == "host":
        host = solution.host(t_id)
        facts = next(iter(solution.iface_facts(t_id).values()), None)
        before = next(iter(starter.iface_facts(s_id).values()), None) or {}
        if facts is None:
            return out
        if getattr(host, "dhcp_enabled", False) and getattr(host, "dhcp_lease", None) and facts["ip"]:
            if getattr(starter.host(s_id), "dhcp_lease", None) is None:
                network = str(ipaddress.IPv4Interface(facts["ip"]).network)
                out.append(("Addressing", {"kind": "dhcp", "device": s_id, "subnet": network,
                                           "gateway": facts["gateway"]}))
        elif (facts["ip"] and not getattr(host, "autoconfigured", False)
              and (facts["ip"], facts["gateway"]) != (before.get("ip"), before.get("gateway"))):
            out.append(("Addressing", {"kind": "address", "device": s_id, "address": facts["ip"],
                                       "gateway": facts["gateway"]}))
        # Backups the solution's server holds (copy ... tftp: / ftp:).
        t_files = getattr(getattr(host, "services", None), "files", None)
        try:
            s_files = getattr(getattr(starter.host(s_id), "services", None), "files", None)
        except (AttributeError, KeyError):
            s_files = None
        if t_files is not None:
            had = set(s_files.files) if s_files is not None else set()
            for f in t_files.user_files()[:5]:
                if f.name not in had:
                    out.append(("Management", {"kind": "file", "device": s_id, "name": f.name}))
        first = next(iter(solution.iface_facts(t_id)), None)
        out += _ipv6_suggestions(s_id, model, {first: facts} if first else {},
                                 {first: before} if first else {})
        return out

    # Routers and switches.
    t_hostname = solution.devices[t_id].hostname
    s_hostname = starter.devices[s_id].hostname if s_id in starter.devices else starter.hostnames.get(s_id, "")
    if t_hostname and t_hostname != s_hostname:
        out.append(("Configuration", {"kind": "config", "device": s_id, "line": f"hostname {t_hostname}"}))

    after, before = solution.iface_facts(t_id), starter.iface_facts(s_id)
    out += _ipv6_suggestions(s_id, model, after, before)
    for key, f in after.items():
        b = before.get(key, {})
        if f["ip"] and f["ip"] != b.get("ip"):
            check = {"kind": "interface", "device": s_id, "interface": f["name"], "ip": f["ip"]}
            if f["status"] == "up":
                check["status"] = "up"
            out.append(("Interfaces", check))
        elif f["mode"] == "trunk" and b.get("mode") != "trunk":
            out.append(("Interfaces", {"kind": "interface", "device": s_id, "interface": f["name"],
                                       "mode": "trunk"}))
        elif f["status"] == "admin-down" and b.get("status") not in (None, "admin-down"):
            out.append(("Interfaces", {"kind": "interface", "device": s_id, "interface": f["name"],
                                       "status": "admin-down"}))
        elif f["mode"] == "routed" and model == "switch" and b.get("mode") != "routed" and not f["ip"]:
            out.append(("Interfaces", {"kind": "interface", "device": s_id, "interface": f["name"],
                                       "mode": "routed"}))

    if model == "switch":
        t_vlans, s_vlans = solution.vlans(t_id), starter.vlans(s_id)
        for vid, name in sorted(t_vlans.items()):
            if vid in _DEFAULT_VLANS:
                continue
            ports = sorted((f["name"] for f in after.values()
                            if f["mode"] == "access" and f["vlan"] == vid),
                           key=lambda n: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", n)])
            old_ports = {f["name"] for f in before.values() if f["mode"] == "access" and f["vlan"] == vid}
            named = name and name != f"VLAN{vid:04d}"
            if vid not in s_vlans or (named and s_vlans.get(vid) != name) or set(ports) - old_ports:
                check = {"kind": "vlan", "device": s_id, "vlan": vid, "ports": ", ".join(ports[:48])}
                if named:
                    check["name"] = name
                out.append(("VLANs", check))
            if solution.is_root(t_id, vid) and not (s_id in starter.devices and starter.is_root(s_id, vid)):
                if any(lab_checks._norm(h).startswith(("spanning-tree vlan", "spanning-tree mst"))
                       for h, _ in solution.sections(t_id)):
                    out.append(("Spanning tree", {"kind": "stp_root", "device": s_id, "vlan": vid}))
        guarded = solution.ra_guarded(t_id) - starter.ra_guarded(s_id)
        for port in sorted(guarded, key=lambda n: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", n)]):
            out.append(("Security", {"kind": "ra_guard", "device": s_id, "interface": port}))

    before_roles = starter.fhrp_roles(s_id) if s_id in starter.devices else {}
    for (port, proto, number, v6), (role, vip) in sorted(solution.fhrp_roles(t_id).items()):
        if before_roles.get((port, proto, number, v6)) == (role, vip):
            continue
        check = {"kind": "fhrp", "device": s_id, "interface": port, "protocol": proto,
                 "fhrp_group": number, "expect": role, "virtual_ip": vip}
        if v6:
            check["ipv6"] = True
        out.append(("Redundancy", check))

    # NTP clients: the solution follows a server the starting lab doesn't.
    t_dev, s_dev = solution.devices.get(t_id), starter.devices.get(s_id)
    t_servers = list(getattr(t_dev.config, "ntp_servers", []) if t_dev is not None else [])
    s_servers = list(getattr(s_dev.config, "ntp_servers", []) if s_dev is not None else [])
    if t_servers and t_servers != s_servers:
        server = next((a for a, prefer in t_servers if prefer), t_servers[0][0])
        out.append(("Management", {"kind": "ntp", "device": s_id, "server": server}))

    for prefix, next_hop in sorted(solution.static_routes(t_id) - starter.static_routes(s_id)):
        out.append(("Routing", {"kind": "route", "device": s_id, "prefix": prefix, "source": "static",
                                "next_hop": next_hop}))
    for prefix, next_hop in sorted(solution.static_routes6(t_id) - starter.static_routes6(s_id)):
        out.append(("Routing", {"kind": "route", "device": s_id, "prefix": prefix, "source": "static",
                                "next_hop": next_hop}))

    old = {lab_checks._norm(h): {lab_checks._norm(l) for l in lines} for h, lines in starter.sections(s_id)}
    for header, lines in solution.sections(t_id):
        if _SKIP_TOP.match(header):
            continue
        key = lab_checks._norm(header)
        if key not in old:
            if lines:
                check = _config_check(s_id, lines, section=header)
            elif _SECRET.search(header):
                check = _config_check(s_id, [header])
            else:
                check = {"kind": "config", "device": s_id, "line": header}
            if check:
                out.append(("Configuration", check))
        else:
            new_lines = [l for l in lines if lab_checks._norm(l) not in old[key]]
            check = _config_check(s_id, new_lines, section=header)
            if check:
                out.append(("Configuration", check))
    # Lines under "line vty" / "line con": passwords and login.
    for header, lines in solution.sections(t_id):
        if not re.match(r"(?i)^line (con|vty|aux)", header):
            continue
        new_lines = [l for l in lines if lab_checks._norm(l) not in old.get(lab_checks._norm(header), set())]
        check = _config_check(s_id, new_lines, section=header)
        if check:
            out.append(("Configuration", check))
    return out


def _ping_suggestions(starter: _Lab, solution: _Lab, mapping: dict[str, str], models: dict[str, str]):
    hosts = [(s, t) for s, t in mapping.items() if models.get(s) == "host"]
    sources, targets = [], []
    for s, t in hosts:
        facts = next(iter(solution.iface_facts(t).values()), None)
        if not (facts and facts["ip"]):
            continue
        sources.append((s, t))
        # A leased address can differ in a student's lab: ping only fixed ones.
        if not getattr(solution.host(t), "dhcp_enabled", False):
            targets.append((s, str(ipaddress.IPv4Interface(facts["ip"]).ip)))
    out = []
    for s_from, t_from in sources:
        for s_to, ip in targets:
            if s_to == s_from or len(out) >= MAX_PINGS:
                continue
            ok, _ = lab_checks._run_ping(_Ctx(solution), {"device": t_from, "target": ip, "expect": "reach"})
            if not ok:
                continue
            if s_from in starter.devices:
                before, _ = lab_checks._run_ping(_Ctx(starter), {"device": s_from, "target": ip, "expect": "reach"})
                if before:
                    continue
            out.append(("Connectivity", {"kind": "ping", "device": s_from, "target": ip, "points": 2}))
    return out


_OSPF_ROUTES_PER_DEVICE = 4


def _ospf(lab: _Lab, device_id: str, ipv6: bool = False) -> list:
    """The device's running OSPF (or OSPFv3) processes in a started lab."""
    if lab.session is None or device_id not in lab.devices:
        return []
    sim = lab.session.simulation
    owner = sim._routers.get(device_id) or sim._switches.get(device_id)
    st = owner.__dict__.get("ospfv3" if ipv6 else "ospf") if owner is not None else None
    if st is None:
        return []
    return [st.processes[k] for k in sorted(st.processes) if st.processes[k].router_id is not None]


def _ospf_suggestions(starter: _Lab, solution: _Lab, mapping: dict[str, str], models: dict[str, str],
                      ipv6: bool = False):
    """Adjacencies, router roles, interface settings and OSPF (or OSPFv3) routes of the solution."""
    out: list[tuple[str, dict]] = []
    group = "OSPFv3" if ipv6 else "OSPF"
    extra = {"ipv6": True} if ipv6 else {}
    back = {t: s for s, t in mapping.items()}
    rid_owner = {p.router_id: t for t in mapping.values() for p in _ospf(solution, t, ipv6)}
    for s_id, t_id in mapping.items():
        if models.get(s_id) not in ("router", "switch"):
            continue
        procs = _ospf(solution, t_id, ipv6)
        if not procs:
            continue
        before = _ospf(starter, s_id, ipv6)
        old_full = {n.rid for p in before for oi in p.ifaces.values()
                    for n in oi.neighbors.values() if n.state == "FULL"}
        for p in procs:
            for oi in sorted(p.ifaces.values(), key=lambda o: o.name):
                for n in oi.neighbors.values():
                    other = back.get(rid_owner.get(n.rid))
                    if n.state != "FULL" or other is None or other <= s_id or n.rid in old_full:
                        continue
                    out.append((group, {"kind": "ospf_neighbor", "device": s_id, "neighbor": other,
                                        "interface": lab_checks.iface_name(oi.name), "state": "full",
                                        "points": 2, **extra}))
        p = procs[0]
        check = {"kind": "ospf_router", "device": s_id, **extra}
        if p.router_id_cfg is not None:
            check["router_id"] = str(p.router_id_cfg)
        if p.is_abr:
            check["abr"] = "yes"
        if p.is_asbr:
            check["asbr"] = "yes"
        if len(check) > 2 + len(extra):
            out.append((group, check))
        st = solution.session.simulation
        owner = st._routers.get(t_id) or st._switches.get(t_id)
        cfgs = owner.__dict__[group.lower()].iface_cfg
        for proc in procs:
            for name, oi in sorted(proc.ifaces.items()):
                cfg = cfgs.get(name)
                check = {"kind": "ospf_interface", "device": s_id, "interface": lab_checks.iface_name(name),
                         **extra}
                if oi.passive and oi.kind != "LOOPBACK":
                    check["passive"] = "yes"
                if cfg is not None and cfg.cost is not None:
                    check["cost"] = cfg.cost
                if cfg is not None and cfg.network == "point-to-point" and oi.kind != "LOOPBACK":
                    check["network"] = "point-to-point"
                if cfg is not None and cfg.priority != 1 and oi.state in ("DR", "BDR", "DROTHER"):
                    check["role"] = oi.state
                if len(check) > 3 + len(extra):
                    out.append((group, check))
        if ipv6:
            old, new = starter.ospf_routes6(s_id), solution.ospf_routes6(t_id)
        else:
            old = lab_checks._routes(starter.run(s_id, "show ip route"))
            new = lab_checks._routes(solution.run(t_id, "show ip route"))
        old_routes = {r["prefix"] for r in old if r["source"].startswith("ospf")}
        added = 0
        for r in new:
            if (not r["source"].startswith("ospf") or r["prefix"] in old_routes
                    or added >= _OSPF_ROUTES_PER_DEVICE):
                continue
            old_routes.add(r["prefix"])
            added += 1
            out.append(("Routing", {"kind": "route", "device": s_id, "prefix": r["prefix"],
                                    "source": r["source"]}))
    return out


_ACL_CHECKS_PER_PORT = 4
_PROTOCOL_WORDS = {None: "ip", 1: "icmp", 6: "tcp", 17: "udp"}


def _acl_state(lab: _Lab, device_id: str):
    from simulator_core.l3 import acl as _acl
    if lab.session is None or device_id not in lab.devices:
        return None
    sim = lab.session.simulation
    return _acl.peek_state(sim._routers.get(device_id) or sim._switches.get(device_id))


def _lab_addresses(lab: _Lab) -> list[ipaddress.IPv4Address]:
    out = []
    # PCs and servers first: they make the most natural test packets.
    hosts_first = sorted(lab.devices.values(), key=lambda d: str(d.model.value) not in ("host", "server"))
    for device in hosts_first:
        for iface in device.interfaces.values():
            if iface.ip_config is not None:
                out.append(iface.ip_config.address)
    return out


def _pick_address(base, wild, known: list) -> ipaddress.IPv4Address | None:
    """An address the entry's address/wildcard matches: a lab address if one does."""
    care = ~int(wild) & 0xFFFFFFFF
    for addr in known:
        if int(addr) & care == int(base) & care:
            return addr
    if int(wild) == 0:
        return base
    if int(wild) == 0xFFFFFFFF:
        return known[0] if known else None
    return ipaddress.IPv4Address((int(base) & care) | 1)


def _acl_suggestions(starter: _Lab, solution: _Lab, mapping: dict[str, str], models: dict[str, str]):
    """Packets the solution's access lists permit or deny that the starting lab treats otherwise."""
    from simulator_core.l3 import acl as _acl
    out: list[tuple[str, dict]] = []
    known = _lab_addresses(solution)
    for s_id, t_id in mapping.items():
        if models.get(s_id) not in ("router", "switch"):
            continue
        st = _acl_state(solution, t_id)
        if st is None:
            continue
        before = _acl_state(starter, s_id)
        for iface, dirs in sorted(st.bindings.items()):
            for direction, name in sorted(dirs.items()):
                acl = st.lists.get(name)
                if acl is None or not acl.entries:
                    continue
                old = None
                if before is not None and before.binding(iface, direction):
                    old = before.lists.get(before.binding(iface, direction))
                candidates: list[tuple[dict, bool, bool]] = []

                def consider(check: dict) -> None:
                    flow = lab_checks._acl_flow(check)
                    permitted, _hit = _acl.describe_flow_result(acl, flow)
                    was, _ = _acl.describe_flow_result(old, flow)
                    if all(c[0] != check for c in candidates):
                        candidates.append((check, permitted, was))

                def base(src, dst, protocol) -> dict:
                    return {"kind": "acl", "device": s_id, "interface": lab_checks.iface_name(iface),
                            "direction": direction, "protocol": protocol, "src": str(src),
                            "dst": str(dst), "points": 2}

                for ace in acl.entries:
                    if ace.protocol not in _PROTOCOL_WORDS:
                        continue
                    src = _pick_address(ace.src, ace.src_wild, known)
                    if acl.standard:
                        dst = next((a for a in known if a != src), None)
                    else:
                        dst = _pick_address(ace.dst, ace.dst_wild, [a for a in known if a != src])
                    if src is None or dst is None or src == dst:
                        continue
                    check = base(src, dst, "icmp" if acl.standard else _PROTOCOL_WORDS[ace.protocol])
                    if ace.dst_ports is not None and ace.dst_ports.op == "eq":
                        check["port"] = ace.dst_ports.ports[0]
                    consider(check)
                # The implicit deny: a lab address no entry permits.
                for src in known:
                    dst = next((a for a in known if a != src), None)
                    if dst is not None:
                        consider(base(src, dst, "icmp"))
                changed = [c for c in candidates if c[1] != c[2]]
                kept = [c for c in candidates if c[1] == c[2] and c[1]] if changed else []
                for check, permitted, _was in (changed + kept)[:_ACL_CHECKS_PER_PORT]:
                    check["expect"] = "permit" if permitted else "deny"
                    out.append(("Access lists", check))
    return out


_NAT_HOSTS_PER_ROUTER = 3


def _nat_suggestions(starter: _Lab, solution: _Lab, mapping: dict[str, str], models: dict[str, str]):
    """Inside hosts the solution's NAT translates on their way out (and one it leaves alone)."""
    from simulator_core.l3 import nat as _nat
    out: list[tuple[str, dict]] = []
    known = _lab_addresses(solution)
    for s_id, t_id in mapping.items():
        if models.get(s_id) != "router" or solution.session is None:
            continue
        router = solution.session.simulation._routers.get(t_id)
        st = _nat.peek_state(router)
        if st is None or not st.inside or not st.outside:
            continue
        old_router = starter.session.simulation._routers.get(s_id) if starter.session else None
        old = _nat.peek_state(old_router)
        table = router.routing_table
        own = {i.ip_config.address for i in router._device.interfaces.values() if i.ip_config}

        def via(addr):
            route = table.lookup(addr)
            return route.outgoing_interface if route is not None else None

        outside = next((a for a in known if a not in own and via(a) in st.outside), None)
        inside = [a for a in known if a not in own and via(a) in st.inside]
        if outside is None or not inside:
            continue
        translated, untranslated = [], []
        for src in inside:
            check = {"kind": "nat", "device": s_id, "protocol": "icmp", "src": str(src),
                     "dst": str(outside), "points": 2}
            flow = lab_checks._acl_flow(check)
            glob, _why = _nat.predict(router, st, flow, via(src), via(outside))
            was = None
            if old_router is not None:
                was, _ = _nat.predict(old_router, old, flow, old_router.routing_table.lookup(src)
                                      and old_router.routing_table.lookup(src).outgoing_interface,
                                      old_router.routing_table.lookup(outside)
                                      and old_router.routing_table.lookup(outside).outgoing_interface)
            if glob is not None and glob != was:
                check["expect"] = "translated"
                if "-" not in glob:
                    check["global_ip"] = glob
                translated.append(check)
            elif glob is None and was is None:
                check["expect"] = "untranslated"
                untranslated.append(check)
        if translated:
            for check in translated[:_NAT_HOSTS_PER_ROUTER] + untranslated[:1]:
                out.append(("NAT", check))
    return out


class _Ctx:
    def __init__(self, lab: _Lab):
        self.session = lab.session


def suggest(starter_canvas: dict | None, solution_canvas: dict | None,
            existing: list[dict] | None = None) -> dict[str, Any]:
    """
    Checks the solution passes and the starting lab doesn't.  Returns
    ``{"suggestions": [{check, description, category}], "unmatched": [hostnames]}``.
    Raises LabError when the solution lab can't be started.
    """
    starter_devices = {d["id"]: d for d in lab_checks.canvas_devices(starter_canvas)}
    if not starter_devices:
        raise lab_checks.LabError("The assignment has no starting lab to compare with.")
    try:
        solution = _Lab(solution_canvas)
    except lab_checks.LabError:
        raise
    except Exception as exc:
        raise lab_checks.LabError(str(exc) or "The solution lab couldn't be started.") from None
    if solution.session is None:
        raise lab_checks.LabError("The solution lab has no devices.")
    try:
        starter = _Lab(starter_canvas)
    except Exception:
        starter = _Lab(None)
        starter.hostnames = {d: v["hostname"] for d, v in starter_devices.items()}
    models = {d: v["model"] for d, v in starter_devices.items()}
    mapping = _match_devices(starter, solution, models)

    raw: list[tuple[str, dict]] = []
    for s_id, t_id in mapping.items():
        try:
            raw += _device_suggestions(starter, solution, s_id, t_id, models[s_id])
        except Exception:  # one odd device must not hide the rest
            continue
    try:
        raw += _ospf_suggestions(starter, solution, mapping, models)
    except Exception:  # suggestions are a convenience: never fail them on OSPF
        pass
    try:
        raw += _ospf_suggestions(starter, solution, mapping, models, ipv6=True)
    except Exception:  # nor on OSPFv3
        pass
    try:
        raw += _acl_suggestions(starter, solution, mapping, models)
    except Exception:  # nor on access lists
        pass
    try:
        raw += _nat_suggestions(starter, solution, mapping, models)
    except Exception:  # nor on NAT
        pass
    raw += _ping_suggestions(starter, solution, mapping, models)

    hostnames = {d: v["hostname"] for d, v in starter_devices.items()}
    known = {lab_checks.describe(c, hostnames) for c in existing or []}
    suggestions, seen = [], set()
    for category, check in raw:
        check.setdefault("points", 1)
        try:
            cleaned = lab_checks.clean_check(check, starter_devices)
        except serializers.ValidationError:
            continue
        cleaned.pop("id", None)
        text = lab_checks.describe(cleaned, hostnames)
        if text in known or text in seen:
            continue
        seen.add(text)
        suggestions.append({"check": cleaned, "description": text, "category": category})
        if len(suggestions) >= MAX_SUGGESTIONS:
            break
    unmatched = sorted(v["hostname"] for d, v in starter_devices.items() if d not in mapping)
    return {"suggestions": suggestions, "unmatched": unmatched}

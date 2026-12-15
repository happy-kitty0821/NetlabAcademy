"""
simulator_core.generic
~~~~~~~~~~~~~~~~~~~~~~
The generic (vendor-neutral) switch and router, and the hub's status.

A generic device has no console.  The web app's panel edits its
*settings*, a plain JSON object, and this module turns them into the
configuration the simulator's switching and routing engines already run
(the same code as the Catalyst and ISR models, so LACP, RSTP, OSPF, NAT
... behave the same), then reads back what the device sees for the
panel's Status tab.

Only open standards are used: 802.1Q VLANs, 802.1AX link aggregation
(LACP, or static), 802.1w rapid spanning tree, LLDP; no CDP and no DTP.

Generic switch settings (``SWITCH_DEFAULTS``; every key optional)::

    {"ports": [{"name": "ethernet1", "enabled": true, "description": "",
                "mode": "access" | "trunk", "vlan": 1, "allowed": "10,20" (trunk; "" = all),
                "native": 1, "edge": false, "cost": null,
                "security": null | {"max": 1, "violation": "shutdown" | "restrict" | "protect",
                                    "sticky": false}}],
     "vlans": [{"id": 10, "name": "users"}],
     "lags": [{"id": 1, "mode": "lacp-active" | "lacp-passive" | "static",
               "members": ["ethernet23", "ethernet24"],
               "port_mode": "access" | "trunk", "vlan": 1, "allowed": "", "native": 1}],
     "stp": {"enabled": true, "priority": 32768},
     "lldp": true,
     "mirror": null | {"sources": ["ethernet1"], "direction": "both" | "rx" | "tx",
                       "destination": "ethernet24"},
     "interfaces": [{"vlan": 1, "address": "10.0.0.2/24"}],     # VLAN interfaces
     "gateway": "10.0.0.1",                                     # when routing is off
     "routing": false,
     "routes": [{"prefix": "0.0.0.0/0", "next_hop": "10.0.0.1"}]}

Generic router settings (``ROUTER_DEFAULTS``)::

    {"interfaces": [{"name": "ethernet1", "enabled": true, "description": "",
                     "mode": "static" | "dhcp" | "none", "address": "10.0.0.1/24",
                     "nat": "none" | "inside" | "outside"}],
     "routes": [{"prefix": "0.0.0.0/0", "next_hop": "203.0.113.1"}],
     "dhcp": [{"interface": "ethernet1", "start": "10.0.0.100", "end": "10.0.0.199",
               "dns": "8.8.8.8"}],
     "nat": {"masquerade": false,
             "forwards": [{"protocol": "tcp", "port": 80, "to": "10.0.0.10", "to_port": 80}]},
     "ospf": {"enabled": false, "router_id": "", "advertise_default": false,
              "interfaces": [{"name": "ethernet1", "area": 0, "passive": false}]},
     "firewall": [{"interface": "ethernet1", "direction": "in", "default": "allow",
                   "rules": [{"action": "deny", "protocol": "icmp",
                              "source": "any", "destination": "10.0.0.1", "port": null}]}],
     "lldp": true}

``normalise`` checks settings and fills in defaults (ValueError names the
bad field), ``config_text`` writes the configuration, ``apply`` loads it
(the device restarts with it, like a reload, without the wait) and
``status`` is the Status tab.
"""

from __future__ import annotations

import copy
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from typing import TYPE_CHECKING, Any, Optional

from simulator_core.types import DeviceModel, InterfaceState

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation
    from simulator_core.topology import Device


SWITCH = "GENERIC_SW"
ROUTER = "GENERIC_RT"

MAX_VLANS = 64
MAX_LAGS = 8
MAX_ROUTES = 64
MAX_RULES = 32
MAX_FORWARDS = 16


def kind_of(device: "Device") -> Optional[str]:
    """"switch", "router" or "hub" for the generic devices and the hub; else None."""
    if getattr(device, "is_hub", False):
        return "hub"
    platform = getattr(device, "platform", None)
    if platform == SWITCH and device.model == DeviceModel.SWITCH:
        return "switch"
    if platform == ROUTER and device.model == DeviceModel.ROUTER:
        return "router"
    return None


def is_generic(device: "Device") -> bool:
    """A generic switch or router (configured from its panel, not a console)."""
    return kind_of(device) in ("switch", "router")


def ports(device: "Device") -> list[str]:
    """The device's front-panel ports, in order (ethernet1, ethernet2 ...)."""
    return [n for n, i in device.interfaces.items()
            if not (i.is_svi or i.is_loopback or i.is_port_channel or i.is_subinterface)]


# ---------------------------------------------------------------------------
# Checking settings
# ---------------------------------------------------------------------------

def _bool(value: Any, field: str) -> bool:
    if isinstance(value, bool):
        return value
    raise ValueError(f"{field}: expected true or false.")


def _int(value: Any, field: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"{field}: expected a whole number.")
    try:
        n = int(value)
    except ValueError:
        raise ValueError(f"{field}: expected a whole number.") from None
    if not low <= n <= high:
        raise ValueError(f"{field}: must be {low} to {high}.")
    return n


def _text(value: Any, field: str, limit: int = 64) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field}: expected text.")
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f"{field}: at most {limit} characters.")
    if any(c in value for c in "\r\n\t?!") or (value and not value.isprintable()):
        raise ValueError(f"{field}: letters, digits, spaces and punctuation other than ? and ! only.")
    return value


def _name(value: Any, field: str) -> str:
    text = _text(value, field, 32)
    if text and not all(c.isalnum() or c in "-_." for c in text):
        raise ValueError(f"{field}: letters, digits, - _ and . only.")
    return text


def _choice(value: Any, field: str, choices: tuple[str, ...]) -> str:
    if value not in choices:
        raise ValueError(f"{field}: must be one of {', '.join(choices)}.")
    return value


def _address(value: Any, field: str) -> str:
    """An address with its prefix length, "10.0.0.1/24"."""
    text = str(value or "").strip()
    try:
        if "/" not in text:
            raise ValueError
        iface = IPv4Interface(text)
    except ValueError:
        raise ValueError(f"{field}: expected an address with its prefix length, like 10.0.0.1/24.") from None
    if iface.network.prefixlen > 31 or iface.network.prefixlen < 8:
        raise ValueError(f"{field}: the prefix length must be 8 to 31.")
    if iface.network.prefixlen < 31 and iface.ip in (iface.network.network_address,
                                                      iface.network.broadcast_address):
        raise ValueError(f"{field}: {iface.ip} is the subnet's network or broadcast address.")
    return str(iface)


def _ip(value: Any, field: str) -> str:
    try:
        return str(IPv4Address(str(value).strip()))
    except ValueError:
        raise ValueError(f"{field}: expected an address like 10.0.0.1.") from None


def _optional_ip(value: Any, field: str) -> str:
    return _ip(value, field) if value not in (None, "") else ""


def _prefix(value: Any, field: str) -> str:
    try:
        return str(IPv4Network(str(value).strip(), strict=True))
    except ValueError:
        raise ValueError(f"{field}: expected a network like 10.1.0.0/16 (0.0.0.0/0 for the default route).") from None


def _vlan_list(value: Any, field: str) -> str:
    """A trunk's allowed VLANs, "10,20,30-40"; "" means all."""
    text = "" if value is None else str(value).replace(" ", "")
    if not text:
        return ""
    out: list[str] = []
    for part in text.split(","):
        low, _, high = part.partition("-")
        a = _int(low, field, 1, 4094)
        b = _int(high, field, 1, 4094) if high else a
        if b < a:
            raise ValueError(f"{field}: {part} is not a range from low to high.")
        out.append(f"{a}-{b}" if b != a else str(a))
    return ",".join(out)


def _endpoint(value: Any, field: str) -> str:
    """A firewall rule's source or destination: "any", an address or a network."""
    text = str(value or "any").strip().lower()
    if text == "any":
        return "any"
    try:
        if "/" in text:
            net = IPv4Network(text, strict=False)
            return str(net) if net.prefixlen < 32 else str(net.network_address)
        return str(IPv4Address(text))
    except ValueError:
        raise ValueError(f"{field}: expected any, an address or a network like 10.0.0.0/24.") from None


def _list(value: Any, field: str, limit: int) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{field}: expected a list.")
    if len(value) > limit:
        raise ValueError(f"{field}: at most {limit}.")
    return value


def _dict(value: Any, field: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{field}: expected an object.")
    return value


SWITCH_PORT = {"enabled": True, "description": "", "mode": "access", "vlan": 1, "allowed": "",
               "native": 1, "edge": False, "cost": None, "security": None}

SWITCH_DEFAULTS: dict[str, Any] = {
    "ports": [], "vlans": [], "lags": [], "stp": {"enabled": True, "priority": 32768},
    "lldp": True, "mirror": None, "interfaces": [], "gateway": "", "routing": False, "routes": [],
}

ROUTER_IFACE = {"enabled": True, "description": "", "mode": "none", "address": "", "nat": "none"}

ROUTER_DEFAULTS: dict[str, Any] = {
    "interfaces": [], "routes": [], "dhcp": [],
    "nat": {"masquerade": False, "forwards": []},
    "ospf": {"enabled": False, "router_id": "", "advertise_default": False, "interfaces": []},
    "firewall": [], "lldp": True,
}


def defaults(device: "Device") -> dict[str, Any]:
    """Factory settings: every port listed with its defaults."""
    return normalise(device, {})


def normalise(device: "Device", data: Any) -> dict[str, Any]:
    """Checked settings with defaults filled in; ValueError names a bad field."""
    kind = kind_of(device)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object.")
    if kind == "switch":
        return _normalise_switch(device, data)
    if kind == "router":
        return _normalise_router(device, data)
    raise ValueError("This device has no settings.")


def _route_list(value: Any) -> list[dict[str, str]]:
    routes = []
    seen = set()
    for i, r in enumerate(_list(value, "routes", MAX_ROUTES)):
        r = _dict(r, f"routes[{i}]")
        prefix = _prefix(r.get("prefix"), f"routes[{i}].prefix")
        hop = _ip(r.get("next_hop"), f"routes[{i}].next_hop")
        if (prefix, hop) in seen:
            raise ValueError(f"routes[{i}]: the same route is listed twice.")
        seen.add((prefix, hop))
        routes.append({"prefix": prefix, "next_hop": hop})
    return routes


def _normalise_switch(device: "Device", data: dict) -> dict[str, Any]:
    names = ports(device)
    given = {}
    for i, p in enumerate(_list(data.get("ports"), "ports", len(names))):
        p = _dict(p, f"ports[{i}]")
        if p.get("name") not in names:
            raise ValueError(f"ports[{i}].name: {p.get('name')!r} is not a port of this switch.")
        given[p["name"]] = p

    vlans: list[dict[str, Any]] = []
    vlan_ids = {1}
    for i, v in enumerate(_list(data.get("vlans"), "vlans", MAX_VLANS)):
        v = _dict(v, f"vlans[{i}]")
        vid = _int(v.get("id"), f"vlans[{i}].id", 2, 4094)
        if 1002 <= vid <= 1005:
            raise ValueError(f"vlans[{i}].id: VLANs 1002-1005 are reserved.")
        if vid in vlan_ids:
            raise ValueError(f"vlans[{i}].id: VLAN {vid} is listed twice.")
        vlan_ids.add(vid)
        vlans.append({"id": vid, "name": _name(v.get("name"), f"vlans[{i}].name")})
    vlans.sort(key=lambda v: v["id"])

    def vlan_of(value: Any, field: str) -> int:
        vid = _int(value if value is not None else 1, field, 1, 4094)
        if vid not in vlan_ids:
            raise ValueError(f"{field}: VLAN {vid} is not in the VLAN list.")
        return vid

    lags: list[dict[str, Any]] = []
    in_lag: dict[str, int] = {}
    for i, g in enumerate(_list(data.get("lags"), "lags", MAX_LAGS)):
        g = _dict(g, f"lags[{i}]")
        gid = _int(g.get("id"), f"lags[{i}].id", 1, 48)
        if any(x["id"] == gid for x in lags):
            raise ValueError(f"lags[{i}].id: group {gid} is listed twice.")
        members = _list(g.get("members"), f"lags[{i}].members", 8)
        if not members:
            raise ValueError(f"lags[{i}].members: choose at least one port.")
        for m in members:
            if m not in names:
                raise ValueError(f"lags[{i}].members: {m!r} is not a port of this switch.")
            if m in in_lag:
                raise ValueError(f"lags[{i}].members: {m} is already in group {in_lag[m]}.")
            in_lag[m] = gid
        mode = _choice(g.get("port_mode", "access"), f"lags[{i}].port_mode", ("access", "trunk"))
        lags.append({
            "id": gid,
            "mode": _choice(g.get("mode", "lacp-active"), f"lags[{i}].mode",
                            ("lacp-active", "lacp-passive", "static")),
            "members": [n for n in names if n in members],
            "port_mode": mode,
            "vlan": vlan_of(g.get("vlan"), f"lags[{i}].vlan"),
            "allowed": _vlan_list(g.get("allowed"), f"lags[{i}].allowed") if mode == "trunk" else "",
            "native": vlan_of(g.get("native"), f"lags[{i}].native") if mode == "trunk" else 1,
        })
    lags.sort(key=lambda g: g["id"])

    out_ports = []
    for name in names:
        p = {**SWITCH_PORT, **given.get(name, {})}
        f = f"ports[{name}]"
        mode = _choice(p["mode"], f + ".mode", ("access", "trunk"))
        sec = p.get("security")
        security = None
        if sec:
            sec = _dict(sec, f + ".security")
            if mode != "access":
                raise ValueError(f"{f}.security: port security needs an access port.")
            if name in in_lag:
                raise ValueError(f"{f}.security: a port in a link aggregation group can't have port security.")
            security = {
                "max": _int(sec.get("max", 1), f + ".security.max", 1, 64),
                "violation": _choice(sec.get("violation", "shutdown"), f + ".security.violation",
                                     ("shutdown", "restrict", "protect")),
                "sticky": _bool(sec.get("sticky", False), f + ".security.sticky"),
            }
        cost = p.get("cost")
        out_ports.append({
            "name": name,
            "enabled": _bool(p["enabled"], f + ".enabled"),
            "description": _text(p["description"], f + ".description", 80),
            "mode": mode,
            "vlan": vlan_of(p["vlan"], f + ".vlan"),
            "allowed": _vlan_list(p["allowed"], f + ".allowed") if mode == "trunk" else "",
            "native": vlan_of(p["native"], f + ".native") if mode == "trunk" else 1,
            "edge": _bool(p["edge"], f + ".edge") if mode == "access" else False,
            "cost": None if cost in (None, "") else _int(cost, f + ".cost", 1, 200_000_000),
            "security": security,
        })

    stp = {**SWITCH_DEFAULTS["stp"], **_dict(data.get("stp"), "stp")}
    priority = _int(stp["priority"], "stp.priority", 0, 61440)
    if priority % 4096:
        raise ValueError("stp.priority: must be a multiple of 4096 (0, 4096, 8192 ... 61440).")

    mirror = None
    if data.get("mirror"):
        m = _dict(data["mirror"], "mirror")
        sources = _list(m.get("sources"), "mirror.sources", len(names))
        dest = m.get("destination")
        if dest not in names:
            raise ValueError("mirror.destination: choose the port the copies go out of.")
        if not sources:
            raise ValueError("mirror.sources: choose at least one port to copy.")
        for s in sources:
            if s not in names:
                raise ValueError(f"mirror.sources: {s!r} is not a port of this switch.")
            if s == dest:
                raise ValueError("mirror.sources: the destination port can't also be a source.")
        if dest in in_lag:
            raise ValueError("mirror.destination: a port in a link aggregation group can't be the destination.")
        mirror = {"sources": [n for n in names if n in sources],
                  "direction": _choice(m.get("direction", "both"), "mirror.direction", ("both", "rx", "tx")),
                  "destination": dest}

    routing = _bool(data.get("routing", False), "routing")
    svis = []
    for i, s in enumerate(_list(data.get("interfaces"), "interfaces", MAX_VLANS)):
        s = _dict(s, f"interfaces[{i}]")
        vid = vlan_of(s.get("vlan"), f"interfaces[{i}].vlan")
        if any(x["vlan"] == vid for x in svis):
            raise ValueError(f"interfaces[{i}].vlan: VLAN {vid} has two addresses.")
        svis.append({"vlan": vid, "address": _address(s.get("address"), f"interfaces[{i}].address")})
    if not routing and len(svis) > 1:
        raise ValueError("interfaces: without routing, the switch has one management address.")
    nets = [IPv4Interface(s["address"]).network for s in svis]
    for i, a in enumerate(nets):
        for b in nets[i + 1:]:
            if a.overlaps(b):
                raise ValueError(f"interfaces: {a} and {b} overlap.")
    svis.sort(key=lambda s: s["vlan"])

    return {
        "ports": out_ports,
        "vlans": vlans,
        "lags": lags,
        "stp": {"enabled": _bool(stp["enabled"], "stp.enabled"), "priority": priority},
        "lldp": _bool(data.get("lldp", True), "lldp"),
        "mirror": mirror,
        "interfaces": svis,
        "gateway": _optional_ip(data.get("gateway"), "gateway") if not routing else "",
        "routing": routing,
        "routes": _route_list(data.get("routes")) if routing else [],
    }


def _normalise_router(device: "Device", data: dict) -> dict[str, Any]:
    names = ports(device)
    given = {}
    for i, p in enumerate(_list(data.get("interfaces"), "interfaces", len(names))):
        p = _dict(p, f"interfaces[{i}]")
        if p.get("name") not in names:
            raise ValueError(f"interfaces[{i}].name: {p.get('name')!r} is not a port of this router.")
        given[p["name"]] = p
    ifaces = []
    for name in names:
        p = {**ROUTER_IFACE, **given.get(name, {})}
        f = f"interfaces[{name}]"
        mode = _choice(p["mode"], f + ".mode", ("static", "dhcp", "none"))
        ifaces.append({
            "name": name,
            "enabled": _bool(p["enabled"], f + ".enabled"),
            "description": _text(p["description"], f + ".description", 80),
            "mode": mode,
            "address": _address(p["address"], f + ".address") if mode == "static" else "",
            "nat": _choice(p["nat"], f + ".nat", ("none", "inside", "outside")),
        })
    statics = {i["name"]: IPv4Interface(i["address"]) for i in ifaces if i["mode"] == "static"}
    names_list = list(statics)
    for i, a in enumerate(names_list):
        for b in names_list[i + 1:]:
            if statics[a].network.overlaps(statics[b].network):
                raise ValueError(f"interfaces: {a} and {b} are in overlapping subnets.")

    dhcp = []
    for i, d in enumerate(_list(data.get("dhcp"), "dhcp", len(names))):
        d = _dict(d, f"dhcp[{i}]")
        name = d.get("interface")
        if name not in statics:
            raise ValueError(f"dhcp[{i}].interface: choose a port with a fixed address.")
        if any(x["interface"] == name for x in dhcp):
            raise ValueError(f"dhcp[{i}].interface: {name} has two DHCP servers.")
        net = statics[name].network
        if net.prefixlen > 30:
            raise ValueError(f"dhcp[{i}].interface: {name}'s subnet is too small for DHCP.")
        start = IPv4Address(_ip(d.get("start"), f"dhcp[{i}].start"))
        end = IPv4Address(_ip(d.get("end"), f"dhcp[{i}].end"))
        for field, a in (("start", start), ("end", end)):
            if a not in net or a in (net.network_address, net.broadcast_address):
                raise ValueError(f"dhcp[{i}].{field}: {a} is not a host address of {net}.")
        if end < start:
            raise ValueError(f"dhcp[{i}].end: must not be before the start.")
        dhcp.append({"interface": name, "start": str(start), "end": str(end),
                     "dns": _optional_ip(d.get("dns"), f"dhcp[{i}].dns")})

    nat_in = _dict(data.get("nat"), "nat")
    outside = [i["name"] for i in ifaces if i["nat"] == "outside"]
    inside = [i["name"] for i in ifaces if i["nat"] == "inside"]
    masquerade = _bool(nat_in.get("masquerade", False), "nat.masquerade")
    forwards = []
    for i, fw in enumerate(_list(nat_in.get("forwards"), "nat.forwards", MAX_FORWARDS)):
        fw = _dict(fw, f"nat.forwards[{i}]")
        forwards.append({
            "protocol": _choice(fw.get("protocol", "tcp"), f"nat.forwards[{i}].protocol", ("tcp", "udp")),
            "port": _int(fw.get("port"), f"nat.forwards[{i}].port", 1, 65535),
            "to": _ip(fw.get("to"), f"nat.forwards[{i}].to"),
            "to_port": _int(fw.get("to_port"), f"nat.forwards[{i}].to_port", 1, 65535),
        })
        if any((x["protocol"], x["port"]) == (forwards[-1]["protocol"], forwards[-1]["port"])
               for x in forwards[:-1]):
            raise ValueError(f"nat.forwards[{i}].port: {fw.get('port')} is forwarded twice.")
    if masquerade or forwards:
        if len(outside) != 1:
            raise ValueError("nat: mark exactly one port as the outside (Internet) port.")
        if not inside:
            raise ValueError("nat: mark the LAN ports as inside.")
    if masquerade and not any(n in statics for n in inside):
        raise ValueError("nat.masquerade: an inside port needs a fixed address.")
    if forwards and outside[0] not in statics:
        raise ValueError("nat.forwards: port forwarding needs a fixed address on the outside port.")

    o = {**ROUTER_DEFAULTS["ospf"], **_dict(data.get("ospf"), "ospf")}
    ospf_ifaces = []
    for i, oi in enumerate(_list(o.get("interfaces"), "ospf.interfaces", len(names))):
        oi = _dict(oi, f"ospf.interfaces[{i}]")
        name = oi.get("name")
        if name not in statics:
            raise ValueError(f"ospf.interfaces[{i}].name: OSPF runs on ports with a fixed address.")
        if any(x["name"] == name for x in ospf_ifaces):
            raise ValueError(f"ospf.interfaces[{i}].name: {name} is listed twice.")
        ospf_ifaces.append({"name": name,
                            "area": _int(oi.get("area", 0), f"ospf.interfaces[{i}].area", 0, 4_294_967_295),
                            "passive": _bool(oi.get("passive", False), f"ospf.interfaces[{i}].passive")})
    ospf_ifaces.sort(key=lambda x: names.index(x["name"]))
    ospf = {"enabled": _bool(o["enabled"], "ospf.enabled"),
            "router_id": _optional_ip(o.get("router_id"), "ospf.router_id"),
            "advertise_default": _bool(o.get("advertise_default", False), "ospf.advertise_default"),
            "interfaces": ospf_ifaces}

    firewall = []
    for i, fw in enumerate(_list(data.get("firewall"), "firewall", len(names) * 2)):
        fw = _dict(fw, f"firewall[{i}]")
        name = fw.get("interface")
        if name not in names:
            raise ValueError(f"firewall[{i}].interface: {name!r} is not a port of this router.")
        direction = _choice(fw.get("direction", "in"), f"firewall[{i}].direction", ("in", "out"))
        if any((x["interface"], x["direction"]) == (name, direction) for x in firewall):
            raise ValueError(f"firewall[{i}]: {name} {direction} has two rule lists.")
        rules = []
        for j, r in enumerate(_list(fw.get("rules"), f"firewall[{i}].rules", MAX_RULES)):
            r = _dict(r, f"firewall[{i}].rules[{j}]")
            f = f"firewall[{i}].rules[{j}]"
            proto = _choice(r.get("protocol", "any"), f + ".protocol", ("any", "icmp", "tcp", "udp"))
            port = r.get("port")
            rules.append({
                "action": _choice(r.get("action", "allow"), f + ".action", ("allow", "deny")),
                "protocol": proto,
                "source": _endpoint(r.get("source"), f + ".source"),
                "destination": _endpoint(r.get("destination"), f + ".destination"),
                "port": (_int(port, f + ".port", 1, 65535)
                         if proto in ("tcp", "udp") and port not in (None, "") else None),
            })
        firewall.append({"interface": name, "direction": direction,
                         "default": _choice(fw.get("default", "allow"), f"firewall[{i}].default",
                                            ("allow", "deny")),
                         "rules": rules})
    firewall.sort(key=lambda x: (names.index(x["interface"]), x["direction"]))

    return {
        "interfaces": ifaces,
        "routes": _route_list(data.get("routes")),
        "dhcp": sorted(dhcp, key=lambda d: names.index(d["interface"])),
        "nat": {"masquerade": masquerade, "forwards": forwards},
        "ospf": ospf,
        "firewall": firewall,
        "lldp": _bool(data.get("lldp", True), "lldp"),
    }


# ---------------------------------------------------------------------------
# Settings -> configuration
# ---------------------------------------------------------------------------

def _mask(prefix: str) -> tuple[str, str]:
    net = IPv4Network(prefix)
    return str(net.network_address), str(net.netmask)


def _ip_mask(address: str) -> str:
    iface = IPv4Interface(address)
    return f"{iface.ip} {iface.netmask}"


def _wildcard(endpoint: str) -> str:
    if endpoint == "any":
        return "any"
    if "/" in endpoint:
        net = IPv4Network(endpoint)
        return f"{net.network_address} {net.hostmask}"
    return f"host {endpoint}"


def _vlan_ranges(ids: list[int]) -> str:
    ids = sorted(set(ids))
    out, i = [], 0
    while i < len(ids):
        j = i
        while j + 1 < len(ids) and ids[j + 1] == ids[j] + 1:
            j += 1
        out.append(str(ids[i]) if i == j else f"{ids[i]}-{ids[j]}")
        i = j + 1
    return ",".join(out)


def config_text(device: "Device", settings: dict[str, Any]) -> str:
    """The configuration *settings* stand for (checked settings: see normalise)."""
    lines = [f"hostname {device.hostname}", "!", "no cdp run",
             "lldp run" if settings["lldp"] else "no lldp run", "!"]
    if kind_of(device) == "switch":
        lines += _switch_lines(settings)
    else:
        lines += _router_lines(settings)
    lines.append("end")
    return "\n".join(lines) + "\n"


def _l2_lines(mode: str, vlan: int, allowed: str, native: int) -> list[str]:
    if mode == "trunk":
        out = [" switchport mode trunk", " switchport nonegotiate"]
        if native != 1:
            out.append(f" switchport trunk native vlan {native}")
        if allowed:
            out.append(f" switchport trunk allowed vlan {allowed}")
        return out
    out = [" switchport mode access"]
    if vlan != 1:
        out.append(f" switchport access vlan {vlan}")
    return out


def _switch_lines(s: dict[str, Any]) -> list[str]:
    lines = ["spanning-tree mode rapid-pvst"]
    vlan_ids = [1] + [v["id"] for v in s["vlans"]]
    if s["stp"]["enabled"]:
        if s["stp"]["priority"] != 32768:
            lines.append(f"spanning-tree vlan {_vlan_ranges(vlan_ids)} priority {s['stp']['priority']}")
    else:
        lines.append(f"no spanning-tree vlan {_vlan_ranges(vlan_ids)}")
    lines.append("!")
    for v in s["vlans"]:
        lines.append(f"vlan {v['id']}")
        if v["name"]:
            lines.append(f" name {v['name']}")
    lines.append("!")
    lag_of = {m: g for g in s["lags"] for m in g["members"]}
    for p in s["ports"]:
        lines.append(f"interface {p['name']}")
        if p["description"]:
            lines.append(f" description {p['description']}")
        g = lag_of.get(p["name"])
        if g is not None:
            lines += _l2_lines(g["port_mode"], g["vlan"], g["allowed"], g["native"])
            mode = {"lacp-active": "active", "lacp-passive": "passive", "static": "on"}[g["mode"]]
            lines.append(f" channel-group {g['id']} mode {mode}")
        else:
            lines += _l2_lines(p["mode"], p["vlan"], p["allowed"], p["native"])
            if p["edge"]:
                lines.append(" spanning-tree portfast")
            sec = p["security"]
            if sec:
                lines.append(" switchport port-security")
                if sec["max"] != 1:
                    lines.append(f" switchport port-security maximum {sec['max']}")
                if sec["violation"] != "shutdown":
                    lines.append(f" switchport port-security violation {sec['violation']}")
                if sec["sticky"]:
                    lines.append(" switchport port-security mac-address sticky")
        if p["cost"] is not None:
            lines.append(f" spanning-tree cost {p['cost']}")
        if not p["enabled"]:
            lines.append(" shutdown")
        lines.append("!")
    for g in s["lags"]:
        lines.append(f"interface Port-channel{g['id']}")
        lines += _l2_lines(g["port_mode"], g["vlan"], g["allowed"], g["native"])
        lines.append("!")
    for svi in s["interfaces"]:
        lines += [f"interface Vlan{svi['vlan']}", f" ip address {_ip_mask(svi['address'])}", "!"]
    m = s["mirror"]
    if m:
        direction = "" if m["direction"] == "both" else f" {m['direction']}"
        lines.append(f"monitor session 1 source interface {' , '.join(m['sources'])}{direction}")
        lines.append(f"monitor session 1 destination interface {m['destination']}")
        lines.append("!")
    if s["routing"]:
        lines.append("ip routing")
        for r in s["routes"]:
            net, mask = _mask(r["prefix"])
            lines.append(f"ip route {net} {mask} {r['next_hop']}")
    elif s["gateway"]:
        lines.append(f"ip default-gateway {s['gateway']}")
    lines.append("!")
    return lines


def _router_lines(s: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    acls = {(f["interface"], f["direction"]): f"FW-{f['interface']}-{f['direction']}"
            for f in s["firewall"]}
    for i in s["interfaces"]:
        lines.append(f"interface {i['name']}")
        if i["description"]:
            lines.append(f" description {i['description']}")
        if i["mode"] == "static":
            lines.append(f" ip address {_ip_mask(i['address'])}")
        elif i["mode"] == "dhcp":
            lines.append(" ip address dhcp")
        if i["nat"] != "none":
            lines.append(f" ip nat {i['nat']}")
        for direction in ("in", "out"):
            acl = acls.get((i["name"], direction))
            if acl:
                lines.append(f" ip access-group {acl} {direction}")
        if not i["enabled"]:
            lines.append(" shutdown")
        lines.append("!")

    addresses = {i["name"]: IPv4Interface(i["address"]) for i in s["interfaces"] if i["mode"] == "static"}
    for d in s["dhcp"]:
        iface = addresses[d["interface"]]
        net = iface.network
        first, last = net.network_address + 1, net.broadcast_address - 1
        start, end = IPv4Address(d["start"]), IPv4Address(d["end"])
        if start > first:
            lines.append(f"ip dhcp excluded-address {first} {start - 1}")
        if end < last:
            lines.append(f"ip dhcp excluded-address {end + 1} {last}")
        if start <= iface.ip <= end:
            lines.append(f"ip dhcp excluded-address {iface.ip}")
        lines.append(f"ip dhcp pool LAN-{d['interface']}")
        lines.append(f" network {net.network_address} {net.netmask}")
        lines.append(f" default-router {iface.ip}")
        if d["dns"]:
            lines.append(f" dns-server {d['dns']}")
        lines.append("!")

    for f in s["firewall"]:
        lines.append(f"ip access-list extended {acls[(f['interface'], f['direction'])]}")
        for r in f["rules"]:
            action = "permit" if r["action"] == "allow" else "deny"
            proto = "ip" if r["protocol"] == "any" else r["protocol"]
            port = f" eq {r['port']}" if r["port"] is not None else ""
            lines.append(f" {action} {proto} {_wildcard(r['source'])} {_wildcard(r['destination'])}{port}")
        if f["default"] == "allow":
            lines.append(" permit ip any any")
        lines.append("!")

    nat = s["nat"]
    inside = [i["name"] for i in s["interfaces"] if i["nat"] == "inside"]
    outside = [i["name"] for i in s["interfaces"] if i["nat"] == "outside"]
    if nat["masquerade"]:
        lines.append("ip access-list standard NAT-INSIDE")
        for name in inside:
            if name in addresses:
                net = addresses[name].network
                lines.append(f" permit {net.network_address} {net.hostmask}")
        lines.append("!")
        lines.append(f"ip nat inside source list NAT-INSIDE interface {outside[0]} overload")
    for fw in nat["forwards"]:
        lines.append(f"ip nat inside source static {fw['protocol']} {fw['to']} {fw['to_port']} "
                     f"{addresses[outside[0]].ip} {fw['port']}")
    if nat["masquerade"] or nat["forwards"]:
        lines.append("!")

    for r in s["routes"]:
        net, mask = _mask(r["prefix"])
        lines.append(f"ip route {net} {mask} {r['next_hop']}")
    if s["routes"]:
        lines.append("!")

    o = s["ospf"]
    if o["enabled"]:
        lines.append("router ospf 1")
        if o["router_id"]:
            lines.append(f" router-id {o['router_id']}")
        for oi in o["interfaces"]:
            lines.append(f" network {addresses[oi['name']].ip} 0.0.0.0 area {oi['area']}")
        for oi in o["interfaces"]:
            if oi["passive"]:
                lines.append(f" passive-interface {oi['name']}")
        if o["advertise_default"]:
            lines.append(" default-information originate")
        lines.append("!")
    return lines


# ---------------------------------------------------------------------------
# Loading settings into a device
# ---------------------------------------------------------------------------

def apply(sim: "Simulation", device_id: str, data: Any) -> list[str]:
    """
    Make *data* the generic device's settings: check them (ValueError), then
    restart the device with the configuration they stand for, kept as its
    saved configuration too.  Returns the configuration lines that failed.
    """
    from simulator_core.device_config import SavedConfig
    from simulator_core.startup import _startup_name, load_config_text

    device = sim.topology.devices[device_id]
    settings = normalise(device, data)
    hostname = device.hostname
    stale_vlans: list[int] = []
    if device.model == DeviceModel.SWITCH:
        wanted = {1} | {v["id"] for v in settings["vlans"]}
        stale_vlans = [v for v in sim.get_switch(device_id).vlans
                       if v not in wanted and not 1002 <= v <= 1005]
    # A configuration change is not a reload: the links stay up.  Line
    # protocol is worked out once, when the new configuration is in, so a
    # port that is up before and after does not go down in between (its
    # neighbours' spanning tree, OSPF and LACP carry on).
    sim.refresh_interface_states = lambda: None
    try:
        sim.load_device(device_id, None)
        device = sim.topology.devices[device_id]
        device.hostname = hostname
        text = config_text(device, settings)
        prelude = "".join(f"no vlan {v}\n" for v in stale_vlans)
        errors = load_config_text(sim, device_id, prelude + text)
    finally:
        del sim.refresh_interface_states
    sim.refresh_interface_states()
    device = sim.topology.devices[device_id]
    device.generic_settings = copy.deepcopy(settings)
    device.config.saved_configs[_startup_name(device)] = SavedConfig(
        text=text, snapshot=sim.capture_device(device_id))
    device.config.config_modified = False
    sim.run_dhcp_clients()
    sim.run()
    return errors


def settings_of(device: "Device") -> dict[str, Any]:
    """The device's current settings (factory settings if none were applied)."""
    if device.generic_settings is not None:
        return copy.deepcopy(device.generic_settings)
    return defaults(device)


# ---------------------------------------------------------------------------
# Status tab
# ---------------------------------------------------------------------------

def _state(iface) -> str:
    if iface.err_disabled:
        return "err-disabled"
    if iface.admin_state != InterfaceState.UP:
        return "disabled"
    return "up" if iface.oper_state == InterfaceState.UP else "down"


def _neighbour_names(sim: "Simulation", device_id: str) -> dict[str, str]:
    """Port -> "HOST port" of the device at the other end of its cable."""
    out = {}
    for name in sim.topology.devices[device_id].interfaces:
        peer = sim.topology.neighbours(device_id, name)
        if peer is not None:
            peer_id, peer_port = peer
            peer_dev = sim.topology.devices.get(peer_id)
            out[name] = f"{peer_dev.hostname if peer_dev else peer_id} {peer_port}"
    return out


def _lldp_rows(proto) -> list[dict[str, Any]]:
    lldp = getattr(proto, "lldp", None)
    if lldp is None or not lldp.enabled:
        return []
    return [{"port": port, "system": e.system_name, "remote_port": e.port_id,
             "description": e.system_description, "address": e.mgmt_ip or "",
             "capabilities": "".join(e.capabilities)}
            for port, e in lldp.neighbors()]


def _route_rows(table) -> list[dict[str, Any]]:
    return [{"network": str(r.network), "next_hop": str(r.next_hop) if r.next_hop else "",
             "interface": r.outgoing_interface or "", "source": r.source.name.lower(),
             "metric": r.metric}
            for r in table.routes]


def status(sim: "Simulation", device_id: str) -> dict[str, Any]:
    """What the device sees now, for the panel's Status tab."""
    device = sim.topology.devices[device_id]
    kind = kind_of(device)
    peers = _neighbour_names(sim, device_id)
    if kind == "hub":
        from simulator_core.devices.hub import hub_loop
        hub = sim.get_host(device_id)
        loop = [sim.topology.devices[h].hostname for h in hub_loop(sim, device_id)]
        return {"kind": "hub", "repeated": hub.repeated, "storm": loop, "storm_drops": hub.storm_drops, "ports": [
            {"name": n, "state": _state(device.interfaces[n]), "connected": peers.get(n, ""),
             "rx": device.interfaces[n].rx_frames, "tx": device.interfaces[n].tx_frames}
            for n in ports(device)]}
    if kind == "switch":
        return _switch_status(sim, device_id, peers)
    if kind == "router":
        return _router_status(sim, device_id, peers)
    raise ValueError("This device has no status panel.")


def _switch_status(sim: "Simulation", device_id: str, peers: dict[str, str]) -> dict[str, Any]:
    device = sim.topology.devices[device_id]
    sw = sim.get_switch(device_id)
    stp = sw.stp

    def stp_of(port: str, vlan: int) -> tuple[str, str]:
        inst = stp.get_instance(vlan)
        ps = inst.get_port(port) if inst is not None else None
        if ps is None:
            return "", ""
        return ps.role.name.lower(), ps.state.name.lower()

    rows = []
    for name in ports(device):
        iface = device.interfaces[name]
        lag = iface.channel_group
        vlan = iface.trunk_native_vlan if iface.switchport_mode == "trunk" else iface.vlan
        stp_port = f"Po{lag}" if lag is not None else name
        role, state = stp_of(stp_port, vlan)
        rows.append({
            "name": name, "state": _state(iface), "description": "",
            "mode": "trunk" if iface.switchport_mode == "trunk" else "access",
            "vlan": vlan, "lag": lag, "stp_role": role, "stp_state": state,
            "speed": iface.oper_speed or iface.speed_kbps or 0,
            "connected": peers.get(name, ""), "error": iface.err_disabled or "",
        })
    lags = []
    for gid, pc in sorted(sw.port_channels.items()):
        po = device.interfaces.get(pc.short) or device.interfaces.get(pc.name)
        lags.append({"id": gid, "name": pc.name, "protocol": pc.protocol,
                     "up": bool(po is not None and po.oper_state == InterfaceState.UP),
                     "members": [{"name": m, "state": pc.member_flag(m)} for m in pc.members]})
    trees = []
    for inst in stp.active_instances():
        trees.append({"vlan": inst.vlan_id, "root": str(inst.root_bridge_id or ""),
                      "bridge": str(inst.bridge_id or ""), "is_root": inst.is_root,
                      "root_port": inst.root_port_name or "", "cost": inst.root_path_cost})
    macs = sorted(({"mac": str(mac), "vlan": vlan, "port": port}
                   for (mac, vlan), port in sw.mac_table.items()),
                  key=lambda r: (r["vlan"], r["port"], r["mac"]))
    out = {"kind": "switch", "ports": rows, "lags": lags, "stp": trees, "macs": macs,
           "lldp": _lldp_rows(sw), "routes": []}
    if sw.routing_enabled:
        out["routes"] = _route_rows(sw.routing_table)
    return out


def _router_status(sim: "Simulation", device_id: str, peers: dict[str, str]) -> dict[str, Any]:
    from simulator_core.l3 import nat as N
    from simulator_core.l3 import ospf as O

    device = sim.topology.devices[device_id]
    router = sim.get_router(device_id)
    rows = []
    for name in ports(device):
        iface = device.interfaces[name]
        rows.append({"name": name, "state": _state(iface),
                     "address": str(iface.ip_config) if iface.ip_config else "",
                     "method": "dhcp" if iface.ip_dhcp else ("static" if iface.ip_config else ""),
                     "connected": peers.get(name, "")})
    arp = sorted(({"address": str(ip), "mac": mac.value} for ip, mac in router.arp_cache.items()),
                 key=lambda r: IPv4Address(r["address"]))
    leases = sorted(({"address": str(b.ip), "mac": b.mac, "pool": b.pool,
                      "expires": b.expires} for b in router.dhcp.bindings.values()),
                    key=lambda r: IPv4Address(r["address"]))
    nat_rows = []
    st = N.peek_state(router)
    if st is not None:
        for t in st.translations:
            nat_rows.append({
                "protocol": t.protocol or "",
                "inside": f"{t.inside_local}" + (f":{t.local_port}" if t.local_port is not None else ""),
                "outside": f"{t.inside_global}" + (f":{t.global_port}" if t.global_port is not None else ""),
                "remote": (f"{t.outside}" + (f":{t.outside_port}" if t.outside_port is not None else "")
                           if t.outside is not None else ""),
                "static": bool(t.static),
            })
    ospf_rows = []
    if O.has_ospf(router):
        for proc in O.state_of(router).processes.values():
            for oi in proc.ifaces.values():
                for nbr in oi.neighbors.values():
                    ospf_rows.append({"router_id": str(nbr.rid), "address": str(nbr.ip),
                                      "interface": oi.name, "state": nbr.state, "area": oi.area})
    return {"kind": "router", "interfaces": rows, "routes": _route_rows(router.routing_table),
            "arp": arp, "leases": leases, "nat": nat_rows, "ospf": ospf_rows,
            "lldp": _lldp_rows(router)}

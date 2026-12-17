"""
apps.courses.checks
~~~~~~~~~~~~~~~~~~~
Automatic checks on a lab assignment.

An instructor lists checks on the assignment, each worth some points:

  ping       — a device can (or can't) reach an address or name
  show       — a "show ..." command's output contains (or lacks) text:
               one or more lines, each plain text or a pattern
  config     — a router's or switch's running-config has (or lacks) lines,
               anywhere or in one section ("interface Gi0/1", "router ospf 1")
  address    — a PC or server has an address (and default gateway)
  interface  — a port's state, switchport mode, access VLAN or address
  vlan       — a switch has (or doesn't have) a VLAN, its name, its ports
  route      — a prefix is (or isn't) in the routing table, from a source
               (connected, static) or through a next hop
  neighbor   — CDP sees another device (on a given local port)
  stp_root   — a switch is (or isn't) the root bridge of a VLAN
  dhcp       — a PC got its address from DHCP (in a subnet, with a gateway)

Every check can carry a hint, shown to the student when it fails, and a
group: checks in a group are listed together, and an "all or nothing"
group earns its points only when every check in it passes.

A check names a device by its id in the starting lab; students' labs are
copies of it, so the id stays the same even if they rename the device.

Checks run on the student's *saved* lab: the server starts it the way
Start does (routers and switches with what ``write memory`` saved, PCs
with their address), lets a minute of lab time pass so protocols that
take time (CDP, DTP, EtherChannel) settle, runs every check, and throws
the lab away.  So the result is the same every time, and the instructor
can run it again.
"""

from __future__ import annotations

import ipaddress
import re
import uuid
from typing import Any, Callable

from rest_framework import serializers

from apps.labs.services import simulation_adapter as adapter

KINDS = ("ping", "show", "config", "address", "interface", "vlan", "route", "neighbor",
         "stp_root", "dhcp", "ospf_neighbor", "ospf_interface", "ospf_router", "acl",
         "nat", "ipv6_address", "ra_guard", "fhrp", "remote_access", "ntp", "file", "snmp")
MAX_CHECKS = 50
MAX_TEXT = 200
MAX_LINES = 10
MAX_HINT = 300
MAX_GROUP = 60
# Lab time let pass after the saved lab starts and before the checks run.
SETTLE_SECONDS = 60

# What each kind expects; the first value is the default.
EXPECT = {
    "ping": ("reach", "fail"),
    "show": ("contains", "absent"),
    "config": ("present", "absent"),
    "address": ("set",),
    "interface": ("match",),
    "vlan": ("exists", "absent"),
    "route": ("present", "absent"),
    "neighbor": ("present", "absent"),
    "stp_root": ("root", "not_root"),
    "dhcp": ("leased",),
    "ospf_neighbor": ("present", "absent"),
    "ospf_interface": ("match",),
    "ospf_router": ("match",),
    "acl": ("permit", "deny"),
    "nat": ("translated", "untranslated"),
    "ipv6_address": ("present", "absent"),
    "ra_guard": ("blocks", "allows"),
    # HSRP/GLBP: active, standby, listen; VRRP: master, backup; GLBP: avf (forwards traffic).
    "fhrp": ("active", "standby", "listen", "master", "backup", "avf"),
    "remote_access": ("login", "refused"),
    "ntp": ("synced", "unsynced"),
    "file": ("present", "absent"),
    "snmp": ("answers", "refused", "trap"),
}

# Which devices a kind can use: None = any.
_DEVICE_MODELS: dict[str, tuple[str, ...] | None] = {
    "ping": None,
    "show": ("router", "switch"),
    "config": ("router", "switch"),
    "address": ("host",),
    "interface": ("router", "switch"),
    "vlan": ("switch",),
    "route": ("router", "switch"),
    "neighbor": ("router", "switch"),
    "stp_root": ("switch",),
    "dhcp": ("host",),
    "ospf_neighbor": ("router", "switch"),
    "ospf_interface": ("router", "switch"),
    "ospf_router": ("router", "switch"),
    "acl": ("router", "switch"),
    "nat": ("router",),
    "ipv6_address": ("router", "switch", "host"),
    "ra_guard": ("switch",),
    "fhrp": ("router", "switch"),
    "remote_access": ("router", "switch", "host"),
    "ntp": ("router", "switch"),
    "file": ("host",),
    "snmp": ("host",),
}

_DEVICE_ERRORS = {
    ("router", "switch"): "This kind of check needs a router or switch.",
    ("host",): "This kind of check needs a PC or server.",
    ("switch",): "This kind of check needs a switch.",
    ("router",): "This kind of check needs a router.",
    ("router", "host"): "This kind of check needs a router or a PC.",
    ("router", "switch", "host"): "This kind of check needs a router, a switch or a PC.",
}

INTERFACE_STATUS = ("", "up", "down", "admin-down")
INTERFACE_MODES = ("", "access", "trunk", "routed")
ROUTE_SOURCES = ("any", "connected", "static", "ospf", "ospf_intra", "ospf_inter", "ospf_external",
                 "ospf_nssa")
_ROUTE_SOURCE_WORDS = {"connected": "connected ", "static": "static ", "ospf": "OSPF ",
                       "ospf_intra": "OSPF intra-area ", "ospf_inter": "OSPF inter-area ",
                       "ospf_external": "OSPF external ", "ospf_nssa": "OSPF NSSA external "}
# exstart: a neighbour stuck in the database exchange, EXSTART or EXCHANGE (an MTU mismatch).
OSPF_STATES = ("full", "2way", "exstart", "any")
OSPF_ROLES = ("", "DR", "BDR", "DROTHER", "P2P")
OSPF_NETWORKS = ("", "broadcast", "point-to-point")
YES_NO = ("", "yes", "no")
ACL_DIRECTIONS = ("in", "out")
ACL_PROTOCOLS = ("ip", "icmp", "tcp", "udp")


# ── Starting-lab devices ─────────────────────────────────────────────────────

def canvas_devices(canvas: dict | None) -> list[dict[str, str]]:
    """The devices of a saved canvas: id, hostname and model."""
    devices = []
    for node in (canvas or {}).get("nodes", []) or []:
        data = node.get("data") or {}
        if not node.get("id"):
            continue
        devices.append({
            "id": str(node["id"]),
            "hostname": str(data.get("hostname") or node["id"]),
            "model": str(data.get("model") or "host"),
        })
    return devices


# ── Validation ───────────────────────────────────────────────────────────────

def _text(raw: dict, key: str, label: str, required: bool = True, limit: int = MAX_TEXT) -> str:
    value = raw.get(key)
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise serializers.ValidationError(f"{label} is required.")
    if len(value) > limit:
        raise serializers.ValidationError(f"{label} can be at most {limit} characters.")
    return value


def _lines(raw: dict, key: str, label: str, regex: bool) -> str:
    """One or more lines (each looked for); patterns must compile."""
    value = raw.get(key)
    value = "" if value is None else str(value)
    lines = [" ".join(l.split()) if not regex else l.strip() for l in value.splitlines()]
    lines = [l for l in lines if l]
    if not lines:
        raise serializers.ValidationError(f"{label} is required.")
    if len(lines) > MAX_LINES:
        raise serializers.ValidationError(f"{label}: at most {MAX_LINES} lines.")
    for line in lines:
        if len(line) > MAX_TEXT:
            raise serializers.ValidationError(f"{label}: each line can be at most {MAX_TEXT} characters.")
        if regex:
            try:
                re.compile(line)
            except re.error as exc:
                raise serializers.ValidationError(f"Not a valid pattern: {line} ({exc}).") from None
    return "\n".join(lines)


def _match(raw: dict) -> str:
    match = raw.get("match") or "text"
    if match not in ("text", "regex"):
        raise serializers.ValidationError('Match must be "text" or "regex".')
    return match


def iface_name(name: str) -> str:
    """IOS short interface name, however it was typed: "gigabitethernet 0/1" → "Gi0/1"."""
    from simulator_core.naming import long_name, short_name
    compact = re.sub(r"\s+", "", name)
    m = re.match(r"^([A-Za-z\-]+)(.*)$", compact)
    if not m:
        return compact
    kind = m.group(1).lower()
    for long_kind in ("FastEthernet", "GigabitEthernet", "TenGigabitEthernet", "Serial", "Port-channel",
                      "Vlan", "Loopback", "Tunnel"):
        if long_kind.lower().startswith(kind) and len(kind) >= 2:
            return short_name(long_kind + m.group(2))
    return short_name(long_name(kind.capitalize() + m.group(2)))


def iface_key(name: str) -> str:
    """Interface name for comparing: "GigabitEthernet0/1", "gi 0/1" → "gi0/1"."""
    return iface_name(name).lower()


def _interface(raw: dict, key: str, label: str, required: bool = True) -> str:
    value = _text(raw, key, label, required=required, limit=40)
    if value and not re.fullmatch(r"[A-Za-z][A-Za-z\-]*\s*\d[\d/.:]*", value):
        raise serializers.ValidationError(f"{label}: give a port name such as Gi0/1, Fa0/24 or Vlan10.")
    return iface_name(value) if value else ""


def _vlan(raw: dict, key: str = "vlan") -> int:
    try:
        vid = int(raw.get(key))
    except (TypeError, ValueError):
        raise serializers.ValidationError("The VLAN must be a number from 1 to 4094.") from None
    if not 1 <= vid <= 4094:
        raise serializers.ValidationError("The VLAN must be a number from 1 to 4094.")
    return vid


def _network(value: str, label: str) -> str:
    try:
        return str(ipaddress.IPv4Network(value, strict=False))
    except ValueError:
        raise serializers.ValidationError(f"{label}: give a network such as 10.0.2.0/24.") from None


def _ipv4(value: str, label: str) -> str:
    try:
        return str(ipaddress.IPv4Address(value))
    except ValueError:
        raise serializers.ValidationError(f"{label} must be an IPv4 address.") from None


def _ipv6_prefixed(text: str, label: str) -> str:
    """``2001:db8:1::10/64`` → ``2001:DB8:1::10/64`` (IOS spelling), or an error."""
    from simulator_core.l3 import ipv6 as V6
    parsed = V6.parse_prefixed(text)
    if parsed is None:
        raise serializers.ValidationError(f"{label}: give the address with its prefix length, "
                                          "e.g. 2001:DB8:1::10/64.")
    return f"{V6.fmt(parsed[0])}/{parsed[1]}"


def _ipv6(text: str, label: str) -> str:
    from simulator_core.l3 import ipv6 as V6
    addr = V6.parse_address(text)
    if addr is None:
        raise serializers.ValidationError(f"{label} must be an IPv6 address.")
    return V6.fmt(addr)


def _host_address(raw: dict, required: bool) -> str:
    address = _text(raw, "address", "The address", required=required)
    if not address:
        return ""
    if ":" in address:
        return _ipv6_prefixed(address, "The address")
    try:
        iface = ipaddress.IPv4Interface(address)
    except ValueError:
        iface = None
    if iface is None or "/" not in address:
        raise serializers.ValidationError("Give the address with its prefix, e.g. 192.168.1.10/24.")
    return str(iface)


def clean_check(raw: Any, devices: dict[str, dict[str, str]]) -> dict[str, Any]:
    """One check as the instructor sent it → its stored form (or an error)."""
    if not isinstance(raw, dict):
        raise serializers.ValidationError("Each check must be an object.")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise serializers.ValidationError(f"Choose a kind of check ({', '.join(KINDS)}).")
    device_id = str(raw.get("device") or "")
    device = devices.get(device_id)
    if device is None:
        raise serializers.ValidationError("Choose a device from the starting lab.")
    allowed = _DEVICE_MODELS[kind]
    if allowed and device["model"] not in allowed:
        raise serializers.ValidationError(_DEVICE_ERRORS[allowed])
    try:
        points = int(raw.get("points", 1))
    except (TypeError, ValueError):
        raise serializers.ValidationError("Points must be a whole number.") from None
    if not 1 <= points <= 100:
        raise serializers.ValidationError("Points must be between 1 and 100.")
    expect = raw.get("expect") or EXPECT[kind][0]
    if expect not in EXPECT[kind]:
        raise serializers.ValidationError(f"Expect one of: {', '.join(EXPECT[kind])}.")
    check_id = str(raw.get("id") or "") or uuid.uuid4().hex[:12]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", check_id):
        raise serializers.ValidationError("Invalid check id.")

    check: dict[str, Any] = {
        "id": check_id, "kind": kind, "device": device_id, "points": points,
        "expect": expect, "label": _text(raw, "label", "The label", required=False),
    }
    hint = _text(raw, "hint", "The hint", required=False, limit=MAX_HINT)
    if hint:
        check["hint"] = hint
    group = " ".join(_text(raw, "group", "The group", required=False, limit=MAX_GROUP).split())
    if group:
        check["group"] = group
        if raw.get("group_all"):
            check["group_all"] = True
    _CLEAN[kind](raw, check, devices)
    return check


def _clean_ping(raw, check, devices):
    target = _text(raw, "target", "The address or name to ping")
    if ":" in target:
        target = _ipv6(target, "The address to ping")
        from simulator_core.l3 import ipv6 as V6
        if V6.is_link_local(V6.parse_address(target)):
            raise serializers.ValidationError("Ping a global IPv6 address, not a link-local one.")
    elif not re.fullmatch(r"[A-Za-z0-9.\-]+", target):
        raise serializers.ValidationError("Ping an IPv4 address or a host name, or an IPv6 address.")
    check["target"] = target


def _clean_show(raw, check, devices):
    command = " ".join(_text(raw, "command", "The command").split())
    if not command.lower().startswith(("show ", "sh ")):
        raise serializers.ValidationError('The command must be a "show" command.')
    check["command"] = command
    match = _match(raw)
    check["text"] = _lines(raw, "text", "The text to look for", regex=match == "regex")
    if match != "text":
        check["match"] = match


def _clean_config(raw, check, devices):
    match = _match(raw)
    check["line"] = _lines(raw, "line", "The configuration line", regex=match == "regex")
    if match != "text":
        check["match"] = match
    section = " ".join(_text(raw, "section", "The section", required=False).split())
    if section:
        check["section"] = section


def _clean_address(raw, check, devices):
    check["address"] = _host_address(raw, required=True)
    gateway = _text(raw, "gateway", "The gateway", required=False)
    if ":" in check["address"]:
        check["gateway"] = _ipv6(gateway, "The gateway") if gateway else ""
    else:
        check["gateway"] = _ipv4(gateway, "The gateway") if gateway else ""


def _clean_ipv6_address(raw, check, devices):
    model = devices[check["device"]]["model"]
    check["interface"] = _interface(raw, "interface", "The port", required=model != "host")
    check["eui64"] = bool(raw.get("eui64"))
    address = _text(raw, "address", "The address")
    from simulator_core.l3 import ipv6 as V6
    bare = V6.parse_address(address)
    if bare is not None and V6.is_link_local(bare):
        address += "/64"                  # a link-local address is given without one
    check["address"] = _ipv6_prefixed(address, "The address")
    addr, plen = V6.parse_prefixed(check["address"])
    if check["eui64"]:
        if plen != 64:
            raise serializers.ValidationError("An EUI-64 address needs a /64 prefix.")
        net = ipaddress.IPv6Network(f"{addr}/64", strict=False)
        check["address"] = f"{V6.fmt(net.network_address)}/64"
    elif V6.is_link_local(addr):
        check["address"] = V6.fmt(addr) + "/64"


def _clean_ra_guard(raw, check, devices):
    check["interface"] = _interface(raw, "interface", "The port")


FHRP_PROTOCOLS = ("hsrp", "vrrp", "glbp")
_FHRP_GROUPS = {"hsrp": (0, 4095), "vrrp": (1, 255), "glbp": (0, 1023)}
_FHRP_ROLES = {"hsrp": ("active", "standby", "listen"), "vrrp": ("master", "backup"),
               "glbp": ("active", "standby", "listen", "avf")}
_FHRP_NAMES = {"hsrp": "HSRP", "vrrp": "VRRP", "glbp": "GLBP"}


REMOTE_PROTOCOLS = ("ssh", "telnet")
_REMOTE_NAMES = {"ssh": "SSH", "telnet": "Telnet"}
# remote_access "via": how the login must have been authenticated (l3/aaa.py)
REMOTE_VIA = ("local", "tacacs", "radius")
_VIA_NAMES = {"local": "the local user database", "tacacs": "TACACS+", "radius": "RADIUS",
              "line": "the line password", "enable": "the enable password", "none": "no authentication"}


def _clean_remote_access(raw, check, devices):
    """From a device, log in to an address over SSH or Telnet (cli/remote.py)."""
    check["protocol"] = _choice(raw, "protocol", REMOTE_PROTOCOLS, "The protocol must be ssh or telnet.")
    check["target"] = _ipv4(_text(raw, "target", "The address to connect to"), "The address to connect to")
    user = _text(raw, "username", "The username", required=check["protocol"] == "ssh", limit=64)
    if user and not re.fullmatch(r"\S+", user):
        raise serializers.ValidationError("The username can't contain spaces.")
    check["username"] = user
    # A lab value the instructor sets for the student to configure; never shown in results.
    check["password"] = _text(raw, "password", "The password", required=False, limit=64)
    privileged = raw.get("privileged") or ""
    if privileged not in YES_NO:
        raise serializers.ValidationError("Privileged must be yes, no or empty.")
    if privileged and check["expect"] == "login":
        check["privileged"] = privileged
    via = raw.get("via") or ""
    if via and via not in REMOTE_VIA:
        raise serializers.ValidationError("Authenticated by must be local, tacacs, radius or empty.")
    if via and check["expect"] == "login":
        check["via"] = via


def _clean_ntp(raw, check, devices):
    """The device's clock is (not) synchronised by NTP, optionally to a given server."""
    server = _text(raw, "server", "The NTP server", required=False)
    check["server"] = _ipv4(server, "The NTP server") if server else ""


def _clean_file(raw, check, devices):
    """The Server appliance holds a file (a backup copied to it), optionally with some lines."""
    from simulator_core.l3.file_server import valid_name
    name = _text(raw, "name", "The file name", limit=64)
    if not valid_name(name):
        raise serializers.ValidationError("The file name: use letters, digits, '.', '_' or '-'.")
    check["name"] = name
    if check["expect"] == "present" and str(raw.get("line") or "").strip():
        match = _match(raw)
        check["line"] = _lines(raw, "line", "The lines to look for", regex=match == "regex")
        if match != "text":
            check["match"] = match


SNMP_VERSIONS = ("2c", "1", "3")
SNMP_LEVELS = ("noauth", "auth", "priv")
SNMP_OBJECTS = ("sysName", "sysLocation", "sysContact")
SNMP_TRAPS = ("coldStart", "linkDown", "linkUp", "authenticationFailure", "ciscoConfigManEvent")
_SNMP_LEVEL_NAMES = {"noauth": "noAuthNoPriv", "auth": "authNoPriv", "priv": "authPriv"}


def _clean_snmp(raw, check, devices):
    """
    From a Server, an SNMP Get to an address answers (optionally with a
    sysName / sysLocation / sysContact) or is refused; or the Server's trap
    receiver got a trap from the address.  The community and the v3
    passwords are lab values the student configures, never shown in results.
    """
    check["target"] = _ipv4(_text(raw, "target", "The agent's address"), "The agent's address")
    if check["expect"] == "trap":
        trap = raw.get("trap") or ""
        if trap and trap not in SNMP_TRAPS:
            raise serializers.ValidationError(f"The trap must be one of: {', '.join(SNMP_TRAPS)}.")
        check["trap"] = trap
        return
    version = _choice(raw, "version", SNMP_VERSIONS, "The SNMP version must be 1, 2c or 3.")
    check["version"] = version
    if version in ("1", "2c"):
        community = _text(raw, "community", "The community", limit=32)
        if any(c.isspace() for c in community):
            raise serializers.ValidationError("The community can't contain spaces.")
        check["community"] = community
    else:
        user = _text(raw, "username", "The v3 user", limit=32)
        if not re.fullmatch(r"[A-Za-z0-9_.@-]+", user):
            raise serializers.ValidationError("The v3 user: letters, digits and . _ @ - only.")
        check["username"] = user
        level = _choice(raw, "level", SNMP_LEVELS, "The security level must be noauth, auth or priv.")
        check["level"] = level
        if level != "noauth":
            check["auth"] = _choice(raw, "auth", ("md5", "sha"), "Authentication must be md5 or sha.")
            check["auth_password"] = _text(raw, "auth_password", "The authentication password", limit=64)
        if level == "priv":
            check["priv"] = _choice(raw, "priv", ("des", "3des", "aes128", "aes192", "aes256"),
                                    "Privacy must be des, 3des or aes128 / 192 / 256.")
            check["priv_password"] = _text(raw, "priv_password", "The privacy password", limit=64)
    obj = raw.get("object") or ""
    if obj and obj not in SNMP_OBJECTS:
        raise serializers.ValidationError("The object must be sysName, sysLocation or sysContact.")
    if check["expect"] == "answers" and obj:
        check["object"] = obj
        value = _text(raw, "value", "The value", required=False)
        if value:
            check["value"] = value


def _clean_fhrp(raw, check, devices):
    check["interface"] = _interface(raw, "interface", "The port")
    proto = _choice(raw, "protocol", FHRP_PROTOCOLS, "The protocol must be hsrp, vrrp or glbp.")
    lo, hi = _FHRP_GROUPS[proto]
    try:
        group = int(raw.get("fhrp_group", lo if proto != "vrrp" else 1))
    except (TypeError, ValueError):
        group = -1
    if not lo <= group <= hi:
        raise serializers.ValidationError(f"The {_FHRP_NAMES[proto]} group must be a number from {lo} to {hi}.")
    if not raw.get("expect") and proto == "vrrp":
        check["expect"] = "master"
    if check["expect"] not in _FHRP_ROLES[proto]:
        raise serializers.ValidationError(
            f"A {_FHRP_NAMES[proto]} router can be: {', '.join(_FHRP_ROLES[proto])}.")
    if proto == "glbp" and devices[check["device"]]["model"] != "router":
        raise serializers.ValidationError("GLBP runs on routers.")
    check["protocol"], check["fhrp_group"] = proto, group
    check["ipv6"] = bool(raw.get("ipv6"))
    if check["ipv6"] and proto == "glbp":
        raise serializers.ValidationError("GLBP is IPv4 only.")
    vip = _text(raw, "virtual_ip", "The virtual address", required=False)
    if vip:
        vip = _ipv6(vip, "The virtual address") if check["ipv6"] else _ipv4(vip, "The virtual address")
    check["virtual_ip"] = vip


def _clean_interface(raw, check, devices):
    check["interface"] = _interface(raw, "interface", "The port")
    status = raw.get("status") or ""
    mode = raw.get("mode") or ""
    if status not in INTERFACE_STATUS:
        raise serializers.ValidationError("Status must be up, down or admin-down.")
    if mode not in INTERFACE_MODES:
        raise serializers.ValidationError("Mode must be access, trunk or routed.")
    if mode and devices[check["device"]]["model"] == "router":
        raise serializers.ValidationError("A switchport mode needs a switch.")
    check["status"], check["mode"] = status, mode
    vlan = raw.get("access_vlan")
    check["access_vlan"] = _vlan(raw, "access_vlan") if vlan not in (None, "") else None
    if check["access_vlan"] is not None and mode not in ("", "access"):
        raise serializers.ValidationError("An access VLAN goes with access mode.")
    ip = _text(raw, "ip", "The address", required=False)
    if ip:
        try:
            check["ip"] = str(ipaddress.IPv4Interface(ip)) if "/" in ip else ""
        except ValueError:
            check["ip"] = ""
        if not check["ip"]:
            raise serializers.ValidationError("Give the address with its prefix, e.g. 10.0.0.1/24.")
    else:
        check["ip"] = ""
    if not (status or mode or check["access_vlan"] or check["ip"]):
        raise serializers.ValidationError("Say what to check: a status, a mode, an access VLAN or an address.")


def _clean_vlan(raw, check, devices):
    check["vlan"] = _vlan(raw)
    check["name"] = _text(raw, "name", "The VLAN name", required=False, limit=32)
    ports = raw.get("ports") or ""
    if isinstance(ports, (list, tuple)):
        ports = ",".join(str(p) for p in ports)
    ports = [p for p in re.split(r"[,\s]+", str(ports).strip()) if p]
    if len(ports) > 48:
        raise serializers.ValidationError("At most 48 ports.")
    check["ports"] = [_interface({"p": port}, "p", "Each port") for port in ports]
    if check["expect"] == "absent" and (check["name"] or ports):
        raise serializers.ValidationError("A VLAN that must not exist has no name or ports to check.")


def _clean_route(raw, check, devices):
    prefix = _text(raw, "prefix", "The network")
    ipv6 = ":" in prefix
    if ipv6:
        # Stored as IOS prints it: 2001:DB8:3::/64.
        text = _ipv6_prefixed(prefix, "The network")
        net = ipaddress.IPv6Network(text, strict=False)
        from simulator_core.l3 import ipv6 as V6
        check["prefix"] = f"{V6.fmt(net.network_address)}/{net.prefixlen}"
    else:
        check["prefix"] = _network(prefix, "The network")
    source = raw.get("source") or "any"
    if source not in ROUTE_SOURCES:
        raise serializers.ValidationError(
            "The route source must be any, connected, static, ospf, ospf_intra, ospf_inter, ospf_external "
            "or ospf_nssa.")
    check["source"] = source
    next_hop = _text(raw, "next_hop", "The next hop", required=False)
    if not next_hop:
        check["next_hop"] = ""
    elif ipv6:
        check["next_hop"] = _ipv6(next_hop, "The next hop")
    elif ":" in next_hop:
        raise serializers.ValidationError("An IPv4 network needs an IPv4 next hop.")
    else:
        check["next_hop"] = _ipv4(next_hop, "The next hop")


def _clean_neighbor(raw, check, devices):
    neighbor = str(raw.get("neighbor") or "")
    if neighbor not in devices or neighbor == check["device"]:
        raise serializers.ValidationError("Choose the neighbor from the other devices in the starting lab.")
    check["neighbor"] = neighbor
    check["interface"] = _interface(raw, "interface", "The local port", required=False)


def _clean_stp_root(raw, check, devices):
    check["vlan"] = _vlan(raw)


def _clean_dhcp(raw, check, devices):
    subnet = _text(raw, "subnet", "The subnet", required=False)
    check["subnet"] = _network(subnet, "The subnet") if subnet else ""
    gateway = _text(raw, "gateway", "The gateway", required=False)
    check["gateway"] = _ipv4(gateway, "The gateway") if gateway else ""


def _area(value: str) -> str:
    """An OSPF area as typed: a number (0-4294967295) or dotted (0.0.0.1)."""
    value = value.strip()
    if value.isdigit() and int(value) <= 0xFFFFFFFF:
        return str(int(value))
    try:
        return str(ipaddress.IPv4Address(value))
    except ValueError:
        raise serializers.ValidationError("The area must be a number such as 0 or 1, or dotted like 0.0.0.1.") from None


def _choice(raw: dict, key: str, options: tuple, message: str) -> str:
    value = raw.get(key) or options[0]
    if value not in options:
        raise serializers.ValidationError(message)
    return value


def _clean_ospf_neighbor(raw, check, devices):
    neighbor = str(raw.get("neighbor") or "")
    if neighbor not in devices or neighbor == check["device"]:
        raise serializers.ValidationError("Choose the neighbor from the other devices in the starting lab.")
    if devices[neighbor]["model"] not in ("router", "switch"):
        raise serializers.ValidationError("An OSPF neighbor is a router or a multilayer switch.")
    check["neighbor"] = neighbor
    check["interface"] = _interface(raw, "interface", "The local port", required=False)
    check["state"] = _choice(raw, "state", OSPF_STATES,
                             "The state must be full, 2way, exstart or any.")
    check["ipv6"] = bool(raw.get("ipv6"))


def _clean_ospf_interface(raw, check, devices):
    check["interface"] = _interface(raw, "interface", "The port")
    area = _text(raw, "area", "The area", required=False, limit=15)
    check["area"] = _area(area) if area else ""
    cost = raw.get("cost")
    if cost in (None, ""):
        check["cost"] = None
    else:
        try:
            check["cost"] = int(cost)
        except (TypeError, ValueError):
            raise serializers.ValidationError("The cost must be a number from 1 to 65535.") from None
        if not 1 <= check["cost"] <= 65535:
            raise serializers.ValidationError("The cost must be a number from 1 to 65535.")
    check["role"] = _choice(raw, "role", OSPF_ROLES, "The role must be DR, BDR, DROTHER or P2P.")
    check["passive"] = _choice(raw, "passive", YES_NO, "Passive must be yes or no.")
    check["network"] = _choice(raw, "network", OSPF_NETWORKS,
                               "The network type must be broadcast or point-to-point.")
    check["ipv6"] = bool(raw.get("ipv6"))
    if not (check["area"] or check["cost"] or check["role"] or check["passive"] or check["network"]):
        raise serializers.ValidationError(
            "Say what to check: the area, cost, DR/BDR role, passive or network type.")


def _clean_ospf_router(raw, check, devices):
    rid = _text(raw, "router_id", "The router ID", required=False)
    check["router_id"] = _ipv4(rid, "The router ID") if rid else ""
    check["abr"] = _choice(raw, "abr", YES_NO, "ABR must be yes or no.")
    check["asbr"] = _choice(raw, "asbr", YES_NO, "ASBR must be yes or no.")
    check["ipv6"] = bool(raw.get("ipv6"))
    if not (check["router_id"] or check["abr"] or check["asbr"]):
        raise serializers.ValidationError("Say what to check: the router ID, ABR or ASBR.")


def _clean_acl(raw, check, devices):
    check["interface"] = _interface(raw, "interface", "The port")
    check["direction"] = _choice(raw, "direction", ACL_DIRECTIONS, "The direction must be in or out.")
    check["protocol"] = _choice(raw, "protocol", ACL_PROTOCOLS,
                                "The protocol must be ip, icmp, tcp or udp.")
    check["src"] = _ipv4(_text(raw, "src", "The source address"), "The source address")
    check["dst"] = _ipv4(_text(raw, "dst", "The destination address"), "The destination address")
    port = raw.get("port")
    if port in (None, "") or check["protocol"] not in ("tcp", "udp"):
        check["port"] = None
    else:
        try:
            check["port"] = int(port)
        except (TypeError, ValueError):
            raise serializers.ValidationError("The port must be a number from 1 to 65535.") from None
        if not 1 <= check["port"] <= 65535:
            raise serializers.ValidationError("The port must be a number from 1 to 65535.")


def _clean_nat(raw, check, devices):
    check["protocol"] = _choice(raw, "protocol", ACL_PROTOCOLS,
                                "The protocol must be ip, icmp, tcp or udp.")
    check["src"] = _ipv4(_text(raw, "src", "The inside address"), "The inside address")
    check["dst"] = _ipv4(_text(raw, "dst", "The outside address"), "The outside address")
    port = raw.get("port")
    if port in (None, "") or check["protocol"] not in ("tcp", "udp"):
        check["port"] = None
    else:
        try:
            check["port"] = int(port)
        except (TypeError, ValueError):
            raise serializers.ValidationError("The port must be a number from 1 to 65535.") from None
        if not 1 <= check["port"] <= 65535:
            raise serializers.ValidationError("The port must be a number from 1 to 65535.")
    glob = _text(raw, "global_ip", "The translated address", required=False)
    check["global_ip"] = _ipv4(glob, "The translated address") if glob else ""
    if check["expect"] == "untranslated":
        check["global_ip"] = ""


_CLEAN: dict[str, Callable[[dict, dict, dict], None]] = {
    "ping": _clean_ping, "show": _clean_show, "config": _clean_config, "address": _clean_address,
    "interface": _clean_interface, "vlan": _clean_vlan, "route": _clean_route,
    "neighbor": _clean_neighbor, "stp_root": _clean_stp_root, "dhcp": _clean_dhcp,
    "ospf_neighbor": _clean_ospf_neighbor, "ospf_interface": _clean_ospf_interface,
    "ospf_router": _clean_ospf_router, "acl": _clean_acl, "nat": _clean_nat,
    "ipv6_address": _clean_ipv6_address,
    "ra_guard": _clean_ra_guard,
    "fhrp": _clean_fhrp,
    "remote_access": _clean_remote_access,
    "ntp": _clean_ntp,
    "file": _clean_file,
    "snmp": _clean_snmp,
}


def clean_checks(raw: Any, canvas: dict | None) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise serializers.ValidationError("Checks must be a list.")
    if len(raw) > MAX_CHECKS:
        raise serializers.ValidationError(f"An assignment can have at most {MAX_CHECKS} checks.")
    devices = {d["id"]: d for d in canvas_devices(canvas)}
    cleaned, seen = [], set()
    for n, item in enumerate(raw, start=1):
        try:
            check = clean_check(item, devices)
        except serializers.ValidationError as exc:
            detail = exc.detail[0] if isinstance(exc.detail, list) else exc.detail
            raise serializers.ValidationError(f"Check {n}: {detail}") from None
        if check["id"] in seen:
            check["id"] = uuid.uuid4().hex[:12]
        seen.add(check["id"])
        cleaned.append(check)
    # A group is all-or-nothing when any of its checks says so.
    all_groups = {c["group"] for c in cleaned if c.get("group_all")}
    for check in cleaned:
        if check.get("group") in all_groups:
            check["group_all"] = True
    return cleaned


# ── Descriptions ─────────────────────────────────────────────────────────────

def _quote_lines(text: str) -> str:
    return " and ".join(f"“{l}”" for l in text.splitlines())


def describe(check: dict, hostnames: dict[str, str]) -> str:
    """What the check looks for, in words (used when it has no label)."""
    name = hostnames.get(check["device"], check["device"])
    kind, expect = check["kind"], check.get("expect")
    if kind == "ping":
        verb = "can ping" if expect == "reach" else "can't ping"
        return f"{name} {verb} {check['target']}"
    if kind == "show":
        verb = "shows" if expect == "contains" else "doesn't show"
        what = "the pattern " if check.get("match") == "regex" else ""
        return f"“{check['command']}” on {name} {verb} {what}{_quote_lines(check['text'])}"
    if kind == "config":
        verb = "has" if expect == "present" else "doesn't have"
        where = f" under “{check['section']}”" if check.get("section") else ""
        return f"{name}'s configuration {verb} {_quote_lines(check['line'])}{where}"
    if kind == "ra_guard":
        if expect == "blocks":
            return f"{check['interface']} on {name} blocks router advertisements (RA guard)"
        return f"{check['interface']} on {name} lets router advertisements through"
    if kind == "remote_access":
        proto = _REMOTE_NAMES[check["protocol"]]
        who = f" as {check['username']}" if check.get("username") else ""
        if expect == "refused":
            return f"{name} can't log in to {check['target']} with {proto}{who}"
        level = {"yes": " at privileged EXEC (#)", "no": " at user EXEC (>)"}.get(check.get("privileged", ""), "")
        via = f", authenticated by {_VIA_NAMES[check['via']]}" if check.get("via") else ""
        return f"{name} can log in to {check['target']} with {proto}{who}{level}{via}"
    if kind == "ntp":
        if expect == "unsynced":
            return f"{name}'s clock is not synchronised by NTP"
        to = f" to {check['server']}" if check.get("server") else ""
        return f"{name}'s clock is synchronised by NTP{to}"
    if kind == "snmp":
        if expect == "trap":
            what = f"a {check['trap']} trap" if check.get("trap") else "a trap or inform"
            return f"{name} receives {what} from {check['target']}"
        how = f"SNMPv{check['version']}"
        if check["version"] == "3":
            how += f" as {check['username']} ({_SNMP_LEVEL_NAMES[check['level']]})"
        if expect == "refused":
            return f"{name} gets no SNMP answer from {check['target']} with {how}"
        text = f"{name} gets an SNMP answer from {check['target']} with {how}"
        if check.get("object"):
            text += f": {check['object']}" + (f" “{check['value']}”" if check.get("value") else "")
        return text
    if kind == "file":
        if expect == "absent":
            return f"{name} has no file “{check['name']}”"
        lines = f" containing {_quote_lines(check['line'])}" if check.get("line") else ""
        return f"{name} has the file “{check['name']}”{lines}"
    if kind == "fhrp":
        proto = _FHRP_NAMES[check["protocol"]] + ("v6" if check.get("ipv6") and check["protocol"] == "hsrp" else "")
        role = {"active": "the active router", "standby": "the standby router", "listen": "a listening router",
                "master": "the master", "backup": "a backup", "avf": "a forwarder (AVF)"}[expect]
        if check["protocol"] == "glbp" and expect in ("active", "standby"):
            role = f"the {expect} virtual gateway (AVG)" if expect == "active" else "the standby virtual gateway"
        text = f"{name} is {role} for {proto} group {check['fhrp_group']} on {check['interface']}"
        if check.get("virtual_ip"):
            text += f" ({check['virtual_ip']})"
        return text
    if kind == "ipv6_address":
        where = f"{check['interface']} on {name}" if check.get("interface") else name
        what = (f"an EUI-64 address in {check['address']}" if check.get("eui64")
                else f"IPv6 address {check['address']}")
        return f"{where} {'has' if expect == 'present' else 'does not have'} {what}"
    if kind == "address":
        text = f"{name} has address {check['address']}"
        if check.get("gateway"):
            text += f" and gateway {check['gateway']}"
        return text
    if kind == "interface":
        parts = []
        if check.get("status"):
            parts.append({"up": "is up", "down": "is down", "admin-down": "is shut down"}[check["status"]])
        if check.get("mode"):
            parts.append(f"is {'an' if check['mode'] == 'access' else 'a'} {check['mode']} port")
        if check.get("access_vlan"):
            parts.append(f"is in VLAN {check['access_vlan']}")
        if check.get("ip"):
            parts.append(f"has address {check['ip']}")
        return f"{check['interface']} on {name} " + ", ".join(parts)
    if kind == "vlan":
        if expect == "absent":
            return f"{name} has no VLAN {check['vlan']}"
        text = f"{name} has VLAN {check['vlan']}"
        if check.get("name"):
            text += f" named {check['name']}"
        if check.get("ports"):
            text += f" on {', '.join(check['ports'])}"
        return text
    if kind == "route":
        text = f"{name} {'has' if expect == 'present' else 'has no'} "
        text += _ROUTE_SOURCE_WORDS.get(check.get("source"), "")
        text += f"route to {check['prefix']}"
        if check.get("next_hop"):
            text += f" via {check['next_hop']}"
        return text
    if kind == "neighbor":
        other = hostnames.get(check["neighbor"], check["neighbor"])
        verb = "sees" if expect == "present" else "doesn't see"
        where = f" on {check['interface']}" if check.get("interface") else ""
        return f"{name} {verb} {other} by CDP{where}"
    ospf = "OSPFv3" if check.get("ipv6") else "OSPF"
    if kind == "ospf_neighbor":
        other = hostnames.get(check["neighbor"], check["neighbor"])
        state = {"full": "a FULL", "2way": "a 2WAY",
                 "exstart": "a stuck (EXSTART/EXCHANGE)"}.get(check.get("state"), "an")
        where = f" on {check['interface']}" if check.get("interface") else ""
        if expect == "absent":
            return f"{name} has no {ospf} adjacency with {other}{where}"
        return f"{name} has {state} {ospf} adjacency with {other}{where}"
    if kind == "ospf_interface":
        parts = []
        if check.get("area"):
            parts.append(f"is in {ospf} area {check['area']}")
        if check.get("cost"):
            parts.append(f"has {ospf} cost {check['cost']}")
        if check.get("role"):
            parts.append(f"is a point-to-point {ospf} link" if check["role"] == "P2P"
                         else f"is the {check['role']}" if check["role"] != "DROTHER" else "is a DROTHER")
        if check.get("passive"):
            parts.append("is passive" if check["passive"] == "yes" else "is not passive")
        if check.get("network"):
            parts.append(f"is {ospf} network type {check['network']}")
        return f"{check['interface']} on {name} " + ", ".join(parts)
    if kind == "ospf_router":
        parts = []
        if check.get("router_id"):
            parts.append(f"has {ospf} router ID {check['router_id']}")
        if check.get("abr"):
            parts.append("is an area border router" if check["abr"] == "yes" else "is not an ABR")
        if check.get("asbr"):
            parts.append("is an AS boundary router" if check["asbr"] == "yes" else "is not an ASBR")
        return f"{name} " + ", ".join(parts)
    if kind == "acl":
        return (f"{check['interface']} on {name} {'permits' if expect == 'permit' else 'denies'} "
                f"{acl_flow_text(check)} {'inbound' if check['direction'] == 'in' else 'outbound'}")
    if kind == "nat":
        if expect == "untranslated":
            return f"{name} doesn't translate {acl_flow_text(check)}"
        return (f"{name} translates {acl_flow_text(check)}"
                + (f" to {check['global_ip']}" if check.get("global_ip") else ""))
    if kind == "stp_root":
        verb = "is" if expect == "root" else "isn't"
        return f"{name} {verb} the spanning-tree root for VLAN {check['vlan']}"
    # dhcp
    text = f"{name} gets an address by DHCP"
    if check.get("subnet"):
        text += f" in {check['subnet']}"
    if check.get("gateway"):
        text += f" with gateway {check['gateway']}"
    return text


def public_checks(checks: list[dict], canvas: dict | None) -> list[dict[str, Any]]:
    """What a student sees of the checks: label (or description), points, hint and group."""
    hostnames = {d["id"]: d["hostname"] for d in canvas_devices(canvas)}
    shown = []
    for c in checks:
        item = {"id": c["id"], "label": c.get("label") or describe(c, hostnames), "points": c["points"]}
        for key in ("hint", "group", "group_all"):
            if c.get(key):
                item[key] = c[key]
        shown.append(item)
    return shown


# ── Saved canvas → lab document ──────────────────────────────────────────────

class LabError(Exception):
    """The saved lab can't be started (shown to the student)."""


def lab_document(canvas: dict | None) -> dict[str, Any]:
    """
    A saved workspace canvas as the topology document Start sends
    (the web app's convertFlowToTopology): each device with its saved
    state, each cable between the ports chosen for it.
    """
    nodes, links = [], []
    for node in (canvas or {}).get("nodes", []) or []:
        data = node.get("data") or {}
        node_id = str(node.get("id") or "")
        if not node_id:
            continue
        model = data.get("model") or "host"
        first: dict[str, Any] = {"name": "eth0" if model == "host" else "Gi0/0"}
        ip = str(data.get("ip") or "").strip()
        if "/" in ip:
            first["ip"] = ip
        if data.get("gateway"):
            first["gateway"] = str(data["gateway"]).strip()
        if data.get("dns") and model == "host":
            first["dns"] = str(data["dns"]).strip()
        doc_node: dict[str, Any] = {
            "id": node_id, "model": model,
            "hostname": data.get("hostname") or node_id,
            "catalogId": data.get("catalogId"),
            "interfaces": [first],
        }
        if data.get("config"):
            doc_node["config"] = data["config"]
        if data.get("dhcp") and model == "host":
            doc_node["dhcp"] = True
        nodes.append(doc_node)
    if not nodes:
        raise LabError("The lab has no devices.")
    names = {n["id"]: n["hostname"] for n in nodes}
    for edge in (canvas or {}).get("edges", []) or []:
        data = edge.get("data") or {}
        source, target = str(edge.get("source") or ""), str(edge.get("target") or "")
        if source not in names or target not in names:
            continue
        if not data.get("ifaceA") or not data.get("ifaceB"):
            raise LabError(f"The cable between {names[source]} and {names[target]} has no ports. "
                           "Open the lab in the workspace and save it again.")
        links.append({
            "id": str(edge.get("id") or uuid.uuid4().hex),
            "device_a": source, "interface_a": str(data["ifaceA"]),
            "device_b": target, "interface_b": str(data["ifaceB"]),
        })
    return {"nodes": nodes, "links": links}


# ── Running ──────────────────────────────────────────────────────────────────

_SUCCESS = re.compile(r"Success rate is (\d+) percent \((\d+)/(\d+)\)")
# "C   10.0.0.0/24 ...", "O IA  10.1.0.0/24 [110/3] via ...", "O*E2  0.0.0.0/0 ..."
_ROUTE = re.compile(r"^([A-Za-z]{1,2})\*?(?: ?(IA|E1|E2|N1|N2))?\s+(\d+\.\d+\.\d+\.\d+/\d+)(.*)$")
# An equal-cost path of the route above: "                [110/3] via 10.0.13.3, ..."
_MORE_PATH = re.compile(r"^\s+\[\d+/\d+\] via (\d+\.\d+\.\d+\.\d+)")
_VIA = re.compile(r"via (\d+\.\d+\.\d+\.\d+)")
_ROUTE_CODES = {"C": "connected", "L": "local", "S": "static", "O": "ospf_intra"}
_OSPF_SUBCODES = {"IA": "ospf_inter", "E1": "ospf_external", "E2": "ospf_external",
                  "N1": "ospf_nssa", "N2": "ospf_nssa"}


def _first_error(output: str) -> str:
    line = next((l.strip() for l in output.splitlines() if l.strip().startswith("%")), "")
    return line.lstrip("% ").strip()


def _norm(line: str) -> str:
    return " ".join(line.split()).lower()


def _found(pattern: str, haystack: list[str] | str, regex: bool, whole_line: bool) -> bool:
    """Is *pattern* in the output (text) or among the lines (config)?"""
    if regex:
        flags = re.IGNORECASE | re.MULTILINE
        if isinstance(haystack, str):
            return re.search(pattern, haystack, flags) is not None
        return any(re.search(pattern, l, flags) for l in haystack)
    if isinstance(haystack, str):
        return _norm(pattern) in _norm(haystack)
    if whole_line:
        return _norm(pattern) in {_norm(l) for l in haystack}
    return any(_norm(pattern) in _norm(l) for l in haystack)


def _all_or_none(patterns: list[str], found: Callable[[str], bool], expect_found: bool) -> tuple[bool, str]:
    hits = [p for p in patterns if found(p)]
    if expect_found:
        missing = [p for p in patterns if p not in hits]
        if not missing:
            return True, "Found" if len(patterns) == 1 else f"All {len(patterns)} found"
        return False, "Not found" if len(patterns) == 1 else f"Not found: {missing[0]}"
    if not hits:
        return True, "Not found"
    return False, "Found" if len(patterns) == 1 else f"Found: {hits[0]}"


def config_sections(running: str) -> list[tuple[str, list[str]]]:
    """
    The running-config as (top-level line, its indented lines), in order.
    "!" separators and the banner lines around it are left out.
    """
    sections: list[tuple[str, list[str]]] = []
    for raw in running.splitlines():
        if not raw.strip() or raw.strip() == "!":
            continue
        if raw[:1].isspace():
            if sections:
                sections[-1][1].append(raw.strip())
        else:
            sections.append((raw.strip(), []))
    return sections


def _section_key(header: str) -> str:
    """Compare section headers with interface names in any spelling."""
    words = header.split()
    if len(words) >= 2 and words[0].lower().startswith("int"):
        return "interface " + iface_key("".join(words[1:]))
    return _norm(header)


def _device_iface(device, name: str):
    """The device's interface called *name* (any spelling), or None."""
    wanted = iface_key(name)
    return next((iface for key, iface in device.interfaces.items() if iface_key(key) == wanted), None)


def _iface_status(iface) -> str:
    from simulator_core.types import InterfaceState
    if iface.admin_state != InterfaceState.UP:
        return "admin-down"
    if getattr(iface, "err_disabled", None):
        return "err-disabled"
    return "up" if iface.oper_state == InterfaceState.UP else "down"


def _iface_mode(device, iface) -> str:
    if device.model.value == "router" or getattr(iface, "is_routed_port", False):
        return "routed"
    if re.match(r"(?i)^vlan\d", iface.name):
        return "svi"
    if iface.switchport_mode == "trunk" or getattr(iface, "dtp_trunking", False):
        return "trunk"
    return "access"


def _run_ping(ctx, check):
    out = adapter.run_device_command(ctx.session, check["device"], f"ping {check['target']}")
    m = _SUCCESS.search(out)
    received, sent = (int(m.group(2)), int(m.group(3))) if m else (0, 0)
    detail = f"{received} of {sent} replies" if m else (_first_error(out) or "No reply")
    return (received > 0) == (check["expect"] == "reach"), detail


def _run_show(ctx, check):
    out = adapter.run_device_command(ctx.session, check["device"], check["command"])
    if out.lstrip().startswith(("% Invalid", "% Incomplete", "% Ambiguous")):
        return False, "The command isn't valid on this device."
    regex = check.get("match") == "regex"
    return _all_or_none(check["text"].splitlines(), lambda p: _found(p, out, regex, False),
                        check["expect"] == "contains")


def _run_config(ctx, check):
    out = adapter.run_device_command(ctx.session, check["device"], "show running-config")
    sections = config_sections(out)
    if check.get("section"):
        wanted = _section_key(check["section"])
        blocks = [lines for header, lines in sections if _section_key(header) == wanted]
        if not blocks:
            present = check["expect"] == "present"
            return not present, f"No “{check['section']}” section"
        lines = [l for block in blocks for l in block]
    else:
        lines = [l for header, block in sections for l in [header, *block]]
    regex = check.get("match") == "regex"
    passed, detail = _all_or_none(check["line"].splitlines(), lambda p: _found(p, lines, regex, True),
                                  check["expect"] == "present")
    return passed, detail.replace("Found", "Line found").replace("Not found", "Line not found") \
        if len(check["line"].splitlines()) == 1 else detail


def _run_address(ctx, check):
    state = adapter.get_device_state(ctx.session, check["device"])
    iface = next(iter(state.get("interfaces", {}).values()), {})
    if ":" in check["address"]:
        v6 = iface.get("ipv6") or {}
        have = v6.get("addresses") or []
        have_gw = v6.get("gateway")
        ok = check["address"] in have and (not check.get("gateway") or have_gw == check["gateway"])
        detail = f"IPv6 address {', '.join(have) or 'not set'}"
        if check.get("gateway"):
            detail += f", gateway {have_gw or 'not set'}"
        return ok, detail
    have_ip, have_gw = iface.get("ip"), iface.get("gateway")
    ok = have_ip == check["address"] and (not check.get("gateway") or have_gw == check["gateway"])
    detail = f"Address {have_ip or 'not set'}"
    if check.get("gateway"):
        detail += f", gateway {have_gw or 'not set'}"
    return ok, detail


def _run_ra_guard(ctx, check):
    """Whether RA guard drops router advertisements arriving on the switch port."""
    from simulator_core.l2 import raguard as RG
    device = ctx.devices[check["device"]]
    iface = _device_iface(device, check["interface"])
    if iface is None:
        return False, f"{ctx.name(check['device'])} has no port {check['interface']}."
    switch = ctx.session.simulation._switches.get(check["device"])
    st = RG.peek(switch)
    policy = st.policy_for(iface.name) if st is not None else None
    if policy is None:
        blocks, detail = False, "No RA guard policy on this port"
    else:
        blocks = policy.blocks
        detail = (f"Policy {policy.name}, device-role {policy.device_role}"
                  + (", trusted port" if policy.trusted else ""))
    return blocks == (check["expect"] == "blocks"), detail


def _run_fhrp(ctx, check):
    """The device's role in a first hop redundancy group (l3/fhrp.py)."""
    from simulator_core.l3 import fhrp as F
    device = ctx.devices[check["device"]]
    iface = _device_iface(device, check["interface"])
    if iface is None:
        return False, f"{ctx.name(check['device'])} has no port {check['interface']}."
    sim = ctx.session.simulation
    owner = sim._routers.get(check["device"]) or sim._switches.get(check["device"])
    st = F.peek(owner) if owner is not None else None
    proto, name = check["protocol"], _FHRP_NAMES[check["protocol"]]
    number = check["fhrp_group"]
    g = st.find(proto, iface.name, number, 6 if check.get("ipv6") else 4) if st is not None else None
    if g is None:
        return False, f"No {name} group {number} on {check['interface']}"
    vip = g.virtual_ip
    shown = _addr_text(vip) if vip is not None else "no virtual address"
    detail = f"{name} group {number} is {g.state}, priority {F.effective_priority(owner, st, g)}, {shown}"
    expect = check["expect"]
    if expect == "avf":
        n = sum(1 for f in g.forwarders.values() if f.state == F.ACTIVE)
        ok = n > 0
        detail += f", forwarding for {n} virtual MAC{'s' if n != 1 else ''}"
    else:
        ok = g.state.lower() == expect
    if ok and check.get("virtual_ip"):
        wanted = ipaddress.ip_address(check["virtual_ip"])
        ok = vip == wanted or wanted in g.virtual_addresses()
    return ok, detail


def _run_remote_access(ctx, check):
    """
    Log in from the device as a student would (ssh -l / telnet), then close
    the session, so later checks see the lab as it was.
    """
    from simulator_core.cli import CLISession
    from simulator_core.cli.engine import CLIMode
    from simulator_core.types import DeviceModel
    sim = ctx.session.simulation
    client = CLISession(device_id=check["device"], simulation=sim)
    client._session_started = True
    if sim.topology.devices[check["device"]].model != DeviceModel.HOST:
        client.mode = CLIMode.PRIV_EXEC
    proto, target = check["protocol"], check["target"]
    name = _REMOTE_NAMES[proto]
    try:
        if proto == "ssh":
            out = client.execute(f"ssh -l {check['username']} {target}")
        else:
            out = client.execute(f"telnet {target}")
        tries = 0
        while client.remote is not None and client.active().pending_input is not None and tries < 3:
            tries += 1
            wanted = client.active().pending_input
            if wanted == "login_user" and check.get("username"):
                out += "\n" + client.execute(check["username"])
            elif wanted == "login_pw":
                out += "\n" + client.execute(check.get("password", ""))
            else:
                break
        session = client.active()
        logged_in = client.remote is not None and session.pending_input is None
        if logged_in:
            prompt = session.prompt()
            privileged = session.mode == CLIMode.PRIV_EXEC
            detail = f"Logged in with {name} ({prompt})"
            ok = check["expect"] == "login"
            wanted = check.get("privileged", "")
            if ok and wanted:
                ok = privileged == (wanted == "yes")
            if check.get("via"):
                via, server = _login_via(session)
                detail += f", authenticated by {_VIA_NAMES.get(via, via)}{f' {server}' if server else ''}"
                ok = ok and via == check["via"]
            return ok, detail
        if client.remote is not None or any(
                text in out for text in ("% Authentication failed", "% Bad passwords", "% Login invalid")):
            detail = "The login was refused (wrong username or password)"
        else:
            error = next((line.strip() for line in out.splitlines()
                          if line.strip().startswith(("%", "Password required"))), "")
            detail = error.lstrip("% ") or f"The {name} connection failed"
        return check["expect"] == "refused", detail
    finally:
        client.close()


def _login_via(session) -> tuple[str, str]:
    """(how a vty login was authenticated, the AAA server that answered)."""
    result = session._aaa_result
    if result is not None:
        return result.method, result.server
    line = session._line_config()
    return ("local" if line is not None and line.login_local else "line"), ""


# Lab time an NTP check waits for a clock to synchronise (polls every 64 s).
NTP_WAIT_SECONDS = 300
NTP_STEP_SECONDS = 64


def _run_ntp(ctx, check):
    """
    NTP needs a few polls: the check lets lab time pass on a private copy
    (``copy_session``) until the clock synchronises or 5 minutes go by.
    """
    from simulator_core.l3 import ntp as N
    session = copy_session(ctx.session)
    sim = session.simulation
    device_id = check["device"]

    def owner():
        return sim._routers.get(device_id) or sim._switches.get(device_id)

    waited = 0
    while not (owner() is not None and N.synchronized(owner())) and waited < NTP_WAIT_SECONDS:
        sim.advance_time(NTP_STEP_SECONDS)
        waited += NTP_STEP_SECONDS
    dev = owner()
    if dev is None:
        return check["expect"] == "unsynced", "Not a router or switch"
    config = dev._device.config
    if not N.synchronized(dev):
        if not config.ntp_servers:
            detail = "No NTP server configured"
        else:
            servers = ", ".join(a for a, _p in config.ntp_servers)
            detail = f"Not synchronised (no usable reply from {servers})"
        return check["expect"] == "unsynced", detail
    reference = N.reference(dev) or ""
    detail = f"Synchronised to {reference}, stratum {N.stratum(dev)}"
    if N.is_master(config) and reference == N.MASTER_REFERENCE:
        detail = f"Its own reference clock (ntp master), stratum {N.stratum(dev)}"
    ok = check["expect"] == "synced"
    if ok and check.get("server"):
        ok = reference == check["server"]
    return ok, detail


def _addr_text(addr) -> str:
    from simulator_core.l3 import ipv6 as V6
    return V6.fmt(addr) if isinstance(addr, ipaddress.IPv6Address) else str(addr)


def _run_ipv6_address(ctx, check):
    from simulator_core.l3 import ipv6 as V6
    device = ctx.devices[check["device"]]
    if check.get("interface"):
        iface = _device_iface(device, check["interface"])
        if iface is None:
            return False, f"{ctx.name(check['device'])} has no port {check['interface']}."
    else:
        iface = next((i for i in device.interfaces.values()
                      if not (i.is_loopback or i.is_svi or i.is_subinterface)), None)
        if iface is None:
            return False, "No network port"
    addr, plen = V6.parse_prefixed(check["address"])
    ll = V6.link_local(iface)
    have = V6.global_addresses(iface)
    if check.get("eui64"):
        wanted = V6.eui64_address(ipaddress.IPv6Network(check["address"]), iface.mac)
        found = any(a.address == wanted and a.prefix_len == 64 for a in have)
    elif V6.is_link_local(addr):
        found = ll == addr
    else:
        found = any(a.address == addr and a.prefix_len == plen for a in have)
    shown = [f"{V6.fmt(a.address)}/{a.prefix_len}" for a in have]
    if ll is not None:
        shown.insert(0, f"{V6.fmt(ll)} (link-local)")
    detail = "IPv6 " + (", ".join(shown) if shown else "not enabled")
    return found == (check["expect"] == "present"), detail


def _run_interface(ctx, check):
    device = ctx.devices[check["device"]]
    iface = _device_iface(device, check["interface"])
    if iface is None:
        return False, f"{ctx.name(check['device'])} has no port {check['interface']}."
    status, mode = _iface_status(iface), _iface_mode(device, iface)
    ip = str(iface.ip_config) if iface.ip_config else ""
    problems, facts = [], [status]
    if check.get("status"):
        if check["status"] == "down" and status != "up":
            pass
        elif status != check["status"]:
            problems.append(f"it is {status}")
    if check.get("mode"):
        facts.append(mode)
        if mode != check["mode"]:
            problems.append(f"it is {'an' if mode == 'access' else 'a'} {mode} port")
    if check.get("access_vlan") is not None:
        facts.append(f"VLAN {iface.vlan}")
        if mode != "access" or iface.vlan != check["access_vlan"]:
            problems.append(f"its access VLAN is {iface.vlan}" if mode == "access" else f"it is a {mode} port")
    if check.get("ip"):
        facts.append(ip or "no address")
        if ip != check["ip"]:
            problems.append(f"its address is {ip or 'not set'}")
    if problems:
        return False, "No: " + "; ".join(dict.fromkeys(problems)) + "."
    text = ", ".join(facts)
    return True, text[:1].upper() + text[1:]


def _run_vlan(ctx, check):
    switch = ctx.session.simulation.get_switch(check["device"])
    vlans = switch.vlans
    vid = check["vlan"]
    if check["expect"] == "absent":
        return vid not in vlans, "Not there" if vid not in vlans else f"VLAN {vid} exists"
    if vid not in vlans:
        return False, f"VLAN {vid} doesn't exist"
    problems = []
    if check.get("name") and vlans[vid].lower() != check["name"].lower():
        problems.append(f"it is named {vlans[vid]}")
    device = ctx.devices[check["device"]]
    for port in check.get("ports") or []:
        iface = _device_iface(device, port)
        if iface is None:
            problems.append(f"there is no port {port}")
        elif _iface_mode(device, iface) != "access" or iface.vlan != vid:
            problems.append(f"{port} isn't an access port in it")
    if problems:
        return False, "No: " + "; ".join(problems[:3]) + "."
    return True, f"VLAN {vid} {vlans[vid]}"


def _routes(output: str) -> list[dict[str, str]]:
    routes = []
    for line in output.splitlines():
        m = _ROUTE.match(line)
        if not m:
            more = _MORE_PATH.match(line)
            if more and routes:
                routes.append({**routes[-1], "next_hop": more.group(1)})
            continue
        via = _VIA.search(m.group(4))
        source = _ROUTE_CODES.get(m.group(1).upper(), m.group(1))
        if m.group(2):
            source = _OSPF_SUBCODES.get(m.group(2), source)
        routes.append({
            "source": source,
            "prefix": str(ipaddress.IPv4Network(m.group(3), strict=False)),
            "next_hop": via.group(1) if via else "",
        })
    return routes


def _source_ok(wanted: str, source: str) -> bool:
    return wanted in ("any", source) or (wanted == "ospf" and source.startswith("ospf"))


_SOURCE_NAMES = {"ospf_intra": "OSPF intra-area", "ospf_inter": "OSPF inter-area",
                 "ospf_external": "OSPF external", "ospf_nssa": "OSPF NSSA external"}


def _run_route_ipv6(ctx, check):
    """An IPv6 route, read from the device's IPv6 routing table."""
    from simulator_core.l3 import ipv6 as V6
    sim = ctx.session.simulation
    owner = sim._routers.get(check["device"]) or sim._switches.get(check["device"])
    stack = getattr(owner, "ipv6", None)
    if stack is None:
        return check["expect"] == "absent", "This device has no IPv6 routing table."
    prefix = ipaddress.IPv6Network(check["prefix"])
    sources = {"C": "connected", "S": "static", "O": "ospf_intra", "OI": "ospf_inter",
               "OE1": "ospf_external", "OE2": "ospf_external", "ON1": "ospf_nssa", "ON2": "ospf_nssa"}
    routes = [{"source": sources.get(r.code, r.code),
               "next_hop": V6.fmt(r.next_hop) if r.next_hop is not None else ""}
              for r in stack.routes.routes if r.network == prefix and r.code != "L"]
    matching = [r for r in routes
                if _source_ok(check.get("source", "any"), r["source"])
                and (not check.get("next_hop") or r["next_hop"] == check["next_hop"])]
    def name(r):
        return _SOURCE_NAMES.get(r["source"], r["source"])

    if check["expect"] == "absent":
        if matching:
            return False, f"The {name(matching[0])} route is there"
        return True, "No such route"
    if matching:
        r = matching[0]
        text = name(r)
        return True, text[:1].upper() + text[1:] + (f" via {r['next_hop']}" if r["next_hop"] else "")
    if routes:
        r = routes[0]
        return False, f"Only a {name(r)} route" + (f" via {r['next_hop']}" if r["next_hop"] else "")
    return False, "No route to it"


def _run_route(ctx, check):
    if ":" in check["prefix"]:
        return _run_route_ipv6(ctx, check)
    out = adapter.run_device_command(ctx.session, check["device"], "show ip route")
    if out.lstrip().startswith("%"):
        return False, _first_error(out) or "This device has no routing table."
    routes = [r for r in _routes(out) if r["prefix"] == check["prefix"] and r["source"] != "local"]
    matching = [r for r in routes
                if _source_ok(check.get("source", "any"), r["source"])
                and (not check.get("next_hop") or r["next_hop"] == check["next_hop"])]

    def name(r):
        return _SOURCE_NAMES.get(r["source"], r["source"])

    if check["expect"] == "absent":
        if matching:
            return False, f"The {name(matching[0])} route is there"
        return True, "No such route"
    if matching:
        r = matching[0]
        text = name(r)
        return True, text[:1].upper() + text[1:] + (f" via {r['next_hop']}" if r["next_hop"] else "")
    if routes:
        r = routes[0]
        return False, f"Only a {name(r)} route" + (f" via {r['next_hop']}" if r["next_hop"] else "")
    return False, "No route to it"


def _run_neighbor(ctx, check):
    from simulator_core.naming import short_name
    sim = ctx.session.simulation
    model = ctx.devices[check["device"]].model.value
    owner = sim.get_switch(check["device"]) if model == "switch" else sim.get_router(check["device"])
    other = ctx.devices.get(check["neighbor"])
    if other is None:
        return check["expect"] == "absent", f"{ctx.name(check['neighbor'])} is not in the lab."
    mgr = getattr(owner, "cdp_manager", None)
    if mgr is None or not mgr.is_enabled:
        return check["expect"] == "absent", "CDP is off on this device."
    seen = [(local, entry) for local, entry in mgr.get_neighbors()
            if entry.device_id.split(".")[0].lower() == other.hostname.lower()]
    if check.get("interface"):
        seen = [(l, e) for l, e in seen if iface_key(l) == iface_key(check["interface"])]
    if check["expect"] == "absent":
        return not seen, "Not seen" if not seen else f"Seen on {short_name(seen[0][0])}"
    if seen:
        return True, f"Seen on {short_name(seen[0][0])}"
    return False, f"{other.hostname} not seen" + (f" on {check['interface']}" if check.get("interface") else "")


def _run_stp_root(ctx, check):
    out = adapter.run_device_command(ctx.session, check["device"], f"show spanning-tree vlan {check['vlan']}")
    if out.lstrip().startswith("%") or "does not exist" in out:
        return check["expect"] == "not_root", f"No spanning tree for VLAN {check['vlan']}"
    root = "This bridge is the root" in out
    return root == (check["expect"] == "root"), "It is the root" if root else "Another switch is the root"


def _run_dhcp(ctx, check):
    host = ctx.session.simulation.get_host(check["device"])
    lease = getattr(host, "dhcp_lease", None)
    iface = next(iter(ctx.devices[check["device"]].interfaces.values()), None)
    ip = iface.ip_config if iface is not None else None
    if not getattr(host, "dhcp_enabled", False):
        return False, "Uses a static address, not DHCP"
    if getattr(host, "autoconfigured", False):
        return False, f"No DHCP server answered: it uses {ip.address}, an address it gave itself"
    if lease is None or ip is None:
        return False, "Got no address from DHCP"
    problems = []
    address = ipaddress.IPv4Interface(str(ip))
    if check.get("subnet") and address.ip not in ipaddress.IPv4Network(check["subnet"]):
        problems.append(f"{address} isn't in {check['subnet']}")
    gateway = iface.default_gateway or ""
    if check.get("gateway") and gateway != check["gateway"]:
        problems.append(f"the gateway is {gateway or 'not set'}")
    if problems:
        return False, "No: " + "; ".join(problems) + "."
    return True, f"Got {address}" + (f", gateway {gateway}" if gateway else "")


def _ospf_of(ctx, device_id: str, ipv6: bool = False):
    """The device's OSPF (or OSPFv3) processes (router or multilayer switch), or []."""
    sim = ctx.session.simulation
    owner = sim._routers.get(device_id) or sim._switches.get(device_id)
    st = owner.__dict__.get("ospfv3" if ipv6 else "ospf") if owner is not None else None
    return [st.processes[k] for k in sorted(st.processes)] if st is not None else []


def _run_ospf_neighbor(ctx, check):
    from simulator_core.naming import short_name
    v6, ospf = bool(check.get("ipv6")), "OSPFv3" if check.get("ipv6") else "OSPF"
    procs = [p for p in _ospf_of(ctx, check["device"], v6) if p.router_id is not None]
    if not procs:
        return check["expect"] == "absent", f"{ospf} isn't running on this device."
    other = ctx.devices.get(check["neighbor"])
    if other is None:
        return check["expect"] == "absent", f"{ctx.name(check['neighbor'])} is not in the lab."
    their_ids = {p.router_id for p in _ospf_of(ctx, check["neighbor"], v6) if p.router_id is not None}
    seen = [(oi, n) for p in procs for oi in p.ifaces.values() for n in oi.neighbors.values()
            if n.rid in their_ids]
    if check.get("interface"):
        seen = [(oi, n) for oi, n in seen if iface_key(oi.name) == iface_key(check["interface"])]
    wanted = {"full": ("FULL",), "2way": ("2WAY",),
              "exstart": ("EXSTART", "EXCHANGE")}.get(check.get("state"), ("FULL", "2WAY"))
    good = [(oi, n) for oi, n in seen if n.state in wanted]
    where = f" on {check['interface']}" if check.get("interface") else ""
    if check["expect"] == "absent":
        if good:
            return False, f"{good[0][1].state} on {short_name(good[0][0].name)}"
        return True, f"No adjacency{where}"
    if good:
        oi, n = good[0]
        return True, f"{n.state} on {short_name(oi.name)} (router ID {n.rid})"
    if seen:
        oi, n = seen[0]
        if n.state == "FULL":
            return False, f"FULL on {short_name(oi.name)}, not stuck"
        return False, f"Stuck in {n.state} on {short_name(oi.name)}"
    return False, f"{other.hostname} is not an {ospf} neighbor{where}"


def _run_ospf_interface(ctx, check):
    from simulator_core.l3 import ospf as _ospf
    device = ctx.devices[check["device"]]
    iface = _device_iface(device, check["interface"])
    if iface is None:
        return False, f"{ctx.name(check['device'])} has no port {check['interface']}."
    procs = _ospf_of(ctx, check["device"], bool(check.get("ipv6")))
    proc = next((p for p in procs if iface.name in p.ifaces), None)
    if proc is None:
        return False, f"{'OSPFv3' if check.get('ipv6') else 'OSPF'} isn't running on {check['interface']}."
    oi = proc.ifaces[iface.name]
    problems, facts = [], []
    area = _ospf.area_text(oi.area, proc.area_dotted.get(oi.area, False))
    if check.get("area"):
        facts.append(f"area {area}")
        if _area(area) != check["area"] and oi.area != _ospf.parse_area(check["area"]):
            problems.append(f"it is in area {area}")
    if check.get("cost"):
        facts.append(f"cost {oi.cost}")
        if oi.cost != check["cost"]:
            problems.append(f"its cost is {oi.cost}")
    if check.get("role"):
        role = {"P2P": "P2P", "DR": "DR", "BDR": "BDR", "DROTHER": "DROTHER",
                "WAITING": "WAITING", "LOOPBACK": "LOOPBACK"}.get(oi.state, oi.state)
        facts.append(role)
        if role != check["role"]:
            problems.append(f"it is {role}")
    if check.get("passive"):
        facts.append("passive" if oi.passive else "not passive")
        if oi.passive != (check["passive"] == "yes"):
            problems.append("it is passive" if oi.passive else "it is not passive")
    if check.get("network"):
        kind = {"BROADCAST": "broadcast", "POINT_TO_POINT": "point-to-point",
                "LOOPBACK": "loopback"}[oi.kind]
        facts.append(kind)
        if kind != check["network"]:
            problems.append(f"its network type is {kind}")
    if problems:
        return False, "No: " + "; ".join(problems) + "."
    text = ", ".join(facts)
    return True, text[:1].upper() + text[1:]


def _run_ospf_router(ctx, check):
    procs = [p for p in _ospf_of(ctx, check["device"], bool(check.get("ipv6"))) if p.router_id is not None]
    if not procs:
        return False, f"{'OSPFv3' if check.get('ipv6') else 'OSPF'} isn't running on this device."
    p = procs[0]
    problems, facts = [], [f"router ID {p.router_id}"]
    if check.get("router_id") and str(p.router_id) != check["router_id"]:
        problems.append(f"its router ID is {p.router_id}")
    if check.get("abr"):
        facts.append("ABR" if p.is_abr else "not an ABR")
        if p.is_abr != (check["abr"] == "yes"):
            problems.append("it is an ABR" if p.is_abr else "it is not an ABR")
    if check.get("asbr"):
        facts.append("ASBR" if p.is_asbr else "not an ASBR")
        if p.is_asbr != (check["asbr"] == "yes"):
            problems.append("it is an ASBR" if p.is_asbr else "it is not an ASBR")
    if problems:
        return False, "No: " + "; ".join(problems) + "."
    text = ", ".join(facts)
    return True, text[:1].upper() + text[1:]


def acl_flow_text(check: dict) -> str:
    """"tcp from 10.1.1.10 to 10.2.2.10 port 80" (ip / icmp echo have no port)."""
    proto = {"ip": "IP", "icmp": "ping (ICMP echo)", "tcp": "TCP", "udp": "UDP"}[check["protocol"]]
    text = f"{proto} from {check['src']} to {check['dst']}"
    if check.get("port"):
        text += f" port {check['port']}"
    return text


def _acl_flow(check: dict):
    """The packet the check describes, as an access list sees it."""
    from simulator_core.l3 import acl as _acl
    proto = {"ip": 0, "icmp": 1, "tcp": 6, "udp": 17}[check["protocol"]]
    flow = dict(src=ipaddress.IPv4Address(check["src"]),
                dst=ipaddress.IPv4Address(check["dst"]), protocol=proto)
    if proto == 1:
        flow.update(icmp_type=8, icmp_code=0)
    elif proto in (6, 17):
        # A new connection from a client port; no port given: any service.
        flow.update(src_port=49152, dst_port=check.get("port"))
    return _acl.Flow(**flow)


def _run_acl(ctx, check):
    """
    Evaluate whatever list is applied to the port in that direction on the
    described packet, so any equivalent list (numbered or named, standard
    or extended, any order that gives the same answer) gets the credit.
    """
    from simulator_core.l3 import acl as _acl
    from simulator_core.naming import short_name
    sim = ctx.session.simulation
    device = ctx.devices[check["device"]]
    iface = _device_iface(device, check["interface"])
    if iface is None:
        return False, f"{ctx.name(check['device'])} has no port {check['interface']}."
    owner = sim._routers.get(check["device"]) or sim._switches.get(check["device"])
    st = _acl.peek_state(owner)
    where = f"{'in' if check['direction'] == 'in' else 'out'} on {short_name(iface.name)}"
    name = st.binding(iface.name, check["direction"]) if st is not None else None
    if name is None:
        permitted, text = True, f"Permitted: no access list is applied {where}"
    else:
        acl = st.lists.get(name)
        permitted, ace = _acl.describe_flow_result(acl, _acl_flow(check))
        verb = "Permitted" if permitted else "Denied"
        if acl is None:
            text = f"Permitted: list {name} is applied {where} but doesn't exist"
        elif not acl.entries:
            text = f"Permitted: list {name} {where} has no entries"
        elif ace is None:
            text = f"{verb} by the implicit deny at the end of list {name} {where}"
        else:
            text = f"{verb} by list {name} {where}, entry {ace.seq} ({ace.body(acl.standard)})"
    return permitted == (check["expect"] == "permit"), text


def _run_nat(ctx, check):
    """
    What the router's NAT configuration does to a new connection from the
    inside address to the outside one: the ports it would come in and go
    out of are found from its routing table, then the static mappings and
    ip nat inside source lists are evaluated, as the router would.
    """
    from simulator_core.l3 import nat as _nat
    from simulator_core.naming import short_name
    sim = ctx.session.simulation
    router = sim._routers.get(check["device"])
    if router is None:
        return False, f"{ctx.name(check['device'])} is not a router."
    src, dst = ipaddress.IPv4Address(check["src"]), ipaddress.IPv4Address(check["dst"])
    back, out = router.routing_table.lookup(src), router.routing_table.lookup(dst)
    if back is None:
        return check["expect"] == "untranslated", f"Not translated: no route to {src}"
    if out is None:
        return check["expect"] == "untranslated", f"Not translated: no route to {dst}"
    glob, why = _nat.predict(router, _nat.peek_state(router), _acl_flow(check),
                             back.outgoing_interface, out.outgoing_interface)
    why = re.sub(r"(GigabitEthernet|FastEthernet|TenGigabitEthernet)\S+",
                 lambda m: short_name(m.group(0)), why)
    if glob is None:
        return check["expect"] == "untranslated", f"Not translated: {why}"
    text = f"Translated to {glob} ({why})"
    if check["expect"] == "untranslated":
        return False, text
    wanted = check.get("global_ip")
    if not wanted:
        return True, text
    if "-" in glob:
        first, last = (ipaddress.IPv4Address(a) for a in glob.split("-"))
        return first <= ipaddress.IPv4Address(wanted) <= last, text
    return glob == wanted, text


def _run_snmp(ctx, check):
    """An SNMP Get from the Server (or its trap log), on a copy of the lab (l3/snmp_manager.py)."""
    from ipaddress import IPv4Address
    from simulator_core.l3 import snmp as S, snmp_manager as M
    session = copy_session(ctx.session)
    sim = session.simulation
    try:
        host = sim.get_host(check["device"])
    except KeyError:
        host = None
    manager = getattr(getattr(host, "services", None), "snmp", None)
    if manager is None:
        return check["expect"] == "refused", "Not a server"
    target = check["target"]
    if check["expect"] == "trap":
        sim.advance_time(5)                     # notifications still queued are sent
        found = [r for r in manager.log if r.source == target and r.result == "ok"
                 and (not check.get("trap") or r.trap == check["trap"])]
        if found:
            last = found[-1]
            return True, f"Received {last.trap or 'a notification'} from {target} (SNMPv{last.version})"
        if not manager.enabled:
            return False, "The server's trap receiver is off"
        rejected = [r for r in manager.log if r.source == target and r.result != "ok"]
        if rejected:
            return False, f"A notification from {target} was rejected: {rejected[-1].result}"
        return False, f"No {check.get('trap') or 'trap'} from {target}"
    cred = M.Credentials(version=check["version"], community=check.get("community", ""),
                         user=check.get("username", ""), level=check.get("level", "noauth"),
                         auth=check.get("auth", ""), auth_password=check.get("auth_password", ""),
                         priv=check.get("priv", ""), priv_password=check.get("priv_password", ""))
    obj = check.get("object") or "sysName"
    answer = M.get(sim, host, IPv4Address(target), cred, [S.resolve(f"{obj}.0")])
    if not answer.ok:
        return check["expect"] == "refused", answer.error
    _oid, kind, value = answer.varbinds[0]
    if kind in ("noSuchObject", "noSuchInstance"):
        detail = f"Answered, but {obj} is outside the view ({kind})"
        return check["expect"] == "answers" and not check.get("object"), detail
    detail = f"Answered: {obj}.0 = {value}"
    if check["expect"] == "refused":
        return False, detail
    if check.get("value"):
        return _norm(value) == _norm(check["value"]), detail
    return True, detail


def _run_file(ctx, check):
    """A file on the Server appliance (TFTP / FTP, l3/file_server.py)."""
    try:
        host = ctx.session.simulation.get_host(check["device"])
    except KeyError:
        host = None
    files = getattr(getattr(host, "services", None), "files", None)
    if files is None:
        return check["expect"] == "absent", "Not a server"
    stored = files.files.get(check["name"])
    if stored is None:
        return check["expect"] == "absent", f"No file {check['name']}"
    detail = f"{check['name']}: {stored.length} bytes"
    if stored.source:
        detail += f" from {stored.source}"
    if check["expect"] == "absent":
        return False, detail
    if not check.get("line"):
        return True, detail
    if stored.kind != "config":
        return False, f"{detail}, not a configuration file"
    lines = [l.strip() for l in stored.text.splitlines()]
    regex = check.get("match") == "regex"
    return _all_or_none(check["line"].splitlines(), lambda p: _found(p, lines, regex, True), True)


_RUN: dict[str, Callable[[Any, dict], tuple[bool, str]]] = {
    "ping": _run_ping, "show": _run_show, "config": _run_config, "address": _run_address,
    "interface": _run_interface, "vlan": _run_vlan, "route": _run_route,
    "neighbor": _run_neighbor, "stp_root": _run_stp_root, "dhcp": _run_dhcp,
    "ospf_neighbor": _run_ospf_neighbor, "ospf_interface": _run_ospf_interface,
    "ospf_router": _run_ospf_router, "acl": _run_acl, "nat": _run_nat,
    "ipv6_address": _run_ipv6_address,
    "ra_guard": _run_ra_guard,
    "fhrp": _run_fhrp,
    "remote_access": _run_remote_access,
    "ntp": _run_ntp,
    "file": _run_file,
    "snmp": _run_snmp,
}


class _Context:
    def __init__(self, session, hostnames: dict[str, str]):
        self.session = session
        self.devices = session.simulation.topology.devices
        self.hostnames = hostnames

    def name(self, device_id: str) -> str:
        device = self.devices.get(device_id)
        return device.hostname if device is not None else self.hostnames.get(device_id, "The device")


def _run_one(ctx: _Context, check: dict) -> tuple[bool, str]:
    if check["device"] not in ctx.devices:
        return False, f"{ctx.hostnames.get(check['device'], 'The device')} is not in the lab."
    return _RUN[check["kind"]](ctx, check)


def apply_groups(checks: list[dict], results: list[dict]) -> int:
    """
    All-or-nothing groups: when one of a group's checks fails, none of
    them earns points.  Updates *results* in place; returns the score.
    """
    passed = {r["id"]: r["passed"] for r in results}
    failed_groups = {c["group"] for c in checks
                     if c.get("group_all") and c.get("group") and not passed.get(c["id"])}
    by_id = {c["id"]: c for c in checks}
    score = 0
    for result in results:
        check = by_id.get(result["id"], {})
        if result["passed"] and check.get("group") in failed_groups and check.get("group_all"):
            result["earned"] = 0
            result["group_failed"] = True
        score += result["earned"]
    return score


def boot_for_checks(canvas: dict | None):
    """Start a saved lab and let it settle, as the checks see it."""
    session = adapter.boot_lab(lab_document(canvas))
    session.simulation.advance_time(SETTLE_SECONDS)
    return session


# Fields of a check that name a device (by its id in the starting lab).
_DEVICE_FIELDS = ("device", "neighbor")


def replacements(devices: dict, starter: dict | None) -> dict[str, str]:
    """
    Stand-ins for starting-lab devices the student deleted: a device that
    wasn't in the starting lab, with the same name (any case) and the same
    kind (router, switch or PC), takes the deleted one's place.  Only an
    unambiguous match counts.  Returns {starting-lab id: stand-in id}.
    """
    start = canvas_devices(starter)
    start_ids = {d["id"] for d in start}
    added: dict[tuple[str, str], list[str]] = {}
    for dev_id, device in devices.items():
        if dev_id not in start_ids:
            key = (str(device.hostname).strip().lower(), device.model.value)
            added.setdefault(key, []).append(dev_id)
    found = {}
    for d in start:
        if d["id"] in devices:
            continue
        match = added.get((d["hostname"].strip().lower(), d["model"]), [])
        if len(match) == 1:
            found[d["id"]] = match[0]
    return found


def _with_stand_ins(checks: list[dict], stand_ins: dict[str, str]) -> list[dict]:
    """The checks with deleted devices swapped for their stand-ins."""
    if not stand_ins:
        return checks
    return [{**c, **{f: stand_ins[c[f]] for f in _DEVICE_FIELDS if c.get(f) in stand_ins}}
            for c in checks]


def check_session(checks: list[dict], session, starter: dict | None,
                  canvas: dict | None = None) -> dict[str, Any]:
    """
    Run every check on a started lab (*session*).  Returns
    ``{"results": [{id, passed, earned, detail}], "score", "total", "error"}``.
    Devices the student deleted are named as in the *starter* lab, or
    replaced by a stand-in with the same name (see ``replacements``).
    """
    total = sum(c["points"] for c in checks)
    hostnames = {d["id"]: d["hostname"] for d in canvas_devices(starter)}
    hostnames.update({d["id"]: d["hostname"] for d in canvas_devices(canvas)})
    ctx = _Context(session, hostnames)
    results = []
    for check in _with_stand_ins(checks, replacements(ctx.devices, starter)):
        try:
            passed, detail = _run_one(ctx, check)
        except Exception:  # one broken check must not hide the others
            passed, detail = False, "This check couldn't run."
        results.append({"id": check["id"], "passed": passed,
                        "earned": check["points"] if passed else 0, "detail": detail})
    score = apply_groups(checks, results)
    return {"results": results, "score": score, "total": total, "error": ""}


def run_checks(checks: list[dict], canvas: dict | None,
               starter: dict | None = None) -> dict[str, Any]:
    """
    Start the saved lab and run every check (see ``check_session``);
    ``error`` is set (and every check failed) when the lab can't start.
    """
    total = sum(c["points"] for c in checks)
    try:
        session = boot_for_checks(canvas)
    except Exception as exc:  # LabError, or the simulator refusing the topology
        message = str(exc) or "The lab couldn't be started."
        return {"results": [{"id": c["id"], "passed": False, "earned": 0, "detail": message}
                            for c in checks],
                "score": 0, "total": total, "error": message}
    return check_session(checks, session, starter, canvas)


# ── Live checks ──────────────────────────────────────────────────────────────

# Lab time a running lab needs before live checks start, so protocols that
# take time (CDP, DTP, spanning tree, OSPF) have settled, as for saved labs.
LIVE_AFTER_SECONDS = SETTLE_SECONDS


def copy_session(session):
    """
    A private copy of a running lab, so the checks' own pings and commands
    don't show up in the student's lab (packet trace, ARP tables, consoles).
    """
    import copy as _copy
    for attempt in range(3):
        try:
            simulation = _copy.deepcopy(session.simulation)
            break
        except RuntimeError:  # the lab changed while it was being copied
            if attempt == 2:
                raise
    return adapter.SimulationSession(id=f"check-{uuid.uuid4()}", simulation=simulation,
                                     topology_doc=session.topology_doc, seed=session.seed)


def _config_body(text: str) -> list[str]:
    """A configuration's lines without the header IOS adds and blank lines."""
    lines = []
    for line in (text or "").splitlines():
        line = line.rstrip()
        if not line or line.startswith(("Building configuration", "Current configuration", "version ")):
            continue
        lines.append(line)
    return lines


def unsaved_devices(session) -> list[dict[str, str]]:
    """
    Routers and switches whose running-config differs from what ``write
    memory`` last saved (or that were never saved): what the checks on the
    saved lab won't see.  Run on a copy (see ``copy_session``).
    """
    from simulator_core.types import DeviceModel
    found = []
    for dev_id, device in session.simulation.topology.devices.items():
        if device.model not in (DeviceModel.ROUTER, DeviceModel.SWITCH) or getattr(device, "is_hub", False):
            continue
        if getattr(device, "generic_settings", None) is not None:
            continue  # a generic device keeps its panel's settings by itself
        name = "config.text" if device.model == DeviceModel.SWITCH else "startup-config"
        saved = device.config.saved_configs.get(name)
        if saved is None and not device.config.config_modified:
            continue  # never configured, so there is nothing to save
        try:
            running = adapter.run_device_command(session, dev_id, "show running-config")
        except Exception:
            continue
        if saved is None:
            found.append({"id": dev_id, "hostname": device.hostname, "reason": "never_saved"})
        elif _config_body(running) != _config_body(saved.text):
            found.append({"id": dev_id, "hostname": device.hostname, "reason": "changed"})
    return sorted(found, key=lambda d: d["hostname"].lower())

"""
apps.labs.services.simulation_adapter
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Bridge between the simulator-core package and the Django API layer.

This module is the ONLY place where simulator-core types are imported
inside Django.  It keeps the adapter contract described in
PROJECT_SPEC.md section 7.3 — the API layer talks to this service,
not directly to simulator_core.

All input from the API is validated here before reaching the simulator.
No arbitrary code or shell execution is ever passed through.
"""

from __future__ import annotations

import hashlib
import random
import re
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from ipaddress import IPv4Address
from typing import Any, Optional

from simulator_core import (
    ConfigurationError,
    Simulation,
    SimulationLimitError,
    TopologyError,
)
from simulator_core.addresses import MACAddress
from simulator_core.devices.host import PingResult
from simulator_core.events import SimulationEvent
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel, InterfaceState


# ---------------------------------------------------------------------------
# Interface catalog (plain Python dict — no Django ORM, no DB access)
#
# Maps catalogId strings to interface template specs.  When a topology node
# carries a catalogId that matches an entry here, its interfaces are
# generated deterministically from the template instead of using the
# JSON-supplied interface list.  Unknown or missing catalogId falls back
# to the JSON-supplied list (backward compatibility).
#
# Fields per entry:
#   count       — number of interfaces to generate
#   port_type   — "FastEthernet" | "GigabitEthernet" | "Ethernet"
#   prefix      — Cisco short prefix, e.g. "Fa0/"
#   start_index — first port number, e.g. 0
#   speed_kbps  — interface speed
#   stp_cost    — IEEE 802.1D short-path STP cost
#   uplinks     — optional list of further port groups with the same fields
#                 (e.g. the 2960's two GigabitEthernet uplinks)
#   name        — optional: the port's name, for a group of one port that is
#                 not numbered (an IP phone's "SW" and "PC" ports)
#   supports_svi        — switch accepts "interface vlan N" (management SVI)
#   supports_l3_routing — switch routes between SVIs (multilayer switch)
#   platform            — hardware for CDP/LLDP/boot/show version text
#                         (simulator_core.platforms: "C9300", "C9500",
#                         "ISR4331", "ASR1001X"); default 2960 / ISR 2911
#
# Port numbering follows the real hardware: a Catalyst 2960-24TT has
# Fa0/1-Fa0/24 plus uplinks Gi0/1-Gi0/2; a 2911 has Gi0/0-Gi0/2; IOS-XE
# routers number slot/subslot/port (an ISR 4331 has Gi0/0/0-Gi0/0/2).
# Keep in sync with apps/web/src/lib/deviceTypes.ts.
# ---------------------------------------------------------------------------

_InterfaceTemplateSpec = dict[str, Any]

INTERFACE_CATALOG: dict[str, _InterfaceTemplateSpec] = {
    "cisco-2960": {
        "count": 24,
        "port_type": "FastEthernet",
        "prefix": "Fa0/",
        "start_index": 1,
        "speed_kbps": 100_000,
        "stp_cost": 19,
        "uplinks": [
            {
                "count": 2,
                "port_type": "GigabitEthernet",
                "prefix": "Gi0/",
                "start_index": 1,
                "speed_kbps": 1_000_000,
                "stp_cost": 4,
            },
        ],
        # A Layer 2 2960 still has a management SVI (interface vlan N) with
        # an IP address, but does not route between VLANs.
        "supports_svi": True,
        "supports_l3_routing": False,
        # Catalyst 2960 factory default is PVST+ ("spanning-tree mode pvst").
        "stp_mode": "pvst",
    },
    # Catalyst 9500-16X: a multilayer switch (core / distribution).  16 SFP+
    # 10G ports plus an 8 x 10G network module; routes between its SVIs
    # with "ip routing" (simulator_core.l3.ml_switch).
    "cisco-9500": {
        "count": 16,
        "port_type": "TenGigabitEthernet",
        "prefix": "Te1/0/",
        "start_index": 1,
        "speed_kbps": 10_000_000,
        "stp_cost": 2,
        "uplinks": [
            {
                "count": 8,
                "port_type": "TenGigabitEthernet",
                "prefix": "Te1/1/",
                "start_index": 1,
                "speed_kbps": 10_000_000,
                "stp_cost": 2,
            },
        ],
        "supports_svi": True,
        "supports_l3_routing": True,
        # Catalyst 9000 factory default is Rapid PVST+.
        "stp_mode": "rapid-pvst",
        "platform": "C9500",      # simulator_core.platforms: CDP, LLDP, boot, flash
    },
    # Catalyst 9300-48P: a multilayer gigabit access switch.  48 x 1G PoE+
    # ports plus a C9300-NM-8X network module (8 x 10G uplinks); routes
    # like the 9500 with "ip routing".
    "cisco-9300": {
        "count": 48,
        "port_type": "GigabitEthernet",
        "prefix": "Gi1/0/",
        "start_index": 1,
        "speed_kbps": 1_000_000,
        "stp_cost": 4,
        "uplinks": [
            {
                "count": 8,
                "port_type": "TenGigabitEthernet",
                "prefix": "Te1/1/",
                "start_index": 1,
                "speed_kbps": 10_000_000,
                "stp_cost": 2,
            },
        ],
        "supports_svi": True,
        "supports_l3_routing": True,
        "stp_mode": "rapid-pvst",
        "platform": "C9300",
    },
    "cisco-2911": {
        "count": 3,
        "port_type": "GigabitEthernet",
        "prefix": "Gi0/",
        "start_index": 0,
        "speed_kbps": 1_000_000,
        "stp_cost": 4,
    },
    # ISR 4331 (IOS-XE): branch router, three onboard gigabit ports.
    "cisco-isr4331": {
        "count": 3,
        "port_type": "GigabitEthernet",
        "prefix": "Gi0/0/",
        "start_index": 0,
        "speed_kbps": 1_000_000,
        "stp_cost": 4,
        "platform": "ISR4331",
    },
    # ASR 1001-X (IOS-XE): WAN edge / aggregation router, six 1G and two
    # 10G built-in ports (Gi0/0/0-5, Te0/0/0-1).
    "cisco-asr1001x": {
        "count": 6,
        "port_type": "GigabitEthernet",
        "prefix": "Gi0/0/",
        "start_index": 0,
        "speed_kbps": 1_000_000,
        "stp_cost": 4,
        "uplinks": [
            {
                "count": 2,
                "port_type": "TenGigabitEthernet",
                "prefix": "Te0/0/",
                "start_index": 0,
                "speed_kbps": 10_000_000,
                "stp_cost": 2,
            },
        ],
        "platform": "ASR1001X",
    },
    "cisco-pc": {
        "count": 1,
        "port_type": "Ethernet",
        "prefix": "eth",
        "start_index": 0,
        "speed_kbps": 100_000,
        "stp_cost": 19,
    },
    "cisco-laptop": {
        "count": 1,
        "port_type": "Ethernet",
        "prefix": "eth",
        "start_index": 0,
        "speed_kbps": 100_000,
        "stp_cost": 19,
    },
    "cisco-server": {
        "count": 1,
        "port_type": "Ethernet",
        "prefix": "eth",
        "start_index": 0,
        "speed_kbps": 100_000,
        "stp_cost": 19,
        # Runs DHCP, DNS and syslog services (simulator_core.l3.server).
        "is_server": True,
    },
    # CUCM (simulator_core.l3.cucm): a call server for IP phones on a
    # server of its own, configured from the CUCM Administration panel.
    "cisco-cucm": {
        "count": 1,
        "port_type": "Ethernet",
        "prefix": "eth",
        "start_index": 0,
        "speed_kbps": 1_000_000,
        "stp_cost": 4,
        "is_cucm": True,
    },
    # The Internet (simulator_core.devices.cloud): an ISP on three ports,
    # each its own subnet, and well-known hosts and DNS beyond it.  Nothing
    # leaves the simulator.
    "internet-cloud": {
        "count": 3,
        "port_type": "Ethernet",
        "prefix": "eth",
        "start_index": 0,
        "speed_kbps": 1_000_000,
        "stp_cost": 4,
        "is_cloud": True,
    },
    # An IP phone (simulator_core.devices.phone): two Gigabit ports, SW to
    # the switch and PC for a computer.
    "ip-phone": {
        "count": 1,
        "port_type": "GigabitEthernet",
        "prefix": "",
        "name": "SW",
        "start_index": 1,
        "speed_kbps": 1_000_000,
        "stp_cost": 4,
        "uplinks": [
            {
                "count": 1,
                "port_type": "GigabitEthernet",
                "prefix": "",
                "name": "PC",
                "start_index": 2,
                "speed_kbps": 1_000_000,
                "stp_cost": 4,
            },
        ],
        "is_phone": True,
    },
    # Vendor-neutral devices (simulator_core.generic): no console, a
    # settings panel in the web app.  Ports are ethernet1, ethernet2 ...
    # A generic managed switch: 24 gigabit ports, Layer 3 capable.
    "generic-switch": {
        "count": 24,
        "port_type": "Ethernet",
        "prefix": "ethernet",
        "start_index": 1,
        "speed_kbps": 1_000_000,
        "stp_cost": 4,
        "supports_svi": True,
        "supports_l3_routing": True,
        "stp_mode": "rapid-pvst",
        "platform": "GENERIC_SW",
    },
    # A generic router: three gigabit ports.
    "generic-router": {
        "count": 3,
        "port_type": "Ethernet",
        "prefix": "ethernet",
        "start_index": 1,
        "speed_kbps": 1_000_000,
        "stp_cost": 4,
        "platform": "GENERIC_RT",
    },
    # An Ethernet hub (simulator_core.devices.hub): repeats every frame.
    # The node's "ports" (4, 8 or 16) sets its size; 8 by default.
    "generic-hub": {
        "count": 8,
        "port_type": "Ethernet",
        "prefix": "ethernet",
        "start_index": 1,
        "speed_kbps": 100_000,
        "stp_cost": 19,
        "is_hub": True,
    },
}

#: The port counts a hub comes in.
HUB_PORTS = (4, 8, 16)


def _port_names(group: _InterfaceTemplateSpec) -> list[str]:
    """A port group's names: its own name, or prefix and number."""
    if group.get("name"):
        return [group["name"]]
    return [f"{group['prefix']}{group['start_index'] + i}" for i in range(group["count"])]


def _generate_interfaces_from_catalog(
    node_id: str,
    template: _InterfaceTemplateSpec,
    original_interfaces: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Generate an interface list from a catalog template.

    MAC seeds are derived deterministically from (node_id + iface_name) so
    that the same document always produces the same topology.

    IP and gateway from the first entry of the original JSON interface list
    are preserved onto the first generated interface (Fa0/1, Gi0/0, eth0).
    """
    # Extract IP/gateway from the first original interface, if present.
    first_ip: str | None = None
    first_gw: str | None = None
    first_dns: str | None = None
    if original_interfaces:
        first_ip = original_interfaces[0].get("ip") or None
        first_gw = original_interfaces[0].get("gateway") or None
        first_dns = original_interfaces[0].get("dns") or None

    groups = [template] + list(template.get("uplinks", []))
    generated_names = [name for g in groups for name in _port_names(g)]
    # Settings the document gives for a port by its exact name win; the
    # legacy "first entry's IP goes on the first port" rule still applies
    # when that entry does not name a catalog port (e.g. "eth0" on a switch).
    by_name = {o.get("name"): o for o in original_interfaces if o.get("name") in generated_names}
    if original_interfaces and original_interfaces[0].get("name") in by_name:
        first_ip = first_gw = first_dns = None

    result: list[dict[str, Any]] = []
    for group in groups:
        for iface_name in _port_names(group):
            # Use MD5 (truncated to 31 bits) for a stable seed across process
            # restarts.  Python's built-in hash() is PYTHONHASHSEED-randomised
            # and would produce different MACs on every server restart.
            mac_seed = int(hashlib.md5(
                (node_id + iface_name).encode()
            ).hexdigest(), 16) % (2 ** 31)
            entry: dict[str, Any] = {
                "name": iface_name,
                "mac_seed": mac_seed,
                "speed_kbps": group["speed_kbps"],
                "stp_cost": group["stp_cost"],
            }
            if not result and first_ip:
                entry["ip"] = first_ip
            if not result and first_gw:
                entry["gateway"] = first_gw
            if not result and first_dns:
                entry["dns"] = first_dns
            for key in ("ip", "gateway", "dns", "shutdown"):
                value = by_name.get(iface_name, {}).get(key)
                if value not in (None, ""):
                    entry[key] = value
            result.append(entry)
    return result


# ---------------------------------------------------------------------------
# Request / response types (dicts, not Django models — these are API payloads)
# ---------------------------------------------------------------------------

def build_device(node: dict[str, Any]) -> Device:
    """
    One node of a topology document as a simulator Device: model, hostname,
    catalog capabilities and interfaces (generated from the catalog), with
    the addresses the document gives.
    """
    node_id = node.get("id")
    if not node_id:
        raise ConfigurationError("Every node must have an 'id'.")

    model_str = node.get("model", "host")
    try:
        model = DeviceModel(model_str)
    except ValueError:
        raise ConfigurationError(
            f"Node {node_id!r} has invalid model {model_str!r}. "
            f"Valid models: {', '.join(m.value for m in DeviceModel)}."
        )
    hostname = node.get("hostname", node_id)
    device = Device(id=str(node_id), model=model, hostname=hostname)

    # Set device capability flags from catalog or model defaults.
    # Routers support SVI and L3 routing by default.
    # Switches only support SVI when explicitly declared in the catalog.
    catalog_id = node.get("catalogId")
    if model == DeviceModel.ROUTER:
        device.supports_svi = True
        device.supports_l3_routing = True
    elif catalog_id and INTERFACE_CATALOG.get(catalog_id, {}).get("supports_svi"):
        device.supports_svi = True
        device.supports_l3_routing = INTERFACE_CATALOG[catalog_id].get(
            "supports_l3_routing", False
        )
    if catalog_id and INTERFACE_CATALOG.get(catalog_id, {}).get("stp_mode"):
        device.stp_mode = INTERFACE_CATALOG[catalog_id]["stp_mode"]
    if catalog_id and INTERFACE_CATALOG.get(catalog_id, {}).get("platform"):
        device.platform = INTERFACE_CATALOG[catalog_id]["platform"]
    if catalog_id and INTERFACE_CATALOG.get(catalog_id, {}).get("is_server"):
        device.is_server = True
    if catalog_id and INTERFACE_CATALOG.get(catalog_id, {}).get("is_cucm"):
        if model != DeviceModel.HOST:
            raise ConfigurationError(f"Node {node_id!r}: CUCM is a host device.")
        device.is_cucm = True
    if catalog_id and INTERFACE_CATALOG.get(catalog_id, {}).get("is_cloud"):
        if model != DeviceModel.HOST:
            raise ConfigurationError(f"Node {node_id!r}: the Internet cloud is a host device.")
        device.is_cloud = True
    if catalog_id and INTERFACE_CATALOG.get(catalog_id, {}).get("is_phone"):
        if model != DeviceModel.HOST:
            raise ConfigurationError(f"Node {node_id!r}: an IP phone is a host device.")
        device.is_phone = True
    template = INTERFACE_CATALOG.get(catalog_id or "")
    if template is not None and template.get("is_hub"):
        if model != DeviceModel.HOST:
            raise ConfigurationError(f"Node {node_id!r}: a hub is a host device.")
        device.is_hub = True
        ports = node.get("ports", template["count"])
        if ports not in HUB_PORTS:
            raise ConfigurationError(f"Node {node_id!r}: a hub has 4, 8 or 16 ports.")
        template = {**template, "count": ports}
    if template is not None and template.get("platform") in ("GENERIC_SW", "GENERIC_RT"):
        wanted = DeviceModel.SWITCH if template["platform"] == "GENERIC_SW" else DeviceModel.ROUTER
        if model != wanted:
            raise ConfigurationError(f"Node {node_id!r}: a generic {wanted.value} must have "
                                     f"model {wanted.value!r}.")
    original_interfaces = node.get("interfaces", [])
    if template is not None:
        iface_list = _generate_interfaces_from_catalog(
            node_id=str(node_id),
            template=template,
            original_interfaces=original_interfaces,
        )
    else:
        iface_list = original_interfaces

    for iface_data in iface_list:
        iface_name = iface_data.get("name")
        if not iface_name:
            raise ConfigurationError(
                f"Node {node_id!r} has an interface without a name."
            )

        mac_seed = iface_data.get("mac_seed", hash(iface_name) % 1000)
        mac = MACAddress.generate(random.Random(mac_seed))

        iface = Interface(name=str(iface_name), mac=mac)

        # Apply speed and STP cost from catalog template when present.
        speed_kbps = iface_data.get("speed_kbps")
        if speed_kbps is not None:
            iface.speed_kbps = int(speed_kbps)

        stp_cost = iface_data.get("stp_cost")
        if stp_cost is not None:
            iface.stp_path_cost = int(stp_cost)

        ip_str = iface_data.get("ip")
        if ip_str:
            iface.set_ip(ip_str)

        # IOS router interfaces ship "shutdown".  A port the lab document
        # addresses is treated as configured (and enabled); an explicit
        # "shutdown": true/false in the document always wins.
        shutdown = iface_data.get("shutdown")
        if shutdown is None:
            shutdown = model == DeviceModel.ROUTER and not ip_str
        if shutdown:
            iface.admin_state = InterfaceState.DOWN

        gateway = iface_data.get("gateway")
        if gateway:
            iface.set_gateway(gateway)

        dns = iface_data.get("dns")
        if dns:
            try:
                iface.dns_server = str(IPv4Address(str(dns)))
            except ValueError:
                raise ConfigurationError(
                    f"Node {node_id!r}: DNS server {dns!r} is not an IPv4 address."
                ) from None

        device.add_interface(iface)

    # Catalyst switches ship a Vlan1 management SVI, shut down and
    # unaddressed ("interface vlan 1 / ip address / no shutdown").
    if (model == DeviceModel.SWITCH and device.supports_svi
            and "Vlan1" not in device.interfaces):
        svi_seed = int(hashlib.md5(
            (str(node_id) + "Vlan1").encode()
        ).hexdigest(), 16) % (2 ** 31)
        svi = Interface(name="Vlan1", mac=MACAddress.generate(random.Random(svi_seed)))
        svi.admin_state = InterfaceState.DOWN
        device.add_interface(svi)
    return device


def build_topology_from_document(doc: dict[str, Any]) -> Topology:
    """
    Convert a JSON topology document into a simulator-core Topology.

    Expected document shape:
    {
        "nodes": [
            {
                "id": "host-a",
                "model": "host",          # "host" | "switch"
                "hostname": "PC-A",
                "interfaces": [
                    {"name": "eth0", "mac_seed": 10, "ip": "192.168.1.1/24"}
                ]
            },
            ...
        ],
        "links": [
            {
                "id": "link-1",
                "device_a": "host-a", "interface_a": "eth0",
                "device_b": "switch-1", "interface_b": "Gi0/0"
            },
            ...
        ]
    }

    MAC addresses are generated from a deterministic seed (mac_seed) so
    that the same document always produces the same topology.
    """
    if not isinstance(doc, dict):
        raise ConfigurationError("Topology document must be a JSON object.")

    nodes = doc.get("nodes", [])
    links = doc.get("links", [])

    if not nodes:
        raise ConfigurationError("Topology must have at least one node.")

    topo = Topology()

    for node in nodes:
        topo.add_device(build_device(node))

    for link_data in links:
        link_id = link_data.get("id")
        if not link_id:
            raise ConfigurationError("Every link must have an 'id'.")

        endpoint_a = (
            str(link_data["device_a"]),
            str(link_data["interface_a"]),
        )
        endpoint_b = (
            str(link_data["device_b"]),
            str(link_data["interface_b"]),
        )
        topo.add_link(Link(id=str(link_id), endpoint_a=endpoint_a, endpoint_b=endpoint_b))

    topo.validate()
    return topo


# ---------------------------------------------------------------------------
# Simulation session manager
# ---------------------------------------------------------------------------

@dataclass
class SimulationSession:
    """
    A live simulation session.  Stored in memory (not the database) for
    this proof-of-concept.  A future iteration may persist these to
    PostgreSQL or Redis.
    """

    id: str
    simulation: Simulation
    topology_doc: dict[str, Any]
    seed: int = 42
    created_at_tick: int = 0

    # Last ping result, if any.
    last_ping: PingResult | None = None

    # CLI sessions keyed by device_id — one per open terminal.
    cli_sessions: dict[str, Any] = field(default_factory=dict)

    # Saved configuration lines that failed to load at start, by device.
    config_errors: dict[str, list[str]] = field(default_factory=dict)

    # Wall-clock time (time.monotonic) the lab's time was last brought up
    # to date; see get_session().  Also when the lab was last used: every
    # request for it goes through get_session().
    last_wall: float = field(default_factory=time.monotonic)

    # Who started the lab (a user id; None for labs started outside a
    # request) and the saved lab it runs, if any.  The administrators'
    # Live simulations page lists them.
    owner_id: Any = None
    lab_id: Optional[str] = None
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


# In-memory session store.  Keyed by session ID (UUID string).
_sessions: dict[str, SimulationSession] = {}
_sessions_lock = threading.Lock()

# A lab nobody has used for this long is ended: its tab was closed (the
# workspace asks for updates every few seconds while it is open).
IDLE_LIMIT_SECONDS = 30 * 60
# How many labs one person can run at once; starting another ends the one
# they used least recently.
MAX_LABS_PER_USER = 3

# Why recent labs were ended, so a request for one can say so.
ENDED_IDLE = "idle"
ENDED_BY_ADMIN = "admin"
ENDED_REPLACED = "replaced"
# The assignment lab it runs was reset to the starting lab.
ENDED_RESET = "reset"
_ended: "OrderedDict[str, str]" = OrderedDict()
_ENDED_KEPT = 1000

# Set in a lab worker process ("w2-"): its labs' ids start with it, so the
# web server's proxy and the main API know which worker holds a lab.
SESSION_ID_PREFIX = ""

# Idle labs are also ended every so often, not only when a lab starts.
REAP_EVERY_SECONDS = 60
_reaper_started = False


class SessionNotFound(KeyError):
    """No running lab with that id (for this user).  ``ended`` says why it
    stopped, when it was ended on purpose: idle, admin or replaced."""

    def __init__(self, session_id: str, ended: Optional[str] = None):
        super().__init__(f"Simulation session {session_id!r} not found.")
        self.ended = ended


def boot_lab(topology_doc: dict[str, Any], seed: int = 42) -> SimulationSession:
    """
    Start a lab the way Start does (every device boots with what it kept),
    without registering it as a live session.  Used directly for automatic
    checks, which run a student's saved lab and throw it away.
    """
    topology = build_topology_from_document(topology_doc)
    # A lab runs for as long as the student works in it: keep the newest
    # events (the packet trace reads them incrementally) instead of
    # stopping at the trace limit.
    # Spanning tree takes lab time to bring ports to forwarding, as on real
    # switches (PortFast and Rapid PVST+ agreement skip the wait).
    sim = Simulation(topology, seed=seed, max_trace=LIVE_TRACE_LIMIT, rolling_trace=True,
                     stp_timers=True)
    session = SimulationSession(
        id=str(uuid.uuid4()),
        simulation=sim,
        topology_doc=topology_doc,
        seed=seed,
    )
    _boot_devices(session)
    return session


def create_session(topology_doc: dict[str, Any], seed: int = 42, *,
                   owner_id: Any = None, lab_id: Optional[str] = None) -> SimulationSession:
    """
    Create a new simulation session from a topology document.

    Labs left idle are ended first.  A person already running
    MAX_LABS_PER_USER labs loses the one they used least recently.
    """
    session = boot_lab(topology_doc, seed)
    if SESSION_ID_PREFIX:
        session.id = SESSION_ID_PREFIX + session.id
    session.owner_id = owner_id
    session.lab_id = lab_id
    _start_reaper()
    end_idle_sessions()
    with _sessions_lock:
        if owner_id is not None:
            mine = sorted((s for s in _sessions.values() if s.owner_id == owner_id),
                          key=lambda s: s.last_wall)
            for old in mine[:max(0, len(mine) - MAX_LABS_PER_USER + 1)]:
                _end(old.id, ENDED_REPLACED)
        _sessions[session.id] = session
    return session


def _end(session_id: str, reason: Optional[str]) -> bool:
    """Drop a session (caller holds the lock); remember why, if given."""
    if _sessions.pop(session_id, None) is None:
        return False
    if reason:
        _ended[session_id] = reason
        while len(_ended) > _ENDED_KEPT:
            _ended.popitem(last=False)
    return True


def idle_seconds(session: SimulationSession, now: Optional[float] = None) -> float:
    """Seconds since the lab was last used."""
    return max(0.0, (time.monotonic() if now is None else now) - session.last_wall)


def end_idle_sessions() -> int:
    """End every lab idle for longer than IDLE_LIMIT_SECONDS; how many."""
    now = time.monotonic()
    with _sessions_lock:
        stale = [s.id for s in _sessions.values() if idle_seconds(s, now) > IDLE_LIMIT_SECONDS]
        for sid in stale:
            _end(sid, ENDED_IDLE)
    return len(stale)


def _start_reaper() -> None:
    """End idle labs every REAP_EVERY_SECONDS in the background (once)."""
    global _reaper_started
    with _sessions_lock:
        if _reaper_started:
            return
        _reaper_started = True

    def loop():
        while True:
            time.sleep(REAP_EVERY_SECONDS)
            try:
                end_idle_sessions()
            except Exception:       # never let the reaper die
                pass

    threading.Thread(target=loop, name="lab-reaper", daemon=True).start()


def summary(session: SimulationSession) -> dict[str, Any]:
    """What the administrators' list shows about a running lab (plain data)."""
    topology = session.simulation.topology
    return {
        "id": session.id,
        "owner_id": None if session.owner_id is None else str(session.owner_id),
        "lab_id": session.lab_id,
        "started_at": session.started_at.isoformat(),
        "idle_seconds": round(idle_seconds(session)),
        "device_count": len(topology.devices),
        "link_count": len(topology.links),
        "consoles_open": len(session.cli_sessions),
    }


def running_sessions() -> list[SimulationSession]:
    """Every running lab, most recently started first (idle ones ended first)."""
    end_idle_sessions()
    with _sessions_lock:
        found = list(_sessions.values())
    return sorted(found, key=lambda s: s.started_at, reverse=True)


def end_session(session_id: str, reason: str = ENDED_BY_ADMIN) -> bool:
    """End someone's lab (an administrator); False if it isn't running."""
    with _sessions_lock:
        return _end(session_id, reason)


def device_models(session: SimulationSession) -> dict[str, str]:
    """Each device's model ("host", "switch", "router"), by device id."""
    return {dev_id: dev.model.value for dev_id, dev in session.simulation.topology.devices.items()}


def _close_console(session: SimulationSession, device_id: str) -> None:
    """Drop a device's console, closing any Telnet / SSH session it opened."""
    cli = session.cli_sessions.pop(device_id, None)
    if cli is not None:
        cli.close()


def run_device_command(session: SimulationSession, device_id: str, command: str) -> str:
    """
    Run one command on a device as an administrator would, already past
    any console login and in privileged EXEC on a router or switch (a PC
    has its command prompt).  For automatic checks: the CLI session is
    not kept and nothing is added to the device's console.
    """
    from simulator_core.cli import CLISession, CLIMode
    if device_id not in session.simulation.topology.devices:
        raise KeyError(f"Device {device_id!r} not found in simulation.")
    cli = CLISession(device_id=device_id, simulation=session.simulation)
    cli._session_started = True
    if session.simulation.topology.devices[device_id].model != DeviceModel.HOST:
        cli.mode = CLIMode.PRIV_EXEC
    try:
        return cli.execute(command)
    finally:
        cli.close()     # a Telnet / SSH session it opened ends with it


def _boot_devices(session: SimulationSession) -> None:
    """
    Boot every device with what it kept from the last run (node "config":
    startup-config, VLANs, configuration register, server services), then
    let PCs that used DHCP ask for an address.
    """
    from simulator_core import generic
    from simulator_core.startup import apply_lab_state, renew_dhcp_clients
    from apps.labs.services import saved_keys
    sim = session.simulation
    session.config_errors = {}
    dhcp_clients = []
    for node in session.topology_doc.get("nodes", []):
        node_id = str(node.get("id"))
        if node_id not in sim.topology.devices:
            continue
        device = sim.topology.devices[node_id]
        if node.get("config") or generic.is_generic(device):
            # A generic device always boots from settings (factory ones if none).
            config, errors = saved_keys.unseal(node.get("config") or {})
            errors += apply_lab_state(sim, node_id, config)
            if errors:
                session.config_errors[node_id] = errors
        device = sim.topology.devices[node_id]
        if (node.get("dhcp") and device.model == DeviceModel.HOST
                and not getattr(device, "is_phone", False)):
            dhcp_clients.append(node_id)
    # The lab starts as if it had been running: spanning tree has settled
    # (changes from now on go through listening / learning).
    sim.settle_stp()
    renew_dhcp_clients(sim, dhcp_clients)


def get_lab_configs(session: SimulationSession) -> dict[str, Any]:
    """
    What each device keeps when the lab stops (simulator_core.startup), with
    keys and password hashes encrypted (saved_keys).
    """
    from simulator_core.startup import lab_state
    from apps.labs.services import saved_keys
    sim = session.simulation
    return {"devices": {dev_id: saved_keys.seal(lab_state(sim, dev_id)) for dev_id in sim.topology.devices}}


def get_session(session_id: str, user_id: Any = None) -> SimulationSession:
    """
    Return an existing session or raise SessionNotFound (a KeyError).

    With ``user_id``, only that person's labs are found (labs started
    outside a request, with no owner, are anyone's).

    Lab time follows the wall clock: every request for a running lab first
    lets the real time since the previous request pass in the simulation,
    so MAC addresses age out and errdisable recovery fires as on a real
    switch.
    """
    session = _sessions.get(session_id)
    if session is None:
        raise SessionNotFound(session_id, _ended.get(session_id))
    if user_id is not None and session.owner_id is not None and session.owner_id != user_id:
        raise SessionNotFound(session_id)
    now = time.monotonic()
    elapsed, session.last_wall = now - session.last_wall, now
    if elapsed > 0:
        session.simulation.advance_time(elapsed)
    return session


def delete_session(session_id: str, user_id: Any = None) -> None:
    """Remove a session from memory (with ``user_id``: only that person's)."""
    with _sessions_lock:
        session = _sessions.get(session_id)
        if session is None:
            return
        if user_id is not None and session.owner_id is not None and session.owner_id != user_id:
            return
        _end(session_id, None)


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------

def run_ping(session: SimulationSession, device_id: str, target_ip: str,
             count: int = 4) -> dict[str, Any]:
    """
    Issue a ping from a device in the simulation and run the simulation
    to completion.  Returns a JSON-serializable dict with the ping result
    and the event trace.
    """
    sim = session.simulation
    host = sim.get_host(device_id)
    first = sim.trace_total
    result = host.ping(target_ip, count=count)
    sim.run()
    session.last_ping = result
    events, _ = sim.trace_since(first)

    return {
        "ping": _ping_result_to_dict(result),
        # This ping's events (the packet trace pane reads all traffic from
        # the trace endpoint).
        "trace": _trace_to_list(events, sim),
    }


def _server_services(session: SimulationSession, device_id: str):
    """The services of a Server appliance; KeyError if it is not one."""
    try:
        host = session.simulation.get_host(device_id)
    except KeyError:
        raise KeyError(f"Device {device_id!r} is not a server.") from None
    if host.services is None:
        raise KeyError(f"Device {device_id!r} is not a server.")
    return host.services


def get_server_services(session: SimulationSession, device_id: str) -> dict[str, Any]:
    """Configuration and state of a server's DHCP, DNS and syslog services."""
    return _server_services(session, device_id).to_dict(session.simulation.lab_time)


def configure_server_services(session: SimulationSession, device_id: str,
                              data: dict[str, Any]) -> dict[str, Any]:
    """Apply the Services panel's form (ValueError names a bad field)."""
    _server_services(session, device_id).configure(data)
    return get_server_services(session, device_id)


def clear_server_syslog(session: SimulationSession, device_id: str) -> dict[str, Any]:
    _server_services(session, device_id).clear_syslog()
    return get_server_services(session, device_id)


def clear_server_dns_log(session: SimulationSession, device_id: str) -> dict[str, Any]:
    """Empty the query log of the server's DNS tab."""
    _server_services(session, device_id).dns.clear_log()
    return get_server_services(session, device_id)


def clear_server_dns_cache(session: SimulationSession, device_id: str) -> dict[str, Any]:
    """Forget the answers the DNS server kept from its forwarder."""
    _server_services(session, device_id).dns.clear_cache()
    return get_server_services(session, device_id)


def clear_server_snmp_log(session: SimulationSession, device_id: str) -> dict[str, Any]:
    """Empty the trap log of the server's SNMP tab."""
    _server_services(session, device_id).snmp.clear_log()
    return get_server_services(session, device_id)


SNMP_ACTIONS = ("snmp_get", "snmp_walk", "snmp_set")
_SYSTEM_OBJECTS = ("sysDescr.0", "sysObjectID.0", "sysUpTime.0", "sysContact.0", "sysName.0",
                   "sysLocation.0")


def snmp_poll(session: SimulationSession, device_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """
    A poll from the server's SNMP manager: Get (default: the system group),
    a walk of a subtree (GetNext) or a Set of sysName / sysContact /
    sysLocation.  The v3 passwords are hashed for this request only and
    never returned.  ValueError names a bad field.
    """
    from ipaddress import IPv4Address
    from simulator_core.l3 import snmp as S, snmp_manager as M
    _server_services(session, device_id)
    host = session.simulation.get_host(device_id)
    try:
        target = IPv4Address(str(data.get("target") or "").strip())
    except ValueError:
        raise ValueError("Enter the agent's IPv4 address.") from None
    cred = M.Credentials.from_dict(data)
    action = data.get("action")
    sim = session.simulation
    if action == "snmp_get":
        names = data.get("oids") or list(_SYSTEM_OBJECTS)
        if not isinstance(names, list) or not 1 <= len(names) <= S.MAX_VARBINDS:
            raise ValueError(f"Ask for 1 to {S.MAX_VARBINDS} objects.")
        oids = [S.resolve(str(n)) for n in names]
        if None in oids:
            raise ValueError(f"Not an object: {names[oids.index(None)]}.")
        answer = M.get(sim, host, target, cred, oids)
    elif action == "snmp_walk":
        subtree = S.resolve(str(data.get("subtree") or "system"))
        if subtree is None:
            raise ValueError("Not a subtree: use a name such as system or ifTable, or an OID.")
        answer = M.walk(sim, host, target, cred, subtree)
    else:
        oid = S.resolve(str(data.get("oid") or ""))
        value = str(data.get("value") or "")
        if oid is None:
            raise ValueError("Choose the object to set.")
        if len(value) > 255:
            raise ValueError("The value is longer than 255 characters.")
        answer = M.set_value(sim, host, target, cred, oid, value)
    return {"ok": answer.ok, "error": answer.error, "varbinds": M.rows(answer.varbinds)}


def clear_server_file_log(session: SimulationSession, device_id: str) -> dict[str, Any]:
    """Empty the transfer log of the server's Files tab."""
    _server_services(session, device_id).files.clear_log()
    return get_server_services(session, device_id)


def delete_server_file(session: SimulationSession, device_id: str, name: str) -> dict[str, Any]:
    """Delete a file the server received (KeyError: none; ValueError: an IOS image)."""
    files = _server_services(session, device_id).files
    if name not in files.files:
        raise KeyError(f"No file {name!r} on the server.")
    if not files.delete(name):
        raise ValueError(f"{name} is a platform image and cannot be deleted.")
    return get_server_services(session, device_id)


def read_server_file(session: SimulationSession, device_id: str, name: str) -> dict[str, Any]:
    """The text of a configuration file on the server (KeyError: none)."""
    text = _server_services(session, device_id).files.file_text(name)
    if text is None:
        raise KeyError(f"No configuration file {name!r} on the server.")
    return {"name": name, "text": text}


def clear_server_web_log(session: SimulationSession, device_id: str) -> dict[str, Any]:
    """Empty the request log of the server's Web tab."""
    _server_services(session, device_id).web.clear_log()
    return get_server_services(session, device_id)


WEB_PAGE_ACTIONS = ("read_page", "save_page", "delete_page", "restore_page")


def web_page_action(session: SimulationSession, device_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """
    Read, save, delete or restore (a default page) one page of the server's
    web site.  KeyError: no such page; ValueError names what is wrong.
    """
    web = _server_services(session, device_id).web
    action, name = data.get("action"), str(data.get("name") or "")
    if action == "save_page":
        web.save_page(name, data.get("text"))
    elif action == "restore_page":
        if not web.restore_page(name):
            raise ValueError(f"{name[:70]} is not a default page.")
    elif name not in web.pages:
        raise KeyError(f"No page {name[:70]!r} on the server.")
    elif action == "read_page":
        return {"name": name, "text": web.pages[name]}
    else:
        web.delete_page(name)
    return get_server_services(session, device_id)


def browse(session: SimulationSession, device_id: str, url: Any) -> dict[str, Any]:
    """
    Open *url* in the browser of a PC or server, through the lab's network
    (simulator_core.l3.web_client; nothing outside the lab is reached).  The
    answer holds the page, or ``error``: "name", "refused", "timed out",
    "unreachable", "no route", "tls" or "lost".  KeyError: not a PC;
    ValueError: not a web address.
    """
    from simulator_core.cli import CLISession
    from simulator_core.l3 import web_client
    device = session.simulation.topology.devices.get(device_id)
    if device is None or device.model != DeviceModel.HOST or any(
            getattr(device, kind, False) for kind in ("is_phone", "is_cloud", "is_hub", "is_cucm")):
        raise KeyError(f"Device {device_id!r} has no web browser.")
    target = web_client.parse_url(url)
    cli = CLISession(device_id=device_id, simulation=session.simulation)
    try:
        page = web_client.open_page(cli, target)
    finally:
        cli.close()
    return {"url": page.url, "error": page.error, "address": page.address, "status": page.status,
            "reason": page.reason, "content_type": page.content_type, "size": page.size,
            "text": page.text, "certificate": page.certificate, "styles": page.styles}


def clear_server_aaa_log(session: SimulationSession, device_id: str) -> dict[str, Any]:
    """Empty the TACACS+ / RADIUS log of the server's AAA tab."""
    _server_services(session, device_id).aaa.clear_log()
    return get_server_services(session, device_id)


# ---------------------------------------------------------------------------
# The Internet cloud: its ISP addresses and the hosts beyond it
# ---------------------------------------------------------------------------

def _cloud(session: SimulationSession, device_id: str):
    device = session.simulation.topology.devices.get(device_id)
    if device is None or not getattr(device, "is_cloud", False):
        raise KeyError(f"Device {device_id!r} is not an Internet cloud.")
    return session.simulation.get_host(device_id)


def get_cloud(session: SimulationSession, device_id: str) -> dict[str, Any]:
    return _cloud(session, device_id).config()


def configure_cloud(session: SimulationSession, device_id: str,
                    data: dict[str, Any]) -> dict[str, Any]:
    """Save the panel's form (ValueError names a bad field)."""
    cloud = _cloud(session, device_id)
    cloud.configure(data, bounce=True)
    session.simulation.run()
    return cloud.config()


# ---------------------------------------------------------------------------
# Generic switch and router: their settings panel; the hub's status
# ---------------------------------------------------------------------------

def _generic_kind(session: SimulationSession, device_id: str) -> str:
    from simulator_core import generic
    device = session.simulation.topology.devices.get(device_id)
    kind = generic.kind_of(device) if device is not None else None
    if kind is None:
        raise KeyError(f"Device {device_id!r} is not a generic switch, router or hub.")
    return kind


def get_generic(session: SimulationSession, device_id: str) -> dict[str, Any]:
    """{"kind", "ports", "settings", "status"} (a hub has no settings)."""
    from simulator_core import generic
    kind = _generic_kind(session, device_id)
    device = session.simulation.topology.devices[device_id]
    return {"kind": kind, "ports": generic.ports(device),
            "settings": generic.settings_of(device) if kind != "hub" else None,
            "status": generic.status(session.simulation, device_id)}


def configure_generic(session: SimulationSession, device_id: str,
                      data: dict[str, Any]) -> dict[str, Any]:
    """Apply the panel's settings (ValueError names a bad field)."""
    from simulator_core import generic
    if _generic_kind(session, device_id) == "hub":
        raise ValueError("A hub has no settings.")
    errors = generic.apply(session.simulation, device_id, data)
    _close_console(session, device_id)
    return {**get_generic(session, device_id), "errors": errors}


# ---------------------------------------------------------------------------
# CUCM: the CUCM Administration panel
# ---------------------------------------------------------------------------

def _call_manager(session: SimulationSession, device_id: str):
    """The call server of a CUCM appliance; KeyError if it is not one."""
    try:
        host = session.simulation.get_host(device_id)
    except KeyError:
        raise KeyError(f"Device {device_id!r} is not a CUCM server.") from None
    if host.call_manager is None:
        raise KeyError(f"Device {device_id!r} is not a CUCM server.")
    return host


def get_cucm(session: SimulationSession, device_id: str) -> dict[str, Any]:
    """CUCM's configuration, its phones' registrations and the calls in progress."""
    host = _call_manager(session, device_id)
    return host.call_manager.status(host._own_ip())


def configure_cucm(session: SimulationSession, device_id: str,
                   data: dict[str, Any]) -> dict[str, Any]:
    """Save the panel's form (ValueError names a bad field)."""
    host = _call_manager(session, device_id)
    host.call_manager.configure(data)
    session.simulation.run()          # phones removed from the list are reset
    return get_cucm(session, device_id)


def cucm_action(session: SimulationSession, device_id: str,
                data: dict[str, Any]) -> dict[str, Any]:
    """``{"action": "reset", "mac": ...}`` resets one phone; without mac, every phone."""
    host = _call_manager(session, device_id)
    if data.get("action") != "reset":
        raise ValueError("Unknown action.")
    mac = data.get("mac")
    if mac is not None and host.call_manager.reset(str(mac)) == 0:
        raise ValueError(f"Phone {mac} is not registered.")
    if mac is None:
        host.call_manager.reset()
    session.simulation.run()
    return get_cucm(session, device_id)


# ---------------------------------------------------------------------------
# IP phones: the phone's keys and screen
# ---------------------------------------------------------------------------

#: What the phone panel can press: action → the phone method it calls.
PHONE_ACTIONS = ("offhook", "onhook", "press", "dial", "answer", "redial")


def _phone_live(phone) -> dict[str, Any]:
    """
    A phone's screen for the live state.  The call timer is left out (it
    would change the live state every second): the panel counts from the
    moment it sees the call connect.
    """
    screen = phone.screen()
    screen.pop("connected_for", None)
    return {"voice_vlan": phone.voice_vlan, "dhcp": phone.dhcp_state(), **screen}


def phone_action(session: SimulationSession, device_id: str,
                 data: dict[str, Any]) -> dict[str, Any]:
    """
    Press a key on an IP phone and run the simulation, so the call server
    answers and the other phone rings in the same request.  *data* is
    ``{"action": "offhook" | "onhook" | "answer" | "redial"}``,
    ``{"action": "press", "key": "0"-"9" | "*" | "#"}`` or
    ``{"action": "dial", "number": "1002"}``.

    Returns the phone's screen (with the call timer).  Raises KeyError for
    a device that is not an IP phone and ValueError for a bad action.
    """
    sim = session.simulation
    device = sim.topology.devices.get(device_id)
    if device is None or not getattr(device, "is_phone", False):
        raise KeyError(f"No IP phone {device_id!r}.")
    if sim.is_offline(device_id):
        raise ValueError("The phone is starting up.")
    action = data.get("action")
    if action not in PHONE_ACTIONS:
        raise ValueError(f"action: one of {', '.join(PHONE_ACTIONS)}.")
    phone = sim.get_host(device_id)
    if action == "press":
        phone.press(str(data.get("key") or ""))
    elif action == "dial":
        phone.dial(str(data.get("number") or "").strip())
    else:
        getattr(phone, action)()
    sim.run()
    return {"phone": {"voice_vlan": phone.voice_vlan, "dhcp": phone.dhcp_state(),
                      **phone.screen()}}


# ---------------------------------------------------------------------------
# Live state for the canvas
# ---------------------------------------------------------------------------

#: Port states the canvas draws, most severe first (a link shows its worse end).
_PORT_ORDER = ("admin-down", "err-disabled", "down", "blocking", "learning", "monitoring", "up")


def _port_live_state(sim, device_id: str, name: str) -> str:
    """
    What a cabled port is doing, for the canvas: "up", "down", "admin-down"
    (shutdown), "err-disabled", on a switch "blocking" / "learning" when
    spanning tree forwards none of the VLANs the port carries, or
    "monitoring" for a SPAN destination port (it sends only mirrored copies).
    """
    from simulator_core.l2.stp import PortState
    device = sim.topology.devices.get(device_id)
    iface = device.interfaces.get(name) if device is not None else None
    if iface is None or sim.is_offline(device_id):
        return "down"
    if iface.err_disabled:
        return "err-disabled"
    if iface.admin_state == InterfaceState.DOWN:
        return "admin-down"
    if iface.oper_state != InterfaceState.UP:
        return "down"
    if iface.span_destination is not None:
        return "monitoring"
    if device.model != DeviceModel.SWITCH or not iface.is_physical_switchport:
        return "up"
    switch = sim.get_switch(device_id)
    # A bundled EtherChannel member runs spanning tree as its port-channel.
    stp_name = f"Po{iface.channel_group}" if iface.in_bundle else name
    carried = [v for v in sorted(switch.vlans) if switch._port_carries_vlan(name, v)]
    if not carried:
        return "up"     # e.g. an access port in a VLAN that is not in the database
    states = [switch.stp.get_port_state(stp_name, v) for v in carried]
    if any(s == PortState.FORWARDING for s in states):
        return "up"
    if any(s in (PortState.LISTENING, PortState.LEARNING) for s in states):
        return "learning"
    return "blocking"


def get_live_state(session: SimulationSession) -> dict[str, Any]:
    """
    What the canvas shows while the lab runs: each device's current
    hostname, a host's address (static or from DHCP), whether a device is
    booting (power cycle, reload, boot loader), and each link's state at
    both ends.
    """
    sim = session.simulation
    devices: dict[str, Any] = {}
    for dev_id, device in sim.topology.devices.items():
        entry: dict[str, Any] = {"hostname": device.hostname,
                                 "booting": sim.is_offline(dev_id)}
        if device.model == DeviceModel.HOST:
            iface = next((i for i in device.interfaces.values()
                          if not (i.is_loopback or i.is_svi or i.is_subinterface)), None)
            entry["ip"] = str(iface.ip_config) if iface is not None and iface.ip_config else None
            entry["gateway"] = iface.default_gateway if iface is not None else None
            dns = sim.get_host(dev_id).dns_server()     # static, or from DHCP
            entry["dns"] = str(dns) if dns else None
            entry["dhcp"] = sim.get_host(dev_id).dhcp_enabled
            # No DHCP server answered: it uses a 169.254.x.x address of its own.
            entry["autoconfigured"] = sim.get_host(dev_id).autoconfigured
            if iface is not None:
                entry.update(_host_ipv6_live(sim, dev_id, iface))
            if getattr(device, "is_phone", False):
                entry["phone"] = _phone_live(sim.get_host(dev_id))
            if getattr(device, "is_cloud", False):
                entry["cloud"] = {"ports": sim.get_host(dev_id).config()["ports"]}
            cm = sim.get_host(dev_id).call_manager
            if cm is not None:
                entry["cucm"] = {"registered": cm.tel.registered_count(),
                                 "phones": len(cm.tel.ephones), "calls": len(cm.tel.calls)}
        devices[dev_id] = entry
    links: dict[str, Any] = {}
    for link in sim.topology.links:
        a = _port_live_state(sim, *link.endpoint_a)
        b = _port_live_state(sim, *link.endpoint_b)
        worst = min((a, b), key=_PORT_ORDER.index)
        links[link.id] = {"state": worst, "a": a, "b": b}
    return {"devices": devices, "links": links}


_HOSTNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,62}$")


def _ipv6_stack(sim, device_id: str):
    proto = (sim._routers.get(device_id) or sim._hosts.get(device_id)
             or sim._switches.get(device_id))
    return getattr(proto, "ipv6", None) if proto is not None else None


def _iface_ipv6(sim, device_id: str, iface) -> Optional[dict[str, Any]]:
    """An interface's IPv6 addresses (None when it has no IPv6)."""
    from simulator_core.l3 import ipv6 as V6
    ll = V6.link_local(iface)
    if ll is None:
        return None
    stack = _ipv6_stack(sim, device_id)
    gateway = stack.gateway(iface) if stack is not None and not stack.is_router else None
    return {
        "link_local": V6.fmt(ll),
        "addresses": [f"{V6.fmt(a.address)}/{a.prefix_len}" for a in V6.global_addresses(iface)],
        "gateway": V6.fmt(gateway) if gateway is not None else None,
    }


def _host_ipv6_live(sim, device_id: str, iface) -> dict[str, Any]:
    """A PC's IPv6 for the canvas: its settings and what it is using now."""
    from simulator_core.l3.ipv6 import host_settings
    settings = host_settings(iface)
    if settings is None:
        return {}
    return {"ipv6": {**settings, "current": _iface_ipv6(sim, device_id, iface)}}


def update_live_device(session: SimulationSession, device_id: str,
                       data: dict[str, Any]) -> dict[str, Any]:
    """
    Apply what the Edit dialog changed to a running device:

    - ``hostname``: any device;
    - ``addressing`` (PCs and servers): ``{"mode": "dhcp"}`` asks for an
      address now (``ipconfig /renew``); ``{"mode": "static", "ip":
      "192.168.1.10/24", "gateway": ..., "dns": ...}`` sets them (an
      empty ip clears the address).

    Raises KeyError for an unknown device and ValueError for a bad value.
    Returns the device's live state (as ``live/`` reports it) plus, after
    DHCP, whether a lease was obtained.
    """
    from ipaddress import IPv4Interface
    sim = session.simulation
    device = sim.topology.devices.get(device_id)
    if device is None:
        raise KeyError(f"Device {device_id!r} not found.")
    result: dict[str, Any] = {}

    hostname = data.get("hostname")
    if hostname is not None:
        hostname = str(hostname).strip()
        if not _HOSTNAME_RE.match(hostname):
            raise ValueError("Hostname: start with a letter; letters, digits, '.', '_' and '-' "
                             "only, at most 63 characters.")
        device.hostname = hostname

    addressing = data.get("addressing")
    if addressing is not None:
        if device.model != DeviceModel.HOST:
            raise ValueError("Only PCs and servers take addressing here: configure routers "
                             "and switches from their console.")
        if getattr(device, "is_phone", False):
            raise ValueError("An IP phone takes its address by DHCP, in the voice VLAN "
                             "its switch port gives it.")
        if getattr(device, "is_cloud", False):
            raise ValueError("The Internet cloud has an ISP address on every port: set them "
                             "in its own panel.")
        if getattr(device, "is_hub", False):
            raise ValueError("A hub has no address.")
        if not isinstance(addressing, dict):
            raise ValueError("addressing must be an object.")
        host = sim.get_host(device_id)
        iface = host._primary_interface()

        def address(field: str) -> Optional[str]:
            text = str(addressing.get(field) or "").strip()
            if not text:
                return None
            try:
                return str(IPv4Address(text))
            except ValueError:
                raise ValueError(f"{field}: {text!r} is not an IPv4 address.") from None

        mode = addressing.get("mode")
        if mode == "dhcp":
            iface.dns_server = None               # the DNS server comes from DHCP
            exchange = host.dhcp_obtain()
            result["dhcp_bound"] = exchange.state == "bound"
        elif mode == "static":
            ip = str(addressing.get("ip") or "").strip()
            gateway, dns = address("gateway"), address("dns")
            if ip:
                try:
                    IPv4Interface(ip)
                except ValueError:
                    raise ValueError(f"ip: {ip!r} is not an address with a prefix "
                                     "(e.g. 192.168.1.10/24).") from None
                if "/" not in ip:
                    raise ValueError("ip: add the prefix length, e.g. 192.168.1.10/24.")
                iface.set_ip(ip)
            else:
                iface.ip_config = None
            iface.default_gateway = gateway
            iface.dns_server = dns
            host.use_static_address()
        else:
            raise ValueError('addressing.mode must be "static" or "dhcp".')
    ipv6 = data.get("ipv6")
    if ipv6 is not None:
        if (device.model != DeviceModel.HOST or getattr(device, "is_phone", False)
                or getattr(device, "is_cloud", False) or getattr(device, "is_hub", False)):
            raise ValueError("Only PCs and servers take IPv6 settings here: configure routers "
                             "from their console.")
        from simulator_core.l3.ipv6 import apply_host_settings
        host = sim.get_host(device_id)
        iface = host._primary_interface()
        apply_host_settings(iface, ipv6)
        host.ipv6.ra_router.pop(iface.name, None)
        host.ipv6._solicited.discard(iface.name)
    sim.refresh_interface_states()
    if ipv6 is not None:
        sim.run()
    result.update(get_live_state(session)["devices"][device_id])
    return result


def get_device_state(session: SimulationSession, device_id: str) -> dict[str, Any]:
    """Return inspectable state for a device (interfaces, ARP cache, MAC table)."""
    sim = session.simulation
    device = sim.topology.devices.get(device_id)
    if device is None:
        raise KeyError(f"Device {device_id!r} not found.")

    state: dict[str, Any] = {
        "id": device.id,
        "hostname": device.hostname,
        "model": device.model.value,
        "interfaces": {},
    }

    for name, iface in device.interfaces.items():
        state["interfaces"][name] = {
            "name": name,
            "mac": iface.mac.value,
            "admin_state": iface.admin_state.name,
            "oper_state": iface.oper_state.name,
            "ip": str(iface.ip_config) if iface.ip_config else None,
            "gateway": iface.default_gateway,
            "ipv6": _iface_ipv6(sim, device_id, iface),
            "rx_frames": iface.rx_frames,
            "tx_frames": iface.tx_frames,
        }

    # Add protocol-specific state.
    if device.model == DeviceModel.HOST:
        host = sim.get_host(device_id)
        state["arp_cache"] = {
            str(ip): mac.value for ip, mac in host.arp_cache.items()
        }
    elif device.model == DeviceModel.SWITCH:
        switch = sim.get_switch(device_id)
        state["mac_table"] = [
            {"mac": mac, "vlan": vlan, "interface": iface}
            for (mac, vlan), iface in switch.mac_table.items()
        ]
        state["vlans"] = [
            {"id": vid, "name": vname}
            for vid, vname in switch.vlans.items()
        ]
    elif device.model == DeviceModel.ROUTER:
        router = sim.get_router(device_id)
        state["arp_cache"] = {
            str(ip): mac.value for ip, mac in router.arp_cache.items()
        }
        state["routing_table"] = [
            {
                "network": str(r.network),
                "next_hop": str(r.next_hop) if r.next_hop else "connected",
                "interface": r.outgoing_interface,
                "source": r.source.name.lower(),
                "metric": r.metric,
            }
            for r in router.routing_table.routes
        ]

    return state


def get_trace(session: SimulationSession) -> list[dict[str, Any]]:
    """Return the full event trace as a list of JSON dicts."""
    sim = session.simulation
    return _trace_to_list(sim.trace, sim)


def get_trace_since(session: SimulationSession, since: int) -> dict[str, Any]:
    """
    Events recorded from event number *since* on, for the packet trace pane:
    ``next`` is the number to ask for next time; ``start`` is higher than
    *since* when older events were dropped (the trace keeps the newest
    LIVE_TRACE_LIMIT).
    """
    sim = session.simulation
    events, start = sim.trace_since(max(0, since))
    # A switch flooding a frame "sends" it out of every port in the VLAN,
    # unplugged ones included (and drops it there): leave those out, as a
    # capture on the cables would.
    events = [e for e in events if not _unplugged_port_event(sim, e)]
    return {"trace": _trace_to_list(events[-MAX_TRACE_PAGE:], sim),
            "start": max(start, sim.trace_total - MAX_TRACE_PAGE),
            "next": sim.trace_total}


def add_live_link(session: SimulationSession, link: dict[str, Any]) -> None:
    """
    Cable two devices in a running lab.  The simulator validates the
    endpoints (devices exist, ports exist and are free), brings the ports up
    and logs the link messages; the session document is updated so the link
    survives a wipe and appears in later topology reads.
    """
    sim_link = Link(
        id=str(link["id"]),
        endpoint_a=(str(link["device_a"]), str(link["interface_a"])),
        endpoint_b=(str(link["device_b"]), str(link["interface_b"])),
    )
    session.simulation.add_link(sim_link)
    session.topology_doc.setdefault("links", []).append({
        "id": sim_link.id,
        "device_a": sim_link.endpoint_a[0], "interface_a": sim_link.endpoint_a[1],
        "device_b": sim_link.endpoint_b[0], "interface_b": sim_link.endpoint_b[1],
    })


def add_live_device(session: SimulationSession, node: dict[str, Any]) -> dict[str, Any]:
    """
    Power a new device up in a running lab (a node dropped on the canvas):
    it starts with factory settings, or with what the node kept ("config"),
    and has no cables yet.  The session document gains the node.
    """
    from simulator_core import generic
    from simulator_core.startup import apply_lab_state
    from apps.labs.services import saved_keys
    device = build_device(node)
    session.simulation.add_device(device)
    config, errors = saved_keys.unseal(node.get("config") or {})
    if node.get("config") or generic.is_generic(device):
        errors += apply_lab_state(session.simulation, device.id, config)
    session.topology_doc.setdefault("nodes", []).append(dict(node))
    return {"id": device.id, "config_errors": errors}


def remove_live_device(session: SimulationSession, device_id: str) -> bool:
    """
    Take a device out of a running lab: its cables are unplugged first (its
    neighbours see the links go down), then it is gone.  False if there is
    no such device.
    """
    if device_id not in session.simulation.topology.devices:
        return False
    _close_console(session, device_id)
    session.simulation.remove_device(device_id)
    doc = session.topology_doc
    doc["nodes"] = [n for n in doc.get("nodes", []) if str(n.get("id")) != device_id]
    doc["links"] = [l for l in doc.get("links", [])
                    if device_id not in (str(l.get("device_a")), str(l.get("device_b")))]
    return True


def remove_live_link(session: SimulationSession, link_id: str) -> bool:
    """Unplug a cable in a running lab. Returns False if no such link."""
    if not any(l.id == link_id for l in session.simulation.topology.links):
        return False
    session.simulation.remove_link(link_id)
    session.topology_doc["links"] = [
        l for l in session.topology_doc.get("links", []) if l.get("id") != link_id
    ]
    return True


def get_syslog(session: SimulationSession, since: int = 0) -> dict[str, Any]:
    """Syslog entries for every device newer than sequence *since*."""
    sim = session.simulation
    return {
        "entries": [e.to_dict() for e in sim.syslog_since(since)],
        "last_seq": sim.syslog_last_seq,
    }


def reset_session(session: SimulationSession) -> dict[str, Any]:
    """Reset the simulation to its initial state (devices boot from what they kept)."""
    session.simulation.reset()
    session.cli_sessions.clear()    # reset() ended every connection with the lab
    _boot_devices(session)
    return {
        "clock": session.simulation.clock,
        "trace": [],
    }


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------

def _ping_result_to_dict(result: PingResult) -> dict[str, Any]:
    return {
        "target_ip": result.target_ip,
        "count": result.count,
        "sent": result.sent,
        "received": result.received,
        "results": [
            {
                "sequence": r.sequence,
                "success": r.success,
                "rtt_ticks": r.rtt_ticks,
                "drop_reason": r.drop_reason,
            }
            for r in result.results
        ],
    }


def _unplugged_port_event(sim, event) -> bool:
    """A frame sent out of, or dropped at, a port with no cable."""
    from simulator_core.events import FrameDropped, FrameTransmit
    return (isinstance(event, (FrameTransmit, FrameDropped))
            and event.interface_name is not None
            and sim.topology.neighbours(event.device_id, event.interface_name) is None)


#: Events a lab keeps for its packet trace (the oldest are dropped).
LIVE_TRACE_LIMIT = 20_000
#: Most events one trace request returns.
MAX_TRACE_PAGE = 2_000


#: How the trace names each ICMP destination-unreachable code.
_UNREACHABLE = {0: "network unreachable", 1: "host unreachable", 2: "protocol unreachable",
                3: "port unreachable", 13: "administratively prohibited"}


def _frame_summary(frame) -> tuple[str, str]:
    """(protocol, one-line description) of a frame, as a packet capture shows it."""
    from simulator_core.frames import (
        ARPMessage, DHCPMessage, DNSMessage, ICMPMessage, IPv4Packet, OSPFHello, SyslogMessage,
        UDPProbe, SipMessage, VoiceMessage,
    )
    tag = f" [VLAN {frame.vlan_tag}]" if getattr(frame, "vlan_tag", None) is not None else ""
    if getattr(frame, "span_copy", False):
        tag += " (SPAN copy)"
    if getattr(frame, "cdp_payload", None) is not None:
        return "CDP", f"CDP from {frame.cdp_payload.device_id}{tag}"
    if getattr(frame, "bpdu_payload", None) is not None:
        return "STP", f"BPDU{tag}"
    payload = frame.payload
    from simulator_core.frames import IPv6Packet
    if isinstance(payload, IPv6Packet):
        from simulator_core.l3.ipv6 import describe
        protocol, text = describe(payload)
        return protocol, f"{text}{tag}"
    if isinstance(payload, ARPMessage):
        if payload.operation == ARPMessage.ARP_REQUEST:
            return "ARP", f"who-has {payload.target_ip} tell {payload.sender_ip}{tag}"
        return "ARP", f"{payload.sender_ip} is-at {payload.sender_mac.value}{tag}"
    if isinstance(payload, IPv4Packet):
        route = f"{payload.src} → {payload.dst}"
        inner = payload.payload
        if isinstance(inner, ICMPMessage):
            if inner.type == ICMPMessage.TIME_EXCEEDED:
                return "ICMP", f"time exceeded {route} (TTL expired in transit){tag}"
            if inner.type == ICMPMessage.DEST_UNREACHABLE:
                why = _UNREACHABLE.get(inner.code, f"unreachable code {inner.code}")
                return "ICMP", f"{why} {route}{tag}"
            kind = {ICMPMessage.ECHO_REQUEST: "echo request",
                    ICMPMessage.ECHO_REPLY: "echo reply"}.get(inner.type, f"type {inner.type}")
            from simulator_core.l3.traceroute import TRACERT_IDENTIFIER
            if inner.identifier == TRACERT_IDENTIFIER and inner.type == ICMPMessage.ECHO_REQUEST:
                return "ICMP", f"tracert probe {route} seq={inner.sequence} ttl={payload.ttl}{tag}"
            return "ICMP", f"{kind} {route} seq={inner.sequence}{tag}"
        if isinstance(inner, OSPFHello):
            return "OSPF", f"{inner.summary} {route}{tag}"
        from simulator_core.frames import FHRP_MESSAGES
        if isinstance(inner, FHRP_MESSAGES):
            from simulator_core.l3.fhrp import protocol_name
            return protocol_name(inner), f"{inner.summary} {route}{tag}"
        if isinstance(inner, UDPProbe):
            return "UDP", (f"traceroute probe {route} port {inner.dst_port} "
                           f"ttl={payload.ttl}{tag}")
        if isinstance(inner, DHCPMessage):
            offered = (f" ({inner.yiaddr})"
                       if inner.msg_type in (DHCPMessage.OFFER, DHCPMessage.ACK) else "")
            return "DHCP", f"{inner.name}{offered} {route}{tag}"
        if isinstance(inner, DNSMessage):
            return "DNS", f"{inner.summary} {route}{tag}"
        if isinstance(inner, SyslogMessage):
            return "Syslog", f"{route} {inner.text}{tag}"
        if isinstance(inner, VoiceMessage):
            return inner.protocol_name, f"{inner.summary} {route}{tag}"
        if isinstance(inner, SipMessage):
            return "SIP", f"{inner.summary} {route}{tag}"
        from simulator_core.frames import AAAMessage, NTPMessage, SNMPMessage, TCPSegment, TFTPMessage
        if isinstance(inner, TCPSegment):
            if inner.aaa is not None:
                return "TACACS+", f"{inner.summary} {route}{tag}"
            if inner.app in ("ftp", "ftp-data"):
                return "FTP", f"{inner.summary} {route}{tag}"
            if inner.http is not None:
                return inner.http.protocol, f"{inner.summary} {route}{tag}"
            label = {"ssh": "SSH", "telnet": "Telnet"}.get(inner.app, "TCP")
            return (label if inner.data else "TCP"), f"{inner.summary} {route}{tag}"
        if isinstance(inner, AAAMessage):
            return "RADIUS", f"{inner.summary} {route}{tag}"
        if isinstance(inner, TFTPMessage):
            return "TFTP", f"{inner.summary} {route}{tag}"
        if isinstance(inner, SNMPMessage):
            return "SNMP", f"{inner.summary} {route}{tag}"
        if isinstance(inner, NTPMessage):
            return "NTP", f"{inner.summary} {route}{tag}"
        return "IPv4", f"{route}{tag}"
    return "Ethernet", f"{frame.src_mac.value} → {frame.dst_mac.value}{tag}"


def _trace_to_list(trace: list[SimulationEvent], sim: Optional[Simulation] = None) -> list[dict[str, Any]]:
    """
    Convert a list of typed events to a list of JSON-safe dicts.  With the
    simulation, each event also names its device by hostname, and frame
    events say what the frame carries (``protocol`` and ``summary``).
    """
    items: list[dict[str, Any]] = []
    devices = sim.topology.devices if sim is not None else {}
    # A frame is shared by the events of every hop (sent, received):
    # decode each frame object once.
    decoded: dict[int, Any] = {}
    for event in trace:
        entry: dict[str, Any] = {
            "type": type(event).__name__,
            "time": event.time,
            "seq": event.seq,
        }
        owner = (getattr(event, "device_id", None) or getattr(event, "switch_id", None)
                 or getattr(event, "src_device_id", None))
        if owner in devices:
            entry["hostname"] = devices[owner].hostname
        frame = getattr(event, "frame", None)
        if frame is not None:
            entry["protocol"], entry["summary"] = _frame_summary(frame)
            _add_capture_columns(entry, event, frame, sim, decoded)
        elif sim is not None and (when := sim.capture_time(event)) is not None:
            entry["lab_time"] = round(when, 6)
        # Extract key fields without dumping the entire dataclass.
        for attr in ("device_id", "switch_id", "interface_name", "reason",
                      "mac_address", "ip_address", "vlan", "src_device_id",
                      "dst_device_id", "limit"):
            val = getattr(event, attr, None)
            if val is not None:
                entry[attr] = str(val) if not isinstance(val, (int, str, bool)) else val

        # Extract message metadata for ARP/ICMP events.
        msg = getattr(event, "message", None)
        if msg is not None:
            entry["message_type"] = type(msg).__name__
            if hasattr(msg, "operation"):
                entry["operation"] = "request" if msg.operation == 1 else "reply"
                entry["sender_ip"] = str(msg.sender_ip)
                entry["target_ip"] = str(msg.target_ip)
            if hasattr(msg, "type"):
                entry["icmp_type"] = "echo_request" if msg.type == 8 else "echo_reply"
                entry["sequence"] = msg.sequence

        items.append(entry)
    return items


def _add_capture_columns(entry: dict[str, Any], event, frame, sim: Optional[Simulation],
                         decoded: dict[int, Any]) -> None:
    """
    What the packet capture view's list and display filters need: source,
    destination, length, the lab time and the Wireshark field map
    (simulator_core.capture, which keeps every secret out of them).
    *decoded* keeps the frames already decoded during one call, by object.
    """
    from simulator_core import capture
    d = decoded.get(id(frame))
    if d is None:
        d = decoded[id(frame)] = capture.dissect(frame)
    entry["src"], entry["dst"], entry["length"], entry["fields"] = d.src, d.dst, d.length, d.fields
    when = sim.capture_time(event) if sim is not None else None
    if when is not None:
        entry["lab_time"] = round(when, 6)


#: The most packets one capture text export holds.
MAX_CAPTURE_EXPORT = 2_000


def _frame_events(sim: Simulation) -> dict[int, SimulationEvent]:
    """The trace's frame events by seq."""
    return {e.seq: e for e in sim.trace_since(0)[0] if getattr(e, "frame", None) is not None}


def _where(sim: Simulation, event) -> str:
    device = sim.topology.devices.get(event.device_id)
    name = device.hostname if device is not None else event.device_id
    return f"{name} {event.interface_name}" if event.interface_name else name


def capture_packet(session: SimulationSession, seq: int) -> Optional[dict[str, Any]]:
    """
    One frame event of the trace decoded layer by layer, for the capture
    view's details pane; None when it is no longer in the trace.
    """
    from simulator_core import capture
    from simulator_core.events import FrameDropped
    sim = session.simulation
    event = _frame_events(sim).get(seq)
    if event is None:
        return None
    d = capture.dissect(event.frame)
    out: dict[str, Any] = {"seq": seq, "layers": d.layers, "where": _where(sim, event)}
    if isinstance(event, FrameDropped):
        out["dropped"] = event.reason
    return out


def capture_export(session: SimulationSession, packets: list[dict[str, Any]], title: str = "") -> str:
    """
    Packets of the capture view as plain text (Wireshark's "Export Packet
    Dissections -> As Plain Text"): each ``{"seq", "no", "time"}`` with its
    columns and layers; a packet no longer in the trace says so.
    """
    from simulator_core import capture
    from simulator_core.events import FrameDropped
    sim = session.simulation
    events = _frame_events(sim)
    rows = []
    for p in packets[:MAX_CAPTURE_EXPORT]:
        event = events.get(p["seq"])
        row: dict[str, Any] = {"no": p["no"], "time": float(p["time"]), "src": "", "dst": "",
                               "protocol": "", "length": 0, "info": "", "layers": None}
        if event is not None:
            d = capture.dissect(event.frame)
            protocol, info = _frame_summary(event.frame)
            row.update(src=d.src, dst=d.dst, protocol=protocol, length=d.length, info=info,
                       layers=d.layers, where=_where(sim, event))
            if isinstance(event, FrameDropped):
                row["dropped"] = event.reason
        rows.append(row)
    return capture.export_text(rows, title=title)


def capture_copy(session: SimulationSession, seqs: list[int]) -> list[dict[str, Any]]:
    """
    Packets of the trace with their columns, filter fields and layers, to keep
    after the lab has stopped (a question's packet capture): numbered from 1,
    timed from the first.  Packets no longer in the trace are left out.
    """
    from simulator_core import capture
    from simulator_core.events import FrameDropped
    sim = session.simulation
    events = _frame_events(sim)
    out: list[dict[str, Any]] = []
    first: Optional[float] = None
    for event in (events[s] for s in seqs if s in events):
        d = capture.dissect(event.frame)
        protocol, info = _frame_summary(event.frame)
        when = sim.capture_time(event) or 0.0
        first = when if first is None else first
        row: dict[str, Any] = {
            "no": len(out) + 1, "time": round(max(0.0, when - first), 6), "where": _where(sim, event),
            "src": d.src, "dst": d.dst, "protocol": protocol, "length": d.length, "info": info,
            "fields": d.fields, "layers": d.layers,
        }
        if isinstance(event, FrameDropped):
            row["dropped"] = event.reason
        out.append(row)
    return out


def get_or_create_cli_session(session: SimulationSession, device_id: str):
    """
    Return the existing CLISession for *device_id* in *session*, or
    create a new one.  Raises KeyError if *device_id* does not exist.
    """
    if device_id not in session.simulation.topology.devices:
        raise KeyError(f"Device {device_id!r} not found in simulation.")
    from simulator_core import generic
    kind = generic.kind_of(session.simulation.topology.devices[device_id])
    if kind is not None:
        raise KeyError(f"The {kind} has no console: use its panel." if kind != "hub"
                       else "A hub has no console.")

    if device_id not in session.cli_sessions:
        from simulator_core.cli import CLISession
        session.cli_sessions[device_id] = CLISession(
            device_id=device_id,
            simulation=session.simulation,
        )
    return session.cli_sessions[device_id]

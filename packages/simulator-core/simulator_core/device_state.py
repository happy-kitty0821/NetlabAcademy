"""
simulator_core.device_state
~~~~~~~~~~~~~~~~~~~~~~~~~~~
Saving and loading a device's whole configuration, for ``write memory``,
``reload`` and password recovery.

The simulator keeps configuration as live objects (the topology ``Device``
with its interfaces and ``DeviceConfig``, plus the ``Switch`` / ``Router``
protocol object: VLANs, STP, static routes, DHCP pools, ...), not as text.
A saved configuration is therefore a deep copy of those objects, taken when
the student saves, alongside the text ``show startup-config`` prints.

Booting loads that copy back, or, when the device boots without its
configuration (config register 0x2142, ``config.text`` renamed), the device
as the lab first started it.

What survives a reload lives in NVRAM / flash and is carried over from the
old device: the saved configuration files and the configuration register.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from simulator_core.types import DeviceModel

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation
    from simulator_core.topology import Device


@dataclass
class DeviceSnapshot:
    """Configuration of one device: its topology Device and protocol object."""
    device: "Device"
    protocol: Any = None   # Switch | Router | None (hosts)


# DeviceConfig fields that are stored in NVRAM / flash, not in the
# configuration itself: they survive reloads and are never part of a
# snapshot (a snapshot inside a snapshot would grow on every save).
NVRAM_FIELDS = ("saved_configs", "flash_files", "config_register", "next_config_register")

# Protocol-object state learned at run time; a booting device starts empty.
_RUNTIME_ATTRS = (
    "_mac_table", "_mac_seen", "_frames_seen", "_mac_moves", "_flap_logged",
    "_mgmt_arp", "_mgmt_pending_arp", "_mgmt_pending_echo", "_mgmt_pending_udp",
    "_arp_cache", "_pending_arp", "_pending_ping_arp", "_pending_echo",
)


def _reset_learned(proto) -> None:
    """
    Empty what a device learns while it runs, so a reload starts clean:
    MAC / ARP tables, CDP neighbours, DHCP server leases and counters,
    addresses leased by ``ip address dhcp``, names learned from DNS,
    DHCP snooping bindings (``ip source binding`` entries are
    configuration and stay), DAI statistics, rate-limit windows and
    dynamically learned port-security addresses (sticky and configured
    ones are configuration and stay).
    """
    from simulator_core.l2.port_security import SECURE_DYNAMIC
    for attr in _RUNTIME_ATTRS:
        value = getattr(proto, attr, None)
        if hasattr(value, "clear"):
            value.clear()
    cdp = getattr(proto, "cdp_manager", None)
    if cdp is not None:
        cdp.clear()
    lldp = getattr(proto, "lldp", None)
    if lldp is not None:
        lldp.clear()
    dhcp = getattr(proto, "dhcp", None)
    if dhcp is not None:
        dhcp.clear_bindings()
        dhcp.clear_conflicts()
        for counters in (dhcp.received, dhcp.sent):
            for key in counters:
                counters[key] = 0
    clients = getattr(proto, "dhcp_clients", None)
    if clients is not None:
        clients.clear_runtime()
    proto.__dict__.pop("name_resolver", None)
    telephony = getattr(proto, "telephony", None)
    if telephony is not None:
        telephony.clear_runtime()
    ospf = proto.__dict__.get("ospf")
    if ospf is not None:
        # Neighbours, the database and OSPF routes are learned, not saved.
        ospf.clear_runtime()
        from simulator_core.l3.routing import RouteSource
        table = getattr(proto, "_routing_table", None) or proto.__dict__.get("_l3_table")
        if table is not None:
            table._routes = [r for r in table._routes if r.source != RouteSource.OSPF]
    ospfv3 = proto.__dict__.get("ospfv3")
    if ospfv3 is not None:
        ospfv3.clear_runtime()
    ipv6 = proto.__dict__.get("ipv6")
    if ipv6 is not None:
        # Neighbours, SLAAC addresses, RA timers and OSPFv3 routes are learned, not saved.
        ipv6.clear_runtime()
        ipv6.ospf_routes = []
    acl = proto.__dict__.get("acl")
    if acl is not None:
        # Access-list match counters and log timers restart at boot.
        acl.clear_runtime()
    for key in ("prefix_lists", "ipv6_prefix_lists"):
        prefix_lists = proto.__dict__.get(key)
        if prefix_lists is not None:
            # Prefix-list hit counts restart at boot.
            prefix_lists.clear_runtime()
    nat = proto.__dict__.get("nat")
    if nat is not None:
        # NAT translations are learned; static mappings stay.
        nat.clear_runtime()
    snooping = getattr(proto, "snooping", None)
    if snooping is not None:
        snooping.bindings.clear()
        snooping._counts.clear()
    raguard = proto.__dict__.get("raguard")
    if raguard is not None:
        # RA guard drop counters restart at boot; policies are configuration.
        raguard.clear_runtime()
    tcp = proto.__dict__.get("tcp")
    if tcp is not None:
        # Telnet / SSH connections and login failures end with a reload.
        tcp.clear_runtime()
    aaa = proto.__dict__.get("aaa")
    if aaa is not None:
        # AAA server statistics and sessions start again at boot.
        aaa.clear_runtime()
    snmp = proto.__dict__.get("snmp")
    if snmp is not None:
        # SNMP counters and pending informs start again at boot.
        snmp.clear_runtime()
    ntp = proto.__dict__.get("ntp")
    if ntp is not None:
        # The clock restarts unset and NTP synchronises again.
        ntp.clear_runtime(getattr(proto, "_sim", None))
    fhrp = proto.__dict__.get("fhrp")
    if fhrp is not None:
        # HSRP / VRRP / GLBP states, routers heard and track states are
        # learned; groups and track objects are configuration.
        fhrp.clear_runtime()
    dai = getattr(proto, "dai", None)
    if dai is not None:
        dai.stats.clear()
        dai._counts.clear()
    for psec in getattr(proto, "_psec", {}).values():
        psec.remove_kind(SECURE_DYNAMIC)
        psec.violation_count = 0
        psec.last_source = None


def _memo(sim: "Simulation") -> dict[int, Any]:
    # Protocol objects point back at the simulation (and through it the
    # topology); those are shared, never copied.
    return {id(sim): sim, id(sim.topology): sim.topology}


def _protocol(sim: "Simulation", device_id: str):
    return sim._switches.get(device_id) or sim._routers.get(device_id)


def capture(sim: "Simulation", device_id: str) -> DeviceSnapshot:
    """Deep copy of the device's current (running) configuration."""
    device = sim.topology.devices[device_id]
    cfg = device.config
    saved = {name: getattr(cfg, name) for name in NVRAM_FIELDS}
    cfg.saved_configs = {}
    cfg.flash_files = {}
    try:
        snap = copy.deepcopy(DeviceSnapshot(device, _protocol(sim, device_id)), _memo(sim))
    finally:
        for name, value in saved.items():
            setattr(cfg, name, value)
    return snap


def load(sim: "Simulation", device_id: str, snapshot: Optional[DeviceSnapshot]) -> None:
    """
    Make *snapshot* the device's running configuration; ``None`` loads the
    device as the lab started it (no configuration).  NVRAM contents carry
    over, as does a switch's VLAN database (vlan.dat); what the device
    learned at run time starts empty (see ``_reset_learned``); line
    protocol, routes and the spanning tree are recomputed.
    """
    from simulator_core.devices.router import Router
    from simulator_core.devices.switch import Switch

    old = sim.topology.devices[device_id]
    old_proto = _protocol(sim, device_id)
    if snapshot is not None:
        fresh = copy.deepcopy(snapshot, _memo(sim))
        device, proto = fresh.device, fresh.protocol
    else:
        initial = sim._topology_snapshot.devices.get(device_id)
        device = copy.deepcopy(initial if initial is not None else old)
        if initial is None:
            from simulator_core.device_config import DeviceConfig
            device.config = DeviceConfig()
        proto = None

    for name in NVRAM_FIELDS:
        setattr(device.config, name, getattr(old.config, name))
    device.config.config_modified = False
    for iface in device.interfaces.values():
        iface.err_disabled = None
    sim.topology.devices[device_id] = device

    if device.model == DeviceModel.SWITCH:
        sim._switches[device_id] = proto if proto is not None else Switch(device=device, simulation=sim)
        proto = sim._switches[device_id]
    elif device.model == DeviceModel.ROUTER:
        sim._routers[device_id] = proto if proto is not None else Router(device=device, simulation=sim)
        proto = sim._routers[device_id]

    if proto is not None:
        _reset_learned(proto)
        cdp = getattr(proto, "cdp_manager", None)
        if cdp is not None:
            cdp.hostname = device.hostname
        if old_proto is not None and device.model == DeviceModel.SWITCH:
            # VLANs live in flash:vlan.dat on a 2960, not in the
            # configuration: they survive a reload and password recovery.
            proto._vlans = dict(old_proto._vlans)
            proto.vtp = old_proto.vtp            # vlan.dat holds the VTP settings too
            proto._vlan_shut = set(old_proto._vlan_shut)
            proto._vlan_suspended = set(old_proto._vlan_suspended)
    for key in [k for k in sim._cdp_last_tx if k[0] == device_id]:
        del sim._cdp_last_tx[key]
    for key in [k for k in sim._lldp_last_tx if k[0] == device_id]:
        del sim._lldp_last_tx[key]
    sim.refresh_interface_states()

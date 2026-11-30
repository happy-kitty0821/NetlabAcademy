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
NVRAM_FIELDS = ("saved_configs", "config_register", "next_config_register")

# Protocol-object state learned at run time; a booting device starts empty.
_RUNTIME_ATTRS = (
    "_mac_table", "_mac_seen", "_frames_seen", "_mac_moves", "_flap_logged",
    "_mgmt_arp", "_mgmt_pending_arp", "_mgmt_pending_echo",
    "_arp_cache", "_pending_arp", "_pending_ping_arp", "_pending_echo",
)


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
    over, run-time tables (MAC, ARP, CDP neighbours) start empty, and line
    protocol, routes and the spanning tree are recomputed.
    """
    from simulator_core.devices.router import Router
    from simulator_core.devices.switch import Switch

    old = sim.topology.devices[device_id]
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
        for attr in _RUNTIME_ATTRS:
            value = getattr(proto, attr, None)
            if hasattr(value, "clear"):
                value.clear()
        cdp = getattr(proto, "cdp_manager", None)
        if cdp is not None:
            cdp._neighbors.clear()
            cdp._last_seen.clear()
            cdp.hostname = device.hostname
    for key in [k for k in sim._cdp_last_tx if k[0] == device_id]:
        del sim._cdp_last_tx[key]
    sim.refresh_interface_states()

"""
DTP (Dynamic Trunking Protocol): settling dynamic ports as trunk or access.

* The IOS mode matrix (see :func:`negotiate_dtp`).
* DTP frames carry the VTP domain: when both switches have a domain and
  the names differ, a dynamic port does not trunk and the switch logs
  %DTP-5-DOMAINMISMATCH (a switch with no domain negotiates with anyone).
* A port-channel negotiates through its members (they take its mode) and
  trunks while its bundled members do.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from simulator_core.types import InterfaceState

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation


def negotiate_dtp(sim: "Simulation") -> None:
    """
    Settle every dynamic switchport as a trunk or an access port.

    IOS rules, by the two ends' administrative modes:

    ===================  =====  =====  =========  =====  ==================
    local vs peer        auto   desir  trunk      access trunk+nonegotiate
    ===================  =====  =====  =========  =====  ==================
    dynamic auto         acc    trunk  trunk      acc    acc
    dynamic desirable    trunk  trunk  trunk      acc    acc
    ===================  =====  =====  =========  =====  ==================

    A port that is down, or cabled to anything but a switchport (a
    router, a PC), runs as access: nobody answers its DTP frames.
    """
    from simulator_core.types import DeviceModel
    mismatched: set = getattr(sim, "_dtp_domain_mismatch", set())
    now: set = set()
    for device in sim._topology.devices.values():
        if device.model != DeviceModel.SWITCH:
            continue
        for name, iface in device.interfaces.items():
            if not iface.switchport_mode.startswith("dynamic_"):
                iface.dtp_trunking = False
                continue
            peer = dtp_peer(sim, device.id, name, iface)
            if peer is not None and _domains_differ(sim, device.id, name):
                now.add((device.id, name))
                if (device.id, name) not in mismatched:
                    sim.log_event(device.id, "DTP", 5, "DOMAINMISMATCH",
                                  f"Unable to perform trunk negotiation on port {name} "
                                  "because of VTP domain mismatch.")
                iface.dtp_trunking = False
                continue
            iface.dtp_trunking = peer is not None and dtp_forms_trunk(iface, peer)
    sim._dtp_domain_mismatch = now


def _vtp_domain(sim: "Simulation", device_id: str) -> str:
    switch = sim._switches.get(device_id)
    return switch.vtp.domain if switch is not None else ""


def _domains_differ(sim: "Simulation", device_id: str, name: str) -> bool:
    """Both ends of the link have a VTP domain, and not the same one."""
    peer = sim._topology.neighbours(device_id, name)
    if peer is None:
        return False
    local, remote = _vtp_domain(sim, device_id), _vtp_domain(sim, peer[0])
    return bool(local and remote and local != remote)


def domain_mismatch(sim: "Simulation", device_id: str, name: str) -> bool:
    """Did DTP on this port stop at a VTP domain mismatch?"""
    return (device_id, name) in getattr(sim, "_dtp_domain_mismatch", set())


def settle_port_channels(sim: "Simulation") -> None:
    """
    A dynamic port-channel runs as a trunk while its bundled members
    negotiated one (they all share its mode); otherwise as access.  Runs
    after EtherChannel bundling.
    """
    for dev_id, switch in sim._switches.items():
        device = sim._topology.devices[dev_id]
        for pc in switch._port_channels.values():
            po = device.interfaces.get(pc.short)
            if po is None:
                continue
            if not po.switchport_mode.startswith("dynamic_"):
                po.dtp_trunking = False
                continue
            members = [device.interfaces[m] for m in pc.bundled if m in device.interfaces]
            po.dtp_trunking = any(m.dtp_trunking for m in members)


def runs_dtp(iface) -> bool:
    """Does this switchport send DTP frames?  Access and nonegotiate ports don't."""
    return (iface.is_physical_switchport and not iface.is_port_channel
            and iface.switchport_mode != "access" and not iface.dtp_nonegotiate)


def dtp_peer(sim: "Simulation", device_id: str, name: str, iface):
    """The switchport across an up link from *iface*, or None."""
    from simulator_core.types import DeviceModel
    if not iface.is_physical_switchport or iface.oper_state != InterfaceState.UP:
        return None
    peer = sim._topology.neighbours(device_id, name)
    if peer is None:
        return None
    peer_dev = sim._topology.devices.get(peer[0])
    if peer_dev is None or peer_dev.model != DeviceModel.SWITCH:
        return None
    peer_iface = peer_dev.interfaces.get(peer[1])
    if peer_iface is None or not peer_iface.is_physical_switchport:
        return None
    return peer_iface


def dtp_forms_trunk(local, peer) -> bool:
    """
    Does dynamic port *local* become a trunk with *peer*?  Only a peer that
    sends DTP frames (not access, not ``nonegotiate``) can bring it up, and
    two ``dynamic auto`` ports both wait for the other, so they stay access.
    """
    if peer.dtp_nonegotiate:
        return False
    if peer.switchport_mode in ("trunk", "dynamic_desirable"):
        return True
    if peer.switchport_mode == "dynamic_auto":
        return local.switchport_mode == "dynamic_desirable"
    return False

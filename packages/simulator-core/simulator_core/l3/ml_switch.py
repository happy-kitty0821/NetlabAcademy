"""
simulator_core.l3.ml_switch
~~~~~~~~~~~~~~~~~~~~~~~~~~~
Layer 3 forwarding for a multilayer switch (Catalyst 9500): with
``ip routing`` on, the switch routes between its SVIs and to static routes,
like a router whose interfaces are the VLANs.

* Connected routes: every SVI that has an address and is up/up.
* Static routes: ``ip route`` (kept even while it cannot be resolved).
* A frame sent to an SVI's MAC for an address that is not the switch's is
  routed: TTL - 1, then out of the egress VLAN after ARP for the next hop
  (the switch's ARP table and queue, shared with its own traffic).
* TTL expiry and no route answer with ICMP time exceeded / host
  unreachable from the ingress SVI, as a router does.

Mixed into :class:`simulator_core.devices.switch.Switch`; a switch without
``supports_l3_routing`` (a 2960) never routes.
"""

from __future__ import annotations

from dataclasses import replace
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Optional, Union

from simulator_core.events import FrameDropped
from simulator_core.frames import EthernetFrame, ICMPMessage, IPv4Packet
from simulator_core.l3.routing import RouteSource, RoutingTable
from simulator_core.types import InterfaceState

if TYPE_CHECKING:
    from simulator_core.topology import Interface

DROP_NO_ROUTE = "no route to host"
DROP_TTL_EXCEEDED = "TTL exceeded"

# ((vlan, svi), next hop), or why there is no way there.
Path = Union[tuple[tuple[int, "Interface"], IPv4Address], str]


def svi_vlan(name: str) -> Optional[int]:
    """``Vlan10`` → 10; anything else → None."""
    if not name.startswith("Vlan"):
        return None
    try:
        return int(name[4:])
    except ValueError:
        return None


class L3Switching:
    """Inter-VLAN routing on a multilayer switch (mixed into ``Switch``)."""

    @property
    def routing_enabled(self) -> bool:
        """``ip routing`` is on and the hardware can route."""
        device = self._device
        return bool(device.supports_l3_routing and getattr(device.config, "ip_routing", False))

    @property
    def routing_table(self) -> RoutingTable:
        """
        The routing table: static routes as configured, connected routes
        rebuilt from the SVIs that are up/up now (so it is never stale).
        """
        rt = getattr(self, "_l3_table", None)
        if rt is None:
            rt = self._l3_table = RoutingTable()
        rt._routes = [r for r in rt._routes if r.source != RouteSource.CONNECTED]
        for name, iface in self._device.interfaces.items():
            if (iface.is_svi and iface.ip_config is not None
                    and iface.admin_state == InterfaceState.UP
                    and iface.oper_state == InterfaceState.UP):
                rt.add_connected_route(iface.ip_config.network, name)
        rt.resolve_static_routes()
        return rt

    def own_ips(self) -> set[IPv4Address]:
        return {svi.ip_config.address for _vlan, svi in self._mgmt_svis()}

    def l3_next_hop(self, dst: IPv4Address) -> Path:
        """Where routed traffic for *dst* leaves: the SVI and the next hop."""
        route = self.routing_table.lookup(dst)
        if route is None:
            return f"no route to {dst}"
        vlan = svi_vlan(route.outgoing_interface)
        svi = self._active_svi(vlan) if vlan is not None else None
        if svi is None:
            return f"the route to {dst} does not leave through a VLAN interface that is up"
        return (vlan, svi), route.next_hop or dst

    def l3_receive(self, time: int, frame: EthernetFrame, vlan: int, svi) -> None:
        """
        An IPv4 packet sent to *svi*'s MAC for another address: one of the
        switch's other SVIs, or a packet to route.
        """
        pkt: IPv4Packet = frame.payload
        if pkt.dst.is_multicast or pkt.dst == IPv4Address("255.255.255.255"):
            return
        if pkt.dst in self.own_ips():
            self._l3_local(time, pkt)
            return
        if pkt.ttl - 1 <= 0:
            self._l3_drop(time, frame, f"Vlan{vlan}", DROP_TTL_EXCEEDED)
            self._l3_error(pkt, svi, ICMPMessage.TIME_EXCEEDED, 0)
            return
        path = self.l3_next_hop(pkt.dst)
        if isinstance(path, str):
            self._l3_drop(time, frame, f"Vlan{vlan}", DROP_NO_ROUTE)
            self._l3_error(pkt, svi, ICMPMessage.DEST_UNREACHABLE, ICMPMessage.HOST_UNREACHABLE)
            return
        self._mgmt_send(replace(pkt, ttl=pkt.ttl - 1))

    def _l3_local(self, time: int, pkt: IPv4Packet) -> None:
        """A packet for another of the switch's SVI addresses."""
        if pkt.udp_probe is not None:
            from simulator_core.l3.traceroute import port_unreachable
            self._mgmt_send(port_unreachable(pkt))
            return
        icmp = pkt.icmp
        if icmp is None:
            return
        if icmp.is_error:
            self.trace.on_icmp(pkt, time)
        elif icmp.type == ICMPMessage.ECHO_REQUEST:
            self._mgmt_send(IPv4Packet(
                src=pkt.dst, dst=pkt.src, protocol=IPv4Packet.PROTOCOL_ICMP, ttl=255,
                payload=ICMPMessage(type=ICMPMessage.ECHO_REPLY, code=0,
                                    sequence=icmp.sequence, identifier=icmp.identifier),
            ))
        elif icmp.type == ICMPMessage.ECHO_REPLY:
            self._mgmt_complete_echo(time, icmp)

    def _l3_error(self, pkt: IPv4Packet, svi, icmp_type: int, code: int) -> None:
        from simulator_core.l3 import traceroute
        if traceroute.may_send_error(pkt):
            self._mgmt_send(traceroute.icmp_error(pkt, icmp_type, code, svi.ip_config.address))

    def _l3_drop(self, time: int, frame: EthernetFrame, iface: str, reason: str) -> None:
        self._sim._record(FrameDropped(
            time=time, seq=self._sim.next_seq(), device_id=self._device.id,
            interface_name=iface, frame=frame, reason=reason,
        ))

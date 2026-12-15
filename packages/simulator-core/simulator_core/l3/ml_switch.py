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
* Routed ports (``no switchport``): a port with its own address.  As on
  IOS-XE each one is given an internal VLAN (1006 upwards, "show vlan
  internal usage") so it can use the SVI code: the port is the only member
  of that VLAN and takes no part in switching, STP or DTP.
* DHCP relay (``ip helper-address`` on an SVI or a routed port): a
  client's broadcast is sent on to each helper with giaddr set to the
  interface's address; the server's answer to giaddr is broadcast back out
  of that interface.
* DHCP server (``ip dhcp pool``, the IOS engine in l3/dhcp.py): a client
  on an SVI or routed port whose subnet has a pool is answered there, as
  are requests relayed to one of the switch's addresses.  As on a router,
  a local pool takes precedence over the helper addresses.
* IPv6 (l3/ipv6.py): the switch's IPv6 stack runs on its SVIs, routed
  ports and loopbacks; its frames enter and leave through the VLAN.

Mixed into :class:`simulator_core.devices.switch.Switch`; a switch without
``supports_l3_routing`` (a 2960) never routes.
"""

from __future__ import annotations

from dataclasses import replace
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Optional, Union

from simulator_core.events import FrameDropped
from simulator_core.addresses import BROADCAST_MAC
from simulator_core.frames import DHCPMessage, EthernetFrame, ICMPMessage, IPv4Packet
from simulator_core.l3.routing import RouteSource, RoutingTable
from simulator_core.types import InterfaceState

if TYPE_CHECKING:
    from simulator_core.topology import Interface

DROP_NO_ROUTE = "no route to host"
DROP_TTL_EXCEEDED = "TTL exceeded"
DROP_ROUTED_TAGGED = "802.1Q-tagged frame received on a routed port"

#: IOS-XE "vlan internal allocation policy ascending": the first internal VLAN.
INTERNAL_VLAN_BASE = 1006

_ZERO_IP = IPv4Address("0.0.0.0")
_LIMITED_BROADCAST = IPv4Address("255.255.255.255")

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

    # ------------------------------------------------------------------
    # Routed ports and their internal VLANs
    # ------------------------------------------------------------------

    def _routed_map(self) -> dict[str, int]:
        """Routed port name -> its internal VLAN."""
        m = getattr(self, "_routed_vlans", None)
        if m is None:
            m = self._routed_vlans = {}
        return m

    def routed_vlan(self, port: str) -> int:
        """The internal VLAN of routed port *port* (allocated on first use)."""
        m = self._routed_map()
        if port not in m:
            used = set(m.values()) | set(self._vlans)
            vid = INTERNAL_VLAN_BASE
            while vid in used:
                vid += 1
            m[port] = vid
        return m[port]

    def release_routed_vlan(self, port: str) -> None:
        """*port* is a switch port again: its internal VLAN is freed."""
        self._routed_map().pop(port, None)

    def internal_vlans(self) -> list[tuple[int, str]]:
        """(VLAN, port) of each routed port, for "show vlan internal usage"."""
        routed = [n for n, i in self._device.interfaces.items() if i.is_routed_port]
        return sorted((self.routed_vlan(n), n) for n in routed)

    def _routed_port_of(self, vlan: int):
        """The routed port that owns internal VLAN *vlan*, or None."""
        for port, vid in self._routed_map().items():
            if vid == vlan:
                iface = self._device.interfaces.get(port)
                return iface if iface is not None and iface.is_routed_port else None
        return None

    def l3_iface(self, vlan: int):
        """The Layer 3 interface of *vlan*: its SVI, or the routed port that owns it."""
        port = self._routed_port_of(vlan)
        return port if port is not None else self._device.interfaces.get(f"Vlan{vlan}")

    def l3_vlan_of(self, name: str) -> Optional[int]:
        """The VLAN behind Layer 3 interface *name* (``Vlan10`` or a routed port)."""
        vlan = svi_vlan(name)
        if vlan is not None:
            return vlan
        iface = self._device.interfaces.get(name)
        if iface is not None and iface.is_routed_port:
            return self.routed_vlan(name)
        return None

    def routed_receive(self, time: int, frame: EthernetFrame, port: str) -> None:
        """A frame arriving on routed port *port*: for the port's address, or dropped."""
        if frame.vlan_tag is not None:
            self._l3_drop(time, frame, port, DROP_ROUTED_TAGGED)
            return
        self._svi_receive(time, frame, self.routed_vlan(port))

    # ------------------------------------------------------------------
    # Routing
    # ------------------------------------------------------------------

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
            if ((iface.is_svi or iface.is_routed_port) and iface.ip_config is not None
                    and iface.admin_state == InterfaceState.UP
                    and iface.oper_state == InterfaceState.UP):
                rt.add_connected_route(iface.ip_config.network, name)
        rt.resolve_static_routes()
        return rt

    def own_ips(self) -> set[IPv4Address]:
        ips = {svi.ip_config.address for _vlan, svi in self._mgmt_svis()}
        if "fhrp" in self.__dict__:
            # Virtual gateway addresses of HSRP / VRRP / GLBP groups it serves.
            from simulator_core.l3 import fhrp
            ips |= fhrp.virtual_ips(self)
        return ips

    def l3_next_hop(self, dst: IPv4Address) -> Path:
        """Where routed traffic for *dst* leaves: the SVI and the next hop."""
        route = self.routing_table.lookup(dst)
        if route is None:
            return f"no route to {dst}"
        vlan = self.l3_vlan_of(route.outgoing_interface)
        svi = self._active_svi(vlan) if vlan is not None else None
        if svi is None:
            return f"the route to {dst} does not leave through an interface that is up"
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
            self._l3_drop(time, frame, svi.name, DROP_TTL_EXCEEDED)
            self._l3_error(pkt, svi, ICMPMessage.TIME_EXCEEDED, 0)
            return
        path = self.l3_next_hop(pkt.dst)
        if isinstance(path, str):
            route = self.routing_table.lookup(pkt.dst)
            discard = route is not None and route.outgoing_interface == "Null0"
            self._l3_drop(time, frame, svi.name,
                          "discard route (Null0)" if discard else DROP_NO_ROUTE)
            self._l3_error(pkt, svi, ICMPMessage.DEST_UNREACHABLE, ICMPMessage.HOST_UNREACHABLE)
            return
        # The outbound access list of the SVI / routed port it leaves by.
        from simulator_core.l3 import acl
        (_vlan, egress), _next_hop = path
        reason = acl.check(self._sim, self, egress.name, "out", pkt)
        if reason is not None:
            self._l3_drop(time, frame, egress.name, reason)
            if acl.may_answer(pkt):
                self._l3_error(pkt, svi, ICMPMessage.DEST_UNREACHABLE, ICMPMessage.ADMIN_PROHIBITED)
            return
        self._mgmt_send(replace(pkt, ttl=pkt.ttl - 1))

    def _l3_local(self, time: int, pkt: IPv4Packet) -> None:
        """A packet for another of the switch's SVI addresses."""
        if pkt.ospf is not None:
            # A virtual link's hello (l3/ospf.py).
            if self.routing_enabled:
                from simulator_core.l3 import ospf
                ospf.receive_virtual(self._sim, self, pkt.src, pkt.ospf)
            return
        if pkt.dhcp is not None:
            self.l3_dhcp_unicast(pkt)
            return
        if pkt.udp_probe is not None:
            from simulator_core.l3.traceroute import port_unreachable
            self._mgmt_send(port_unreachable(pkt))
            return
        if pkt.dns is not None:
            from simulator_core.l3 import dns_client
            dns_client.resolver(self).receive(pkt.dns)
            return
        if (pkt.tcp is not None or pkt.ntp is not None or pkt.aaa is not None or pkt.tftp is not None
                or pkt.snmp is not None):
            from simulator_core.l3 import aaa, ntp, tcp
            if pkt.tcp is not None:
                tcp.receive(self._sim, self, pkt)
            elif pkt.aaa is not None:
                aaa.receive(self._sim, self, pkt)
            elif pkt.tftp is not None:
                from simulator_core.l3 import file_transfer
                file_transfer.receive(self._sim, self, pkt)
            elif pkt.snmp is not None:
                from simulator_core.l3 import snmp
                snmp.receive(self._sim, self, pkt)
            else:
                ntp.receive(self._sim, self, pkt)
            return
        icmp = pkt.icmp
        if icmp is None:
            return
        if icmp.is_error:
            self.trace.on_icmp(pkt, time)
            if "tcp" in self.__dict__:
                from simulator_core.l3 import tcp
                tcp.on_icmp_error(self, pkt)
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

    # ------------------------------------------------------------------
    # IPv6 (the stack is l3/ipv6.py)
    # ------------------------------------------------------------------

    def ipv6_interfaces(self):
        """The interfaces IPv6 can run on: SVIs, routed ports and loopbacks."""
        for name, iface in self._device.interfaces.items():
            if iface.is_svi or iface.is_routed_port or iface.is_loopback:
                yield name, iface

    def ipv6_transmit(self, event) -> None:
        """Send an IPv6 frame out of an SVI (into its VLAN) or a routed port."""
        vlan = self.l3_vlan_of(event.interface_name)
        if vlan is not None:
            self._svi_send(event.time, event.frame, vlan)

    def ipv6_receive(self, time: int, frame: EthernetFrame, vlan: int) -> bool:
        """
        An IPv6 frame in *vlan*: the VLAN's SVI (or routed port) takes it if
        it runs IPv6.  True when it was sent to the interface's MAC, so it
        goes no further; multicast is still flooded.
        """
        from simulator_core.l3 import ipv6 as V6
        stack = getattr(self, "ipv6", None)
        iface = self.l3_iface(vlan)
        if stack is None or iface is None or not V6.is_active(iface) or not V6.usable(iface):
            return False
        stack.receive(iface.name, frame, time)
        return frame.dst_mac == iface.mac or self._serves_mac(iface.name, frame.dst_mac)

    # ------------------------------------------------------------------
    # DHCP relay (ip helper-address)
    # ------------------------------------------------------------------

    @property
    def supports_dhcp_server(self) -> bool:
        """A multilayer switch can serve and relay DHCP (a 2960 cannot)."""
        return bool(self._device.supports_l3_routing)

    def l3_dhcp_broadcast(self, frame: EthernetFrame, svi, vlan: int) -> None:
        """
        A client's DHCP broadcast heard on *svi* (an SVI or routed port):
        answer it from a pool for the interface's subnet, or relay it to the
        interface's helper addresses.
        """
        pkt = frame.payload
        if not (frame.ethertype == EthernetFrame.ETHERTYPE_IPV4
                and isinstance(pkt, IPv4Packet) and pkt.dst == _LIMITED_BROADCAST):
            return
        msg = pkt.dhcp
        if msg is None or not msg.from_client or msg.giaddr != _ZERO_IP:
            return
        own = svi.ip_config.address
        if self.dhcp.enabled and self.dhcp.pool_for(own) is not None:
            reply = self._dhcp_answer(msg, own, own)
            if reply is not None:
                self._dhcp_broadcast(svi, vlan, reply)
            return
        if self.routing_enabled and svi.helper_addresses and self.dhcp.enabled:
            self._dhcp_relay(msg, svi)

    def _dhcp_answer(self, msg: DHCPMessage, segment: IPv4Address,
                     server_id: IPv4Address) -> Optional[DHCPMessage]:
        """What the switch's DHCP server answers to *msg* (None: nothing)."""
        from simulator_core.l3.dhcp import addresses_in_use
        return self.dhcp.handle(msg, segment, server_id, self.own_ips(),
                                addresses_in_use(self._sim, msg.client_mac),
                                self._sim.lab_time)

    def _dhcp_relay(self, msg: DHCPMessage, svi) -> None:
        """Send a client's message on to each helper address of *svi*."""
        relayed = replace(msg, giaddr=svi.ip_config.address)
        for helper in svi.helper_addresses:
            self._mgmt_send(IPv4Packet(src=None, dst=IPv4Address(helper),
                                       protocol=IPv4Packet.PROTOCOL_UDP, ttl=255,
                                       payload=relayed))

    def l3_dhcp_unicast(self, pkt: IPv4Packet) -> None:
        """
        DHCP sent to one of the switch's addresses: a request relayed to its
        pools (answered to the relay's giaddr), a client's release, or a
        server's answer to a request this switch relayed (broadcast out of
        the interface whose address is giaddr).
        """
        msg: DHCPMessage = pkt.dhcp
        if not self.dhcp.enabled:
            return
        if msg.from_client:
            if msg.giaddr != _ZERO_IP:
                segment = msg.giaddr
            elif msg.msg_type == DHCPMessage.RELEASE and msg.ciaddr != _ZERO_IP:
                segment = msg.ciaddr
            else:
                return
            reply = self._dhcp_answer(msg, segment, pkt.dst)
            if reply is not None and msg.giaddr != _ZERO_IP:
                self._mgmt_send(IPv4Packet(src=pkt.dst, dst=msg.giaddr,
                                           protocol=IPv4Packet.PROTOCOL_UDP, ttl=255,
                                           payload=reply))
            return
        if msg.giaddr == _ZERO_IP or not self.routing_enabled:
            return
        for vlan, iface in self._mgmt_svis():
            if iface.ip_config.address == msg.giaddr:
                self._dhcp_broadcast(iface, vlan, msg)
                return

    def _dhcp_broadcast(self, iface, vlan: int, msg: DHCPMessage) -> None:
        """Send *msg* to 255.255.255.255 out of SVI or routed port *iface*."""
        out = IPv4Packet(src=iface.ip_config.address, dst=_LIMITED_BROADCAST,
                         protocol=IPv4Packet.PROTOCOL_UDP, ttl=255, payload=msg)
        self._svi_send(self._sim.clock + 1, EthernetFrame(
            src_mac=iface.mac, dst_mac=BROADCAST_MAC,
            ethertype=EthernetFrame.ETHERTYPE_IPV4, payload=out,
            frame_id=self._frame_id(),
        ), vlan)

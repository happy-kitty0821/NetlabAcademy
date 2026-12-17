"""
simulator_core.devices.router
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Router device — IPv4 packet forwarding.

Responsibilities:
- Maintain a routing table (connected + static routes).
- On IPv4 FrameArrival: look up destination, decrement TTL, forward.
- ARP resolution for next-hop on egress interface.
- ICMP time-exceeded when TTL hits 0.
- ICMP destination unreachable when no route exists.
- Router-originated ping (CLI ``ping`` on a router).
- 802.1Q subinterfaces (router-on-a-stick): ``Gi0/0.10`` with
  ``encapsulation dot1Q 10`` sends and receives VLAN-10-tagged frames on
  its physical parent; a ``native`` subinterface uses untagged frames.
- DHCP server (ip dhcp pool) and relay agent (ip helper-address); DHCP
  client (ip address dhcp, l3/dhcp_client.py).
- Call server for IP phones (telephony-service, l3/telephony.py).
- CLI: ip route, show ip route.

No host I/O, no sockets, no subprocess.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from ipaddress import IPv4Address, IPv4Network
from typing import TYPE_CHECKING, Optional

from simulator_core.platforms import router_platform

from simulator_core.addresses import BROADCAST_MAC, MACAddress, ZERO_MAC
from simulator_core.events import (
    ARPRequestSent,
    ARPReplySent,
    FrameArrival,
    FrameDropped,
    FrameTransmit,
    DROP_NO_ROUTE,
    DROP_TTL_EXCEEDED,
)
from simulator_core.frames import (
    LIMITED_BROADCAST,
    ARPMessage,
    DHCPMessage,
    EthernetFrame,
    ICMPMessage,
    IPv4Packet,
)
from simulator_core.l3 import dns_client, ntp, tcp, traceroute
from simulator_core.l3.dhcp import DHCPServer
from simulator_core.l3.dhcp_client import RouterDHCPClients
from simulator_core.l3.telephony import TelephonyService
from simulator_core.l3.routing import NULL0, RoutingTable, RouteSource

#: Why a packet routed to a discard route was dropped.
DROP_NULL0 = "discard route (Null0)"
from simulator_core.topology import Device
from simulator_core.types import InterfaceState
from simulator_core.l2.cdp import CDPManager

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation
    from simulator_core.devices.host import PingResult


_ZERO_IP = IPv4Address("0.0.0.0")

# Reason recorded when the DHCP server or relay refuses option 82 from a
# client message that no relay agent forwarded.
DROP_OPTION82_UNTRUSTED = ("DHCP option 82 with giaddr 0.0.0.0 on an untrusted interface "
                           "(ip dhcp relay information trusted)")

# ICMP identifier for router-originated echoes (distinct from hosts' 0xACAD).
_ROUTER_ICMP_IDENTIFIER: int = 0x1051

# Ticks between successive router-originated echo requests (matches Host).
_RTT_SPACING: int = 6

# Reason recorded for the echo IOS discards while it resolves the next hop.
DROP_ARP_PENDING = "ARP resolution pending (first echo dropped, as on IOS)"

# Reason recorded when a router-originated ping has no matching route.
DROP_ROUTER_NO_ROUTE = "no route to destination in the routing table"


class Router:
    """
    Protocol logic for a simulated IPv4 router.

    One Router instance exists per ROUTER-model Device in the Simulation.
    """

    def __init__(self, device: Device, simulation: "Simulation") -> None:
        self._device = device
        self._sim = simulation

        # Routing table
        self._routing_table = RoutingTable()

        # ARP cache: IPv4Address → MACAddress
        self._arp_cache: dict[IPv4Address, MACAddress] = {}

        # Pending packets awaiting ARP resolution:
        # dst_ip → list of (packet, ingress_interface)
        self._pending_arp: dict[IPv4Address, list[tuple[IPv4Packet, str]]] = {}

        # Router-originated pings awaiting ARP for their next hop:
        # next_hop_ip → list of (sequence, result, dst_ip, src_ip, egress_iface)
        self._pending_ping_arp: dict[
            IPv4Address,
            list[tuple[int, "PingResult", IPv4Address, IPv4Address, str]],
        ] = {}
        # Echo requests in flight: (sequence, identifier) → (send_tick, result)
        self._pending_echo: dict[tuple[int, int], tuple[int, "PingResult"]] = {}
        # traceroute probes this router sent and the answers (l3/traceroute.py)
        self.trace = traceroute.ProbeTracker()

        # DHCP server ("ip dhcp pool ...") and relay ("ip helper-address").
        self.dhcp = DHCPServer()
        # DHCP client of each interface with "ip address dhcp".
        self.dhcp_clients = RouterDHCPClients(self)
        # Call server for IP phones ("telephony-service", Cisco CME).
        self.telephony = TelephonyService(self)
        # IPv6 (l3/ipv6.py): addresses, neighbour discovery, RAs, echo.
        from simulator_core.l3.ipv6 import IPv6Stack
        self.ipv6 = IPv6Stack(self, device, simulation, router=True)

        # CDP manager
        hostname = device.hostname if hasattr(device, "hostname") else device.id
        from simulator_core.l2.lldp import LLDPManager
        self.lldp = LLDPManager()
        self.cdp_manager = CDPManager(
            device_id=device.id,
            hostname=hostname,
            capabilities="Router",
            platform=router_platform(device).cdp_long,
        )

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def device_id(self) -> str:
        return self._device.id

    @property
    def routing_table(self) -> RoutingTable:
        return self._routing_table

    @property
    def arp_cache(self) -> dict[IPv4Address, MACAddress]:
        return dict(self._arp_cache)

    # ------------------------------------------------------------------
    # Route management (called by simulation on interface change)
    # ------------------------------------------------------------------

    def update_connected_routes(self) -> None:
        """
        Rebuild connected routes from all interfaces that have an IP address
        and are in the UP state, then re-resolve static routes against them.

        Must be called whenever an interface's address or admin state
        changes (the CLI does this after ``ip address``, ``no ip address``,
        ``shutdown`` and ``no shutdown``), otherwise the routing table goes
        stale.
        """
        # An interface that went down gives up its DHCP address.
        self.dhcp_clients.drop_down_interfaces()

        # Remove all existing connected routes, and default routes from DHCP
        self._routing_table._routes = [
            r for r in self._routing_table._routes
            if r.source not in (RouteSource.CONNECTED, RouteSource.DHCP)
        ]

        # IOS installs a connected route only while the interface is
        # up/up (administratively up AND line protocol up).
        for name, iface in self._device.interfaces.items():
            if (iface.ip_config
                    and iface.admin_state == InterfaceState.UP
                    and iface.oper_state == InterfaceState.UP):
                net = iface.ip_config.network
                self._routing_table.add_connected_route(net, name)
        self._routing_table._routes += self.dhcp_clients.default_routes()

        self._routing_table.resolve_static_routes()

        # Cached next-hop mappings for subnets that are no longer connected
        # would let traffic leave through a dead interface; drop them.
        self._arp_cache = {
            ip: mac for ip, mac in self._arp_cache.items()
            if any(
                r.source == RouteSource.CONNECTED and ip in r.network
                for r in self._routing_table.routes
            )
        }

    # ------------------------------------------------------------------
    # FrameArrival handler
    # ------------------------------------------------------------------

    def handle_frame_arrival(self, event: FrameArrival) -> None:
        """Process a frame arriving at the router."""
        frame = event.frame
        # A SPAN copy is mirrored traffic for an analyzer: not routed.
        if frame.span_copy:
            return

        # CDP frames are consumed locally — never forwarded.
        if frame.cdp_payload is not None:
            self.cdp_manager.update_neighbor(
                local_interface=event.interface_name,
                entry=frame.cdp_payload,
                current_tick=event.time,
            )
            return

        # 802.1Q demultiplexing: hand the frame to the subinterface that owns
        # its VLAN (or to the physical port when untagged and no native
        # subinterface exists).  Frames for VLANs with no subinterface are
        # not ours.
        logical = self._ingress_interface(event.interface_name, frame.vlan_tag)
        if logical is None:
            return
        if logical != event.interface_name:
            event = replace(event, interface_name=logical)

        if frame.ethertype == EthernetFrame.ETHERTYPE_ARP:
            # Router participates in ARP for its own interfaces
            from simulator_core.frames import ARPMessage
            assert isinstance(frame.payload, ARPMessage)
            self._handle_arp(event, frame.payload)

        elif frame.ethertype == EthernetFrame.ETHERTYPE_IPV4:
            assert isinstance(frame.payload, IPv4Packet)
            # A router only routes frames addressed to its own interface MAC.
            # Unicast frames a switch flooded towards it (unknown destination)
            # belong to another station and must not be routed a second time.
            iface = self._device.interfaces.get(event.interface_name)
            if frame.payload.fhrp is not None:
                # HSRP / GLBP hellos and VRRP advertisements (l3/fhrp.py).
                from simulator_core.l3 import fhrp
                if self._acl_permits(event, frame.payload, event.interface_name, "in"):
                    fhrp.receive(self._sim, self, event.interface_name, frame.payload.src,
                                 frame.payload.fhrp, frame.src_mac)
                return
            if frame.payload.ospf is not None and frame.payload.dst != IPv4Address("224.0.0.5"):
                # A unicast OSPF hello is a virtual link's: ours, or one to route on.
                if iface is not None and frame.dst_mac != iface.mac:
                    return
                if not self._acl_permits(event, frame.payload, event.interface_name, "in"):
                    return
                if frame.payload.dst in self._own_ips():
                    from simulator_core.l3 import ospf
                    ospf.receive_virtual(self._sim, self, frame.payload.src, frame.payload.ospf)
                    return
                self._handle_ipv4(event, frame.payload)
                return
            if frame.payload.ospf is not None:
                # OSPF hellos to 224.0.0.5 are for the OSPF process only.
                from simulator_core.l3 import ospf
                if frame.dst_mac == ospf.OSPF_MAC or (iface is not None and frame.dst_mac == iface.mac):
                    # An inbound access list checks hellos too (l3/acl.py).
                    if self._acl_permits(event, frame.payload, event.interface_name, "in"):
                        ospf.receive(self._sim, self, event.interface_name,
                                     frame.payload.src, frame.payload.ospf)
                return
            if (iface is not None and not frame.dst_mac.is_broadcast
                    and frame.dst_mac != iface.mac and not self._virtual_mac(event.interface_name, frame)):
                return
            if not self._acl_permits(event, frame.payload, event.interface_name, "in"):
                return
            self._handle_ipv4(event, frame.payload)

        elif frame.ethertype == EthernetFrame.ETHERTYPE_IPV6:
            self.ipv6.receive(event.interface_name, frame, event.time)

    def _virtual_mac(self, iface_name: str, frame: EthernetFrame) -> bool:
        """The frame is for a virtual MAC this router serves (HSRP, VRRP, GLBP)."""
        if "fhrp" not in self.__dict__:
            return False
        from simulator_core.l3 import fhrp
        return fhrp.owns_mac(self, iface_name, frame.dst_mac)

    def ipv6_transmit(self, event: FrameTransmit) -> None:
        """How l3/ipv6.py puts a frame on the wire (subinterfaces tag it)."""
        self._schedule_tx(event)

    # ------------------------------------------------------------------
    # ARP
    # ------------------------------------------------------------------

    def _handle_arp(self, event: FrameArrival, arp: ARPMessage) -> None:
        """Process ARP request/reply."""
        # Find the interface the ARP came in on
        iface_name = event.interface_name
        iface = self._device.interfaces.get(iface_name)
        if iface is None or iface.ip_config is None:
            return

        own_ip = iface.ip_config.address

        # Learn sender mapping; not that of a PC without a DHCP address (a probe
        # from 0.0.0.0, or 169.254.x.x), which IOS ignores as not on this subnet.
        foreign = ((arp.sender_ip.is_unspecified or arp.sender_ip.is_link_local)
                   and arp.sender_ip not in iface.ip_config.network)
        if not foreign:
            self._arp_cache[arp.sender_ip] = arp.sender_mac

        if arp.operation == ARPMessage.ARP_REQUEST and "fhrp" in self.__dict__:
            # A virtual gateway address this router serves: answered with
            # the group's virtual MAC (l3/fhrp.py).
            from simulator_core.l3 import fhrp
            vmac = fhrp.arp_answer(self, iface_name, arp.target_ip, arp.sender_mac)
            if vmac is not None:
                self._send_arp_reply(event, arp, iface, sender_ip=arp.target_ip, mac=vmac,
                                     frame_mac=fhrp.arp_frame_source(iface, vmac))
                return

        if arp.operation == ARPMessage.ARP_REQUEST and arp.target_ip == own_ip:
            # Reply to ARP request for our IP
            self._send_arp_reply(event, arp, iface)
        elif (arp.operation == ARPMessage.ARP_REQUEST and self._nat_alias(iface_name, arp.target_ip)):
            # A static or pool NAT address on the outside subnet (an IOS alias).
            self._send_arp_reply(event, arp, iface, sender_ip=arp.target_ip)
        elif (arp.operation == ARPMessage.ARP_REQUEST and not foreign
              and arp.target_ip not in iface.ip_config.network):
            # Proxy ARP (on by default in IOS): answer for an off-link address
            # we can route out of a *different* interface, so a neighbour
            # using an exit-interface static route can reach it.
            route = self._routing_table.lookup(arp.target_ip)
            if route is not None and route.outgoing_interface != iface_name:
                self._send_arp_reply(event, arp, iface, sender_ip=arp.target_ip)

        elif arp.operation == ARPMessage.ARP_REPLY:
            # Unblock pending packets
            self._unblock_pending(arp.sender_ip, arp.sender_mac)
            self._unblock_pending_pings(arp.sender_ip, arp.sender_mac)

    def _send_arp_reply(self, event: FrameArrival, request: ARPMessage, iface,
                        sender_ip: Optional[IPv4Address] = None,
                        mac: Optional[MACAddress] = None,
                        frame_mac: Optional[MACAddress] = None) -> None:
        own_mac = mac if mac is not None else iface.mac
        own_ip = sender_ip if sender_ip is not None else iface.ip_config.address
        t = event.time + 1

        reply = ARPMessage(
            operation=ARPMessage.ARP_REPLY,
            sender_mac=own_mac,
            sender_ip=own_ip,
            target_mac=request.sender_mac,
            target_ip=request.sender_ip,
        )
        frame = EthernetFrame(
            src_mac=frame_mac or own_mac,
            dst_mac=request.sender_mac,
            ethertype=EthernetFrame.ETHERTYPE_ARP,
            payload=reply,
            frame_id=str(uuid.uuid4()),
        )

        seq_reply = self._sim.next_seq()
        self._sim.schedule(ARPReplySent(
            time=t, seq=seq_reply,
            device_id=self.device_id,
            message=reply,
        ))

        seq_tx = self._sim.next_seq()
        self._schedule_tx(FrameTransmit(
            time=t, seq=seq_tx,
            device_id=self.device_id,
            interface_name=iface.name,
            frame=frame,
        ))

    def _send_arp_request(self, target_ip: IPv4Address, iface_name: str) -> None:
        """Send an ARP request for target_ip out of iface_name."""
        iface = self._device.interfaces.get(iface_name)
        if iface is None or iface.ip_config is None:
            return

        own_mac = iface.mac
        own_ip = iface.ip_config.address
        t = self._sim.clock + 1

        arp_msg = ARPMessage(
            operation=ARPMessage.ARP_REQUEST,
            sender_mac=own_mac,
            sender_ip=own_ip,
            target_mac=ZERO_MAC,
            target_ip=target_ip,
        )
        frame = EthernetFrame(
            src_mac=own_mac,
            dst_mac=BROADCAST_MAC,
            ethertype=EthernetFrame.ETHERTYPE_ARP,
            payload=arp_msg,
            frame_id=str(uuid.uuid4()),
        )

        seq_req = self._sim.next_seq()
        self._sim.schedule(ARPRequestSent(
            time=t, seq=seq_req,
            device_id=self.device_id,
            message=arp_msg,
        ))

        seq_tx = self._sim.next_seq()
        self._schedule_tx(FrameTransmit(
            time=t, seq=seq_tx,
            device_id=self.device_id,
            interface_name=iface_name,
            frame=frame,
        ))

    def _unblock_pending(self, ip: IPv4Address, mac: MACAddress) -> None:
        """ARP reply received — forward pending packets."""
        pending = self._pending_arp.pop(ip, [])
        for pkt, iface_name in pending:
            self._forward_packet(pkt, mac, iface_name)

    # ------------------------------------------------------------------
    # IPv4 forwarding
    # ------------------------------------------------------------------

    def _handle_ipv4(self, event: FrameArrival, pkt: IPv4Packet) -> None:
        """Process an IPv4 packet — forward or drop."""
        nat = self.__dict__.get("nat")
        if nat is not None and event.interface_name in nat.outside:
            # Outside to inside: the inside global address is translated
            # back before the packet is routed (l3/nat.py).
            from simulator_core.l3 import nat as N
            pkt = N.untranslate_inbound(self._sim, nat, pkt)
        own_ips = self._own_ips()
        if pkt.dst == LIMITED_BROADCAST or pkt.dst in own_ips:
            if pkt.dhcp is not None:
                if not self.dhcp_clients.receive(event, pkt.dhcp):
                    self._handle_dhcp(event, pkt, pkt.dhcp)
                return
        if pkt.dst == LIMITED_BROADCAST:
            return  # a limited broadcast is never routed

        # Check if the packet is destined for us (one of our interface IPs)
        for iface in self._device.interfaces.values():
            if iface.ip_config and iface.ip_config.address == pkt.dst:
                # Packet is for us — handle ICMP echo
                if pkt.protocol == IPv4Packet.PROTOCOL_ICMP:
                    assert isinstance(pkt.payload, ICMPMessage)
                    if pkt.payload.type == ICMPMessage.ECHO_REQUEST:
                        self._send_icmp_echo_reply(event, pkt)
                    elif pkt.payload.type == ICMPMessage.ECHO_REPLY:
                        self._complete_echo(event.time, pkt.payload)
                    elif pkt.payload.is_error:
                        from simulator_core.devices.host import echo_prohibited
                        echo_prohibited(self._pending_echo, pkt)
                        self.trace.on_icmp(pkt, event.time)
                        if "tcp" in self.__dict__:
                            tcp.on_icmp_error(self, pkt)
                elif pkt.tcp is not None:
                    tcp.receive(self._sim, self, pkt)       # Telnet / SSH (l3/tcp.py)
                elif pkt.ntp is not None:
                    ntp.receive(self._sim, self, pkt)       # l3/ntp.py
                elif pkt.aaa is not None:
                    from simulator_core.l3 import aaa
                    aaa.receive(self._sim, self, pkt)       # RADIUS replies (l3/aaa.py)
                elif pkt.tftp is not None:
                    from simulator_core.l3 import file_transfer
                    file_transfer.receive(self._sim, self, pkt)     # TFTP (l3/file_transfer.py)
                elif pkt.snmp is not None:
                    from simulator_core.l3 import snmp
                    snmp.receive(self._sim, self, pkt)      # the SNMP agent (l3/snmp.py)
                elif pkt.udp_probe is not None:
                    # No service on a traceroute port: the trace has arrived.
                    self._send_routed(traceroute.port_unreachable(pkt))
                elif pkt.dns is not None:
                    # The answer to "ping <name>" (cli/names.py).
                    dns_client.resolver(self).receive(pkt.dns)
                elif pkt.voice is not None:
                    self.telephony.receive(pkt)
                elif pkt.sip is not None:
                    self.telephony.receive_sip(pkt)
                return

        if "fhrp" in self.__dict__:
            # The virtual gateway address of a group this router serves.
            from simulator_core.l3 import fhrp
            if fhrp.is_virtual_ip(self, pkt.dst):
                if (pkt.protocol == IPv4Packet.PROTOCOL_ICMP
                        and isinstance(pkt.payload, ICMPMessage)
                        and pkt.payload.type == ICMPMessage.ECHO_REQUEST):
                    self._send_icmp_echo_reply(event, pkt)
                return

        # Decrement TTL
        new_ttl = pkt.ttl - 1
        if new_ttl <= 0:
            # TTL exceeded — drop, and tell the sender (traceroute relies on it)
            self._sim._record(FrameDropped(
                time=event.time, seq=self._sim.next_seq(),
                device_id=self.device_id,
                interface_name=event.interface_name,
                frame=event.frame,
                reason=DROP_TTL_EXCEEDED,
            ))
            self._send_icmp_error(event, pkt, ICMPMessage.TIME_EXCEEDED, 0)
            return

        # Look up route
        route = self._routing_table.lookup(pkt.dst)
        if route is None:
            # No route — drop, and answer host unreachable
            self._sim._record(FrameDropped(
                time=event.time, seq=self._sim.next_seq(),
                device_id=self.device_id,
                interface_name=event.interface_name,
                frame=event.frame,
                reason=DROP_NO_ROUTE,
            ))
            self._send_icmp_error(event, pkt, ICMPMessage.DEST_UNREACHABLE,
                                  ICMPMessage.HOST_UNREACHABLE)
            return

        if route.outgoing_interface == NULL0:
            # A discard route: dropped, answered unreachable (IOS "ip unreachables").
            self._sim._record(FrameDropped(
                time=event.time, seq=self._sim.next_seq(), device_id=self.device_id,
                interface_name=event.interface_name, frame=event.frame, reason=DROP_NULL0,
            ))
            self._send_icmp_error(event, pkt, ICMPMessage.DEST_UNREACHABLE,
                                  ICMPMessage.HOST_UNREACHABLE)
            return

        # Determine next-hop
        if route.next_hop is not None:
            next_hop_ip = route.next_hop
        else:
            # Directly connected — the destination IS the next hop
            next_hop_ip = pkt.dst

        # Check egress interface state
        egress_iface = self._device.interfaces.get(route.outgoing_interface)
        if egress_iface is None or egress_iface.admin_state == InterfaceState.DOWN:
            self._sim._record(FrameDropped(
                time=event.time, seq=self._sim.next_seq(),
                device_id=self.device_id,
                interface_name=route.outgoing_interface,
                frame=event.frame,
                reason="egress interface down",
            ))
            return

        # Inside to outside: the source is translated after routing and
        # before the outbound access list (IOS order of operations).
        sent = pkt
        if (nat is not None and event.interface_name in nat.inside
                and route.outgoing_interface in nat.outside):
            from simulator_core.l3 import nat as N
            translated = N.translate_outbound(self._sim, self, nat, pkt, route.outgoing_interface)
            if isinstance(translated, str):
                self._sim._record(FrameDropped(
                    time=event.time, seq=self._sim.next_seq(),
                    device_id=self.device_id, interface_name=route.outgoing_interface,
                    frame=event.frame, reason=translated,
                ))
                return
            pkt = translated

        # An outbound access list checks only packets the router forwards.
        if not self._acl_permits(event, pkt, route.outgoing_interface, "out", answer=sent):
            return

        # Create forwarded packet with decremented TTL
        forwarded_pkt = IPv4Packet(
            src=pkt.src,
            dst=pkt.dst,
            protocol=pkt.protocol,
            ttl=new_ttl,
            payload=pkt.payload,
        )

        # Check ARP cache for next-hop MAC
        if next_hop_ip in self._arp_cache:
            # Cache hit — forward immediately
            dst_mac = self._arp_cache[next_hop_ip]
            self._forward_packet(forwarded_pkt, dst_mac, route.outgoing_interface)
        else:
            # Cache miss — ARP request needed
            self._pending_arp.setdefault(next_hop_ip, []).append(
                (forwarded_pkt, route.outgoing_interface)
            )
            self._send_arp_request(next_hop_ip, route.outgoing_interface)

    def _acl_permits(self, event: FrameArrival, pkt: IPv4Packet, iface_name: str,
                     direction: str, answer: Optional[IPv4Packet] = None) -> bool:
        """
        Run the access list applied to *iface_name* in *direction* on *pkt*
        (l3/acl.py).  A denied packet is dropped and its sender told
        "administratively prohibited".
        """
        from simulator_core.l3 import acl
        reason = acl.check(self._sim, self, iface_name, direction, pkt)
        if reason is None:
            return True
        self._sim._record(FrameDropped(
            time=event.time, seq=self._sim.next_seq(),
            device_id=self.device_id, interface_name=iface_name,
            frame=event.frame, reason=reason,
        ))
        # (*answer*: the packet as it arrived, before NAT changed it.)
        if acl.may_answer(pkt):
            self._send_icmp_error(event, answer or pkt, ICMPMessage.DEST_UNREACHABLE,
                                  ICMPMessage.ADMIN_PROHIBITED)
        return False

    def _nat_alias(self, iface_name: str, ip: IPv4Address) -> bool:
        nat = self.__dict__.get("nat")
        iface = self._device.interfaces.get(iface_name)
        if nat is None or iface_name not in nat.outside or iface is None or iface.ip_config is None:
            return False
        return ip in iface.ip_config.network and ip in nat.aliases()

    def _forward_packet(self, pkt: IPv4Packet, dst_mac: MACAddress, iface_name: str) -> None:
        """Encapsulate and transmit an IPv4 packet."""
        iface = self._device.interfaces.get(iface_name)
        if iface is None:
            return

        frame = EthernetFrame(
            src_mac=iface.mac,
            dst_mac=dst_mac,
            ethertype=EthernetFrame.ETHERTYPE_IPV4,
            payload=pkt,
            frame_id=str(uuid.uuid4()),
        )

        t = self._sim.clock + 1
        seq_tx = self._sim.next_seq()
        self._schedule_tx(FrameTransmit(
            time=t, seq=seq_tx,
            device_id=self.device_id,
            interface_name=iface_name,
            frame=frame,
        ))

    def _send_icmp_echo_reply(self, event: FrameArrival, pkt: IPv4Packet) -> None:
        """Send an ICMP echo reply back to the source."""
        assert isinstance(pkt.payload, ICMPMessage)
        iface = self._device.interfaces.get(event.interface_name)
        if iface is None:
            return

        reply_icmp = ICMPMessage(
            type=ICMPMessage.ECHO_REPLY,
            code=0,
            sequence=pkt.payload.sequence,
            identifier=pkt.payload.identifier,
        )
        reply_pkt = IPv4Packet(
            src=pkt.dst,
            dst=pkt.src,
            protocol=IPv4Packet.PROTOCOL_ICMP,
            ttl=64,
            payload=reply_icmp,
        )
        frame = EthernetFrame(
            src_mac=iface.mac,
            dst_mac=event.frame.src_mac,
            ethertype=EthernetFrame.ETHERTYPE_IPV4,
            payload=reply_pkt,
            frame_id=str(uuid.uuid4()),
        )

        t = event.time + 1
        seq_tx = self._sim.next_seq()
        self._schedule_tx(FrameTransmit(
            time=t, seq=seq_tx,
            device_id=self.device_id,
            interface_name=event.interface_name,
            frame=frame,
        ))

    # ------------------------------------------------------------------
    # Router-originated ping
    # ------------------------------------------------------------------

    def ping(self, dst_ip: str, count: int = 5) -> "PingResult":
        """
        Send *count* ICMP echo requests from this router to *dst_ip*.

        The source address is the egress interface's address, chosen by a
        routing-table lookup, as on IOS.  When the next hop is not yet in the
        ARP cache the first echo is discarded while ARP resolves, producing
        the familiar ``.!!!!`` of a router's first ping.

        Returns a PingResult that fills in as the simulation runs; call
        ``simulation.run()`` afterwards.
        """
        from simulator_core.devices.host import EchoResult, PingResult

        dst = IPv4Address(dst_ip)
        result = PingResult(target_ip=dst_ip, count=count, sent=count, received=0)

        # Each ping is a self-contained run: echoes from an earlier ping that
        # never resolved or never got a reply have timed out and must not be
        # sent (or matched) now.
        self._pending_ping_arp.clear()
        self._pending_echo.clear()

        def fail_all(reason: str) -> "PingResult":
            for seq in range(count):
                result.results.append(EchoResult(
                    sequence=seq, success=False, rtt_ticks=None, drop_reason=reason,
                ))
            return result

        # Pinging one of our own up interfaces is answered locally.
        for iface in self._device.interfaces.values():
            if (iface.ip_config and iface.ip_config.address == dst
                    and iface.admin_state == InterfaceState.UP):
                for seq in range(count):
                    result.results.append(EchoResult(
                        sequence=seq, success=True, rtt_ticks=0, drop_reason=None,
                    ))
                result.received = count
                return result

        route = self._routing_table.lookup(dst)
        if route is None:
            return fail_all(DROP_ROUTER_NO_ROUTE)
        egress = self._device.interfaces.get(route.outgoing_interface)
        if (egress is None or egress.ip_config is None
                or egress.admin_state == InterfaceState.DOWN):
            return fail_all("egress interface down")

        next_hop = route.next_hop if route.next_hop is not None else dst
        src_ip = egress.ip_config.address

        if next_hop in self._arp_cache:
            mac = self._arp_cache[next_hop]
            for seq in range(count):
                self._schedule_router_echo(
                    dst, src_ip, mac, egress.name, seq, result,
                    self._sim.clock + 1 + seq * _RTT_SPACING,
                )
            return result

        # ARP miss: IOS drops the echo that triggered resolution.
        result.results.append(EchoResult(
            sequence=0, success=False, rtt_ticks=None, drop_reason=DROP_ARP_PENDING,
        ))
        pending = self._pending_ping_arp.setdefault(next_hop, [])
        for seq in range(1, count):
            pending.append((seq, result, dst, src_ip, egress.name))
        self._send_arp_request(next_hop, egress.name)
        return result

    def _unblock_pending_pings(self, ip: IPv4Address, mac: MACAddress) -> None:
        """ARP reply for a ping's next hop — send the waiting echoes."""
        pending = self._pending_ping_arp.pop(ip, [])
        for k, (seq, result, dst, src_ip, iface_name) in enumerate(pending):
            self._schedule_router_echo(
                dst, src_ip, mac, iface_name, seq, result,
                self._sim.clock + 1 + k * _RTT_SPACING,
            )

    def _schedule_router_echo(
        self,
        dst: IPv4Address,
        src_ip: IPv4Address,
        dst_mac: MACAddress,
        iface_name: str,
        sequence: int,
        result: "PingResult",
        t: int,
    ) -> None:
        iface = self._device.interfaces.get(iface_name)
        if iface is None:
            return
        icmp = ICMPMessage(
            type=ICMPMessage.ECHO_REQUEST,
            code=0,
            sequence=sequence,
            identifier=_ROUTER_ICMP_IDENTIFIER,
        )
        pkt = IPv4Packet(
            src=src_ip, dst=dst,
            protocol=IPv4Packet.PROTOCOL_ICMP,
            ttl=255,
            payload=icmp,
        )
        frame = EthernetFrame(
            src_mac=iface.mac,
            dst_mac=dst_mac,
            ethertype=EthernetFrame.ETHERTYPE_IPV4,
            payload=pkt,
            frame_id=str(uuid.uuid4()),
        )
        self._schedule_tx(FrameTransmit(
            time=t, seq=self._sim.next_seq(),
            device_id=self.device_id,
            interface_name=iface_name,
            frame=frame,
        ))
        self._pending_echo[(sequence, _ROUTER_ICMP_IDENTIFIER)] = (t, result)

    def _complete_echo(self, arrive_time: int, icmp: ICMPMessage) -> None:
        """Record an echo reply for a router-originated ping."""
        from simulator_core.devices.host import EchoResult

        entry = self._pending_echo.pop((icmp.sequence, icmp.identifier), None)
        if entry is None:
            return  # not ours — ignore
        send_tick, result = entry
        result.received += 1
        result.results.append(EchoResult(
            sequence=icmp.sequence,
            success=True,
            rtt_ticks=arrive_time - send_tick,
            drop_reason=None,
        ))

    # ------------------------------------------------------------------
    # DHCP server and relay agent
    # ------------------------------------------------------------------

    def _own_ips(self) -> set[IPv4Address]:
        return {i.ip_config.address for i in self._device.interfaces.values()
                if i.ip_config is not None}

    def _addresses_in_use(self, client_mac: MACAddress) -> frozenset:
        """
        Addresses configured anywhere in the lab, apart from the client's
        own: what the IOS ping check before an offer would find in use.
        """
        from simulator_core.l3.dhcp import addresses_in_use
        return addresses_in_use(self._sim, client_mac)

    def _handle_dhcp(self, event: FrameArrival, pkt: IPv4Packet, msg: DHCPMessage) -> None:
        iface = self._device.interfaces.get(event.interface_name)
        if iface is None or iface.ip_config is None or not self.dhcp.enabled:
            return
        own = iface.ip_config.address
        if not msg.from_client:
            # A server's answer to a request we relayed: hand it to the
            # client on the interface named by giaddr.
            if msg.giaddr != _ZERO_IP:
                out = self._iface_with_ip(msg.giaddr)
                if out is not None:
                    self._send_dhcp_broadcast(out, msg)
            return
        if (msg.giaddr == _ZERO_IP and msg.relay_info is not None
                and not (iface.dhcp_relay_trusted or self.dhcp.relay_trust_all)):
            # IOS drops relay information (option 82) that no relay agent
            # added: a DHCP snooping switch inserted it.  "ip dhcp relay
            # information trusted" (or "no ip dhcp snooping information
            # option" on the switch) lets it through.
            self._sim._record(FrameDropped(
                time=event.time, seq=self._sim.next_seq(), device_id=self.device_id,
                interface_name=event.interface_name, frame=event.frame,
                reason=DROP_OPTION82_UNTRUSTED,
            ))
            return
        if msg.giaddr == _ZERO_IP:
            # From a client on this interface's subnet.  With no local pool
            # for it, a helper address relays the message to a server.
            if self.dhcp.pool_for(own) is None and iface.helper_addresses:
                relayed = replace(msg, giaddr=own)
                for helper in iface.helper_addresses:
                    self._send_dhcp_unicast(IPv4Address(helper), relayed)
                return
            segment, server_id = own, own
        else:
            # Relayed to us: the relay's address picks the pool.
            segment, server_id = msg.giaddr, pkt.dst
        if msg.msg_type == DHCPMessage.RELEASE and msg.ciaddr != _ZERO_IP:
            segment = msg.ciaddr
        reply = self.dhcp.handle(msg, segment, server_id, self._own_ips(),
                                 self._addresses_in_use(msg.client_mac), self._sim.lab_time)
        if reply is None:
            return
        if msg.giaddr == _ZERO_IP:
            self._send_dhcp_broadcast(event.interface_name, reply)
        else:
            self._send_dhcp_unicast(msg.giaddr, reply, src=server_id)

    def _iface_with_ip(self, ip: IPv4Address) -> Optional[str]:
        for name, i in self._device.interfaces.items():
            if i.ip_config is not None and i.ip_config.address == ip:
                return name
        return None

    def _send_dhcp_broadcast(self, iface_name: str, msg: DHCPMessage) -> None:
        """Send *msg* to 255.255.255.255 out of *iface_name*."""
        iface = self._device.interfaces.get(iface_name)
        if iface is None or iface.ip_config is None:
            return
        pkt = IPv4Packet(src=iface.ip_config.address, dst=LIMITED_BROADCAST,
                         protocol=IPv4Packet.PROTOCOL_UDP, ttl=255, payload=msg)
        frame = EthernetFrame(src_mac=iface.mac, dst_mac=BROADCAST_MAC,
                              ethertype=EthernetFrame.ETHERTYPE_IPV4,
                              payload=pkt, frame_id=str(uuid.uuid4()))
        self._schedule_tx(FrameTransmit(time=self._sim.clock + 1, seq=self._sim.next_seq(),
                                        device_id=self.device_id,
                                        interface_name=iface_name, frame=frame))

    def send_syslog(self, dst: IPv4Address, msg) -> None:
        """Send a syslog message to a ``logging host``."""
        self._send_dhcp_unicast(dst, msg)

    def _send_dhcp_unicast(self, dst: IPv4Address, msg,
                           src: Optional[IPv4Address] = None) -> None:
        """
        Route a UDP message to *dst*: DHCP to a helper address or a relay's
        giaddr, or syslog to a logging host.
        """
        egress = self._egress_for(dst)
        if isinstance(egress, str):
            return
        self._send_routed(IPv4Packet(src=src or egress.ip_config.address, dst=dst,
                                     protocol=IPv4Packet.PROTOCOL_UDP, ttl=255,
                                     payload=msg))

    def _egress_for(self, dst: IPv4Address):
        """The up, addressed interface towards *dst*, or why there is none."""
        route = self._routing_table.lookup(dst)
        if route is None or route.outgoing_interface is None:
            return "no route to the destination"
        if route.outgoing_interface == NULL0:
            return DROP_NULL0
        egress = self._device.interfaces.get(route.outgoing_interface)
        if (egress is None or egress.ip_config is None
                or egress.admin_state == InterfaceState.DOWN):
            return "egress interface down"
        return egress

    def _send_routed(self, pkt: IPv4Packet) -> Optional[str]:
        """
        Send a packet this router originates (an ICMP error, a traceroute
        probe, DHCP, syslog) towards ``pkt.dst``, resolving the next hop
        with ARP first if needed.  Returns why it cannot be sent, or None.
        """
        route = self._routing_table.lookup(pkt.dst)
        egress = self._egress_for(pkt.dst)
        if isinstance(egress, str):
            return egress
        next_hop = route.next_hop if route.next_hop is not None else pkt.dst
        mac = self._arp_cache.get(next_hop)
        if mac is not None:
            self._forward_packet(pkt, mac, egress.name)
        else:
            self._pending_arp.setdefault(next_hop, []).append((pkt, egress.name))
            self._send_arp_request(next_hop, egress.name)
        return None

    def _send_icmp_error(self, event: FrameArrival, pkt: IPv4Packet,
                         icmp_type: int, code: int) -> None:
        """
        Answer *pkt* with an ICMP error from the interface it arrived on
        (time exceeded, unreachable), as IOS does with "ip unreachables".
        """
        iface = self._device.interfaces.get(event.interface_name)
        if (iface is None or iface.ip_config is None
                or not traceroute.may_send_error(pkt)):
            return
        self._send_routed(traceroute.icmp_error(pkt, icmp_type, code,
                                                iface.ip_config.address))

    def trace_send(self, dst: IPv4Address, ttl: int, n: int):
        """
        Send traceroute probe *n* (UDP to port 33434 + n) with *ttl*; returns
        its key, or why it cannot be sent.
        """
        egress = self._egress_for(dst)
        if isinstance(egress, str):
            return egress
        probe = traceroute.udp_probe(egress.ip_config.address, dst, ttl,
                                     traceroute.BASE_PORT + n)
        key = traceroute.probe_key(probe)
        self.trace.sent(key, self._sim.clock + 1)
        error = self._send_routed(probe)
        return error if error else key

    # ------------------------------------------------------------------
    # 802.1Q subinterfaces
    # ------------------------------------------------------------------

    def _ingress_interface(self, physical: str, vlan_tag: Optional[int]) -> Optional[str]:
        """Logical interface that receives a frame arriving on *physical*."""
        subifs = [
            i for i in self._device.interfaces.values()
            if i.is_subinterface and i.parent_name == physical and i.dot1q_vlan is not None
        ]
        if vlan_tag is not None:
            match = next((i for i in subifs if i.dot1q_vlan == vlan_tag and not i.dot1q_native), None)
            return match.name if match else None
        native = next((i for i in subifs if i.dot1q_native), None)
        return native.name if native else physical

    def _schedule_tx(self, event: FrameTransmit) -> None:
        """
        Schedule a transmit, translating a subinterface into its physical
        parent plus the subinterface's 802.1Q tag (none for the native VLAN).
        """
        iface = self._device.interfaces.get(event.interface_name)
        if iface is not None and iface.is_subinterface:
            if iface.dot1q_vlan is None:
                return  # no encapsulation configured: cannot send
            tag = None if iface.dot1q_native else iface.dot1q_vlan
            event = replace(
                event,
                interface_name=iface.parent_name,
                frame=replace(event.frame, vlan_tag=tag),
            )
        self._sim.schedule(event)

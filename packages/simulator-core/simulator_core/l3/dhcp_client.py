"""
simulator_core.l3.dhcp_client
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
The IOS DHCP client of a router: ``ip address dhcp`` on an interface.

Runs on lab time (Simulation.run_dhcp_clients).  While the interface is
up/up and has no lease it broadcasts a DISCOVER, again after 4, 8, 16 and
then every 32 seconds without an answer.  From the lease the router takes:

- the interface address (%DHCP-6-ADDRESS_ASSIGN in the log);
- a default route to the server's default router, with administrative
  distance 254, so a static or OSPF default route wins over it;
- the DNS servers and domain name (``show hosts``).

Half way through the lease the client asks to extend it, then every minute;
a lease that runs out takes the address with it.  The address is also given
up when the interface goes down: the client asks again once it is back.

No host I/O, no socket imports.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from typing import TYPE_CHECKING, Optional

from simulator_core.addresses import BROADCAST_MAC, IPv4Interface
from simulator_core.events import FrameArrival, FrameDropped, FrameTransmit
from simulator_core.frames import LIMITED_BROADCAST, DHCPMessage, EthernetFrame, IPv4Packet
from simulator_core.l3.routing import RouteEntry, RouteSource
from simulator_core.types import InterfaceState

if TYPE_CHECKING:
    from simulator_core.devices.router import Router

#: First wait before asking again, doubled after each miss up to RETRY_MAX
#: (seconds of lab time).
RETRY_FIRST = 4
RETRY_MAX = 32

#: Seconds between attempts to extend a lease past its half-way point.
RENEW_RETRY = 60

#: Administrative distance of the default route a lease brings.
DEFAULT_ROUTE_DISTANCE = 254

_ZERO_IP = IPv4Address("0.0.0.0")
_DEFAULT_ROUTE = IPv4Network("0.0.0.0/0")
# First transaction ID; each exchange uses the next one (deterministic).
_XID_BASE = 0x10510000

DROP_OVERLAP = "DHCP client: the offered subnet {net} overlaps with {iface}, so the offer is refused"


@dataclass(frozen=True)
class ClientLease:
    address: IPv4Interface
    server: IPv4Address
    routers: tuple[IPv4Address, ...]
    dns_servers: tuple[IPv4Address, ...]
    domain_name: str
    obtained: float                 # lab time
    lease_time: Optional[int]       # seconds; None = infinite


@dataclass
class ClientState:
    """The DHCP client on one interface."""
    xid: int = 0
    phase: str = "init"             # init, selecting, requesting, bound, renewing
    next_try: float = 0.0
    misses: int = 0
    lease: Optional[ClientLease] = None


class RouterDHCPClients:
    """The DHCP clients of one router, by interface name."""

    def __init__(self, router: "Router") -> None:
        self._router = router
        self._states: dict[str, ClientState] = {}
        self._count = 0
        # An address came or went: the caller refreshes routes (``settle``).
        self._changed = False

    # ------------------------------------------------------------------
    # Configuration (ip address dhcp / no ip address)
    # ------------------------------------------------------------------

    def start(self, name: str) -> None:
        """``ip address dhcp``: ask for an address at the next lab second."""
        iface = self._interfaces[name]
        iface.ip_dhcp = True
        iface.ip_config = None
        self._states[name] = ClientState()

    def release(self, name: str) -> bool:
        """
        Tell the server the address is no longer used.  True if a RELEASE
        was sent: run the simulation to deliver it, then ``stop``.
        """
        state = self._states.get(name)
        if state is None or state.lease is None:
            return False
        self._router._send_dhcp_unicast(state.lease.server, DHCPMessage(
            msg_type=DHCPMessage.RELEASE, xid=state.xid,
            client_mac=self._interfaces[name].mac, ciaddr=state.lease.address.address,
            server_id=state.lease.server), src=state.lease.address.address)
        return True

    def stop(self, name: str) -> None:
        """The interface no longer uses DHCP."""
        iface = self._interfaces[name]
        iface.ip_dhcp = False
        iface.ip_config = None
        self._states.pop(name, None)

    def clear_runtime(self) -> None:
        """Leases are learned: a booting router asks again."""
        for name, iface in self._interfaces.items():
            if iface.ip_dhcp:
                iface.ip_config = None
        self._states.clear()

    # ------------------------------------------------------------------
    # What the leases bring
    # ------------------------------------------------------------------

    def leases(self) -> list[tuple[str, ClientLease]]:
        return [(n, s.lease) for n, s in self._states.items() if s.lease is not None]

    def default_routes(self) -> list[RouteEntry]:
        return [RouteEntry(network=_DEFAULT_ROUTE, next_hop=lease.routers[0],
                           outgoing_interface=name, source=RouteSource.DHCP,
                           metric=DEFAULT_ROUTE_DISTANCE)
                for name, lease in self.leases() if lease.routers]

    def drop_down_interfaces(self) -> None:
        """An interface that went down gives up its address."""
        for name, iface in self._interfaces.items():
            if iface.ip_dhcp and not self._up(iface):
                iface.ip_config = None
                self._states.pop(name, None)

    # ------------------------------------------------------------------
    # Lab time
    # ------------------------------------------------------------------

    def tick(self, now: float) -> bool:
        """Send what is due.  True if anything was sent (the caller runs the simulation)."""
        sent = False
        for name, iface in self._interfaces.items():
            if not iface.ip_dhcp or not self._up(iface):
                continue
            state = self._states.setdefault(name, ClientState())
            if now < state.next_try:
                continue
            lease = state.lease
            if lease is None:
                self._count += 1
                state.xid, state.phase = _XID_BASE + self._count, "selecting"
                state.next_try = now + min(RETRY_FIRST << min(state.misses, 8), RETRY_MAX)
                state.misses += 1
                self._send(name, DHCPMessage(msg_type=DHCPMessage.DISCOVER, xid=state.xid,
                                             client_mac=iface.mac))
                sent = True
            elif lease.lease_time is not None and now >= lease.obtained + lease.lease_time / 2:
                # (A real client sends this to its server only; server_id
                # keeps other servers out of it.)
                state.phase, state.next_try = "renewing", now + RENEW_RETRY
                self._send(name, DHCPMessage(msg_type=DHCPMessage.REQUEST, xid=state.xid,
                                             client_mac=iface.mac, ciaddr=lease.address.address,
                                             server_id=lease.server))
                sent = True
        return sent

    def settle(self, now: float) -> bool:
        """
        After the simulation ran: drop leases that have run out.  True if
        an address changed (the caller refreshes interfaces and routes).
        """
        for name, lease in self.leases():
            if lease.lease_time is not None and now >= lease.obtained + lease.lease_time:
                self._lose(name)
        changed, self._changed = self._changed, False
        return changed

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------

    def receive(self, event: FrameArrival, msg: DHCPMessage) -> bool:
        """A server's message heard on an interface.  True if it was for its client."""
        name = event.interface_name
        iface = self._interfaces.get(name)
        if iface is None or not iface.ip_dhcp or msg.from_client or msg.client_mac != iface.mac:
            return False
        state = self._states.get(name)
        if state is None or msg.xid != state.xid:
            return True
        if msg.msg_type == DHCPMessage.OFFER and state.phase == "selecting":
            offered = self._address(msg)
            other = self._overlap(name, offered.network)
            if other is not None:
                sim = self._router._sim
                sim._record(FrameDropped(
                    time=event.time, seq=sim.next_seq(), device_id=self._router.device_id,
                    interface_name=name, frame=event.frame,
                    reason=DROP_OVERLAP.format(net=offered.network, iface=other)))
                return True
            state.phase = "requesting"
            self._send(name, DHCPMessage(msg_type=DHCPMessage.REQUEST, xid=state.xid,
                                         client_mac=iface.mac, server_id=msg.server_id,
                                         requested_ip=msg.yiaddr))
        elif msg.msg_type == DHCPMessage.ACK and state.phase in ("requesting", "renewing"):
            self._bind(name, state, msg)
        elif msg.msg_type == DHCPMessage.NAK and state.phase in ("requesting", "renewing"):
            self._lose(name)
        return True

    def _bind(self, name: str, state: ClientState, ack: DHCPMessage) -> None:
        from simulator_core.naming import long_name
        iface, sim = self._interfaces[name], self._router._sim
        address = self._address(ack)
        new = iface.ip_config != address
        state.lease = ClientLease(
            address=address, server=ack.server_id or _ZERO_IP, routers=ack.routers,
            dns_servers=ack.dns_servers, domain_name=ack.domain_name,
            obtained=sim.lab_time, lease_time=ack.lease_time)
        state.phase, state.misses, state.next_try = "bound", 0, sim.lab_time
        self._changed = True
        if new:
            iface.ip_config = address
            hostname = self._router._device.hostname
            sim.log_event(self._router.device_id, "DHCP", 6, "ADDRESS_ASSIGN",
                          f"Interface {long_name(name)} assigned DHCP address {address.address}, "
                          f"mask {address.network.netmask}, hostname {hostname}")

    def _lose(self, name: str) -> None:
        """The lease ran out or was refused: start over."""
        self._interfaces[name].ip_config = None
        self._states[name] = ClientState(next_try=self._router._sim.lab_time + RETRY_FIRST)
        self._changed = True

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @property
    def _interfaces(self) -> dict:
        return self._router._device.interfaces

    @staticmethod
    def _up(iface) -> bool:
        return iface.admin_state == InterfaceState.UP and iface.oper_state == InterfaceState.UP

    @staticmethod
    def _address(msg: DHCPMessage) -> IPv4Interface:
        mask = msg.subnet_mask or IPv4Address("255.255.255.0")
        return IPv4Interface(address=msg.yiaddr,
                             prefix_length=IPv4Network(f"0.0.0.0/{mask}").prefixlen)

    def _overlap(self, name: str, network: IPv4Network) -> Optional[str]:
        for other, iface in self._interfaces.items():
            if (other != name and iface.ip_config is not None
                    and iface.ip_config.network.overlaps(network)):
                return other
        return None

    def _send(self, name: str, msg: DHCPMessage) -> None:
        """Broadcast *msg* from the client port (UDP 68) out of *name*."""
        router, iface = self._router, self._interfaces[name]
        src = iface.ip_config.address if iface.ip_config is not None else _ZERO_IP
        pkt = IPv4Packet(src=src, dst=LIMITED_BROADCAST, protocol=IPv4Packet.PROTOCOL_UDP,
                         ttl=255, payload=msg)
        frame = EthernetFrame(src_mac=iface.mac, dst_mac=BROADCAST_MAC,
                              ethertype=EthernetFrame.ETHERTYPE_IPV4,
                              payload=pkt, frame_id=str(uuid.uuid4()))
        router._schedule_tx(FrameTransmit(time=router._sim.clock + 1, seq=router._sim.next_seq(),
                                          device_id=router.device_id, interface_name=name,
                                          frame=frame))


__all__ = ["ClientLease", "ClientState", "DEFAULT_ROUTE_DISTANCE", "RouterDHCPClients"]

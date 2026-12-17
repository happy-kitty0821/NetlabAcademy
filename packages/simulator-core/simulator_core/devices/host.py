"""
simulator_core.devices.host
~~~~~~~~~~~~~~~~~~~~~~~~~~~
Host (PC / end-station) device protocol logic.

Responsibilities:
- IPv4 addressing and pre-flight route checking.
- ARP cache management and ARP request/reply generation.
- ICMP echo request/reply handling (ping).
- FrameArrival dispatch for ARP and ICMP payloads.

The Host communicates with the rest of the simulation exclusively through
the Simulation.schedule() method — it does not directly mutate other devices.

No host I/O, no socket imports.
"""

from __future__ import annotations

import uuid
import zlib
from dataclasses import dataclass, field, replace
from ipaddress import IPv4Address, IPv4Network, IPv6Address
from typing import TYPE_CHECKING, Optional, Union

from simulator_core.addresses import BROADCAST_MAC, MACAddress, ZERO_MAC
from simulator_core.events import (
    ARPCacheUpdated,
    ARPReplySent,
    ARPRequestSent,
    FrameArrival,
    FrameDropped,
    FrameTransmit,
    ICMPEchoReplySent,
    ICMPEchoRequestSent,
    DROP_INTERFACE_ADMIN_DOWN,
    DROP_NO_ROUTE,
)
from simulator_core.exceptions import ConfigurationError
from simulator_core.frames import (
    LIMITED_BROADCAST,
    ARPMessage,
    DHCPMessage,
    DNSMessage,
    EthernetFrame,
    ICMPMessage,
    IPv4Packet,
    SyslogMessage,
)
from simulator_core.l3 import dns_client, traceroute
from simulator_core.l3.dhcp import addresses_in_use
from simulator_core.l3.cucm import CallManager
from simulator_core.l3.dns_server import Forward, fmt as fmt_dns
from simulator_core.l3.server import ServerServices
from simulator_core.topology import Device
from simulator_core.types import DEFAULT_VLAN, InterfaceState
from simulator_core.l2.cdp import CDPManager

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EchoResult:
    """Result for a single ICMP echo exchange."""

    sequence: int
    success: bool
    rtt_ticks: Optional[int]   # None if no reply received
    drop_reason: Optional[str]  # set when success is False
    #: answered "administratively prohibited" (an access list): 'U' in ping
    unreachable: bool = False


def echo_prohibited(pending: dict, pkt: "IPv4Packet") -> None:
    """
    ICMP unreachable "administratively prohibited" about one of our echo
    requests (an access list denied it on the way): record it, so ping
    prints 'U' for it instead of waiting for a timeout.
    """
    icmp = pkt.icmp
    original = icmp.original if icmp is not None else None
    if (icmp is None or icmp.type != ICMPMessage.DEST_UNREACHABLE
            or icmp.code != ICMPMessage.ADMIN_PROHIBITED
            or original is None or original.icmp is None
            or original.icmp.type != ICMPMessage.ECHO_REQUEST):
        return
    echo = original.icmp
    entry = pending.pop((echo.sequence, echo.identifier), None)
    if entry is None:
        return
    _sent, result = entry
    result.results.append(EchoResult(
        sequence=echo.sequence, success=False, rtt_ticks=None, unreachable=True,
        drop_reason=(f"{pkt.src} answered: destination unreachable, administratively "
                     f"prohibited (an access list denied the echo)"),
    ))


@dataclass
class PingResult:
    """Aggregate result for a ping session (one or more echo requests)."""

    target_ip: str
    count: int
    sent: int
    received: int
    results: list[EchoResult] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Host protocol object
# ---------------------------------------------------------------------------

@dataclass
class DHCPLease:
    """What the PC's DHCP client obtained (``ipconfig /all``)."""

    server: IPv4Address
    dns_servers: tuple[IPv4Address, ...]
    domain_name: str
    obtained: float                 # lab time
    lease_time: Optional[int]       # seconds; None = infinite
    tftp_servers: tuple[IPv4Address, ...] = ()     # option 150 (IP phones)


@dataclass
class DHCPExchange:
    """One DISCOVER-OFFER-REQUEST-ACK exchange started by ``ipconfig /renew``."""

    xid: int
    state: str = "selecting"        # selecting, requesting, bound, refused
    offer: Optional[DHCPMessage] = None


# First DHCP transaction ID; each exchange uses the next one (deterministic).
_DHCP_XID_BASE: int = 0x3903F326

# The addresses a PC takes by itself when no DHCP server answers (APIPA,
# RFC 3927), and when it asks again, in seconds of lab time: the DISCOVERs of
# the first minute, then every five minutes (as Windows does).
AUTOCONFIG_NETWORK = IPv4Network("169.254.0.0/16")
_AUTOCONFIG_TRIES: int = 10
_DHCP_RETRIES: tuple[int, ...] = (4, 8, 16, 32)
_DHCP_RETRY_SECONDS: int = 300

# First DNS query ID (deterministic, like the DHCP transaction IDs).
_DNS_ID_BASE: int = 0x1A2B

_ZERO_IP = IPv4Address("0.0.0.0")


@dataclass
class DNSLookup:
    """One DNS query (``nslookup`` / ``ping <name>``) and what came back."""

    ident: int
    name: str
    server: Optional[Union[IPv4Address, IPv6Address]]
    #: "no-server" (none configured), "pending" (no answer yet: run the
    #: simulation; still pending afterwards = timed out), "answered".
    state: str = "pending"
    answer: Optional[IPv4Address] = None
    rcode: str = "NOERROR"
    qtype: str = "A"
    reply: Optional[DNSMessage] = None

    @property
    def address(self) -> Optional[Union[IPv4Address, IPv6Address]]:
        """The address an A or AAAA lookup found."""
        return dns_client.address_in(self.reply) if self.reply is not None else None

# Identifier used for all ICMP echo messages from a given Host instance.
# Using a fixed constant keeps the simulation deterministic.
_ICMP_IDENTIFIER: int = 0xACAD  # "ACAD" — NetLab Academy marker


class Host:
    """
    Protocol logic for a simulated end-host (PC / server).

    One Host instance exists per HOST-model Device in the Simulation.
    """

    def __init__(self, device: Device, simulation: "Simulation") -> None:
        self._device = device
        self._sim = simulation

        # ARP cache: IPv4Address → MACAddress
        self._arp_cache: dict[IPv4Address, MACAddress] = {}

        # Pending pings awaiting ARP resolution of their next hop:
        # next_hop_ip → list of (sequence, ping_result, final_dst_ip)
        self._pending_arp: dict[
            IPv4Address, list[tuple[int, PingResult, IPv4Address]]
        ] = {}

        # Pending echo requests awaiting reply:
        # (sequence, identifier) → (send_tick, ping_result)
        self._pending_echo: dict[tuple[int, int], tuple[int, PingResult]] = {}

        # DHCP client: True once the PC takes its address from DHCP
        # ("ipconfig /renew"); a static "ipconfig <ip> <mask>" turns it off.
        self.dhcp_enabled: bool = False
        self.dhcp_lease: Optional[DHCPLease] = None
        self._dhcp: Optional[DHCPExchange] = None
        self._dhcp_count: int = 0
        # When a PC without a lease asks again (lab time), and how often it has.
        self._dhcp_next: float = 0.0
        self._dhcp_misses: int = 0
        # The 169.254.x.x address being checked with ARP, and if it is in use.
        self._arp_probe: Optional[IPv4Address] = None
        self._arp_probe_used: bool = False

        # Packets other than pings waiting for ARP to resolve their next
        # hop (DNS queries): next_hop_ip -> [IPv4Packet].
        self._pending_ip: dict[IPv4Address, list[IPv4Packet]] = {}
        self._arp_asked: dict[IPv4Address, int] = {}
        # tracert probes this PC sent and the answers (l3/traceroute.py)
        self.trace = traceroute.ProbeTracker()
        # DNS client: queries by ID.
        self._dns_lookups: dict[int, DNSLookup] = {}
        self._dns_count: int = 0

        # The Server appliance's DHCP, DNS and syslog services (None on a PC).
        self.services: Optional[ServerServices] = (
            ServerServices() if getattr(device, "is_server", False) else None
        )
        # The CUCM appliance's call server (None on other hosts).
        self.call_manager: Optional[CallManager] = (
            CallManager(self) if getattr(device, "is_cucm", False) else None
        )

        # IPv6 (l3/ipv6.py): static or SLAAC address, neighbour discovery, echo.
        from simulator_core.l3.ipv6 import IPv6Stack
        self.ipv6 = IPv6Stack(self, device, simulation, router=False)

        # CDP manager
        hostname = device.hostname if hasattr(device, "hostname") else device.id
        self.cdp_manager = CDPManager(
            device_id=device.id,
            hostname=hostname,
            capabilities="Host",
            platform="Generic Host",
        )

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def device_id(self) -> str:
        return self._device.id

    @property
    def arp_cache(self) -> dict[IPv4Address, MACAddress]:
        """Read-only view of the ARP cache."""
        return dict(self._arp_cache)

    # ------------------------------------------------------------------
    # Configuration helpers (delegating to topology Interface)
    # ------------------------------------------------------------------

    def _primary_interface(self):  # -> Interface
        """Return the first (and only, for PoC) interface on this host."""
        ifaces = list(self._device.interfaces.values())
        if not ifaces:
            raise ConfigurationError(
                f"Host {self._device.hostname!r} has no interfaces."
            )
        return ifaces[0]

    def _own_ip(self) -> Optional[IPv4Address]:
        iface = self._primary_interface()
        if iface.ip_config is None:
            return None
        return iface.ip_config.address

    def _own_mac(self) -> MACAddress:
        return self._primary_interface().mac

    def _own_iface_name(self) -> str:
        return self._primary_interface().name

    def _egress(self, frame: EthernetFrame) -> EthernetFrame:
        """A frame this host sends, as it leaves the port (an IP phone tags
        it with its voice VLAN; a PC sends it as it is)."""
        return frame

    # ------------------------------------------------------------------
    # Ping — public API
    # ------------------------------------------------------------------

    def ping(self, dst_ip: str, count: int = 4) -> PingResult:
        """
        Initiate a ping from this host to *dst_ip*.

        Pre-flight checks:
        1. Raises ConfigurationError if the source interface has no IP.
        2. Returns a failed PingResult (no events scheduled) if *dst_ip* is
           outside the local subnet and no default gateway is configured.

        Otherwise, schedules ARP (if needed) and ICMP echo events.

        Returns the PingResult object, which is populated asynchronously as
        the simulation runs.  Call simulation.run() after ping() to fill it.
        """
        # --- Validate source IP ---
        own_ip = self._own_ip()
        if own_ip is None:
            raise ConfigurationError(
                f"Host {self._device.hostname!r} cannot ping: no IP address "
                f"configured on interface {self._own_iface_name()!r}."
            )

        dst = IPv4Address(dst_ip)
        iface = self._primary_interface()
        own_iface_config = iface.ip_config  # IPv4Interface

        # Each ping is a self-contained run: echoes from an earlier ping that
        # never resolved or never got a reply have timed out, so they must
        # not be sent (or matched against this ping's replies) now.
        self._pending_arp.clear()
        self._pending_echo.clear()

        # A host answers its own address itself: nothing is sent.
        if dst == own_ip:
            result = PingResult(target_ip=dst_ip, count=count, sent=count, received=count)
            result.results = [EchoResult(sequence=seq, success=True, rtt_ticks=0, drop_reason=None)
                              for seq in range(count)]
            return result

        # --- Pre-flight: interface admin state ---
        # If the interface is down, we still schedule the events so the trace
        # captures a FrameDropped.  The drop is generated by the frame delivery
        # path in Simulation._deliver_frame().

        # --- Pre-flight: route check ---
        # Check if dst is in the same subnet.  If not, we need a gateway.
        in_local_subnet = dst in own_iface_config.network

        # The Layer-2 next hop: the destination itself when on-link,
        # otherwise the default gateway.  ARP always resolves the next hop,
        # never an off-link destination (a real host never ARPs for an IP
        # outside its own subnet).
        next_hop = dst
        if not in_local_subnet:
            gateway = iface.default_gateway
            if gateway is not None:
                next_hop = IPv4Address(gateway)
            if gateway is None:
                # Deterministic pre-flight failure — no events scheduled.
                result = PingResult(
                    target_ip=dst_ip,
                    count=count,
                    sent=count,
                    received=0,
                )
                for seq in range(count):
                    result.results.append(EchoResult(
                        sequence=seq,
                        success=False,
                        rtt_ticks=None,
                        drop_reason=DROP_NO_ROUTE,
                    ))
                return result

        # --- Build the PingResult (to be filled as simulation runs) ---
        result = PingResult(target_ip=dst_ip, count=count, sent=count, received=0)

        # --- Schedule ARP + ICMP ---
        if next_hop in self._arp_cache:
            # Cache hit: schedule ICMP immediately.
            next_hop_mac = self._arp_cache[next_hop]
            for seq in range(count):
                self._schedule_echo_request(dst, next_hop_mac, seq, result)
        else:
            # Cache miss: ARP for the next hop, register pending ping.
            self._schedule_arp_request(next_hop, own_ip)
            pending = self._pending_arp.setdefault(next_hop, [])
            for seq in range(count):
                pending.append((seq, result, dst))

        return result

    # ------------------------------------------------------------------
    # Event handling
    # ------------------------------------------------------------------

    def handle_frame_arrival(self, event: FrameArrival) -> None:
        """Dispatch an incoming frame to the correct protocol handler."""
        frame = event.frame
        # A SPAN copy is captured traffic for an analyzer, not addressed to
        # this host: it shows in the trace but is not processed.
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
        # An end host has no 802.1Q support: tagged frames are not for it.
        if frame.vlan_tag is not None:
            return
        if frame.ethertype == EthernetFrame.ETHERTYPE_ARP:
            assert isinstance(frame.payload, ARPMessage)
            self._handle_arp(event, frame.payload)
        elif frame.ethertype == EthernetFrame.ETHERTYPE_IPV4:
            assert isinstance(frame.payload, IPv4Packet)
            self._handle_ipv4(event, frame.payload)
        elif frame.ethertype == EthernetFrame.ETHERTYPE_IPV6:
            self.ipv6.receive(event.interface_name, frame, event.time)

    def ipv6_transmit(self, event: FrameTransmit) -> None:
        """How l3/ipv6.py puts a frame on the wire (an IP phone tags it)."""
        self._sim.schedule(replace(event, frame=self._egress(event.frame)))

    def _handle_arp(self, event: FrameArrival, arp: ARPMessage) -> None:
        """Process an arriving ARP message."""
        if self._arp_probe is not None and arp.sender_mac != self._own_mac() and (
                arp.sender_ip == self._arp_probe
                or (arp.sender_ip == _ZERO_IP and arp.target_ip == self._arp_probe)):
            self._arp_probe_used = True     # somebody has it, or is about to take it
        own_ip = self._own_ip()
        if own_ip is None:
            return  # no IP — ignore

        # Always learn the sender's mapping (an ARP probe has none).
        if arp.sender_ip != _ZERO_IP:
            self._learn_arp(event.time, arp.sender_ip, arp.sender_mac)

        if arp.operation == ARPMessage.ARP_REQUEST and arp.target_ip == own_ip:
            # We are the target — send a reply.
            self._schedule_arp_reply(event, arp)

        elif arp.operation == ARPMessage.ARP_REPLY and arp.target_ip == own_ip:
            # ARP reply addressed to us — unblock pending pings and packets.
            self._unblock_pending_pings(event.time, arp.sender_ip, arp.sender_mac)
            for pkt in self._pending_ip.pop(arp.sender_ip, []):
                self._transmit_ip(pkt, arp.sender_mac)

    def _handle_ipv4(self, event: FrameArrival, pkt: IPv4Packet) -> None:
        """Process an arriving IPv4 packet."""
        if pkt.dhcp is not None:
            if self.services is not None and pkt.dhcp.from_client:
                self._serve_dhcp(event, pkt, pkt.dhcp)
            else:
                self._handle_dhcp(pkt.dhcp)
            return
        own_ip = self._own_ip()
        if own_ip is None or pkt.dst != own_ip:
            return  # not addressed to us

        if self.call_manager is not None and (
                pkt.sip is not None or (pkt.voice is not None and pkt.voice.kind != "rtp")):
            # TFTP, Skinny and SIP for CUCM (l3/cucm.py).
            self.call_manager.receive(pkt, own_ip)
            return

        if pkt.dns is not None:
            self.dns_in(pkt.src, pkt.dst, pkt.dns, event.frame.src_mac)
            return
        if pkt.syslog is not None:
            if self.services is not None and self.services.syslog_enabled:
                msg = pkt.syslog
                self.services.store_syslog(pkt.src, msg.hostname, msg.severity,
                                           msg.text, self._sim.lab_time)
            return

        if pkt.tcp is not None:
            # A PC is a Telnet / SSH client only: a SYN for it is refused
            # (the Server appliance's TACACS+ listens on port 49).
            from simulator_core.l3 import tcp
            tcp.receive(self._sim, self, pkt)
            return
        if pkt.aaa is not None:
            from simulator_core.l3 import aaa_server
            aaa_server.receive(self._sim, self, pkt)     # RADIUS on the Server appliance
            return
        if pkt.tftp is not None:
            from simulator_core.l3 import file_server
            file_server.receive_tftp(self._sim, self, pkt)   # TFTP on the Server appliance
            return
        if pkt.snmp is not None:
            from simulator_core.l3 import snmp_manager
            snmp_manager.receive(self._sim, self, pkt)       # the SNMP manager on the Server appliance
            return
        if pkt.ntp is not None:
            return                  # no NTP service on a PC

        if pkt.udp_probe is not None:
            # A traceroute probe: no service on that port, so the trace has
            # reached us.
            self._send_packet(traceroute.port_unreachable(pkt))
            return

        if pkt.protocol == IPv4Packet.PROTOCOL_ICMP:
            assert isinstance(pkt.payload, ICMPMessage)
            icmp = pkt.payload
            if icmp.type == ICMPMessage.ECHO_REQUEST:
                self._schedule_icmp_reply(event, pkt, icmp)
            elif icmp.type == ICMPMessage.ECHO_REPLY:
                if icmp.identifier == traceroute.TRACERT_IDENTIFIER:
                    self.trace.on_icmp(pkt, event.time)
                else:
                    self._complete_echo(event.time, icmp)
            elif icmp.is_error:
                echo_prohibited(self._pending_echo, pkt)
                self.trace.on_icmp(pkt, event.time)
                if "tcp" in self.__dict__:
                    from simulator_core.l3 import tcp
                    tcp.on_icmp_error(self, pkt)

    # ------------------------------------------------------------------
    # DHCP client
    # ------------------------------------------------------------------

    def dhcp_renew(self) -> DHCPExchange:
        """
        Start obtaining an address by DHCP (``ipconfig /renew``): broadcast
        a DISCOVER.  Run the simulation, then read the exchange's state:
        "bound" once an ACK arrived.
        """
        self.dhcp_enabled = True
        self._dhcp_count += 1
        exchange = DHCPExchange(xid=_DHCP_XID_BASE + self._dhcp_count)
        self._dhcp = exchange
        self._send_dhcp(DHCPMessage(
            msg_type=DHCPMessage.DISCOVER, xid=exchange.xid,
            client_mac=self._own_mac(),
            requested_ip=None if self.autoconfigured else self._own_ip(),
        ))
        return exchange

    @property
    def autoconfigured(self) -> bool:
        """On DHCP, but with an address it gave itself: no server answered."""
        cfg = self._primary_interface().ip_config
        return (self.dhcp_enabled and self.dhcp_lease is None
                and cfg is not None and cfg.network == AUTOCONFIG_NETWORK)

    def dhcp_obtain(self) -> DHCPExchange:
        """
        Ask for an address by DHCP and run the simulation.  Without an answer
        a PC takes one from 169.254.0.0/16 and keeps asking (``dhcp_tick``).
        """
        self._dhcp_misses = 0
        return self._dhcp_attempt()

    def dhcp_tick(self, now: float) -> None:
        """Lab time passed: a PC without a lease asks again when it is due,
        and at once when its cable comes back."""
        if not self.dhcp_enabled or self._dhcp is None or self.dhcp_lease is not None:
            return
        if not self._link_up():
            self._dhcp_next, self._dhcp_misses = 0.0, 0
        elif now >= self._dhcp_next:
            self._dhcp_attempt()

    def _dhcp_attempt(self) -> DHCPExchange:
        exchange = self.dhcp_renew()
        self._sim.run()
        now = self._sim.lab_time
        if exchange.state == "bound":
            return exchange
        wait = (_DHCP_RETRIES[self._dhcp_misses] if self._dhcp_misses < len(_DHCP_RETRIES)
                else _DHCP_RETRY_SECONDS)
        self._dhcp_misses += 1
        self._dhcp_next = now + wait
        lease = self.dhcp_lease
        if lease is not None and (lease.lease_time is None
                                  or now < lease.obtained + lease.lease_time):
            return exchange                 # the lease it has is still good
        self.dhcp_lease = None
        if not self.autoconfigured:
            self._clear_address()           # a static address from before, or an expired lease
            self._autoconfigure()
        return exchange

    def _link_up(self) -> bool:
        iface = self._primary_interface()
        return (iface.oper_state == InterfaceState.UP
                and self._sim.topology.neighbours(self.device_id, iface.name) is not None)

    def _autoconfigure(self) -> None:
        """
        Take a 169.254.x.x address nobody on the link uses: an ARP probe asks
        first.  The address follows from the MAC address, so a PC comes back
        to the same one.  There is no gateway.
        """
        if self.call_manager is not None or not self._link_up():
            return                          # a CUCM has no such thing; no cable, no link
        for n in range(_AUTOCONFIG_TRIES):
            pick = zlib.crc32(f"{self._own_mac().value}/{n}".encode()) % (254 * 256)
            address = AUTOCONFIG_NETWORK.network_address + 256 + pick   # 169.254.1.0 - 254.255
            self._arp_probe, self._arp_probe_used = address, False
            self._schedule_arp_request(address, _ZERO_IP)
            self._sim.run()
            self._arp_probe = None
            if not self._arp_probe_used:
                self._primary_interface().set_ip(f"{address}/{AUTOCONFIG_NETWORK.prefixlen}")
                return

    def dhcp_release(self) -> bool:
        """
        Give the address back (``ipconfig /release``): send a RELEASE to
        the server and clear the address.  False if the PC has no lease.
        """
        if not self.dhcp_enabled or self.dhcp_lease is None:
            return False
        own = self._own_ip()
        if own is not None:
            self._send_dhcp(DHCPMessage(
                msg_type=DHCPMessage.RELEASE, xid=_DHCP_XID_BASE + self._dhcp_count,
                client_mac=self._own_mac(), ciaddr=own,
                server_id=self.dhcp_lease.server,
            ), dst=self.dhcp_lease.server)
        self._clear_address()
        self.dhcp_lease = None
        self._dhcp = None
        return True

    def use_static_address(self) -> None:
        """A static address was configured: stop using DHCP."""
        self.dhcp_enabled = False
        self.dhcp_lease = None
        self._dhcp = None

    def _clear_address(self) -> None:
        iface = self._primary_interface()
        iface.ip_config = None
        iface.default_gateway = None
        self._arp_cache.clear()
        self._pending_ip.clear()

    # ------------------------------------------------------------------
    # DNS client
    # ------------------------------------------------------------------

    def dns_server(self) -> Optional[IPv4Address]:
        """The DNS server this PC asks: its static setting, else DHCP's."""
        static = self._primary_interface().dns_server
        if static:
            return IPv4Address(static)
        if self.dhcp_lease is not None and self.dhcp_lease.dns_servers:
            return self.dhcp_lease.dns_servers[0]
        return None

    def dns_servers(self) -> list[Union[IPv4Address, IPv6Address]]:
        """Every DNS server this PC can ask: the IPv4 one first, then the IPv6 one."""
        first = self.dns_server()
        second = self._primary_interface().ipv6_dns_server
        return ([first] if first is not None else []) + ([IPv6Address(second)] if second else [])

    def dns_lookup(self, name: str, qtype: str = "A",
                   server: Optional[Union[IPv4Address, IPv6Address]] = None) -> DNSLookup:
        """
        Ask *server* (default: the first DNS server) for the *qtype* records
        of *name* (``nslookup``).  Run the simulation, then read the lookup:
        "answered", or still "pending" (timed out).
        """
        self._dns_count += 1
        lookup = DNSLookup(ident=_DNS_ID_BASE + self._dns_count, name=name, qtype=qtype,
                           server=server or next(iter(self.dns_servers()), None))
        if lookup.server is None:
            lookup.state = "no-server"
            return lookup
        self._dns_lookups[lookup.ident] = lookup
        self._send_dns(lookup.server, DNSMessage(ident=lookup.ident, name=name, qtype=qtype))
        return lookup

    def _own_addresses(self) -> set:
        from simulator_core.l3.ipv6 import own_addresses
        own = self._own_ip()
        return set(own_addresses(self._primary_interface())) | ({own} if own is not None else set())

    def _send_dns(self, dst: Union[IPv4Address, IPv6Address], msg: DNSMessage) -> None:
        if dst in self._own_addresses() or dst.is_loopback:
            # A server that uses its own DNS: the message never leaves it.
            self.dns_in(dst, dst, msg)
        elif dst.version == 4:
            self.send_ip(dst, msg)
        else:
            dns_client.send_ipv6(self, dst, msg, self._own_iface_name())

    def dns_in(self, src, dst, msg: DNSMessage,
               back: Optional[Union[MACAddress, str]] = None) -> None:
        """
        A DNS message from *src* to this device's address *dst*.  *back* is
        how an answer returns: the MAC address an IPv4 query came from (the
        client's, or the router before it), the interface of an IPv6 one, or
        None for this device's own.
        """
        dns = self.services.dns if self.services is not None else None
        now = self._sim.lab_time
        if msg.is_response:
            done = dns.answered(msg, src, now) if dns is not None else None
            if done is not None:
                self._dns_reply(*done)          # the answer a client waits for
            else:
                self._complete_dns(msg)
            return
        if dns is None or not dns.enabled:
            return
        entry = dns.received(msg, "this server" if back is None else fmt_dns(src), now)
        client = (src, dst, back)
        out = dns.answer(msg, self._own_addresses(), now)
        if isinstance(out, Forward):
            self._send_dns(out.server, dns.forward(client, msg, out, entry))
        else:
            dns.note(entry, out)
            self._dns_reply(client, out)

    def _dns_reply(self, client: tuple, reply: DNSMessage) -> None:
        src, dst, back = client
        if back is None:
            self.dns_in(dst, src, reply)
        elif src.version == 4:
            self._transmit_ip(IPv4Packet(src=dst, dst=src, protocol=IPv4Packet.PROTOCOL_UDP,
                                         ttl=64, payload=reply), back, self._sim.clock + 1)
        else:
            dns_client.send_ipv6(self, src, reply, back, src=dst)

    def _complete_dns(self, msg: DNSMessage) -> None:
        lookup = self._dns_lookups.pop(msg.ident, None)
        if lookup is None:
            return
        lookup.state, lookup.answer, lookup.rcode = "answered", msg.answer, msg.rcode
        lookup.reply = msg

    # ------------------------------------------------------------------
    # Sending UDP (DNS) to an IP address
    # ------------------------------------------------------------------

    def send_ip(self, dst: IPv4Address, payload) -> bool:
        """
        Send a UDP payload (DNS) to *dst*: on-link, or through the default
        gateway, resolving the next hop with ARP first if needed.  False
        when there is no address or no way to reach *dst*.
        """
        own = self._own_ip()
        if own is None:
            return False
        pkt = IPv4Packet(src=own, dst=dst, protocol=IPv4Packet.PROTOCOL_UDP,
                         ttl=64, payload=payload)
        return self._send_packet(pkt) is None

    def _send_packet(self, pkt: IPv4Packet) -> Optional[str]:
        """
        Send an IPv4 packet on-link or through the default gateway, after
        ARP for the next hop if needed.  Returns why it cannot be sent, or
        None.
        """
        iface = self._primary_interface()
        own = self._own_ip()
        if own is None:
            return "no IP address configured"
        next_hop = pkt.dst
        if pkt.dst not in iface.ip_config.network:
            if not iface.default_gateway:
                return "no default gateway configured"
            next_hop = IPv4Address(iface.default_gateway)
        mac = self._arp_cache.get(next_hop)
        if mac is not None:
            self._transmit_ip(pkt, mac)
        else:
            self._pending_ip.setdefault(next_hop, []).append(pkt)
            # One ARP request per tick for a next hop (probes sent together
            # share it); a later send asks again if nobody answered.
            if self._arp_asked.get(next_hop) != self._sim.clock:
                self._arp_asked[next_hop] = self._sim.clock
                self._schedule_arp_request(next_hop, own)
        return None

    def trace_send(self, dst: IPv4Address, ttl: int, n: int):
        """
        Send tracert probe *n* (an ICMP echo request) with *ttl*; returns its
        key, or why it cannot be sent.
        """
        own = self._own_ip()
        if own is None:
            return "Unable to contact IP driver. General failure."
        probe = traceroute.echo_probe(own, dst, ttl, n)
        key = traceroute.probe_key(probe)
        self.trace.sent(key, self._sim.clock + 1)
        error = self._send_packet(probe)
        if error == "no default gateway configured":
            return "Transmit error: code 1231."
        return error if error else key

    def _transmit_ip(self, pkt: IPv4Packet, dst_mac: MACAddress,
                     time: Optional[int] = None) -> None:
        frame = EthernetFrame(src_mac=self._own_mac(), dst_mac=dst_mac,
                              ethertype=EthernetFrame.ETHERTYPE_IPV4,
                              payload=pkt, frame_id=str(uuid.uuid4()))
        self._sim.schedule(FrameTransmit(
            time=time if time is not None else self._sim.clock + 1,
            seq=self._sim.next_seq(), device_id=self.device_id,
            interface_name=self._own_iface_name(), frame=self._egress(frame),
        ))

    # ------------------------------------------------------------------
    # Server appliance: the DHCP service
    # ------------------------------------------------------------------

    def _serve_dhcp(self, event: FrameArrival, pkt: IPv4Packet, msg: DHCPMessage) -> None:
        """
        Answer a DHCP client: one on this subnet (broadcast), or one whose
        router relayed the request here (``ip helper-address``: unicast,
        giaddr names the client's subnet).
        """
        svc = self.services
        own = self._own_ip()
        if svc is None or not svc.dhcp.enabled or own is None:
            return
        if pkt.dst not in (LIMITED_BROADCAST, own):
            return
        relayed = msg.giaddr != _ZERO_IP
        segment = msg.giaddr if relayed else own
        if msg.msg_type == DHCPMessage.RELEASE and msg.ciaddr != _ZERO_IP:
            segment = msg.ciaddr
        reply = svc.dhcp.handle(msg, segment, own, {own},
                                addresses_in_use(self._sim, msg.client_mac),
                                self._sim.lab_time)
        if reply is None:
            return
        if relayed:
            # Back to the relay agent, through the router that brought it.
            out = IPv4Packet(src=own, dst=msg.giaddr, protocol=IPv4Packet.PROTOCOL_UDP,
                             ttl=64, payload=reply)
            self._transmit_ip(out, event.frame.src_mac, event.time + 1)
        else:
            out = IPv4Packet(src=own, dst=LIMITED_BROADCAST, protocol=IPv4Packet.PROTOCOL_UDP,
                             ttl=64, payload=reply)
            self._transmit_ip(out, BROADCAST_MAC, event.time + 1)

    def _handle_dhcp(self, msg: DHCPMessage) -> None:
        exchange = self._dhcp
        if (exchange is None or msg.from_client or msg.xid != exchange.xid
                or msg.client_mac != self._own_mac()):
            return
        if msg.msg_type == DHCPMessage.OFFER and exchange.state == "selecting":
            # Take the first offer and ask for it.
            exchange.state = "requesting"
            exchange.offer = msg
            self._send_dhcp(DHCPMessage(
                msg_type=DHCPMessage.REQUEST, xid=exchange.xid,
                client_mac=self._own_mac(), server_id=msg.server_id,
                requested_ip=msg.yiaddr,
            ))
        elif msg.msg_type == DHCPMessage.ACK and exchange.state == "requesting":
            self._apply_lease(msg)
            exchange.state = "bound"
        elif msg.msg_type == DHCPMessage.NAK and exchange.state == "requesting":
            exchange.state = "refused"

    def _apply_lease(self, ack: DHCPMessage) -> None:
        from ipaddress import IPv4Network
        iface = self._primary_interface()
        mask = ack.subnet_mask or IPv4Address("255.255.255.0")
        prefix = IPv4Network(f"0.0.0.0/{mask}").prefixlen
        if iface.ip_config is None or iface.ip_config.address != ack.yiaddr:
            self._arp_cache.clear()
        iface.set_ip(f"{ack.yiaddr}/{prefix}")
        iface.default_gateway = str(ack.routers[0]) if ack.routers else None
        self.dhcp_lease = DHCPLease(
            server=ack.server_id or IPv4Address("0.0.0.0"),
            dns_servers=ack.dns_servers, domain_name=ack.domain_name,
            obtained=self._sim.lab_time, lease_time=ack.lease_time,
            tftp_servers=ack.tftp_servers,
        )

    def _send_dhcp(self, msg: DHCPMessage, dst: IPv4Address = LIMITED_BROADCAST) -> None:
        """Send a DHCP message from the client port (UDP 68)."""
        own = self._own_ip() if msg.msg_type == DHCPMessage.RELEASE else None
        dst_mac = BROADCAST_MAC
        if dst != LIMITED_BROADCAST:
            # Unicast to the server: its MAC, or the gateway's when the
            # server is on another subnet (broadcast if neither is known).
            iface = self._primary_interface()
            hop = dst
            if (iface.ip_config is not None and dst not in iface.ip_config.network
                    and iface.default_gateway):
                hop = IPv4Address(iface.default_gateway)
            dst_mac = self._arp_cache.get(hop, BROADCAST_MAC)
        pkt = IPv4Packet(src=own or IPv4Address("0.0.0.0"), dst=dst,
                         protocol=IPv4Packet.PROTOCOL_UDP, ttl=64, payload=msg)
        frame = EthernetFrame(src_mac=self._own_mac(), dst_mac=dst_mac,
                              ethertype=EthernetFrame.ETHERTYPE_IPV4,
                              payload=pkt, frame_id=str(uuid.uuid4()))
        self._sim.schedule(FrameTransmit(
            time=self._sim.clock + 1, seq=self._sim.next_seq(),
            device_id=self.device_id, interface_name=self._own_iface_name(),
            frame=self._egress(frame),
        ))

    # ------------------------------------------------------------------
    # ARP scheduling helpers
    # ------------------------------------------------------------------

    def _schedule_arp_request(self, target_ip: IPv4Address, own_ip: IPv4Address) -> None:
        """Broadcast an ARP request for *target_ip*."""
        own_mac = self._own_mac()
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
        arp_event = ARPRequestSent(
            time=t, seq=seq_req,
            device_id=self.device_id,
            message=arp_msg,
        )
        self._sim.schedule(arp_event)

        seq_tx = self._sim.next_seq()
        tx_event = FrameTransmit(
            time=t, seq=seq_tx,
            device_id=self.device_id,
            interface_name=self._own_iface_name(),
            frame=self._egress(frame),
        )
        self._sim.schedule(tx_event)

    def _schedule_arp_reply(self, event: FrameArrival, request: ARPMessage) -> None:
        """Send a unicast ARP reply to the requester."""
        own_mac = self._own_mac()
        own_ip = self._own_ip()
        assert own_ip is not None
        t = event.time + 1

        arp_reply = ARPMessage(
            operation=ARPMessage.ARP_REPLY,
            sender_mac=own_mac,
            sender_ip=own_ip,
            target_mac=request.sender_mac,
            target_ip=request.sender_ip,
        )
        frame = EthernetFrame(
            src_mac=own_mac,
            dst_mac=request.sender_mac,
            ethertype=EthernetFrame.ETHERTYPE_ARP,
            payload=arp_reply,
            frame_id=str(uuid.uuid4()),
        )

        seq_reply = self._sim.next_seq()
        reply_event = ARPReplySent(
            time=t, seq=seq_reply,
            device_id=self.device_id,
            message=arp_reply,
        )
        self._sim.schedule(reply_event)

        seq_tx = self._sim.next_seq()
        tx_event = FrameTransmit(
            time=t, seq=seq_tx,
            device_id=self.device_id,
            interface_name=self._own_iface_name(),
            frame=self._egress(frame),
        )
        self._sim.schedule(tx_event)

    # ------------------------------------------------------------------
    # ARP cache helpers
    # ------------------------------------------------------------------

    def _learn_arp(self, time: int, ip: IPv4Address, mac: MACAddress) -> None:
        """Update ARP cache and record an ARPCacheUpdated event."""
        self._arp_cache[ip] = mac
        seq = self._sim.next_seq()
        evt = ARPCacheUpdated(
            time=time, seq=seq,
            device_id=self.device_id,
            ip_address=str(ip),
            mac_address=mac.value,
        )
        self._sim.schedule(evt)

    def _unblock_pending_pings(
        self,
        time: int,
        sender_ip: IPv4Address,
        sender_mac: MACAddress,
    ) -> None:
        """ARP reply received — schedule waiting ICMP echo requests.

        *sender_ip* is the resolved next hop; each pending echo carries its
        own final destination, which differs from the next hop when the
        destination is reached through the default gateway.
        """
        pending = self._pending_arp.pop(sender_ip, [])
        for seq, result, dst_ip in pending:
            self._schedule_echo_request(dst_ip, sender_mac, seq, result)

    # ------------------------------------------------------------------
    # ICMP scheduling helpers
    # ------------------------------------------------------------------

    def _schedule_echo_request(
        self,
        dst_ip: IPv4Address,
        dst_mac: MACAddress,
        sequence: int,
        result: PingResult,
    ) -> None:
        """
        Schedule one ICMP echo request and register it as pending.

        Each request is offset by its sequence number so requests are
        spaced one tick apart and the trace interleaves correctly:
          seq 0 → clock + 2
          seq 1 → clock + 3
          seq 2 → clock + 4
          ...
        This mirrors a real host where each echo request is sent after
        the previous one, not all simultaneously.
        """
        own_ip = self._own_ip()
        own_mac = self._own_mac()
        assert own_ip is not None

        # Space each request enough that the previous one has completed
        # its full round trip before the next is sent.
        # Round-trip path: host→switch (1 tick) + switch→host-b (1 tick)
        # + processing (1 tick) + reply path (2 ticks) = ~5 ticks per ping.
        # Using 6 ticks between requests gives headroom and clean separation.
        RTT_SPACING = 6
        t = self._sim.clock + 2 + sequence * RTT_SPACING

        icmp = ICMPMessage(
            type=ICMPMessage.ECHO_REQUEST,
            code=0,
            sequence=sequence,
            identifier=_ICMP_IDENTIFIER,
        )
        pkt = IPv4Packet(
            src=own_ip, dst=dst_ip,
            protocol=IPv4Packet.PROTOCOL_ICMP,
            ttl=64,
            payload=icmp,
        )
        frame = EthernetFrame(
            src_mac=own_mac,
            dst_mac=dst_mac,
            ethertype=EthernetFrame.ETHERTYPE_IPV4,
            payload=pkt,
            frame_id=str(uuid.uuid4()),
        )

        seq_icmp = self._sim.next_seq()
        icmp_event = ICMPEchoRequestSent(
            time=t, seq=seq_icmp,
            src_device_id=self.device_id,
            dst_device_id="unknown",
            message=icmp,
        )
        self._sim.schedule(icmp_event)

        seq_tx = self._sim.next_seq()
        tx_event = FrameTransmit(
            time=t, seq=seq_tx,
            device_id=self.device_id,
            interface_name=self._own_iface_name(),
            frame=self._egress(frame),
        )
        self._sim.schedule(tx_event)

        # Register as pending — keyed by (sequence, identifier).
        self._pending_echo[(sequence, _ICMP_IDENTIFIER)] = (t, result)

    def _schedule_icmp_reply(
        self,
        event: FrameArrival,
        pkt: IPv4Packet,
        icmp: ICMPMessage,
    ) -> None:
        """
        Schedule an ICMP echo reply in response to a received request.

        The reply is sent at event.time + 1, which is naturally spaced
        because the requests themselves arrive at different ticks (seq 0
        arrives at tick T, seq 1 at T+1, etc.) thanks to the spacing fix
        in _schedule_echo_request.
        """
        own_ip = self._own_ip()
        own_mac = self._own_mac()
        assert own_ip is not None

        t = event.time + 1

        reply_icmp = ICMPMessage(
            type=ICMPMessage.ECHO_REPLY,
            code=0,
            sequence=icmp.sequence,
            identifier=icmp.identifier,
        )
        reply_pkt = IPv4Packet(
            src=own_ip, dst=pkt.src,
            protocol=IPv4Packet.PROTOCOL_ICMP,
            ttl=64,
            payload=reply_icmp,
        )
        dst_mac = event.frame.src_mac
        reply_frame = EthernetFrame(
            src_mac=own_mac,
            dst_mac=dst_mac,
            ethertype=EthernetFrame.ETHERTYPE_IPV4,
            payload=reply_pkt,
            frame_id=str(uuid.uuid4()),
        )

        seq_icmp = self._sim.next_seq()
        icmp_event = ICMPEchoReplySent(
            time=t, seq=seq_icmp,
            src_device_id=self.device_id,
            dst_device_id="unknown",
            message=reply_icmp,
        )
        self._sim.schedule(icmp_event)

        seq_tx = self._sim.next_seq()
        tx_event = FrameTransmit(
            time=t, seq=seq_tx,
            device_id=self.device_id,
            interface_name=self._own_iface_name(),
            frame=self._egress(reply_frame),
        )
        self._sim.schedule(tx_event)

    def _complete_echo(self, arrive_time: int, icmp: ICMPMessage) -> None:
        """Record the ICMP echo reply in the pending PingResult."""
        key = (icmp.sequence, icmp.identifier)
        entry = self._pending_echo.pop(key, None)
        if entry is None:
            return  # unsolicited reply — ignore
        send_tick, result = entry
        rtt = arrive_time - send_tick
        result.received += 1
        result.results.append(EchoResult(
            sequence=icmp.sequence,
            success=True,
            rtt_ticks=rtt,
            drop_reason=None,
        ))

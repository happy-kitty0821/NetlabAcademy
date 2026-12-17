"""
simulator_core.devices.cloud
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
The Internet: a cloud a lab connects routers (or PCs) to, standing in for
an ISP and the hosts beyond it.  Nothing leaves the simulator.

Each port is a customer link of its own subnet, with the ISP's address on
it (eth0 203.0.113.1/24, eth1 198.51.100.1/24, eth2 192.0.2.1/24 unless the
lab gives others).  A customer router uses the ISP address as its default
route and an address of the subnet on its outside port, or takes both from
the ISP's DHCP server (``ip address dhcp``).  A port can be a /31 link.

What the cloud does with a packet that reaches one of its ports:

* For the ISP address itself: ping replies, traceroute ends there.
* For a subnet of another port: routed to it (one ISP router hop), so two
  sites on the cloud can reach each other's public addresses.
* For an Internet host (``INTERNET_HOSTS`` unless the lab gives others:
  public DNS resolvers, www.example.com, www.cisco.com...): the host
  answers pings and traceroute probes; the hosts marked as DNS servers
  answer queries for every host's name ("www.example.com" also answers as
  "example.com").  The path to them is the ISP's address, then an ISP
  core router (``CORE``), then the host, each costing a hop of TTL, so
  traceroute shows three hops.
* From a private source address (RFC 1918, shared 100.64/10, link-local):
  dropped, because the replies could never be routed back to it on the
  Internet - the lab needs NAT.  The packet trace says so.
* For a private or unused address: dropped (nothing answers).

Answers from beyond the ISP take ``LATENCY`` extra ticks, so Internet
round trips look longer than LAN ones.  The cloud runs no CDP (an ISP
doesn't with its customers) and has no console: ``configure`` takes the
ISP addresses and the hosts from its panel in the web app, and ``config``
is what the lab keeps (startup.py).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from typing import TYPE_CHECKING, Any, Optional

from simulator_core.addresses import BROADCAST_MAC, ZERO_MAC, IPv4Interface, MACAddress
from simulator_core.devices.host import Host
from simulator_core.events import FrameArrival, FrameDropped, FrameTransmit
from simulator_core.frames import (
    LIMITED_BROADCAST, ARPMessage, DNSMessage, DNSRecord, EthernetFrame, ICMPMessage, IPv4Packet,
)
from simulator_core.exceptions import ConfigurationError
from simulator_core.l3 import traceroute
from simulator_core.l3.dhcp import DHCPServer, addresses_in_use
from simulator_core.l3.server import _NAME_RE
from simulator_core.types import InterfaceState

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation
    from simulator_core.topology import Device

#: The ISP addresses each port has unless the lab sets one.
DEFAULT_PORTS = {
    "eth0": "203.0.113.1/24",
    "eth1": "198.51.100.1/24",
    "eth2": "192.0.2.1/24",
}

#: The ISP's core router: the second hop of a traceroute into the Internet.
CORE = IPv4Address("100.64.0.1")

#: Extra ticks an answer from beyond the ISP takes.
LATENCY = 10

#: Most hosts a lab can put on the Internet.
MAX_HOSTS = 100

#: Hosts on the Internet unless the lab gives others: address -> name.
INTERNET_HOSTS: dict[IPv4Address, str] = {
    IPv4Address("8.8.8.8"): "dns.google",
    IPv4Address("8.8.4.4"): "dns.google",
    IPv4Address("1.1.1.1"): "one.one.one.one",
    IPv4Address("1.0.0.1"): "one.one.one.one",
    IPv4Address("9.9.9.9"): "dns9.quad9.net",
    IPv4Address("93.184.215.14"): "www.example.com",
    IPv4Address("72.163.4.185"): "www.cisco.com",
    IPv4Address("142.250.80.46"): "www.google.com",
    IPv4Address("140.82.112.3"): "github.com",
    IPv4Address("185.199.108.153"): "www.netlab.academy",
}

#: Which of INTERNET_HOSTS are DNS servers.
RESOLVERS = {IPv4Address(a) for a in ("8.8.8.8", "8.8.4.4", "1.1.1.1", "1.0.0.1", "9.9.9.9")}

#: Source addresses the Internet can't route replies back to.
_NOT_ROUTED = tuple(IPv4Network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
    "169.254.0.0/16", "127.0.0.0/8", "0.0.0.0/8"))

DROP_PRIVATE_SOURCE = ("Internet: {src} is a private address - replies can't be routed back to it "
                       "on the Internet (translate it with NAT)")
DROP_NO_HOST = "Internet: nothing answers at {dst}"
DROP_TTL = "Internet: TTL expired"


def is_private(addr: IPv4Address) -> bool:
    return any(addr in n for n in _NOT_ROUTED)


@dataclass(frozen=True)
class InternetHost:
    """A host beyond the ISP: its name ("" for none), and if it answers DNS."""
    name: str
    dns: bool = False


def default_hosts() -> dict[IPv4Address, InternetHost]:
    return {a: InternetHost(n, a in RESOLVERS) for a, n in INTERNET_HOSTS.items()}


def _not_public(net: IPv4Network) -> Optional[str]:
    """Why *net* can't be on the Internet, or None."""
    if any(net.overlaps(n) for n in _NOT_ROUTED):
        return "is a private or reserved address: use a public one"
    if int(net.broadcast_address) >= int(IPv4Address("224.0.0.0")):
        return "is a multicast or reserved address: use a public one"
    return None


def _items(value: Any, field: str) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(i, dict) for i in value):
        raise ValueError(f"{field}: expected a list of objects.")
    return value


def _parse_port(name: str, text: str) -> Optional[IPv4Interface]:
    if not text:
        return None
    try:
        cfg = IPv4Interface.parse(text)
    except (ConfigurationError, ValueError):
        raise ValueError(f"{name}: {text!r} is not a host address with a prefix length "
                         "(e.g. 203.0.113.1/24).") from None
    if not 8 <= cfg.prefix_length <= 31:
        raise ValueError(f"{name}: use a prefix length from /8 to /31, so a router fits "
                         "on the link.")
    why = _not_public(cfg.network)
    if why:
        raise ValueError(f"{name}: {text} {why}.")
    return cfg


def _parse_hosts(items: list[dict]) -> dict[IPv4Address, InternetHost]:
    if len(items) > MAX_HOSTS:
        raise ValueError(f"At most {MAX_HOSTS} Internet hosts.")
    hosts: dict[IPv4Address, InternetHost] = {}
    for item in items:
        text = str(item.get("address") or "").strip()
        name = str(item.get("name") or "").strip().rstrip(".").lower()
        try:
            addr = IPv4Address(text)
        except ValueError:
            raise ValueError(f"Host {name or '(no name)'}: {text or '(empty)'} is not an "
                             "IPv4 address.") from None
        why = _not_public(IPv4Network(addr))
        if why:
            raise ValueError(f"Host {addr} {why}.")
        if addr in hosts:
            raise ValueError(f"Host {addr}: the address is used twice.")
        if name and not _NAME_RE.match(name):
            raise ValueError(f"Host {addr}: {name!r} is not a valid host name (letters, digits "
                             "and '-', separated by dots).")
        hosts[addr] = InternetHost(name, item.get("dns") is True)
    return hosts


class InternetCloud(Host):
    """Protocol logic for the Internet cloud (see the module docstring)."""

    def __init__(self, device: "Device", simulation: "Simulation") -> None:
        super().__init__(device, simulation)
        self.dhcp_enabled = False
        # Packets for another port waiting for ARP: address -> [(packet, port)]
        self._waiting: dict = {}
        self.hosts = default_hosts()
        for name, iface in device.interfaces.items():
            if iface.ip_config is None and name in DEFAULT_PORTS:
                iface.set_ip(DEFAULT_PORTS[name])
            iface.default_gateway = None
        # The ISP's DHCP server, for customers with "ip address dhcp".
        self.isp_dhcp = DHCPServer()
        self._serve_ports({n: i.ip_config for n, i in device.interfaces.items()})

    # -- configuration -------------------------------------------------------

    def config(self) -> dict[str, Any]:
        """The ISP address of every port ("" for none) and the Internet's hosts."""
        return {
            "ports": [{"port": n, "address": str(i.ip_config) if i.ip_config else ""}
                      for n, i in sorted(self._device.interfaces.items())],
            "hosts": [{"address": str(a), "name": h.name, "dns": h.dns}
                      for a, h in self.hosts.items()],
        }

    def configure(self, data: dict[str, Any], bounce: bool = False) -> None:
        """
        Replace the configuration with *data* (see ``config``; a missing
        list, or a port not listed, stays as it is).  Raises ValueError,
        naming the field, when a value is invalid; nothing changes then.

        With *bounce* (a running lab), the ports whose address changed go
        down and up, as when an ISP re-provisions a link: the customer's
        router forgets the old ISP address instead of reaching it from its
        ARP cache.
        """
        interfaces = self._device.interfaces
        ports = {n: i.ip_config for n, i in sorted(interfaces.items())}
        if data.get("ports") is not None:
            for item in _items(data["ports"], "ports"):
                name = str(item.get("port") or "")
                if name not in ports:
                    raise ValueError(f"The Internet cloud has no port {name or '(empty)'}.")
                ports[name] = _parse_port(name, str(item.get("address") or "").strip())
        hosts = self.hosts
        if data.get("hosts") is not None:
            hosts = _parse_hosts(_items(data["hosts"], "hosts"))

        used = [(n, c) for n, c in ports.items() if c is not None]
        for i, (name, cfg) in enumerate(used):
            for other, cfg2 in used[i + 1:]:
                if cfg.network.overlaps(cfg2.network):
                    raise ValueError(f"{name} ({cfg}) and {other} ({cfg2}) overlap: each port "
                                     "needs a subnet of its own.")
            for addr in hosts:
                if addr in cfg.network:
                    raise ValueError(f"Host {addr} is inside the subnet of {name} "
                                     f"({cfg.network}): Internet hosts are beyond the ISP.")

        self.hosts = hosts
        self._serve_ports(ports)
        changed = [n for n, c in ports.items() if c != interfaces[n].ip_config]
        if not changed:
            return
        for name in changed:
            interfaces[name].ip_config = ports[name]
        self._arp_cache.clear()
        self._waiting.clear()
        if bounce:
            for state in (InterfaceState.DOWN, InterfaceState.UP):
                for name in changed:
                    interfaces[name].admin_state = state
                self._sim.refresh_interface_states()

    def _serve_ports(self, ports: dict[str, Optional[IPv4Interface]]) -> None:
        """
        One DHCP pool per addressed port: its subnet, the ISP address as
        default router and the Internet's first two DNS servers.
        """
        dhcp = self.isp_dhcp
        dhcp.excluded = []
        for name, cfg in ports.items():
            old = dhcp.pools.get(name)
            if old is not None and (cfg is None or old.network != cfg.network):
                dhcp.remove_pool(name)
            if cfg is None:
                continue
            pool = dhcp.pool(name)
            pool.network, pool.default_routers = cfg.network, [cfg.address]
            pool.dns_servers = [a for a, h in self.hosts.items() if h.dns][:2]
            dhcp.exclude(cfg.address, cfg.address)

    def resolve(self, name: str) -> Optional[IPv4Address]:
        """The address of the first host called *name* (or www.*name*)."""
        name = name.lower().rstrip(".")
        for wanted in (name, f"www.{name}"):
            for addr, host in self.hosts.items():
                if host.name and host.name == wanted:
                    return addr
        return None

    # -- addresses -----------------------------------------------------------

    def ports(self) -> list[tuple[str, object]]:
        """(port, address/prefix) for every addressed port, in name order."""
        return [(n, i.ip_config) for n, i in sorted(self._device.interfaces.items())
                if i.ip_config is not None]

    def _port_for(self, addr: IPv4Address) -> Optional[str]:
        for name, cfg in self.ports():
            if addr in cfg.network:
                return name
        return None

    def _port_ip(self, name: str) -> Optional[IPv4Address]:
        iface = self._device.interfaces.get(name)
        return iface.ip_config.address if iface is not None and iface.ip_config else None

    # -- frames --------------------------------------------------------------

    def handle_frame_arrival(self, event: FrameArrival) -> None:
        frame = event.frame
        if frame.span_copy or frame.vlan_tag is not None:
            return
        if frame.cdp_payload is not None:
            self.cdp_manager.update_neighbor(local_interface=event.interface_name,
                                             entry=frame.cdp_payload, current_tick=event.time)
            return
        iface = self._device.interfaces.get(event.interface_name)
        if iface is None or iface.ip_config is None:
            return
        if frame.ethertype == EthernetFrame.ETHERTYPE_ARP:
            self._arp(event, iface, frame.payload)
        elif frame.ethertype == EthernetFrame.ETHERTYPE_IPV4:
            if frame.payload.dhcp is not None:
                self._isp_dhcp(event, iface, frame.payload)
                return
            if frame.dst_mac != iface.mac:
                return
            self._ipv4(event, iface, frame.payload)

    def _arp(self, event: FrameArrival, iface, arp: ARPMessage) -> None:
        if not arp.sender_ip.is_unspecified:        # an ARP probe has no address yet
            self._arp_cache[arp.sender_ip] = arp.sender_mac
        if arp.operation == ARPMessage.ARP_REQUEST and arp.target_ip == iface.ip_config.address:
            reply = ARPMessage(operation=ARPMessage.ARP_REPLY, sender_mac=iface.mac,
                               sender_ip=arp.target_ip, target_mac=arp.sender_mac,
                               target_ip=arp.sender_ip)
            self._send_frame(iface, arp.sender_mac, reply, EthernetFrame.ETHERTYPE_ARP,
                             event.time + 1)
        elif arp.operation == ARPMessage.ARP_REPLY:
            for pkt, port in self._waiting.pop(arp.sender_ip, []):
                self._send_frame(self._device.interfaces[port], arp.sender_mac, pkt,
                                 EthernetFrame.ETHERTYPE_IPV4, self._sim.clock + 1)

    def _isp_dhcp(self, event: FrameArrival, iface, pkt: IPv4Packet) -> None:
        """Answer a customer's DHCP client on this port."""
        msg, own = pkt.dhcp, iface.ip_config.address
        if not msg.from_client or int(msg.giaddr) or pkt.dst not in (LIMITED_BROADCAST, own):
            return
        # No console to clear conflicts with: look for free addresses afresh.
        self.isp_dhcp.clear_conflicts()
        reply = self.isp_dhcp.handle(msg, own, own, {own},
                                     addresses_in_use(self._sim, msg.client_mac), self._sim.lab_time)
        if reply is not None:
            self._send_frame(iface, BROADCAST_MAC,
                             IPv4Packet(src=own, dst=LIMITED_BROADCAST,
                                        protocol=IPv4Packet.PROTOCOL_UDP, ttl=64, payload=reply),
                             EthernetFrame.ETHERTYPE_IPV4, event.time + 1)

    def _ipv4(self, event: FrameArrival, iface, pkt: IPv4Packet) -> None:
        if pkt.ospf is not None:
            return
        own = iface.ip_config.address
        back = (iface, event.frame.src_mac)

        def drop(reason: str) -> None:
            self._sim._record(FrameDropped(time=event.time, seq=self._sim.next_seq(),
                                           device_id=self.device_id,
                                           interface_name=event.interface_name,
                                           frame=event.frame, reason=reason))

        # Addressed to the ISP router on this port.
        if pkt.dst == own:
            self._answer_as(pkt, own, back, delay=1)
            return

        # Another customer link on the cloud: one ISP router hop.
        port = self._port_for(pkt.dst)
        if port is not None and port != iface.name:
            if pkt.ttl <= 1:
                self._error(pkt, ICMPMessage.TIME_EXCEEDED, 0, own, back, 1)
                drop(DROP_TTL)
                return
            fwd = IPv4Packet(src=pkt.src, dst=pkt.dst, protocol=pkt.protocol,
                             ttl=pkt.ttl - 1, payload=pkt.payload)
            self._route_out(port, fwd)
            return
        if port == iface.name:
            return  # on the customer's own link: not ours to answer

        # The Internet beyond: ISP edge (this port), ISP core, then the host.
        if is_private(pkt.src):
            drop(DROP_PRIVATE_SOURCE.format(src=pkt.src))
            return
        if pkt.ttl <= 1:
            self._error(pkt, ICMPMessage.TIME_EXCEEDED, 0, own, back, 1)
            drop(DROP_TTL)
            return
        if pkt.ttl == 2:
            self._error(pkt, ICMPMessage.TIME_EXCEEDED, 0, CORE, back, 1 + LATENCY // 2)
            drop(DROP_TTL)
            return
        if pkt.dst not in self.hosts:
            drop(DROP_NO_HOST.format(dst=pkt.dst))
            return
        self._answer_as(pkt, pkt.dst, back, delay=LATENCY)

    # -- answers ---------------------------------------------------------------

    def _answer_as(self, pkt: IPv4Packet, me: IPv4Address, back, delay: int) -> None:
        """Reply to *pkt* as the host *me* would."""
        icmp = pkt.icmp
        if icmp is not None and icmp.type == ICMPMessage.ECHO_REQUEST:
            reply = IPv4Packet(src=me, dst=pkt.src, protocol=IPv4Packet.PROTOCOL_ICMP, ttl=64,
                               payload=ICMPMessage(type=ICMPMessage.ECHO_REPLY, code=0,
                                                   sequence=icmp.sequence,
                                                   identifier=icmp.identifier))
            self._reply(reply, back, delay)
        elif pkt.udp_probe is not None:
            self._error(pkt, ICMPMessage.DEST_UNREACHABLE, ICMPMessage.PORT_UNREACHABLE,
                        me, back, delay)
        elif (pkt.dns is not None and not pkt.dns.is_response
              and me in self.hosts and self.hosts[me].dns):
            msg = self._dns_answer(pkt.dns)
            self._reply(IPv4Packet(src=me, dst=pkt.src, protocol=IPv4Packet.PROTOCOL_UDP,
                                   ttl=64, payload=msg), back, delay)

    def _dns_answer(self, query: DNSMessage) -> DNSMessage:
        """The internet's hosts have IPv4 addresses (A) and reverse names (PTR)."""
        answer = self.resolve(query.name)
        records: list[DNSRecord] = []
        found = answer is not None
        if answer is not None and query.qtype in ("A", "ANY"):
            records.append(DNSRecord(name=query.name, type="A", value=str(answer)))
        if query.name.endswith(".in-addr.arpa"):
            address = next((a for a in self.hosts if a.reverse_pointer == query.name), None)
            found = address is not None
            if found and query.qtype in ("PTR", "ANY"):
                records.append(DNSRecord(name=query.name, type="PTR", value=self.hosts[address].name))
        return DNSMessage(ident=query.ident, name=query.name, is_response=True,
                          answer=answer if records and records[0].type == "A" else None,
                          rcode="NOERROR" if found else "NXDOMAIN", qtype=query.qtype,
                          records=tuple(records), authoritative=False)

    def _error(self, pkt: IPv4Packet, icmp_type: int, code: int, src: IPv4Address,
               back, delay: int) -> None:
        if traceroute.may_send_error(pkt):
            self._reply(traceroute.icmp_error(pkt, icmp_type, code, src), back, delay)

    def _reply(self, pkt: IPv4Packet, back, delay: int) -> None:
        iface, mac = back
        self._send_frame(iface, mac, pkt, EthernetFrame.ETHERTYPE_IPV4, self._sim.clock + delay)

    def _route_out(self, port: str, pkt: IPv4Packet) -> None:
        iface = self._device.interfaces[port]
        mac = self._arp_cache.get(pkt.dst)
        if mac is not None:
            self._send_frame(iface, mac, pkt, EthernetFrame.ETHERTYPE_IPV4, self._sim.clock + 1)
            return
        self._waiting.setdefault(pkt.dst, []).append((pkt, port))
        request = ARPMessage(operation=ARPMessage.ARP_REQUEST, sender_mac=iface.mac,
                             sender_ip=iface.ip_config.address,
                             target_mac=ZERO_MAC, target_ip=pkt.dst)
        self._send_frame(iface, BROADCAST_MAC, request,
                         EthernetFrame.ETHERTYPE_ARP, self._sim.clock + 1)

    def _send_frame(self, iface, dst_mac: MACAddress, payload, ethertype: int, time: int) -> None:
        frame = EthernetFrame(src_mac=iface.mac, dst_mac=dst_mac, ethertype=ethertype,
                              payload=payload, frame_id=str(uuid.uuid4()))
        self._sim.schedule(FrameTransmit(time=max(time, self._sim.clock + 1),
                                         seq=self._sim.next_seq(), device_id=self.device_id,
                                         interface_name=iface.name, frame=frame))

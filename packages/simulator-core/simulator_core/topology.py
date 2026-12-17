"""
simulator_core.topology
~~~~~~~~~~~~~~~~~~~~~~~
Topology domain objects: Interface, Device, Link, Topology.

These objects represent *configuration* — the static or configurable
description of a network.  Runtime protocol state (ARP cache, MAC table,
etc.) lives in the device protocol objects in simulator_core.devices.

All mutation happens through explicit setters; no untyped dict is used as the
canonical representation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from simulator_core.addresses import IPv4Interface, MACAddress
from simulator_core.exceptions import ConfigurationError, TopologyError
from simulator_core.types import DeviceModel, InterfaceState
from simulator_core.device_config import DeviceConfig

# ---------------------------------------------------------------------------
# Topology size limits (configurable defaults)
# ---------------------------------------------------------------------------

MAX_NODES: int = 64
MAX_LINKS: int = 128


# ---------------------------------------------------------------------------
# Interface
# ---------------------------------------------------------------------------


@dataclass
class Interface:
    """
    One physical or logical port on a device.

    Attributes
    ----------
    name:
        Human-readable name unique within the owning device, e.g. ``"eth0"``.
    mac:
        The 48-bit unicast MAC address assigned to this interface.
    admin_state:
        Whether the interface has been administratively enabled or disabled.
    oper_state:
        Current operational state (derived from admin_state and link state).
        Kept in sync by the simulation engine.
    ip_config:
        Optional IPv4 address and prefix.  ``None`` means unconfigured.
    default_gateway:
        Optional IPv4 gateway address.  Used by Host for route lookups.
    rx_frames:
        Count of frames received (incremented by the simulation engine).
    tx_frames:
        Count of frames transmitted (incremented by the simulation engine).
    """

    name: str
    mac: MACAddress
    admin_state: InterfaceState = InterfaceState.UP
    oper_state: InterfaceState = InterfaceState.UP
    ip_config: Optional[IPv4Interface] = None
    default_gateway: Optional[str] = None  # dotted-decimal IPv4 string
    # "ip address dhcp" on a router: ip_config is the address leased so far
    # (l3/dhcp_client.py).
    ip_dhcp: bool = False
    # A PC's DNS server (static setting; DHCP can supply one too).
    dns_server: Optional[str] = None
    # LLDP per interface ("no lldp transmit" / "no lldp receive"); LLDP
    # itself is off until "lldp run".
    lldp_transmit: bool = True
    lldp_receive: bool = True

    # ── IPv6 (l3/ipv6.py) ────────────────────────────────────────────────────
    # "ipv6 address 2001:DB8::1/64 [eui-64]" lines, in order: (text, prefix
    # length, eui-64).  For eui-64 the text is the prefix.
    ipv6_addresses: list = field(default_factory=list)
    # "ipv6 address FE80::1 link-local"; otherwise FE80::<EUI-64 of the MAC>.
    ipv6_link_local: Optional[str] = None
    # "ipv6 enable": a link-local address with no global one.
    ipv6_enable: bool = False
    # "ipv6 address autoconfig" (router) / SLAAC on a PC: addresses built
    # from router advertisements.
    ipv6_autoconfig: bool = False
    # What SLAAC built: (address text, prefix length).
    ipv6_slaac: list = field(default_factory=list)
    # A PC's IPv6 default gateway (static, or the router an RA came from).
    ipv6_gateway: Optional[str] = None
    #: A PC's IPv6 DNS server (asked when there is no IPv4 one, or it is silent).
    ipv6_dns_server: Optional[str] = None
    # "ipv6 nd ra suppress [all]": "" (send RAs), "ra" (no periodic ones)
    # or "all" (none, not even in answer to a solicitation).
    ipv6_ra_suppress: str = ""

    # ── Port media type & speed ───────────────────────────────────────────────
    # "ethernet" (10 Mbps), "fastethernet" (100 Mbps), "gigabitethernet" (1 Gbps),
    # "tengigabitethernet" (10 Gbps), "loopback" (virtual, no speed)
    port_type: str = "gigabitethernet"

    # 802.1Q VLAN of a router subinterface (``encapsulation dot1Q <vlan>``);
    # None until configured.  ``dot1q_native`` marks the native VLAN, whose
    # frames travel untagged.
    dot1q_vlan: Optional[int] = None
    dot1q_native: bool = False
    # "ip helper-address <ip>": DHCP relay targets of a router interface.
    helper_addresses: list = field(default_factory=list)
    # "ip dhcp relay information trusted": accept DHCP option 82 with a
    # zero giaddr (as inserted by a DHCP snooping switch) on this interface.
    dhcp_relay_trusted: bool = False
    # The port's rated speed in Kbps (from the port type or the device
    # catalog): what it can run at, not what it negotiated.
    speed_kbps: Optional[int] = None
    # "mtu <bytes>" (the interface MTU) and "ip mtu <bytes>" (the largest IP
    # packet; None = the interface MTU).  OSPF compares them (l3/ospf.py).
    mtu: int = 1500
    ip_mtu: Optional[int] = None
    # "ipv6 mtu <bytes>": the largest IPv6 packet (None = the interface MTU).
    # OSPFv3 compares it (l3/ospfv3.py).
    ipv6_mtu: Optional[int] = None
    # "switchport voice vlan": a VLAN id (an IP phone tags its frames with
    # it on this access port), "dot1p" (priority-tagged, VLAN 0), "untagged",
    # or None.
    voice_vlan: Optional[object] = None
    # "speed <10|100|1000>" in Mb/s; None = "speed auto".
    speed_config: Optional[int] = None
    # Duplex mode: "auto" | "full" | "half"
    duplex: str = "auto"
    # What the link runs at (l2/autoneg.py), set while the port is up:
    # speed in Mb/s, "full" / "half", and whether each was negotiated.
    oper_speed: Optional[int] = field(default=None, repr=False)
    oper_duplex: Optional[str] = field(default=None, repr=False)
    speed_auto: bool = field(default=True, repr=False)
    duplex_auto: bool = field(default=True, repr=False)
    # Error counters a duplex mismatch drives up.
    late_collisions: int = field(default=0, repr=False)
    crc_errors: int = field(default=0, repr=False)

    # ── Switchport configuration ──────────────────────────────────────────────
    # Port mode: "access" | "trunk" | "dynamic_auto" | "dynamic_desirable" | "routed".
    # Catalyst ports start as "dynamic auto": access until a neighbour asks
    # to trunk (trunk or dynamic desirable).
    switchport_mode: str = "dynamic_auto"
    # Access VLAN (used when mode == "access")
    vlan: int = 1
    # Trunk configuration (used when mode == "trunk")
    trunk_native_vlan: int = 1
    trunk_allowed_vlans: Optional[list] = None   # None = all; list of ints
    trunk_encapsulation: str = "dot1q"           # "dot1q" | "isl" (ISL not simulated)
    # DTP: ``switchport nonegotiate`` stops the port sending DTP frames, so
    # a dynamic neighbour will not form a trunk with it.
    dtp_nonegotiate: bool = False
    # Outcome of DTP for a dynamic port (set by the simulation): True while
    # the port has negotiated a trunk, False while it runs as access.
    dtp_trunking: bool = field(default=False, repr=False)

    # Err-disable: the cause ("bpduguard", "psecure-violation", ...) while a
    # protection feature holds the port down, and the lab time (seconds) it
    # happened.  Cleared by "shutdown" or by errdisable recovery.
    err_disabled: Optional[str] = None
    err_disabled_at: float = field(default=0.0, repr=False)

    # Storm control (l2/storm_control.py): traffic type ("broadcast",
    # "multicast", "unicast") -> its StormLevel, and the actions
    # ("shutdown", "trap") taken when a storm is detected.
    storm_control: dict = field(default_factory=dict, repr=False)
    storm_action: set = field(default_factory=set, repr=False)

    # SPAN: the monitor session this port is the destination of (derived
    # from the switch's sessions, l2/span.py), or None.
    span_destination: Optional[int] = field(default=None, repr=False)

    # EtherChannel: "channel-group N mode <mode>" on a member port, and the
    # bundling state l2/etherchannel.py decided for it: "P" bundled,
    # "I" stand-alone, "s" suspended, "D" down.
    channel_group: Optional[int] = None
    channel_mode: Optional[str] = None
    ec_state: Optional[str] = field(default=None, repr=False)

    # ── STP per-interface settings ────────────────────────────────────────────
    stp_portfast: bool = False
    stp_bpduguard: bool = False
    stp_bpdufilter: bool = False
    stp_guard: str = "none"          # "none" | "root" | "loop"
    stp_port_priority: int = 128     # 0-240, increment of 16
    stp_path_cost: Optional[int] = None   # None = auto-calculated from speed

    # ── Counters ──────────────────────────────────────────────────────────────
    rx_frames: int = field(default=0, repr=False)
    tx_frames: int = field(default=0, repr=False)

    def __post_init__(self) -> None:
        # Auto-detect port type from name if not explicitly set
        if not hasattr(self, '_port_type_detected'):
            from simulator_core.port_types import detect_port_type, PortType
            self._port_type_detected = detect_port_type(self.name)
            # Set port_type string from detected type if it's still default
            if self.port_type == "gigabitethernet":
                self.port_type = self._port_type_detected.value
            # Auto-set speed from port type if not explicitly configured
            if self.speed_kbps is None:
                self.speed_kbps = self._port_type_detected.speed_kbps

    # ── Switchport operational mode ───────────────────────────────────────────

    @property
    def oper_switchport_mode(self) -> str:
        """
        The mode the port actually runs in: ``switchport_mode`` is the
        administrative mode, and a dynamic port runs as a trunk or as an
        access port depending on what DTP negotiated.
        """
        mode = self.switchport_mode
        if mode.startswith("dynamic_"):
            return "trunk" if self.dtp_trunking else "access"
        return mode

    @property
    def is_trunk(self) -> bool:
        """True while the port operates as an 802.1Q trunk."""
        return self.oper_switchport_mode == "trunk"

    @property
    def is_access(self) -> bool:
        """True while the port operates as an access port."""
        return self.oper_switchport_mode == "access"

    # ── Interface type classification ─────────────────────────────────────────

    @property
    def is_port_channel(self) -> bool:
        """True for an EtherChannel logical interface (``Po1``)."""
        return self.name.lower().startswith("po")

    @property
    def in_bundle(self) -> bool:
        """A channel member that is not working on its own (bundled,
        suspended or down): its traffic goes through the port-channel."""
        return self.channel_group is not None and self.ec_state != "I"

    @property
    def is_svi(self) -> bool:
        """True if this is a Switch Virtual Interface (Vlan<N>)."""
        return self.name.lower().startswith("vlan")

    @property
    def is_loopback(self) -> bool:
        """True if this is a loopback interface."""
        return self.name.lower().startswith("loopback")

    @property
    def is_subinterface(self) -> bool:
        """True for a router subinterface such as ``Gi0/0.10``."""
        return "." in self.name

    @property
    def parent_name(self) -> str:
        """Physical parent of a subinterface (``Gi0/0.10`` → ``Gi0/0``)."""
        return self.name.split(".", 1)[0]

    @property
    def is_physical_switchport(self) -> bool:
        """
        True if this interface is a physical Ethernet port that supports
        Layer 2 switchport commands (mode, trunk, access VLAN, etc.).

        SVIs, loopbacks and subinterfaces are Layer 3 logical interfaces and
        must NOT accept switchport commands.
        """
        return (not self.is_svi and not self.is_loopback and not self.is_subinterface
                and not self.is_routed_port)

    @property
    def is_routed_port(self) -> bool:
        """A multilayer switch port turned into a Layer 3 port (``no switchport``)."""
        return self.switchport_mode == "routed"

    def set_ip(self, cidr: str) -> None:
        """
        Assign an IPv4 address and prefix to this interface.

        Parameters
        ----------
        cidr:
            A CIDR string such as ``"192.168.1.1/24"``.

        Raises
        ------
        ConfigurationError
            If the CIDR string is malformed or the address is not a valid
            host address.
        """
        self.ip_config = IPv4Interface.parse(cidr)

    def set_gateway(self, gateway_ip: str) -> None:
        """
        Set the default gateway for this interface.

        Parameters
        ----------
        gateway_ip:
            A dotted-decimal IPv4 address string, e.g. ``"192.168.1.254"``.

        Raises
        ------
        ConfigurationError
            If the string is not a valid IPv4 address.
        """
        from ipaddress import IPv4Address  # stdlib — no host I/O

        try:
            IPv4Address(gateway_ip)
        except ValueError as exc:
            raise ConfigurationError(
                f"Invalid gateway address {gateway_ip!r}: {exc}"
            ) from exc
        self.default_gateway = gateway_ip


# ---------------------------------------------------------------------------
# Device
# ---------------------------------------------------------------------------


@dataclass
class Device:
    """
    A simulated network device.

    Attributes
    ----------
    id:
        Stable UUID string.  Must be unique within a Topology.
    model:
        Determines which protocol logic is instantiated for this device.
    hostname:
        Human-readable label.
    interfaces:
        Ordered mapping of interface name → Interface.
    config:
        Shared device configuration (users, lines, logging, enable secret).
    """

    id: str
    model: DeviceModel
    hostname: str
    interfaces: dict[str, Interface] = field(default_factory=dict)
    config: DeviceConfig = field(default_factory=DeviceConfig)
    # Capability flags — set by the device catalog at initialization time.
    # A pure L2 switch (e.g. Catalyst 2960 without IP services image)
    # does not support SVIs or L3 routing.  A router or multilayer switch
    # enables these explicitly.
    supports_svi: bool = False          # interface vlan N creates an SVI
    supports_l3_routing: bool = False   # ip route, routed physical ports
    # Factory spanning-tree mode for a switch ("pvst" on Catalyst 2960s);
    # None keeps the simulator default (rapid-pvst).
    stp_mode: Optional[str] = None
    # A host that is the Server appliance: it can run DHCP, DNS and syslog
    # services (l3/server.py).
    is_server: bool = False
    # A host that is an IP phone (devices/phone.py): an uplink port (SW) to
    # the switch and a PC port, with a small switch inside between them.
    is_phone: bool = False
    # A host that is a CUCM appliance (l3/cucm.py): a call server for IP
    # phones, configured from the web app's CUCM Administration panel.
    is_cucm: bool = False
    # A host that is the Internet cloud (devices/cloud.py): an ISP and the
    # hosts beyond it, never the real Internet.
    is_cloud: bool = False
    # A host that is an Ethernet hub (devices/hub.py): it repeats frames.
    is_hub: bool = False
    # A generic (vendor-neutral) switch or router's settings from its panel
    # in the web app (simulator_core.generic); None on other devices.
    generic_settings: Optional[dict] = None
    # Hardware platform from the device catalog ("C9500"); see platforms.py.
    platform: Optional[str] = None

    def add_interface(self, interface: Interface) -> None:
        """
        Add an interface to this device.

        Raises
        ------
        TopologyError
            If an interface with the same name already exists on this device.
        """
        if interface.name in self.interfaces:
            raise TopologyError(
                f"Device {self.hostname!r} has a duplicate interface name "
                f"{interface.name!r}: an interface with that name already exists."
            )
        self.interfaces[interface.name] = interface

    def get_interface(self, name: str) -> Interface:
        """
        Return the named interface.

        Raises
        ------
        TopologyError
            If no interface with that name exists.
        """
        try:
            return self.interfaces[name]
        except KeyError:
            raise TopologyError(
                f"Device {self.hostname!r} has no interface named {name!r}."
            )


# ---------------------------------------------------------------------------
# Link
# ---------------------------------------------------------------------------


@dataclass
class Link:
    """
    A point-to-point Ethernet link between two device interfaces.

    Attributes
    ----------
    id:
        Stable UUID string.  Must be unique within a Topology.
    endpoint_a, endpoint_b:
        Each endpoint is a ``(device_id, interface_name)`` tuple.
    admin_state:
        Whether the link is administratively up.  When DOWN, any frame
        traversal produces a FrameDropped event.
    """

    id: str
    endpoint_a: tuple[str, str]  # (device_id, interface_name)
    endpoint_b: tuple[str, str]
    admin_state: InterfaceState = InterfaceState.UP


# ---------------------------------------------------------------------------
# Topology
# ---------------------------------------------------------------------------


@dataclass
class Topology:
    """
    A complete network topology: a set of devices and links.

    The topology is the *configuration description* of the network.  It does
    not contain runtime protocol state.

    Attributes
    ----------
    devices:
        Mapping of device_id → Device.
    links:
        List of all links in the topology.
    max_nodes:
        Maximum number of devices allowed.
    max_links:
        Maximum number of links allowed.
    """

    devices: dict[str, Device] = field(default_factory=dict)
    links: list[Link] = field(default_factory=list)
    max_nodes: int = MAX_NODES
    max_links: int = MAX_LINKS

    # ------------------------------------------------------------------
    # Mutation helpers
    # ------------------------------------------------------------------

    def add_device(self, device: Device) -> None:
        """
        Add a device to the topology.

        Raises
        ------
        TopologyError
            If a device with the same ID already exists, or the node cap
            would be exceeded.
        """
        if device.id in self.devices:
            raise TopologyError(
                f"Topology already contains a device with id {device.id!r}."
            )
        if len(self.devices) >= self.max_nodes:
            raise TopologyError(
                f"Topology node limit ({self.max_nodes}) reached; cannot add "
                f"device {device.hostname!r}."
            )
        self.devices[device.id] = device

    def add_link(self, link: Link) -> None:
        """
        Add a link to the topology.

        Raises
        ------
        TopologyError
            If the link cap would be exceeded.  Full structural validation is
            deferred to :meth:`validate`.
        """
        if len(self.links) >= self.max_links:
            raise TopologyError(
                f"Topology link limit ({self.max_links}) reached; cannot add "
                f"link {link.id!r}."
            )
        self.links.append(link)

    def remove_link(self, link_id: str) -> None:
        """Remove a link by ID. No-op if not found."""
        self.links = [lnk for lnk in self.links if lnk.id != link_id]

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def validate(self) -> None:
        """
        Perform a full structural validation pass.

        Raises
        ------
        TopologyError
            On any violation:
            - Fewer than 1 device.
            - Node or link cap exceeded.
            - Duplicate device IDs (already prevented by add_device).
            - Duplicate interface names within a device.
            - A link whose endpoint references a missing device or interface.
            - A self-link (both endpoints on the same device).
            - An interface appearing in more than one link.
        """
        if not self.devices:
            raise TopologyError("Topology must contain at least one device.")

        if len(self.devices) > self.max_nodes:
            raise TopologyError(
                f"Topology has {len(self.devices)} nodes which exceeds the "
                f"maximum of {self.max_nodes}."
            )

        if len(self.links) > self.max_links:
            raise TopologyError(
                f"Topology has {len(self.links)} links which exceeds the "
                f"maximum of {self.max_links}."
            )

        # Check for duplicate interface names within each device.
        for device in self.devices.values():
            seen: set[str] = set()
            for iface_name in device.interfaces:
                if iface_name in seen:
                    raise TopologyError(
                        f"Device {device.hostname!r} has duplicate interface "
                        f"name {iface_name!r}."
                    )
                seen.add(iface_name)

        # Check link endpoints and build endpoint usage map.
        endpoint_usage: dict[tuple[str, str], str] = {}  # (dev_id, iface) → link_id

        for link in self.links:
            for endpoint in (link.endpoint_a, link.endpoint_b):
                dev_id, iface_name = endpoint

                # Device must exist.
                if dev_id not in self.devices:
                    raise TopologyError(
                        f"Link {link.id!r} references non-existent device "
                        f"{dev_id!r}."
                    )

                # Interface must exist on that device.
                device = self.devices[dev_id]
                if iface_name not in device.interfaces:
                    raise TopologyError(
                        f"Link {link.id!r} references non-existent interface "
                        f"{iface_name!r} on device {device.hostname!r}."
                    )

                # Interface must not already be in another link.
                if endpoint in endpoint_usage:
                    raise TopologyError(
                        f"Interface {iface_name!r} on device "
                        f"{device.hostname!r} appears in more than one link "
                        f"({endpoint_usage[endpoint]!r} and {link.id!r})."
                    )
                endpoint_usage[endpoint] = link.id

            # Self-link check.
            if link.endpoint_a[0] == link.endpoint_b[0]:
                dev_id = link.endpoint_a[0]
                hostname = self.devices[dev_id].hostname
                raise TopologyError(
                    f"Link {link.id!r} is a self-link: both endpoints are on "
                    f"device {hostname!r} ({dev_id!r})."
                )

    # ------------------------------------------------------------------
    # Query helpers
    # ------------------------------------------------------------------

    def neighbours(
        self,
        device_id: str,
        interface_name: str,
    ) -> Optional[tuple[str, str]]:
        """
        Return ``(peer_device_id, peer_interface_name)`` for the device/interface
        pair, or ``None`` if no link connects to that interface.
        """
        target = (device_id, interface_name)
        for link in self.links:
            if link.endpoint_a == target:
                return link.endpoint_b
            if link.endpoint_b == target:
                return link.endpoint_a
        return None

    def get_link(
        self,
        device_id: str,
        interface_name: str,
    ) -> Optional[Link]:
        """
        Return the Link object connected to ``(device_id, interface_name)``,
        or ``None`` if unconnected.
        """
        target = (device_id, interface_name)
        for link in self.links:
            if link.endpoint_a == target or link.endpoint_b == target:
                return link
        return None

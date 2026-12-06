"""
simulator_core.devices.phone
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
An IP phone: an end device with two Gigabit ports and a small switch
inside, so a PC can share the phone's cable to the switch.

    switch port ── SW [ phone ] PC ── PC

* **SW** (port 1) is the uplink to the switch, **PC** (port 2) is for a
  computer.  The PC's frames pass through the phone untagged, so the PC is
  in the switch port's access (data) VLAN.
* The switch tells the phone its voice VLAN in CDP (the Appliance VLAN TLV,
  from ``switchport voice vlan``).  The phone then tags its own frames with
  that VLAN, and takes its address by DHCP there.  With no voice VLAN (or
  CDP off) the phone works untagged in the data VLAN, like a PC; with
  ``switchport voice vlan dot1p`` it sends priority-tagged frames (VLAN 0)
  in the data VLAN.
* It always uses DHCP.  It asks when its uplink comes up and when the
  voice VLAN it is told changes; with no answer it asks again after 4, 8,
  16 and then every DHCP_RETRY_SECONDS of lab time (as a DHCP client backs
  off), so a pool configured later is found.
* BPDUs and CDP are link-local: the phone does not pass them between its
  ports.

The phone advertises itself in CDP (``show cdp neighbors``: capabilities
``H P M``, Device ID ``SEP`` + its MAC) and LLDP (capability T).  There is
no call server in a lab yet: the phone's status shows it unregistered.

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Optional

from simulator_core.events import FrameArrival, FrameTransmit
from simulator_core.frames import EthernetFrame
from simulator_core.l2.lldp import LLDPManager
from simulator_core.topology import Device
from simulator_core.types import InterfaceState

from .host import Host

if TYPE_CHECKING:
    from simulator_core.l2.cdp import CDPEntry
    from simulator_core.simulation import Simulation

#: The phone's ports, as the lab names them.
UPLINK = "SW"
PC_PORT = "PC"
#: How the phone names its ports in CDP and LLDP.
PORT_ID = {UPLINK: "Port 1", PC_PORT: "Port 2"}

MODEL = "Cisco IP Phone 8841"
CDP_PLATFORM = "Cisco IP Phone 8841"
SOFTWARE = "sip88xx.14-2-1-0001-1 (NetLab Academy simulator)"
#: First wait before asking DHCP again, doubled after each miss up to
#: DHCP_RETRY_SECONDS (seconds of lab time).
DHCP_FIRST_RETRY = 4
DHCP_RETRY_SECONDS = 32

# BPDUs and CDP are never passed between the phone's ports.
_LINK_LOCAL = (EthernetFrame.ETHERTYPE_BPDU, EthernetFrame.ETHERTYPE_CDP)


class Phone(Host):
    """Protocol logic for an IP phone (see the module docstring)."""

    def __init__(self, device: Device, simulation: "Simulation") -> None:
        super().__init__(device, simulation)
        self.dhcp_enabled = True
        # What the switch said in CDP: a VLAN id, "dot1p", or None.
        self.voice_vlan: Optional[object] = None
        # Where it was heard: (switch hostname, switch port).
        self.voice_vlan_from: Optional[tuple[str, str]] = None
        self.dhcp_attempts: int = 0
        self._misses: int = 0            # attempts since the network last changed
        self._renew_due: bool = True
        self._next_try: float = 0.0
        self._uplink_up: bool = False
        self.cdp_manager.capabilities = "Phone"
        self.cdp_manager.platform = CDP_PLATFORM
        self.cdp_manager.hostname = self.sep_name
        # Phones run LLDP (LLDP-MED) from the start.
        self.lldp = LLDPManager()
        self.lldp.enabled = True

    # ------------------------------------------------------------------
    # Ports and names
    # ------------------------------------------------------------------

    def _primary_interface(self):
        return self._device.interfaces[UPLINK]

    @property
    def sep_name(self) -> str:
        """The name a Cisco phone goes by: SEP and its MAC address."""
        return "SEP" + self._own_mac().value.replace(":", "").upper()

    @property
    def vlan_tag(self) -> Optional[int]:
        """The 802.1Q tag on the phone's own frames (0 = priority tag only)."""
        if isinstance(self.voice_vlan, int):
            return self.voice_vlan
        return 0 if self.voice_vlan == "dot1p" else None

    def _untagged_is_mine(self) -> bool:
        """The phone is in the data VLAN (no voice VLAN, or dot1p)."""
        return self.vlan_tag in (None, 0)

    def _egress(self, frame: EthernetFrame) -> EthernetFrame:
        tag = self.vlan_tag
        return frame if tag is None else replace(frame, vlan_tag=tag)

    # ------------------------------------------------------------------
    # Frames
    # ------------------------------------------------------------------

    def handle_frame_arrival(self, event: FrameArrival) -> None:
        frame = event.frame
        if frame.span_copy:
            return
        if frame.cdp_payload is not None or frame.ethertype in _LINK_LOCAL:
            return
        mine = frame.dst_mac == self._own_mac()
        group = int(frame.dst_mac.value[:2], 16) & 1 == 1     # broadcast or multicast

        if event.interface_name == PC_PORT:
            if frame.vlan_tag is not None:
                return                       # the PC port is an access port
            if self._untagged_is_mine() and (mine or group):
                super().handle_frame_arrival(event)
            if not mine:
                self._forward(event, UPLINK)
            return

        # From the switch.
        if frame.vlan_tag is not None:
            if frame.vlan_tag == self.vlan_tag and frame.vlan_tag != 0:
                super().handle_frame_arrival(replace(event, frame=replace(frame, vlan_tag=None)))
            elif frame.vlan_tag == 0 and self.vlan_tag == 0:
                super().handle_frame_arrival(replace(event, frame=replace(frame, vlan_tag=None)))
            return
        if self._untagged_is_mine() and (mine or group):
            super().handle_frame_arrival(event)
        if not mine:
            self._forward(event, PC_PORT)

    def _forward(self, event: FrameArrival, port: str) -> None:
        """Pass a frame through the phone's switch out of *port*."""
        if self._sim.topology.neighbours(self.device_id, port) is None:
            return
        self._sim.schedule(FrameTransmit(
            time=event.time + 1, seq=self._sim.next_seq(),
            device_id=self.device_id, interface_name=port, frame=event.frame,
        ))

    # ------------------------------------------------------------------
    # Voice VLAN (CDP) and DHCP
    # ------------------------------------------------------------------

    def heard_cdp(self, port: str, entry: "CDPEntry") -> None:
        """The switch's CDP advertisement arrived on *port* (the uplink)."""
        if port != UPLINK:
            return
        if entry.appliance_vlan != self.voice_vlan:
            self.voice_vlan = entry.appliance_vlan
            self._new_network()
        self.voice_vlan_from = ((entry.device_id, entry.local_interface)
                                if entry.appliance_vlan is not None else None)

    def _new_network(self) -> None:
        """Moved VLAN or lost the link: the old address is no good."""
        self._clear_address()
        self.dhcp_lease = None
        self._dhcp = None
        self._renew_due = True
        self._misses = 0

    def tick(self, now: float) -> bool:
        """
        Lab time passed (Simulation.run_phones): follow the uplink and ask
        for an address when it is due.  True if the phone sent DHCP (the
        caller runs the simulation).
        """
        up = self._primary_interface().oper_state == InterfaceState.UP
        if not up:
            if self._uplink_up:
                self._uplink_up = False
                self.voice_vlan = None
                self.voice_vlan_from = None
                self._new_network()
            return False
        self._uplink_up = True
        if not self.dhcp_enabled:
            return False
        if self._renew_due or (self.dhcp_lease is None and now >= self._next_try):
            self._renew_due = False
            self._next_try = now + min(DHCP_FIRST_RETRY << self._misses, DHCP_RETRY_SECONDS)
            self._misses += 1
            self.dhcp_attempts += 1
            self.dhcp_renew()
            return True
        return False

    def dhcp_state(self) -> str:
        """"bound", "waiting" (not asked yet) or "no answer" (asked, no lease)."""
        if self.dhcp_lease is not None and self._own_ip() is not None:
            return "bound"
        return "no answer" if self.dhcp_attempts else "waiting"

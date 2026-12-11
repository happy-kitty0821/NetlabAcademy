"""
simulator_core.devices.hub
~~~~~~~~~~~~~~~~~~~~~~~~~~
An Ethernet hub: a repeater with N ports.  Every frame that arrives on a
port goes out of every other port that has a cable, unchanged - unicast,
broadcast, tagged or not, spanning-tree BPDUs included.  It learns no
addresses, so every device on a hub sees every frame, which is what the
packet trace shows students (and why switches replaced hubs).

It has no address, no console and no settings; it runs neither CDP nor
LLDP.  Collisions and half duplex are not modelled.

Spanning tree in this simulator works link by link (each port has one
neighbour), so it does not see a switched network through a hub: a hub
cabled to two ports of the same switched network is a loop it can't
block, and traffic across it fails until a cable is removed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from simulator_core.devices.host import Host
from simulator_core.events import FrameArrival, FrameTransmit

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation
    from simulator_core.topology import Device


class Hub(Host):
    """A repeater: what one port hears, every other port sends."""

    def __init__(self, device: "Device", simulation: "Simulation") -> None:
        super().__init__(device, simulation)
        self.cdp_manager.is_enabled = False
        self.dhcp_enabled = False
        #: Frames repeated since the lab started.
        self.repeated: int = 0

    def handle_frame_arrival(self, event: FrameArrival) -> None:
        if event.frame.span_copy:
            return
        for name in self._device.interfaces:
            if name == event.interface_name:
                continue
            if self._sim.topology.neighbours(self.device_id, name) is None:
                continue
            self.repeated += 1
            self._sim.schedule(FrameTransmit(
                time=event.time + 1, seq=self._sim.next_seq(),
                device_id=self.device_id, interface_name=name, frame=event.frame,
            ))

    def dhcp_renew(self) -> None:
        """A hub has no address to ask for."""
        return None

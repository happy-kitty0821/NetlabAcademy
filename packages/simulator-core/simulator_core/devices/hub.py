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

Hubs cabled into a loop (a ring, or two hubs joined by more than one
cable) are a broadcast storm on a real network: every frame circles and
multiplies at line rate, and the segment carries nothing else.  The
simulator models the storm from its cause rather than sending frames
forever: while a hub is on a loop of hubs, every frame reaching it is
dropped ("broadcast storm"), so traffic through the segment fails, and the
storm ends as soon as a cable in the loop is removed.  As switches do
(devices/switch.py), a hub also drops a frame that has passed through it
LOOP_FRAME_LIMIT times, so no loop can fill the event queue.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from simulator_core.devices.host import Host
from simulator_core.devices.switch import LOOP_FRAME_LIMIT
from simulator_core.events import FrameArrival, FrameDropped, FrameTransmit

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation
    from simulator_core.topology import Device

STORM_REASON = "broadcast storm: a loop of hubs saturates this segment"


def hub_loop(sim: "Simulation", device_id: str) -> list[str]:
    """
    The hubs of the loop *device_id* is on (sorted ids), or [] when it is on
    none: in the graph of hubs and the cables between them, its part has at
    least as many cables as hubs (parallel cables count).
    """
    topo = sim.topology
    devices = topo.devices

    def hub(dev_id: str) -> bool:
        return getattr(devices.get(dev_id), "is_hub", False)

    edges = [(link.endpoint_a[0], link.endpoint_b[0]) for link in topo.links
             if hub(link.endpoint_a[0]) and hub(link.endpoint_b[0])]
    part, grew = {device_id}, True
    while grew:
        grew = False
        for a, b in edges:
            if (a in part) != (b in part):
                part |= {a, b}
                grew = True
    cables = sum(1 for a, b in edges if a in part)
    return sorted(part) if cables and cables >= len(part) else []


class Hub(Host):
    """A repeater: what one port hears, every other port sends."""

    def __init__(self, device: "Device", simulation: "Simulation") -> None:
        super().__init__(device, simulation)
        self.cdp_manager.is_enabled = False
        self.dhcp_enabled = False
        #: Frames repeated since the lab started.
        self.repeated: int = 0
        #: Frames lost to a broadcast storm (the hub is on a loop of hubs).
        self.storm_drops: int = 0
        # How often each frame has passed through (one circling a loop of
        # hubs keeps coming back).
        self._frames_seen: dict[str, int] = {}

    def handle_frame_arrival(self, event: FrameArrival) -> None:
        if event.frame.span_copy:
            return
        if hub_loop(self._sim, self.device_id):
            self.storm_drops += 1
            self._sim._record(FrameDropped(
                time=event.time, seq=self._sim.next_seq(), device_id=self.device_id,
                interface_name=event.interface_name, frame=event.frame, reason=STORM_REASON,
            ))
            return
        if len(self._frames_seen) > 20_000:
            self._frames_seen.clear()
        seen = self._frames_seen.get(event.frame.frame_id, 0) + 1
        self._frames_seen[event.frame.frame_id] = seen
        if seen > LOOP_FRAME_LIMIT:
            self._sim._record(FrameDropped(
                time=event.time, seq=self._sim.next_seq(), device_id=self.device_id,
                interface_name=event.interface_name, frame=event.frame,
                reason="loop of hubs: frame seen repeatedly",
            ))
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

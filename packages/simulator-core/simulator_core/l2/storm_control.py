"""
Storm control (Catalyst traffic suppression).

    interface: storm-control {broadcast | multicast | unicast} level
                   {<rising %> [<falling %>] | bps <rising> [<falling>]
                    | pps <rising> [<falling>]}
               storm-control action {shutdown | trap}

Each port meters the broadcast, multicast and unicast frames it receives in
one-second windows of lab time.  When a type rises above its rising
threshold the port blocks that type for the rest of the window, and keeps
blocking until a window ends below the falling threshold.  With ``action
shutdown`` the port is err-disabled instead (cause "storm-control"); every
storm is logged (``%STORM_CONTROL-3-FILTERED`` / ``-SHUTDOWN``).

The simulator sends single frames, not traffic at line rate, so a storm is
modelled from its cause.  Once a switching loop is seen (the same frame
coming back), the VLAN has a storm: every switch port the looping traffic
reaches receives it at line rate (100 %), and the storm lasts as long as
the VLAN's forwarding topology still loops -- until spanning tree is turned
back on, a link in the loop goes down, or a port is err-disabled.  Frame
sizes are estimated (64 bytes, 118 bytes for a 100-byte ping).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from simulator_core.naming import short_name
from simulator_core.types import InterfaceState

if TYPE_CHECKING:
    from simulator_core.frames import EthernetFrame
    from simulator_core.simulation import Simulation

TRAFFIC_TYPES = ("broadcast", "multicast", "unicast")

#: Size of a minimum frame on the wire (64 bytes + preamble and gap), used
#: for the packet rate of a storm at line rate.
_WIRE_BYTES = 84


@dataclass(frozen=True)
class StormLevel:
    """One ``storm-control <type> level ...`` setting."""

    unit: str               # "level" (percent of bandwidth) | "bps" | "pps"
    rising: float
    falling: float


@dataclass
class _Meter:
    """What one port received in the current one-second window."""

    window: int = 0
    frames: dict[str, int] = field(default_factory=dict)
    bytes: dict[str, int] = field(default_factory=dict)
    blocking: set[str] = field(default_factory=set)


def traffic_type(frame: "EthernetFrame") -> str:
    dst = frame.dst_mac
    if dst.is_broadcast:
        return "broadcast"
    if int(dst.value[:2], 16) & 1:
        return "multicast"
    return "unicast"


def _frame_bytes(frame: "EthernetFrame") -> int:
    from simulator_core.frames import EthernetFrame
    return 118 if frame.ethertype == EthernetFrame.ETHERTYPE_IPV4 else 64


def format_rate(value: float) -> str:
    """1000000 -> "1m", 1500 -> "1.5k" (IOS accepts and shows k / m / g)."""
    for suffix, scale in (("g", 1e9), ("m", 1e6), ("k", 1e3)):
        if value >= scale:
            scaled = value / scale
            return f"{scaled:g}{suffix}"
    return f"{value:g}"


def parse_rate(text: str) -> Optional[float]:
    """"1m" -> 1000000, "500" -> 500, "1.5k" -> 1500; None if not a rate."""
    text = text.lower()
    scale = {"k": 1e3, "m": 1e6, "g": 1e9}.get(text[-1:], 1)
    number = text[:-1] if scale != 1 else text
    try:
        value = float(number)
    except ValueError:
        return None
    return value * scale if value >= 0 else None


class StormControl:
    """Storm-control meters and storms for one simulation."""

    def __init__(self, sim: "Simulation") -> None:
        self._sim = sim
        self._meters: dict[tuple[str, str], _Meter] = {}
        # Storms under way: VLAN -> traffic type -> switches that saw the loop.
        self._storms: dict[int, dict[str, set[str]]] = {}
        # (device, port) -> traffic types it receives at line rate.
        self._storm_ports: dict[tuple[str, str], set[str]] = {}
        self._busy = False
        self._dirty = False

    def clear(self) -> None:
        self._meters.clear()
        self._storms.clear()
        self._storm_ports.clear()

    def reset_port(self, device_id: str, port: str) -> None:
        """The port's settings changed: start metering afresh (forwarding)."""
        self._meters.pop((device_id, port), None)

    def forget_device(self, device_id: str) -> None:
        for key in [k for k in self._meters if k[0] == device_id]:
            del self._meters[key]
        for kinds in self._storms.values():
            for seeds in kinds.values():
                seeds.discard(device_id)
        self.evaluate()

    # ── Queries (show storm-control) ─────────────────────────────────────────

    def state(self, device_id: str, port: str, kind: str) -> str:
        iface = self._sim.topology.devices[device_id].interfaces[port]
        if iface.oper_state != InterfaceState.UP:
            return "Link Down"
        meter = self._meters.get((device_id, port))
        return "Blocking" if meter is not None and kind in meter.blocking else "Forwarding"

    def current(self, device_id: str, port: str, kind: str, unit: str) -> float:
        """This window's rate of *kind* on the port, in *unit*."""
        self._roll(device_id, port)
        iface = self._sim.topology.devices[device_id].interfaces[port]
        if iface.oper_state != InterfaceState.UP:
            return 0.0
        meter = self._meters.get((device_id, port))
        storming = kind in self._storm_ports.get((device_id, port), ())
        return self._measure(iface, meter, kind, unit, storming)

    # ── Frames ───────────────────────────────────────────────────────────────

    def on_ingress(self, device_id: str, port: str, frame: "EthernetFrame") -> Optional[str]:
        """
        Meter a frame arriving on *port*.  Returns why it is dropped when the
        port is blocking its type, else None.
        """
        iface = self._sim.topology.devices[device_id].interfaces.get(port)
        if iface is None or not iface.storm_control:
            return None
        kind = traffic_type(frame)
        meter = self._roll(device_id, port)
        meter.frames[kind] = meter.frames.get(kind, 0) + 1
        meter.bytes[kind] = meter.bytes.get(kind, 0) + _frame_bytes(frame)
        if kind not in meter.blocking:
            level = iface.storm_control.get(kind)
            if level is None:
                return None
            if self._measure(iface, meter, kind, level.unit, False) <= level.rising:
                return None
            self._start_blocking(device_id, port, kind)
            if iface.err_disabled:
                return f"storm control: {short_name(port)} shut down by a {kind} storm"
        return f"storm control: {kind} traffic above the level on {short_name(port)}"

    def loop_detected(self, device_id: str, vlan: int, frame: "EthernetFrame") -> None:
        """A switch saw the same frame come back: the VLAN has a storm."""
        seeds = self._storms.setdefault(vlan, {}).setdefault(traffic_type(frame), set())
        if device_id not in seeds:
            seeds.add(device_id)
            self.evaluate()

    # ── Lab time and topology changes ────────────────────────────────────────

    def tick(self) -> None:
        """Lab time passed: close finished windows, then re-check storms."""
        for device_id, port in list(self._meters):
            self._roll(device_id, port)
        self.evaluate()

    def evaluate(self) -> None:
        """
        Work out which ports a storm reaches and apply the thresholds.
        Called when a storm starts, lab time passes and the topology changes
        (an err-disabled port changes it again, so this repeats until stable).
        """
        if self._busy:
            self._dirty = True
            return
        self._busy = True
        try:
            for _ in range(8):
                self._dirty = False
                self._storm_ports = self._find_storm_ports()
                self._apply_storms()
                if not self._dirty:
                    break
        finally:
            self._busy = False

    # ── Internals ────────────────────────────────────────────────────────────

    def _roll(self, device_id: str, port: str) -> _Meter:
        """The port's meter, moved on to the current window if one ended."""
        now = int(self._sim.lab_time)
        meter = self._meters.get((device_id, port))
        if meter is None:
            meter = self._meters[(device_id, port)] = _Meter(window=now)
            return meter
        if now > meter.window:
            iface = self._sim.topology.devices[device_id].interfaces.get(port)
            storming = self._storm_ports.get((device_id, port), set())
            for kind in list(meter.blocking):
                level = iface.storm_control.get(kind) if iface is not None else None
                if level is None:
                    meter.blocking.discard(kind)
                    continue
                # The finished window decides; an idle window counts as zero.
                last = meter if now == meter.window + 1 else None
                rate = self._measure(iface, last, kind, level.unit, kind in storming)
                if rate < level.falling:
                    meter.blocking.discard(kind)
            meter.window = now
            meter.frames.clear()
            meter.bytes.clear()
        return meter

    @staticmethod
    def _measure(iface, meter: Optional[_Meter], kind: str, unit: str, storming: bool) -> float:
        speed_bps = (iface.oper_speed or 100) * 1_000_000
        if storming:
            return {"level": 100.0, "bps": float(speed_bps),
                    "pps": float(speed_bps // (_WIRE_BYTES * 8))}[unit]
        if meter is None:
            return 0.0
        if unit == "pps":
            return float(meter.frames.get(kind, 0))
        bits = meter.bytes.get(kind, 0) * 8
        return float(bits) if unit == "bps" else bits * 100.0 / speed_bps

    def _start_blocking(self, device_id: str, port: str, kind: str) -> None:
        iface = self._sim.topology.devices[device_id].interfaces[port]
        meter = self._meters.setdefault((device_id, port), _Meter(window=int(self._sim.lab_time)))
        meter.blocking.add(kind)
        name = short_name(port)
        if "shutdown" in iface.storm_action:
            self._sim.log_event(device_id, "STORM_CONTROL", 3, "SHUTDOWN",
                                f"A packet storm was detected on {name}. "
                                f"The interface has been disabled.")
            if self._sim.err_disable(device_id, port, "storm-control"):
                meter.blocking.clear()
                self._sim.refresh_interface_states()
        else:
            self._sim.log_event(device_id, "STORM_CONTROL", 3, "FILTERED",
                                f"A packet storm was detected on {name}. "
                                f"A packet filter action has been applied on the interface.")

    def _apply_storms(self) -> None:
        """Ports a storm reaches start blocking (or shut down) when configured."""
        for (device_id, port), kinds in sorted(self._storm_ports.items()):
            device = self._sim.topology.devices.get(device_id)
            iface = device.interfaces.get(port) if device else None
            if iface is None or not iface.storm_control or iface.err_disabled:
                continue
            meter = self._roll(device_id, port)
            for kind in sorted(kinds):
                if kind in iface.storm_control and kind not in meter.blocking:
                    self._start_blocking(device_id, port, kind)
        # A port that went down stops blocking.
        for (device_id, port), meter in self._meters.items():
            device = self._sim.topology.devices.get(device_id)
            iface = device.interfaces.get(port) if device else None
            if iface is None or iface.oper_state != InterfaceState.UP:
                meter.blocking.clear()

    def _find_storm_ports(self) -> dict[tuple[str, str], set[str]]:
        """
        Ports that receive a storm.  For each VLAN with a storm, the switches
        are joined by the links that forward the VLAN at both ends (a
        port-channel counts once).  A port receives the storm when the link
        it is on lies on a loop, or when the switch at the other end can
        still reach a loop without that link: looping traffic is flooded to
        it.  Only the parts of the network where the loop was seen count.
        """
        result: dict[tuple[str, str], set[str]] = {}
        for vlan in list(self._storms):
            edges = self._forwarding_edges(vlan)
            nodes = {n for e in edges for n in (e[0][0], e[1][0])}
            for kind, seeds in list(self._storms[vlan].items()):
                seeds &= nodes
                reached = False
                for i, (a, b) in enumerate(edges if seeds else []):
                    rest = edges[:i] + edges[i + 1:]
                    for near, far in ((a, b), (b, a)):
                        # "near" receives what "far"'s side of the network floods.
                        comp_nodes, comp_edges = _component(far[0], rest)
                        loops = near[0] in comp_nodes or comp_edges >= len(comp_nodes)
                        whole = comp_nodes | _component(near[0], rest)[0]
                        if loops and whole & seeds:
                            result.setdefault(near, set()).add(kind)
                            reached = True
                if not reached:
                    del self._storms[vlan][kind]      # the loop is gone: storm over
            if not self._storms[vlan]:
                del self._storms[vlan]
        return result

    def _forwarding_edges(self, vlan: int) -> list[tuple[tuple[str, str], tuple[str, str]]]:
        sim = self._sim
        devices = sim.topology.devices
        seen: set[frozenset] = set()
        edges = []
        for link in sim.topology.links:
            ends = []
            for dev_id, port in (link.endpoint_a, link.endpoint_b):
                switch = sim._switches.get(dev_id)
                iface = devices[dev_id].interfaces.get(port) if switch else None
                if (iface is None or iface.oper_state != InterfaceState.UP
                        or iface.span_destination is not None):
                    break
                logical = f"Po{iface.channel_group}" if iface.in_bundle else port
                if iface.in_bundle and iface.ec_state != "P":
                    break
                if not (switch._port_carries_vlan(logical, vlan)
                        and switch.stp.is_port_forwarding(logical, vlan)):
                    break
                ends.append((dev_id, logical, port))
            if len(ends) != 2:
                continue
            key = frozenset(((ends[0][0], ends[0][1]), (ends[1][0], ends[1][1])))
            if key in seen:
                continue            # another member of the same port-channel
            seen.add(key)
            # Storm-control meters sit on the physical port the frames arrive on.
            edges.append(((ends[0][0], ends[0][2]), (ends[1][0], ends[1][2])))
        return edges


def _component(start: str, edges) -> tuple[set[str], int]:
    """Switches reachable from *start* over *edges*, and the edges among them."""
    nodes = {start}
    changed = True
    while changed:
        changed = False
        for a, b in edges:
            if (a[0] in nodes) != (b[0] in nodes):
                nodes |= {a[0], b[0]}
                changed = True
    count = sum(1 for a, b in edges if a[0] in nodes)
    return nodes, count

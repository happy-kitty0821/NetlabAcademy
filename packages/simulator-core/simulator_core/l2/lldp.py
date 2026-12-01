"""
simulator_core.l2.lldp
~~~~~~~~~~~~~~~~~~~~~~
LLDP (IEEE 802.1AB): the vendor-neutral neighbour discovery protocol.

Like CDP it runs on lab time (Simulation.run_lldp): every port that is up
advertises when it comes up and then every ``lldp timer`` seconds, and the
device on the other end of the cable keeps the entry for its holdtime.
Unlike CDP it is off on Cisco switches and routers until ``lldp run``.
Each interface can stop sending (``no lldp transmit``) or listening
(``no lldp receive``); those flags live on the Interface.

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

#: IOS defaults.
DEFAULT_TIMER = 30
DEFAULT_HOLDTIME = 120
DEFAULT_REINIT = 2


@dataclass(frozen=True)
class LLDPEntry:
    """What a neighbour advertised (the TLVs ``show lldp neighbors detail`` prints)."""

    chassis_id: str                 # e.g. "0019.e86a.6f80"
    port_id: str                    # e.g. "Fa0/1"
    port_description: str           # e.g. "FastEthernet0/1"
    system_name: str
    system_description: str
    capabilities: tuple[str, ...]   # "B" (bridge), "R" (router)
    mgmt_ip: Optional[str]
    holdtime: int


class LLDPManager:
    """LLDP on one switch or router: settings, neighbour table, counters."""

    def __init__(self) -> None:
        self.enabled: bool = False          # "lldp run"
        self.timer: int = DEFAULT_TIMER
        self.holdtime: int = DEFAULT_HOLDTIME
        self.reinit: int = DEFAULT_REINIT
        self._neighbors: dict[str, LLDPEntry] = {}
        self._last_seen: dict[str, float] = {}
        self.frames_out: int = 0
        self.frames_in: int = 0
        self.entries_aged: int = 0

    def update(self, local_port: str, entry: LLDPEntry, now: float) -> None:
        self._neighbors[local_port] = entry
        self._last_seen[local_port] = now
        self.frames_in += 1

    def forget(self, local_port: str) -> None:
        self._neighbors.pop(local_port, None)
        self._last_seen.pop(local_port, None)

    def expire(self, now: float) -> None:
        for port in [p for p, seen in self._last_seen.items()
                     if now - seen > self._neighbors[p].holdtime]:
            self.forget(port)
            self.entries_aged += 1

    def remaining(self, local_port: str, now: float) -> int:
        entry = self._neighbors.get(local_port)
        if entry is None:
            return 0
        return max(0, int(entry.holdtime - max(0.0, now - self._last_seen[local_port])))

    def neighbors(self) -> list[tuple[str, LLDPEntry]]:
        return sorted(self._neighbors.items())

    def clear(self) -> None:
        """``clear lldp table`` (also when LLDP stops or the device reloads)."""
        self._neighbors.clear()
        self._last_seen.clear()

    def clear_counters(self) -> None:
        self.frames_out = self.frames_in = self.entries_aged = 0

    def global_config_lines(self) -> list[str]:
        """The running-config's global LLDP lines (IOS order)."""
        lines = []
        if self.holdtime != DEFAULT_HOLDTIME:
            lines.append(f"lldp holdtime {self.holdtime}")
        if self.reinit != DEFAULT_REINIT:
            lines.append(f"lldp reinit {self.reinit}")
        if self.timer != DEFAULT_TIMER:
            lines.append(f"lldp timer {self.timer}")
        if self.enabled:
            lines.append("lldp run")
        return lines

"""
SPAN: local port mirroring (Catalyst ``monitor session``).

A session copies the traffic of its sources to its destination ports, where
a protocol analyzer (a PC running a capture) sees it.

* Sources are switch ports (or port-channels) or VLANs, never both in one
  session.  Each source is monitored in one direction: ``rx`` (frames the
  switch receives on it), ``tx`` (frames the switch sends out of it) or
  ``both``.
* A destination port only carries the copies.  It does not switch traffic:
  frames arriving on it are dropped, nothing is forwarded or flooded out of
  it, it takes no part in spanning tree and it sends no BPDUs or CDP.
  ``show interfaces status`` shows it as "monitoring".
* Copies leave untagged (``encapsulation native``, the default) or with the
  802.1Q tag the source frame carried (``encapsulation replicate``).
* Layer-2 control frames (BPDUs, CDP) are not mirrored, and copies are never
  mirrored again.  A frame monitored on both its ingress and its egress port
  is copied twice, as on a Catalyst.

Copies are marked ``span_copy``.  The device that receives one records its
arrival (so it shows in the packet trace) but does not process it: a host
treats it as captured traffic, and a switch or router does not switch or
route it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from simulator_core.frames import EthernetFrame

#: Session numbers a Catalyst 2960 accepts.
SESSION_MIN, SESSION_MAX = 1, 66
DIRECTIONS = ("rx", "tx", "both")


@dataclass
class SpanSession:
    """One ``monitor session``."""

    number: int
    #: Source port -> "rx" | "tx" | "both"
    source_ports: dict[str, str] = field(default_factory=dict)
    #: Source VLAN -> "rx" | "tx" | "both"
    source_vlans: dict[int, str] = field(default_factory=dict)
    destinations: list[str] = field(default_factory=list)
    #: "native" (copies untagged) or "replicate" (copies keep their tag)
    encapsulation: str = "native"

    @property
    def active(self) -> bool:
        """A session mirrors once it has a source and a destination."""
        return bool((self.source_ports or self.source_vlans) and self.destinations)

    def watches_port(self, port: str, direction: str) -> bool:
        mode = self.source_ports.get(port)
        return mode is not None and mode in (direction, "both")

    def watches_vlan(self, vlan: Optional[int], direction: str) -> bool:
        mode = self.source_vlans.get(vlan) if vlan is not None else None
        return mode is not None and mode in (direction, "both")


def mirrorable(frame: "EthernetFrame") -> bool:
    """User traffic is mirrored; L2 control frames and copies are not."""
    return (not frame.span_copy and frame.bpdu_payload is None
            and frame.cdp_payload is None)


def span_copy(frame: "EthernetFrame", encapsulation: str) -> "EthernetFrame":
    """The copy a destination port sends."""
    tag = frame.vlan_tag if encapsulation == "replicate" else None
    return replace(frame, span_copy=True, vlan_tag=tag)


# ---------------------------------------------------------------------------
# Port lists as IOS prints them: "Fa0/1-3,Fa0/5" (show) and
# "Fa0/1 - 3 , Fa0/5" (running-config)
# ---------------------------------------------------------------------------

_NUM_RE = re.compile(r"^(.*?)(\d+)$")


def _runs(names: list[str]) -> list[tuple[str, Optional[str]]]:
    """Group short names into (first, last) runs of consecutive ports."""
    runs: list[list[str]] = []
    for name in names:
        m = _NUM_RE.match(name)
        if runs and m:
            prev = _NUM_RE.match(runs[-1][-1])
            if (prev and prev.group(1) == m.group(1)
                    and int(prev.group(2)) + 1 == int(m.group(2))):
                runs[-1].append(name)
                continue
        runs.append([name])
    return [(run[0], _NUM_RE.match(run[-1]).group(2) if len(run) > 1 else None)
            for run in runs]


def format_ports(names: list[str], config: bool = False) -> str:
    """Short port names as one IOS list."""
    dash, comma = (" - ", " , ") if config else ("-", ",")
    return comma.join(first + (f"{dash}{last}" if last else "") for first, last in _runs(names))


def format_vlans(vlans: list[int], config: bool = False) -> str:
    """VLAN IDs as one IOS list ("10,20-22" or "10 , 20 - 22")."""
    dash, comma = (" - ", " , ") if config else ("-", ",")
    parts: list[str] = []
    ordered = sorted(vlans)
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1] == ordered[j] + 1:
            j += 1
        parts.append(str(ordered[i]) if i == j else f"{ordered[i]}{dash}{ordered[j]}")
        i = j + 1
    return comma.join(parts)


def parse_vlan_list(text: str) -> Optional[list[int]]:
    """'10 , 20 - 22' -> [10, 20, 21, 22]; None when it is not a VLAN list."""
    result: list[int] = []
    for part in text.replace(" ", "").split(","):
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            return None
        first = int(m.group(1))
        last = int(m.group(2)) if m.group(2) else first
        if not (1 <= first <= last <= 4094):
            return None
        result += [v for v in range(first, last + 1) if v not in result]
    return result

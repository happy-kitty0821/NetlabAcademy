"""
simulator_core.l2.autoneg
~~~~~~~~~~~~~~~~~~~~~~~~~
Ethernet speed and duplex: autonegotiation, and the mismatches CCNA
troubleshooting is about.

The rules (as taught for Cisco switches):

- A port autonegotiates unless both ``speed`` and ``duplex`` are set.  It
  advertises its configured speed (or every speed it supports) and its
  configured duplex (or both).
- Two negotiating ports use the fastest speed both offer, full duplex if
  both offer it.
- A negotiating port facing one that does not (both settings hard-coded)
  senses the speed, but cannot learn the duplex: it uses half duplex at
  10 or 100 Mb/s and full duplex at 1000 Mb/s (unless its own duplex is
  set).  With the other side set to full, that is a duplex mismatch.
- Two hard-coded ports must agree on speed; each uses its own duplex.
- No common speed (or duplex, between negotiating ports): the link stays
  down.

A duplex mismatch leaves the link up, but frames are lost (the half-duplex
side sees late collisions, the full-duplex side CRC errors) and CDP logs
%CDP-4-DUPLEX_MISMATCH.

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

SPEEDS = (10, 100, 1000)


@dataclass(frozen=True)
class LinkSettings:
    """What one end of a link runs at."""

    speed: int                  # Mb/s
    duplex: str                 # "full" | "half"
    speed_auto: bool            # negotiated / sensed (shown "a-100")
    duplex_auto: bool           # negotiated / defaulted (shown "a-full")


def supported_speeds(iface) -> tuple[int, ...]:
    """Speeds the port's hardware can run (a FastEthernet port: 10 and 100)."""
    if iface.name.lower().startswith("eth"):
        top = 1000          # a PC's network card (eth0): 10/100/1000
    else:
        top = (iface.speed_kbps or 100_000) // 1000      # the port's rated speed
    return tuple(s for s in SPEEDS if s <= top) or (top,)


def negotiates(iface) -> bool:
    return not (iface.speed_config is not None and iface.duplex != "auto")


def _offers(iface) -> tuple[set[int], set[str]]:
    speeds = {iface.speed_config} if iface.speed_config is not None else set(supported_speeds(iface))
    duplexes = {iface.duplex} if iface.duplex != "auto" else {"full", "half"}
    return speeds, duplexes


def settle(local, peer) -> Optional[LinkSettings]:
    """
    What *local* runs at on a cable to *peer*, or None when the two cannot
    agree on a speed (the link stays down).
    """
    local_speeds, local_duplexes = _offers(local)
    peer_speeds, peer_duplexes = _offers(peer)
    speed_auto = local.speed_config is None
    duplex_auto = local.duplex == "auto"
    if negotiates(local) and negotiates(peer):
        speeds = local_speeds & peer_speeds
        duplexes = local_duplexes & peer_duplexes
        if not speeds or not duplexes:
            return None
        return LinkSettings(max(speeds), "full" if "full" in duplexes else "half",
                            speed_auto, duplex_auto)
    if negotiates(local):
        # The peer does not negotiate: sense its speed, default the duplex.
        speed = peer.speed_config
        if speed not in local_speeds:
            return None
        duplex = local.duplex if not duplex_auto else ("half" if speed <= 100 else "full")
        return LinkSettings(speed, duplex, speed_auto, duplex_auto)
    # This end is hard-coded: the peer has to run at our speed.
    speed = local.speed_config
    if negotiates(peer):
        if speed not in peer_speeds:
            return None
    elif peer.speed_config != speed:
        return None
    return LinkSettings(speed, local.duplex, False, False)

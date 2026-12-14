"""
Device clocks and NTP (cli/ntp.py).

**Clock.**  Every router and switch has a software clock that runs with lab
time.  As on IOS without a hardware calendar it starts unset at boot:
``00:00:00 UTC Mon Mar 1 1993`` plus the time since the device booted, shown
with ``*`` (not authoritative).  ``clock set`` and NTP move it; a reload
sets it back.  The clock never reads the host's real time, so the same lab
gives the same clocks every time (grading stays deterministic).

**NTP.**  ``ntp master [stratum]`` makes a device a time source (its own
clock, reference 127.127.1.1); ``ntp server <address>`` makes it a client.
Clients poll their servers on lab time every 64 seconds with NTP requests
(UDP 123) that travel through the network, so routing and ACLs apply.  A
server answers with its clock and stratum (16 when it is not synchronized
itself).  Two good replies in a row synchronise the client: its clock takes
the server's time and its stratum is the server's plus one.  Eight polls
without an answer (reach 0) lose the synchronisation again.  IOS needs a
few minutes for the same; one minute is enough here.

Packets are delivered within one lab instant, so the offset a client
measures is exactly the difference between the two clocks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.frames import IPv4Packet, NTPMessage

#: The unset IOS clock: 00:00:00 UTC Monday 1 March 1993 (Unix seconds).
EPOCH = datetime(1993, 3, 1, tzinfo=timezone.utc).timestamp()
#: Unix time of the NTP era (1 January 1900).
NTP_UNIX = 2208988800
POLL = 64
SYNC_AFTER = 2              # good replies in a row
MASTER_REFERENCE = "127.127.1.1"
UNSYNCED = 16


@dataclass
class Peer:
    address: str
    reach: int = 0                  # 8-bit register, one bit per poll
    stratum: int = UNSYNCED
    ref_id: str = ""
    offset: float = 0.0             # server clock - our clock (seconds)
    delay: float = 0.0              # seconds
    good: int = 0                   # good replies in a row
    next_poll: Optional[float] = None
    last_reply: Optional[float] = None
    # Polls the last request stands for: lab time passes in steps, and
    # nothing in the network changes inside a step, so the polls a long
    # step covers all have the outcome of the one sent at its end.
    credit: int = 1
    awaiting: bool = False          # the last request had no reply yet


@dataclass
class NtpState:
    boot: Optional[float] = None    # lab time the clock started (None: at lab time 0)
    offset: float = 0.0             # seconds added to the unset clock
    authoritative: bool = False     # set by clock set / NTP (no '*')
    source: str = ""                # "user", "ntp" or "" (none)
    synced_to: Optional[str] = None # the peer we follow
    stratum: int = UNSYNCED
    last_update: Optional[float] = None
    peers: dict = field(default_factory=dict)   # address -> Peer

    def clear_runtime(self, sim=None) -> None:
        """A reload: the clock starts unset again and NTP synchronises anew."""
        self.boot = sim.lab_time if sim is not None else None
        self.offset = 0.0
        self.authoritative = False
        self.source = ""
        self.synced_to = None
        self.stratum = UNSYNCED
        self.last_update = None
        self.peers.clear()


def state(owner) -> NtpState:
    st = owner.__dict__.get("ntp")
    if st is None:
        st = owner.__dict__["ntp"] = NtpState()
    return st


def _owner(sim, device_id: str):
    return sim._routers.get(device_id) or sim._switches.get(device_id)


# ---------------------------------------------------------------------------
# The clock
# ---------------------------------------------------------------------------

_UNSET = NtpState()


def peek(owner) -> NtpState:
    """The device's clock state without creating it (an unset clock)."""
    return owner.__dict__.get("ntp") or _UNSET


def now(sim, owner) -> float:
    """The device's clock: Unix seconds (UTC)."""
    st = peek(owner)
    boot = st.boot or 0.0
    return EPOCH + (sim.lab_time - boot) + st.offset


def clock_of(sim, device_id: str) -> tuple[float, bool]:
    """(UTC seconds, authoritative) of a device's clock; the unset clock for others."""
    owner = _owner(sim, device_id)
    if owner is None:
        return EPOCH + sim.lab_time, False
    return now(sim, owner), authoritative(owner)


def authoritative(owner) -> bool:
    """No '*' before the time: set by hand, synchronised, or ntp master (its own reference)."""
    device = getattr(owner, "_device", None)
    return peek(owner).authoritative or (device is not None and is_master(device.config))


def set_clock(sim, owner, utc: float) -> None:
    st = state(owner)
    st.offset += utc - now(sim, owner)
    st.authoritative = True
    st.source = "user"


def local(utc: float, config) -> tuple[datetime, str]:
    """The local time and zone name of *utc* with ``clock timezone``."""
    name, hours, minutes = config.clock_timezone or ("UTC", 0, 0)
    shift = timedelta(hours=hours, minutes=minutes if hours >= 0 else -minutes)
    return datetime.fromtimestamp(utc, tz=timezone.utc) + shift, name


def _ms(dt: datetime) -> str:
    return f"{dt.microsecond // 1000:03d}"


def clock_text(utc: float, config, authoritative: bool) -> str:
    """``*00:05:12.345 UTC Mon Mar 1 1993`` (show clock)."""
    dt, zone = local(utc, config)
    mark = "" if authoritative else "*"
    return (f"{mark}{dt:%H:%M:%S}.{_ms(dt)} {zone} {dt:%a %b} {dt.day} {dt.year}")


def log_stamp(utc: float, authoritative: bool) -> str:
    """``*Mar  1 00:02:13.412:`` (service timestamps log datetime msec, UTC)."""
    dt = datetime.fromtimestamp(utc, tz=timezone.utc)
    mark = "" if authoritative else "*"
    return f"{mark}{dt:%b} {dt.day:>2} {dt:%H:%M:%S}.{_ms(dt)}:"


def ntp_timestamp(utc: float) -> str:
    """An NTP timestamp in hex, as ``show ntp status`` prints it."""
    seconds = utc + NTP_UNIX
    whole = int(seconds)
    fraction = int((seconds - whole) * (1 << 32))
    return f"{whole:08X}.{fraction:08X}"


# ---------------------------------------------------------------------------
# NTP
# ---------------------------------------------------------------------------

def is_master(config) -> bool:
    return config.ntp_master is not None


def stratum(owner) -> int:
    """This device's stratum: a synchronized client's, else a master's, else 16."""
    config = owner._device.config
    st = peek(owner)
    if st.synced_to is not None:
        return st.stratum
    if is_master(config):
        return config.ntp_master
    return UNSYNCED


def synchronized(owner) -> bool:
    return stratum(owner) < UNSYNCED


def reference(owner) -> Optional[str]:
    st = peek(owner)
    if st.synced_to is not None:
        return st.synced_to
    if is_master(owner._device.config):
        return MASTER_REFERENCE
    return None


def configured(sim, owner) -> None:
    """ntp server changed: the new peers' first poll is due now."""
    st = state(owner)
    _sync_peers(owner._device.config, st)
    for peer in st.peers.values():
        if peer.next_poll is None:
            peer.next_poll = sim.lab_time


def _sync_peers(config, st: NtpState) -> None:
    """Peers follow the configured servers."""
    wanted = [address for address, _prefer in config.ntp_servers]
    for address in list(st.peers):
        if address not in wanted:
            del st.peers[address]
            if st.synced_to == address:
                st.synced_to = None
                st.stratum = UNSYNCED
    for address in wanted:
        st.peers.setdefault(address, Peer(address=address))


def _source_address(owner, config, dst: IPv4Address) -> Optional[IPv4Address]:
    if config.ntp_source:
        iface = owner._device.interfaces.get(config.ntp_source)
        if iface is not None and iface.ip_config is not None:
            return iface.ip_config.address
    return None


def run(sim) -> None:
    """
    Lab time passed: every NTP client polls the servers that are due, then
    the simulation delivers the requests and the replies.
    """
    from simulator_core import generic
    from simulator_core.l3 import tcp
    sent = False
    for device_id in sorted(sim.topology.devices):
        owner = _owner(sim, device_id)
        if owner is None or sim.is_offline(device_id) or generic.is_generic(owner._device):
            continue
        config = owner._device.config
        if not config.ntp_servers and "ntp" not in owner.__dict__:
            continue
        st = state(owner)
        _sync_peers(config, st)
        for peer in st.peers.values():
            if peer.next_poll is None:
                peer.next_poll = sim.lab_time
            if sim.lab_time < peer.next_poll:
                continue
            # One request stands for every poll due in this step (Peer.credit).
            polls = int((sim.lab_time - peer.next_poll) // POLL) + 1
            if peer.awaiting:
                peer.good = 0                   # the last request went unanswered
            peer.reach = (peer.reach << min(polls, 8)) & 0xFF
            peer.credit = polls
            peer.awaiting = True
            peer.next_poll += polls * POLL
            if peer.reach == 0 and st.synced_to == peer.address:
                _unsync(sim, owner, st, peer)
            try:
                dst = IPv4Address(peer.address)
            except ValueError:
                continue
            msg = NTPMessage(mode="client", stratum=stratum(owner), transmit=now(sim, owner) + NTP_UNIX)
            if tcp.send(owner, _source_address(owner, config, dst), dst, msg,
                        protocol=IPv4Packet.PROTOCOL_UDP) is None:
                sent = True
    if sent:
        sim.run()


def receive(sim, owner, pkt: IPv4Packet) -> None:
    """An NTP packet for one of this device's addresses."""
    msg = pkt.ntp
    device = getattr(owner, "_device", None)
    if msg is None or device is None:
        return
    config = device.config
    if msg.mode == "client":
        # A server (master, or synchronized itself) answers with its clock.
        if not config.ntp_servers and not is_master(config):
            return                              # NTP is not running here
        ref = reference(owner) or ""
        reply = NTPMessage(mode="server", stratum=stratum(owner),
                           transmit=now(sim, owner) + NTP_UNIX, ref_id=ref)
        from simulator_core.l3 import tcp
        tcp.send(owner, pkt.dst, pkt.src, reply, protocol=IPv4Packet.PROTOCOL_UDP)
        return
    st = state(owner)
    peer = st.peers.get(str(pkt.src))
    if peer is None:
        return
    peer.reach |= (1 << min(peer.credit, 8)) - 1
    peer.awaiting = False
    peer.last_reply = sim.lab_time
    peer.stratum = msg.stratum
    peer.ref_id = msg.ref_id
    peer.offset = (msg.transmit - NTP_UNIX) - now(sim, owner)
    peer.delay = 0.001
    if msg.stratum >= UNSYNCED:
        peer.good = 0
        if st.synced_to == peer.address:
            _unsync(sim, owner, st, peer)
        return
    peer.good += peer.credit
    if peer.good >= SYNC_AFTER:
        _select(sim, owner, st, config)


def _select(sim, owner, st: NtpState, config) -> None:
    """Follow the best peer: preferred first, then the lowest stratum."""
    prefer = {address for address, p in config.ntp_servers if p}
    ready = [p for p in st.peers.values() if p.good >= SYNC_AFTER and p.stratum < UNSYNCED]
    if not ready:
        return
    best = min(ready, key=lambda p: (p.address not in prefer, p.stratum,
                                     [address for address, _ in config.ntp_servers].index(p.address)))
    if is_master(config) and best.stratum + 1 >= config.ntp_master and st.synced_to is None:
        return                                  # our own reference is as good
    first = st.synced_to != best.address
    st.offset += best.offset
    best.offset = 0.0
    st.synced_to = best.address
    st.stratum = best.stratum + 1
    st.authoritative = True
    st.source = "ntp"
    st.last_update = sim.lab_time
    if first:
        sim.log_event(owner._device.id, "NTP", 5, "PEERSYNC", f"NTP synced to peer {best.address}")


def _unsync(sim, owner, st: NtpState, peer: Peer) -> None:
    st.synced_to = None
    st.stratum = UNSYNCED
    sim.log_event(owner._device.id, "NTP", 4, "PEERUNREACH", f"Peer {peer.address} is unreachable")

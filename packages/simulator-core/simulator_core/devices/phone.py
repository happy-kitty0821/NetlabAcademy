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
``H P M``, Device ID ``SEP`` + its MAC) and LLDP (capability T).

With an address, it finds its call server: the TFTP server from DHCP
option 150 names it, the phone registers over Skinny and then keeps alive
(l3/telephony.py, a router running ``telephony-service``).  Its keys
(``offhook``, ``press``, ``answer``, ``onhook``, ...) drive calls; in a
call it sends RTP voice packets straight to the other phone.

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import replace
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Optional

from simulator_core.events import FrameArrival, FrameTransmit
from simulator_core.frames import EthernetFrame, IPv4Packet, VoiceMessage
from simulator_core.l3.telephony import KEEPALIVE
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
#: Seconds before asking the TFTP server or the call server again.
REGISTER_RETRY = 10
#: Register attempts with no answer before going back to TFTP.
REGISTER_TRIES = 3
#: Seconds before trying again after the call server said no.
REJECT_RETRY = 30
#: Unanswered keepalives before the phone registers again.
KEEPALIVES_MISSED = 2
#: Voice packets at the start of a call, then one every RTP_INTERVAL
#: seconds: a sample of the RTP stream, enough to see where it goes.
RTP_BURST = 3
RTP_INTERVAL = 10

#: What the screen says when a call ends or cannot be made.
RELEASE_TEXT = {
    "busy": "Busy", "unassigned number": "Unknown number",
    "not registered": "Number unavailable", "declined": "Call declined",
    "hung up": "Call ended", "call dropped": "Call dropped",
    "trunk unreachable": "Call failed: no route to the far call server",
    "trunk timeout": "Call failed: no answer from the far call server",
    "call failed": "Call failed",
}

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
        # Call server (l3/telephony.py).  reg_state: "no address", "no tftp"
        # (no option 150), "tftp" (asking for the configuration),
        # "registering", "registered" or "rejected".
        self.reg_state = "no address"
        self.reg_reason = ""
        self.reg_misses = 0
        self.tftp_server: Optional[IPv4Address] = None
        self.call_server: Optional[IPv4Address] = None
        self.lines: tuple[tuple[str, str], ...] = ()
        self._reg_next = 0.0
        self._ka_next = 0.0
        self._ka_unanswered = 0
        # The call: call_state is "onhook", "offhook" (waiting for dial
        # tone), "dialing", "ringback", "ringing", "connected" or "failed".
        self._reset_call()
        self.last_dialled = ""
        self.notice = ""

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
        self._lose_server("no address")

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

    # ------------------------------------------------------------------
    # Call server: TFTP, registration and keepalives (l3/telephony.py)
    # ------------------------------------------------------------------

    def _lose_server(self, state: str) -> None:
        """Start over: no call server (no address, no option 150, moved)."""
        if self.call_state != "onhook":
            self._reset_call()
        self.reg_state, self.reg_reason, self.reg_misses = state, "", 0
        self.tftp_server = self.call_server = None
        self.lines = ()

    def voice_tick(self, now: float) -> bool:
        """
        Lab time passed (Simulation.run_phones, after DHCP): ask the TFTP
        server, register, send keepalives and the voice of a call when they
        are due.  True if the phone sent anything.
        """
        if self.dhcp_state() != "bound" or self.dhcp_lease is None:
            if self.reg_state != "no address":
                self._lose_server("no address")
            return False
        servers = self.dhcp_lease.tftp_servers
        if not servers:
            if self.reg_state != "no tftp":
                self._lose_server("no tftp")
            return False
        state = self.reg_state
        if self.tftp_server != servers[0] or (state == "rejected" and now >= self._reg_next):
            self.reg_misses = 0
            return self._ask_tftp(servers[0], now)
        if state == "tftp" and now >= self._reg_next:
            self.reg_misses += 1
            return self._ask_tftp(servers[0], now)
        if state == "registering" and now >= self._reg_next:
            self.reg_misses += 1
            if self.reg_misses >= REGISTER_TRIES:
                self.reg_misses = 0
                return self._ask_tftp(servers[0], now)
            return self._register(now)
        if state != "registered":
            return False
        sent = False
        if now >= self._ka_next:
            if self._ka_unanswered >= KEEPALIVES_MISSED:
                # The call server stopped answering: register again.
                if self.call_state != "onhook":
                    self._reset_call()
                    self.notice = "Call dropped"
                self.reg_misses = 0
                return self._register(now)
            self._ka_unanswered += 1
            self._ka_next = now + KEEPALIVE
            sent = self._send_server(VoiceMessage("keepalive"))
        if self.call_state == "connected" and now >= self._rtp_next:
            self._rtp_next = now + RTP_INTERVAL
            sent = self._send_rtp(1) or sent
        return sent

    def _ask_tftp(self, server: IPv4Address, now: float) -> bool:
        self.tftp_server, self.call_server, self.lines = server, None, ()
        self.reg_state, self._reg_next = "tftp", now + REGISTER_RETRY
        return self._send_to(server, VoiceMessage("tftp_request", mac=self.cisco_mac))

    def _register(self, now: float) -> bool:
        self.reg_state, self._reg_next = "registering", now + REGISTER_RETRY
        return self._send_to(self.call_server, VoiceMessage("register", mac=self.cisco_mac))

    @property
    def cisco_mac(self) -> str:
        raw = self._own_mac().value.replace(":", "").upper()
        return f"{raw[0:4]}.{raw[4:8]}.{raw[8:12]}"

    # ------------------------------------------------------------------
    # The phone's keys (the lab calls these; the simulation runs after)
    # ------------------------------------------------------------------

    def offhook(self) -> bool:
        """Lift the handset (or press Speaker / New call)."""
        if self.call_state == "ringing":
            return self.answer()
        if self.call_state != "onhook":
            return False
        self.notice, self.dialled, self.call_state = "", "", "offhook"
        return self._send_server(VoiceMessage("offhook"))

    def press(self, key: str) -> bool:
        """A key on the keypad; on hook, it lifts the handset first."""
        if len(key) != 1 or key not in "0123456789*#":
            raise ValueError(f"not a keypad key: {key!r}")
        sent = False
        if self.call_state == "onhook":
            sent = self.offhook()
        if self.call_state not in ("offhook", "dialing"):
            return sent
        self.dialled += key
        return self._send_server(VoiceMessage("digit", number=key)) or sent

    def dial(self, number: str) -> bool:
        """Lift the handset and key in *number*."""
        if not number or any(k not in "0123456789*#" for k in number):
            raise ValueError(f"not a number: {number!r}")
        if self.call_state not in ("onhook", "offhook", "dialing") or self.dialled:
            return False
        sent = False
        for key in number:
            sent = self.press(key) or sent
        return sent

    def redial(self) -> bool:
        return bool(self.last_dialled) and self.dial(self.last_dialled)

    def answer(self) -> bool:
        if self.call_state != "ringing":
            return False
        return self._send_server(VoiceMessage("answer", call_id=self.call_id))

    def onhook(self) -> bool:
        """Hang up: end, decline or abandon the call."""
        if self.call_state == "onhook":
            return False
        sent = self._send_server(VoiceMessage("release", call_id=self.call_id))
        was = self.call_state
        self._reset_call()
        self.notice = "Call ended" if was == "connected" else ""
        return sent

    # ------------------------------------------------------------------
    # Messages from the call server and the other phone
    # ------------------------------------------------------------------

    def _handle_ipv4(self, event: FrameArrival, pkt: IPv4Packet) -> None:
        if pkt.voice is None:
            super()._handle_ipv4(event, pkt)
            return
        own = self._own_ip()
        if own is not None and pkt.dst == own:
            self._voice(pkt)

    def _voice(self, pkt: IPv4Packet) -> None:
        msg, now, kind = pkt.voice, self._sim.lab_time, pkt.voice.kind
        if kind == "rtp":
            # The stream from the phone it talks to (across a SIP trunk the
            # two phones' call ids come from different call servers).
            if self.call_state == "connected" and pkt.src == self.peer_ip:
                self.rtp_received += 1
            return
        if kind == "tftp_config":
            if self.reg_state == "tftp" and pkt.src == self.tftp_server and msg.peer:
                self.call_server, self.reg_misses = msg.peer, 0
                self._register(now)
            return
        if pkt.src != self.call_server:
            return
        if kind == "register_ack":
            if self.reg_state == "registering":
                self.reg_state, self.reg_reason, self.reg_misses = "registered", "", 0
                self.lines = msg.lines
                self._ka_unanswered, self._ka_next = 0, now + KEEPALIVE
            return
        if kind == "register_reject":
            if self.reg_state == "registering":
                self.reg_state, self.reg_reason = "rejected", msg.reason
                self._reg_next = now + REJECT_RETRY
            return
        if kind == "reset":
            if self.call_state != "onhook":
                self._reset_call()
            self.reg_misses = 0
            if self.tftp_server is not None:
                self._ask_tftp(self.tftp_server, now)
            return
        if self.reg_state != "registered":
            return
        if kind == "keepalive_ack":
            self._ka_unanswered = 0
        elif kind == "dialtone":
            if self.call_state == "offhook":
                self.call_state = "dialing"
        elif kind == "ring":
            if self.call_state == "onhook":
                self.call_state, self.call_id, self.notice = "ringing", msg.call_id, ""
                self.remote_number, self.remote_name = msg.number, msg.name
        elif kind == "ringback":
            if self.call_state in ("offhook", "dialing"):
                self.call_state, self.call_id = "ringback", msg.call_id
                self.remote_number, self.remote_name = msg.number, msg.name
                self.last_dialled = msg.number
        elif kind == "connect":
            if msg.call_id == self.call_id and self.call_state in ("ringback", "ringing"):
                self.call_state, self.peer_ip, self.connected_at = "connected", msg.peer, now
                self.remote_number, self.remote_name = msg.number, msg.name
                self._rtp_next = now + RTP_INTERVAL
                self._send_rtp(RTP_BURST)
        elif kind == "release":
            self._released(msg)

    def _released(self, msg: VoiceMessage) -> None:
        """The call server ended the call, or would not place it."""
        text = RELEASE_TEXT.get(msg.reason, msg.reason.capitalize())
        if msg.call_id == 0:
            # Dialling failed (unknown number, busy, unregistered).
            if self.call_state in ("offhook", "dialing"):
                self.call_state, self.notice = "failed", text
                self.remote_number, self.last_dialled = msg.number, msg.number
            return
        if msg.call_id != self.call_id:
            return
        if self.call_state == "ringing":
            caller = self.remote_name or self.remote_number
            self._reset_call()
            self.notice = f"Missed call from {caller}"
        elif self.call_state == "connected":
            self._reset_call()
            self.notice = text
        else:
            number = self.remote_number
            self._reset_call()
            self.call_state, self.notice, self.remote_number = "failed", text, number

    # ------------------------------------------------------------------
    # Sending
    # ------------------------------------------------------------------

    def _send_to(self, dst: Optional[IPv4Address], msg: VoiceMessage) -> bool:
        own = self._own_ip()
        if own is None or dst is None:
            return False
        pkt = IPv4Packet(src=own, dst=dst, protocol=msg.ip_protocol, ttl=64, payload=msg)
        return self._send_packet(pkt) is None

    def _send_server(self, msg: VoiceMessage) -> bool:
        if self.reg_state != "registered":
            return False
        return self._send_to(self.call_server, msg)

    def _send_rtp(self, count: int) -> bool:
        sent = False
        for _ in range(count):
            self.rtp_sent += 1
            sent = self._send_to(self.peer_ip, VoiceMessage(
                "rtp", call_id=self.call_id, seq=self.rtp_sent)) or sent
        return sent

    def _reset_call(self) -> None:
        self.call_state = "onhook"
        self.dialled = ""
        self.call_id = 0
        self.remote_number = self.remote_name = ""
        self.peer_ip: Optional[IPv4Address] = None
        self.connected_at: Optional[float] = None
        self.rtp_sent = self.rtp_received = 0
        self._rtp_next = 0.0

    def registration_text(self) -> str:
        """The registration state in words (status screen, console)."""
        state = self.reg_state
        again = f" (tried {self.reg_misses + 1} times)" if self.reg_misses else ""
        if state == "no address":
            return "Not registered: no IP address yet"
        if state == "no tftp":
            return "Not registered: DHCP gave no TFTP server (option 150)"
        if state == "tftp":
            return f"Asking TFTP server {self.tftp_server} for its configuration{again}"
        if state == "registering":
            return f"Registering with {self.call_server}{again}"
        if state == "rejected":
            return f"Registration rejected by {self.call_server}: {self.reg_reason}"
        return f"Registered with {self.call_server}"

    def call_text(self) -> str:
        """The call in words."""
        other = self.remote_name or self.remote_number
        return {
            "offhook": "Off hook, waiting for dial tone",
            "dialing": f"Dialling {self.dialled}".rstrip(),
            "ringback": f"Ringing {other}",
            "ringing": f"Incoming call from {other}",
            "connected": f"Connected to {other}: voice sent {self.rtp_sent}, "
                         f"received {self.rtp_received}",
            "failed": f"{self.notice}: {other}".rstrip(": "),
        }.get(self.call_state, "Idle")

    def screen(self) -> dict:
        """What the phone's screen shows (the lab's phone panel)."""
        return {
            "registration": self.reg_state,
            "registration_text": self.registration_text(),
            "reason": self.reg_reason,
            "attempts": self.reg_misses,
            "tftp_server": str(self.tftp_server) if self.tftp_server else None,
            "call_server": str(self.call_server) if self.call_server else None,
            "lines": [{"number": n, "name": m} for n, m in self.lines],
            "state": self.call_state,
            "dialled": self.dialled,
            "remote_number": self.remote_number,
            "remote_name": self.remote_name,
            "call_id": self.call_id,
            "peer": str(self.peer_ip) if self.peer_ip else None,
            "connected_for": (round(self._sim.lab_time - self.connected_at, 1)
                              if self.connected_at is not None else None),
            "rtp_sent": self.rtp_sent,
            "rtp_received": self.rtp_received,
            "notice": self.notice,
            "last_dialled": self.last_dialled,
        }

"""
simulator_core.l3.telephony
~~~~~~~~~~~~~~~~~~~~~~~~~~~
A call server on a router, as Cisco Unified CME (``telephony-service``)
runs one: IP phones register with it and it connects their calls.

How a phone gets going (devices/phone.py):

1. DHCP gives it an address and option 150, the TFTP server.
2. It asks the TFTP server for its configuration file; a router running
   telephony-service answers with the call server's address (its
   ``ip source-address``).  No telephony-service there: no answer.
3. It registers there over Skinny (SCCP, TCP 2000).  The router takes it
   when the phone's MAC address is an ``ephone`` or, with auto-registration
   on (the default), while there are fewer phones than ``max-ephones``;
   ``auto assign`` then gives it a free directory number (``ephone-dn``).
4. Every KEEPALIVE seconds it sends a keepalive; a phone the router has not
   heard from for EXPIRE seconds is unregistered.

Calls: the phone sends OffHook (the router answers with dial tone) and each
key it presses.  When the digits are a directory number the router rings
the phone with that number and plays ringback to the caller; when nothing
can match it releases the call ("unassigned number").  Answer connects the
two: each phone is told the other's address and they send RTP voice packets
to each other directly, so voice depends on the network between the phones
as much as signalling depends on the path to the router.

Configuration changes reach a registered phone when it registers again
(``restart`` / ``reset`` under ``ephone``, or ``reset all``), as on CME.

A number that is not one of the router's ephone-dns but matches a
``dial-peer voice ... voip`` goes over a SIP trunk to another call server
(l3/sip_trunk.py).

No host I/O, no socket imports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Optional

from simulator_core.frames import IPv4Packet, VoiceMessage
from simulator_core.l3.sip_trunk import SipTrunk, TrunkLeg

if TYPE_CHECKING:
    from simulator_core.devices.router import Router

#: Seconds between a phone's keepalives.
KEEPALIVE = 30
#: Seconds without hearing from a registered phone before it is dropped.
EXPIRE = 3 * KEEPALIVE
#: What a 2911 running CME allows.
MAX_EPHONES = 42
MAX_DN = 150
DEFAULT_PORT = 2000

_MAC_RE = re.compile(r"^[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}$")


def cisco_mac(mac: str) -> Optional[str]:
    """A MAC in Cisco form ("7E41.A2CD.5AC9") from any usual notation."""
    raw = re.sub(r"[.:\-]", "", mac.strip().lower())
    if not re.fullmatch(r"[0-9a-f]{12}", raw):
        return None
    dotted = f"{raw[0:4]}.{raw[4:8]}.{raw[8:12]}"
    return dotted.upper() if _MAC_RE.match(dotted) else None


@dataclass
class EphoneDN:
    """``ephone-dn <tag>``: a directory number (a line)."""
    tag: int
    number: str = ""
    name: str = ""


@dataclass
class Ephone:
    """``ephone <tag>``: a phone, by MAC, and the lines on its buttons."""
    tag: int
    mac: str = ""                                            # Cisco form
    buttons: dict[int, int] = field(default_factory=dict)    # button → DN tag
    # Run time
    ip: Optional[IPv4Address] = None
    registered: bool = False
    last_seen: float = 0.0
    offhook: bool = False
    digits: str = ""
    call_id: Optional[int] = None


@dataclass
class Call:
    id: int
    caller: Optional[int]       # ephone tags (None: across the SIP trunk)
    called: Optional[int]
    caller_dn: Optional[int]    # ephone-dn tags
    called_dn: Optional[int]
    state: str = "alerting"     # trying (INVITE sent) | alerting | connected
    started: float = 0.0
    connected_at: Optional[float] = None
    trunk: Optional[TrunkLeg] = None


class TelephonyService(SipTrunk):
    """``telephony-service`` on one router (see the module docstring)."""

    def __init__(self, router: "Router") -> None:
        self._router = router
        self.enabled = False
        self.max_ephones = 0
        self.max_dn = 0
        self.source_ip: Optional[IPv4Address] = None
        self.port = DEFAULT_PORT
        self.auto_assign: Optional[tuple[int, int]] = None
        self.auto_reg = True
        self.dns: dict[int, EphoneDN] = {}
        self.ephones: dict[int, Ephone] = {}
        self.calls: dict[int, Call] = {}
        self._next_call = 1
        self._init_trunk()

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    @property
    def configured(self) -> bool:
        """Anything to show in the running-config."""
        return self.enabled or bool(self.dns) or bool(self.ephones) or self.trunk_configured

    def disable(self) -> None:
        """``no telephony-service``: every phone loses its registration."""
        for ephone in self.ephones.values():
            self._drop(ephone, "reset")
        self.enabled = False
        self.max_ephones = self.max_dn = 0
        self.source_ip = None
        self.port = DEFAULT_PORT
        self.auto_assign = None
        self.auto_reg = True

    def remove_ephone(self, tag: int) -> None:
        ephone = self.ephones.pop(tag, None)
        if ephone is not None:
            self._drop(ephone, "reset")

    def remove_dn(self, tag: int) -> None:
        self.dns.pop(tag, None)
        for ephone in self.ephones.values():
            for button in [b for b, dn in ephone.buttons.items() if dn == tag]:
                del ephone.buttons[button]

    def restart(self, tag: Optional[int] = None, kind: str = "restart") -> int:
        """``restart`` / ``reset`` one ephone (or all): it registers again."""
        count = 0
        for ephone in self.ephones.values():
            if (tag is None or ephone.tag == tag) and ephone.registered:
                self._drop(ephone, kind)
                count += 1
        return count

    def clear_runtime(self) -> None:
        """A reload: no registrations, no calls."""
        for ephone in self.ephones.values():
            ephone.ip, ephone.registered, ephone.offhook = None, False, False
            ephone.digits, ephone.call_id = "", None
        self.calls.clear()

    def ephone_by_mac(self, mac: str) -> Optional[Ephone]:
        return next((e for e in self.ephones.values() if e.mac == mac), None)

    # ------------------------------------------------------------------
    # What show commands and the lab read
    # ------------------------------------------------------------------

    def lines_of(self, ephone: Ephone) -> list[tuple[int, EphoneDN]]:
        """(button, DN) for each button that has a DN with a number."""
        return [(b, self.dns[dn]) for b, dn in sorted(ephone.buttons.items())
                if dn in self.dns]

    def dn_state(self, tag: int) -> str:
        """IOS ephone-dn state: DOWN, IDLE, SEIZE, ALERTING, RINGING, CONNECTED."""
        owner = next((e for e in self.ephones.values()
                      if tag in e.buttons.values() and e.registered), None)
        if owner is None:
            return "DOWN"
        call = self.calls.get(owner.call_id) if owner.call_id else None
        if call is not None:
            if call.state == "connected":
                return "CONNECTED"
            return "RINGING" if call.called == owner.tag else "ALERTING"
        return "SEIZE" if owner.offhook else "IDLE"

    def registered_count(self) -> int:
        return sum(1 for e in self.ephones.values() if e.registered)

    # ------------------------------------------------------------------
    # Messages from phones
    # ------------------------------------------------------------------

    def receive(self, pkt: IPv4Packet) -> None:
        """A telephony message addressed to one of the router's addresses."""
        msg = pkt.voice
        if msg is None:
            return
        if msg.kind == "tftp_request":
            # The router's TFTP server hands out the phone's configuration
            # file, which names the call server (CME writes these files).
            if self.enabled and self.source_ip is not None:
                self._send(pkt.src, VoiceMessage("tftp_config", mac=msg.mac,
                                                 peer=self.source_ip), src=pkt.dst)
            return
        if msg.kind == "rtp":
            return
        # Skinny: only the source address listens on TCP 2000.
        if not self.enabled or self.source_ip is None or pkt.dst != self.source_ip:
            return
        if msg.kind == "register":
            self._register(pkt.src, msg)
            return
        ephone = next((e for e in self.ephones.values()
                       if e.registered and e.ip == pkt.src), None)
        if ephone is None:
            # Not (or no longer) registered here: tell it to start again.
            if msg.kind != "release":
                self._send(pkt.src, VoiceMessage("reset", reason="not registered"))
            return
        ephone.last_seen = self._now()
        if msg.kind == "keepalive":
            self._send(ephone.ip, VoiceMessage("keepalive_ack"))
        elif msg.kind == "offhook":
            self._offhook(ephone)
        elif msg.kind == "digit":
            self._digit(ephone, msg.number)
        elif msg.kind == "answer":
            self._answer(ephone, msg.call_id)
        elif msg.kind == "release":
            self._hang_up(ephone)

    def _register(self, src: IPv4Address, msg: VoiceMessage) -> None:
        mac = cisco_mac(msg.mac) or msg.mac
        ephone = self.ephone_by_mac(mac)
        if ephone is None:
            if not self.auto_reg:
                self._reject(src, mac, "not configured (no auto-reg-ephone)")
                return
            if len(self.ephones) >= self.max_ephones:
                self._reject(src, mac, f"max-ephones {self.max_ephones} reached")
                return
            tag = next(t for t in range(1, MAX_EPHONES + 2) if t not in self.ephones)
            ephone = self.ephones[tag] = Ephone(tag=tag, mac=mac)
            self._auto_assign(ephone)
        # Registering again (the phone restarted): its old call is gone.
        self._end_call(ephone, "call dropped", tell_self=False)
        ephone.ip, ephone.registered, ephone.last_seen = src, True, self._now()
        ephone.offhook, ephone.digits = False, ""
        lines = tuple((dn.number, dn.name) for _, dn in self.lines_of(ephone) if dn.number)
        self._send(src, VoiceMessage("register_ack", mac=mac, lines=lines))
        self._log("REGISTER", f"ephone-{ephone.tag}:SEP{mac.replace('.', '')} IP:{src} "
                              f"Socket:{ephone.tag} DeviceType:Phone has registered.")

    def _auto_assign(self, ephone: Ephone) -> None:
        if self.auto_assign is None:
            return
        low, high = self.auto_assign
        taken = {dn for e in self.ephones.values() for dn in e.buttons.values()}
        for tag in range(low, high + 1):
            dn = self.dns.get(tag)
            if dn is not None and dn.number and tag not in taken:
                ephone.buttons[1] = tag
                return

    def _reject(self, src: IPv4Address, mac: str, reason: str) -> None:
        self._send(src, VoiceMessage("register_reject", mac=mac, reason=reason))
        self._log("REG_ALARM", f"SEP{mac.replace('.', '')} IP:{src} registration "
                               f"rejected: {reason}.", severity=6)

    # ------------------------------------------------------------------
    # Calls
    # ------------------------------------------------------------------

    def _offhook(self, ephone: Ephone) -> None:
        if ephone.call_id is not None:
            return
        ephone.offhook, ephone.digits = True, ""
        if self.lines_of(ephone):
            self._send(ephone.ip, VoiceMessage("dialtone"))

    def _digit(self, ephone: Ephone, digit: str) -> None:
        if not ephone.offhook or ephone.call_id is not None or not self.lines_of(ephone):
            return
        ephone.digits += digit
        dialled = ephone.digits
        numbers = {tag: dn.number for tag, dn in self.dns.items() if dn.number}
        exact = [tag for tag, n in numbers.items() if n == dialled]
        longer = [tag for tag, n in numbers.items() if n.startswith(dialled) and n != dialled]
        # Numbers on other call servers (dial-peers, l3/sip_trunk.py).
        remote, remote_pending = self.match_dial_peers(dialled)
        if exact and not longer:
            ephone.digits = ""
            self._place_call(ephone, exact[0])
        elif remote and not longer and not remote_pending:
            ephone.digits = ""
            self._place_trunk_call(ephone, remote[0], dialled.rstrip("#"))
        elif not exact and not longer and not remote and not remote_pending:
            ephone.digits = ""
            self._send(ephone.ip, VoiceMessage("release", number=dialled,
                                               reason="unassigned number"))

    def _place_call(self, caller: Ephone, dn_tag: int) -> None:
        caller_dn_tag = self.lines_of(caller)[0][1].tag
        called_dn = self.dns[dn_tag]
        callee = next((e for e in self.ephones.values()
                       if dn_tag in e.buttons.values() and e.registered), None)
        reason = None
        if callee is None:
            reason = "not registered"
        elif callee.tag == caller.tag or callee.call_id is not None or callee.offhook:
            reason = "busy"
        if reason is not None:
            self._send(caller.ip, VoiceMessage("release", number=called_dn.number,
                                               reason=reason))
            return
        call = Call(id=self._next_call, caller=caller.tag, called=callee.tag,
                    caller_dn=caller_dn_tag, called_dn=dn_tag, started=self._now())
        self._next_call += 1
        self.calls[call.id] = call
        caller.call_id = callee.call_id = call.id
        me = self.dns[caller_dn_tag]
        self._send(callee.ip, VoiceMessage("ring", call_id=call.id, number=me.number,
                                           name=me.name))
        self._send(caller.ip, VoiceMessage("ringback", call_id=call.id,
                                           number=called_dn.number, name=called_dn.name))

    def _answer(self, ephone: Ephone, call_id: int) -> None:
        call = self.calls.get(call_id)
        if call is None or call.called != ephone.tag or call.state != "alerting":
            return
        if call.trunk is not None:
            self._trunk_answer(ephone, call)
            return
        caller = self.ephones.get(call.caller)
        if caller is None or not caller.registered:
            self._end_call(ephone, "call dropped")
            return
        call.state, call.connected_at = "connected", self._now()
        ephone.offhook = True
        a, b = self.dns.get(call.caller_dn), self.dns.get(call.called_dn)
        self._send(caller.ip, VoiceMessage("connect", call_id=call.id, peer=ephone.ip,
                                           number=b.number if b else "",
                                           name=b.name if b else ""))
        self._send(ephone.ip, VoiceMessage("connect", call_id=call.id, peer=caller.ip,
                                           number=a.number if a else "",
                                           name=a.name if a else ""))

    def _hang_up(self, ephone: Ephone) -> None:
        """The phone went on hook (or ended / declined the call)."""
        call = self.calls.get(ephone.call_id) if ephone.call_id else None
        reason = "hung up"
        if call is not None and call.state == "alerting" and call.called == ephone.tag:
            reason = "declined"
        self._end_call(ephone, reason, tell_self=False)
        ephone.offhook, ephone.digits = False, ""

    @staticmethod
    def _idle_after_release(call: Call, ephone: Ephone) -> bool:
        """
        A phone told its call is over goes back on hook when it was talking
        or ringing; a caller still hearing ringback keeps its handset up
        (it shows why the call failed until it hangs up).
        """
        return call.state == "connected" or call.called == ephone.tag

    def _end_call(self, ephone: Ephone, reason: str, tell_self: bool = True) -> None:
        """End *ephone*'s call: release both ends (the other with *reason*)."""
        call = self.calls.pop(ephone.call_id, None) if ephone.call_id else None
        ephone.call_id = None
        if call is None:
            return
        if call.trunk is not None:
            self._trunk_end(call, reason)        # the far side is another call server
        other_tag = call.called if call.caller == ephone.tag else call.caller
        other = self.ephones.get(other_tag) if other_tag is not None else None
        if other is not None and other.call_id == call.id:
            other.call_id = None
            if self._idle_after_release(call, other):
                other.offhook = False
            if other.registered:
                self._send(other.ip, VoiceMessage("release", call_id=call.id, reason=reason))
        if tell_self and self._idle_after_release(call, ephone):
            ephone.offhook = False
        if tell_self and ephone.registered:
            self._release_phone(ephone, call, reason)

    # ------------------------------------------------------------------
    # Lab time
    # ------------------------------------------------------------------

    def tick(self, now: float) -> bool:
        """Unregister phones not heard from for EXPIRE seconds; True if it sent."""
        sent = False
        for ephone in self.ephones.values():
            if ephone.registered and now - ephone.last_seen > EXPIRE:
                had_call = ephone.call_id is not None
                self._unregister(ephone, abnormal=True)
                sent = sent or had_call
        return self._trunk_tick(now) or sent

    def _drop(self, ephone: Ephone, kind: str) -> None:
        """Tell a registered phone to register again, and forget it."""
        if ephone.registered and ephone.ip is not None:
            self._send(ephone.ip, VoiceMessage("reset", reason=kind))
        self._unregister(ephone, abnormal=False)

    def _unregister(self, ephone: Ephone, abnormal: bool) -> None:
        if not ephone.registered:
            return
        self._end_call(ephone, "call dropped", tell_self=False)
        how = "abnormally" if abnormal else "normally"
        mnemonic = "UNREGISTER_ABNORMAL" if abnormal else "UNREGISTER_NORMAL"
        self._log(mnemonic, f"ephone-{ephone.tag}:SEP{ephone.mac.replace('.', '')} "
                            f"IP:{ephone.ip} Socket:{ephone.tag} DeviceType:Phone "
                            f"has unregistered {how}.")
        ephone.registered, ephone.offhook, ephone.digits = False, False, ""

    # ------------------------------------------------------------------
    # Plumbing
    # ------------------------------------------------------------------

    def _now(self) -> float:
        return self._router._sim.lab_time

    def _send(self, dst: Optional[IPv4Address], msg: VoiceMessage,
              src: Optional[IPv4Address] = None) -> None:
        if dst is None:
            return
        source = src or self.source_ip
        if source is None:
            return
        self._router._send_routed(IPv4Packet(src=source, dst=dst, protocol=msg.ip_protocol,
                                             ttl=255, payload=msg))

    def _log(self, mnemonic: str, message: str, severity: int = 6) -> None:
        self._router._sim.log_event(self._router.device_id, "IPPHONE", severity,
                                    mnemonic, message)

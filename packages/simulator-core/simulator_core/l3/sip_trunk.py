"""
simulator_core.l3.sip_trunk
~~~~~~~~~~~~~~~~~~~~~~~~~~~
SIP trunks between call servers (l3/telephony.py): a phone on one router
calls a phone on another.

Configuration, as on Cisco CME::

    dial-peer voice 100 voip
     destination-pattern 2...
     session protocol sipv2
     session target ipv4:10.0.0.2

A number a phone dials that is not one of the router's own ephone-dns but
matches a dial-peer's ``destination-pattern`` goes to the dial-peer's
``session target`` over SIP (UDP 5060):

    caller's CME                              called CME
      INVITE (caller, number, caller's phone address) ─────▶
      ◀───── 100 Trying, 180 Ringing        (rings the phone)
      ◀───── 200 OK (called phone's address)  (answered)
      ACK ─────▶
      ... RTP voice goes phone to phone, routed between the two sites ...
      BYE ─────▶ / ◀───── BYE, answered with 200 OK

Failures come back as responses: 404 Not Found (no such number there),
480 Temporarily Unavailable (its phone is not registered), 486 Busy Here,
603 Decline (the called phone declined).  Hanging up while it rings sends
CANCEL (answered with 200 OK and 487 Request Terminated).  An INVITE with no
answer for INVITE_TIMEOUT seconds of lab time fails the call (SIP's Timer B
is 32 seconds; a lab need not wait that long).

Patterns: digits, ``.`` (any digit), ``[1-3]`` / ``[159]`` (one of these),
and a final ``T`` (any number of digits, ended with ``#``).  A dial-peer's
``session protocol`` defaults to H.323, which the simulator does not model:
the trunk needs ``session protocol sipv2``.

Both directions need configuring: each router needs a dial-peer for the
other's numbers.  The SIP source address is the interface towards the far
router, or the one ``bind control source-interface`` names (voice service
voip / sip).

No host I/O, no socket imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Optional

from simulator_core.frames import IPv4Packet, SipMessage, VoiceMessage

if TYPE_CHECKING:
    from simulator_core.l3.telephony import Call, Ephone

#: Seconds of lab time an INVITE waits for an answer.
INVITE_TIMEOUT = 10
CODECS = ("g711ulaw", "g711alaw", "g729r8")
_DIGITS = frozenset("0123456789")


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

def pattern_tokens(pattern: str) -> Optional[list]:
    """A destination-pattern as a list of allowed-character sets (and "T"), or None."""
    out: list = []
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "[":
            end = pattern.find("]", i)
            if end < 0 or end == i + 1:
                return None
            body, chars, j = pattern[i + 1:end], set(), 0
            while j < len(body):
                if j + 2 < len(body) and body[j + 1] == "-":
                    lo, hi = body[j], body[j + 2]
                    if not (lo.isdigit() and hi.isdigit() and lo <= hi):
                        return None
                    chars.update(str(d) for d in range(int(lo), int(hi) + 1))
                    j += 3
                elif body[j].isdigit():
                    chars.add(body[j])
                    j += 1
                else:
                    return None
            out.append(frozenset(chars))
            i = end + 1
        elif c == ".":
            out.append(_DIGITS)
            i += 1
        elif c in "Tt":
            if i != len(pattern) - 1 or not out:
                return None
            out.append("T")
            i += 1
        elif c in "0123456789*#":
            out.append(frozenset(c))
            i += 1
        else:
            return None
    return out or None


def match_pattern(pattern: str, dialled: str) -> Optional[str]:
    """
    "full" when *dialled* is a whole number the pattern matches, "prefix"
    when more digits could still make it match, None when it cannot.
    """
    tokens = pattern_tokens(pattern)
    if tokens is None:
        return None
    variable = tokens[-1] == "T"
    fixed = tokens[:-1] if variable else tokens
    if variable:
        if dialled.endswith("#"):
            body = dialled[:-1]
            if (len(body) > len(fixed)
                    and all(body[i] in fixed[i] for i in range(len(fixed)))
                    and all(ch in _DIGITS for ch in body[len(fixed):])):
                return "full"
            return None
        n = min(len(dialled), len(fixed))
        ok = all(dialled[i] in fixed[i] for i in range(n))
        return "prefix" if ok and all(ch in _DIGITS for ch in dialled[n:]) else None
    if len(dialled) > len(fixed) or not all(dialled[i] in fixed[i] for i in range(len(dialled))):
        return None
    return "full" if len(dialled) == len(fixed) else "prefix"


def explicit_digits(pattern: str) -> int:
    """How specific a pattern is: its fixed digits (more wins)."""
    tokens = pattern_tokens(pattern) or []
    return sum(1 for t in tokens if t != "T" and len(t) == 1)


# ---------------------------------------------------------------------------
# Configuration and call state
# ---------------------------------------------------------------------------

@dataclass
class DialPeer:
    """``dial-peer voice <tag> voip``."""
    tag: int
    pattern: str = ""
    target: Optional[IPv4Address] = None
    protocol: str = "h323"          # "sipv2" once "session protocol sipv2"
    codec: Optional[str] = None     # None = the default (g711ulaw), not shown
    description: str = ""


@dataclass
class TrunkLeg:
    """The far side of a call that crosses a SIP trunk."""
    direction: str                  # "out" (we sent the INVITE) or "in"
    sip_id: str
    peer: IPv4Address               # the other call server
    number: str                     # the far party's number
    name: str = ""
    media: Optional[IPv4Address] = None     # the far phone's address (SDP)
    dial_peer: Optional[int] = None
    ringback_sent: bool = False     # the caller's phone knows the call id


@dataclass
class VoiceServiceConfig:
    """``voice service voip`` and its ``sip`` section."""
    entered: bool = False
    allow: list[str] = field(default_factory=list)     # "sip to sip", ...
    bind_control: Optional[str] = None                 # interface name
    bind_media: Optional[str] = None


class SipTrunk:
    """SIP trunk half of TelephonyService (mixed in; see the module docstring)."""

    def _init_trunk(self) -> None:
        self.dial_peers: dict[int, DialPeer] = {}
        self.voip = VoiceServiceConfig()

    @property
    def trunk_configured(self) -> bool:
        return bool(self.dial_peers) or self.voip.entered

    def match_dial_peers(self, dialled: str) -> tuple[list[DialPeer], bool]:
        """(dial-peers *dialled* fully matches, best first; whether more digits could match one)."""
        full, pending = [], False
        for peer in self.dial_peers.values():
            if not peer.pattern:
                continue
            m = match_pattern(peer.pattern, dialled)
            if m == "full":
                full.append(peer)
            elif m == "prefix":
                pending = True
        full.sort(key=lambda p: (-explicit_digits(p.pattern), p.tag))
        return full, pending

    def trunk_calls(self) -> list["Call"]:
        return [c for c in self.calls.values() if c.trunk is not None]

    # ------------------------------------------------------------------
    # Outgoing
    # ------------------------------------------------------------------

    def _place_trunk_call(self, caller: "Ephone", peer: DialPeer, number: str) -> None:
        from simulator_core.l3.telephony import Call
        if peer.protocol != "sipv2":
            self._router._sim.log_event(
                self._router.device_id, "SIM", 4, "H323",
                f"dial-peer voice {peer.tag} uses H.323 (the default), which the simulator "
                "does not model: add 'session protocol sipv2'.")
            self._send(caller.ip, VoiceMessage("release", number=number, reason="call failed"))
            return
        if peer.target is None:
            self._send(caller.ip, VoiceMessage("release", number=number, reason="call failed"))
            return
        me = self.lines_of(caller)[0][1]
        call = Call(id=self._next_call, caller=caller.tag, called=None, caller_dn=me.tag,
                    called_dn=None, state="trying", started=self._now())
        self._next_call += 1
        source = self._sip_source(peer.target)
        call.trunk = TrunkLeg(direction="out", sip_id=f"{call.id}@{source or 'unknown'}",
                              peer=peer.target, number=number, dial_peer=peer.tag)
        error = self._sip_send(peer.target, SipMessage(
            method="INVITE", call_id=call.trunk.sip_id, from_number=me.number,
            from_name=me.name, to_number=number, media=caller.ip))
        if error is not None:
            self._send(caller.ip, VoiceMessage("release", number=number,
                                               reason="trunk unreachable"))
            return
        self.calls[call.id] = call
        caller.call_id = call.id

    # ------------------------------------------------------------------
    # SIP from the other call server
    # ------------------------------------------------------------------

    def receive_sip(self, pkt: IPv4Packet) -> None:
        msg = pkt.sip
        if msg is None or not self.enabled:
            return
        call = next((c for c in self.trunk_calls() if c.trunk.sip_id == msg.call_id), None)
        if msg.method == "INVITE":
            if call is None:
                self._incoming_invite(pkt.src, msg)
            return
        if msg.method in ("BYE", "CANCEL"):
            if call is None:
                self._sip_send(pkt.src, self._reply(msg, 481))
                return
            self._sip_send(pkt.src, self._reply(msg, 200))
            if msg.method == "CANCEL":
                self._sip_send(pkt.src, self._reply(msg, 487, cseq="INVITE"))
            self._far_end_released(call, "hung up")
            return
        if msg.method == "ACK" or call is None or call.trunk.direction != "out":
            return
        self._response(call, msg)

    def _incoming_invite(self, src: IPv4Address, msg: SipMessage) -> None:
        from simulator_core.l3.telephony import Call
        dn = next((d for d in self.dns.values() if d.number and d.number == msg.to_number), None)
        if dn is None:
            self._sip_send(src, self._reply(msg, 404))
            return
        callee = next((e for e in self.ephones.values()
                       if dn.tag in e.buttons.values() and e.registered), None)
        if callee is None:
            self._sip_send(src, self._reply(msg, 480))
            return
        if callee.call_id is not None or callee.offhook:
            self._sip_send(src, self._reply(msg, 486))
            return
        call = Call(id=self._next_call, caller=None, called=callee.tag, caller_dn=None,
                    called_dn=dn.tag, state="alerting", started=self._now())
        self._next_call += 1
        call.trunk = TrunkLeg(direction="in", sip_id=msg.call_id, peer=src,
                              number=msg.from_number, name=msg.from_name, media=msg.media)
        self.calls[call.id] = call
        callee.call_id = call.id
        self._send(callee.ip, VoiceMessage("ring", call_id=call.id, number=msg.from_number,
                                           name=msg.from_name))
        self._sip_send(src, self._reply(msg, 100))
        self._sip_send(src, self._reply(msg, 180, to_name=dn.name))

    def _response(self, call: "Call", msg: SipMessage) -> None:
        """A response to our INVITE (the call is ours, outgoing)."""
        if msg.cseq != "INVITE":
            return
        trunk = call.trunk
        caller = self.ephones.get(call.caller)
        if msg.status == 180 and call.state == "trying":
            call.state = "alerting"
            trunk.name = msg.to_name
            if caller is not None and caller.registered:
                trunk.ringback_sent = True
                self._send(caller.ip, VoiceMessage("ringback", call_id=call.id,
                                                   number=trunk.number, name=msg.to_name))
        elif msg.status == 200 and call.state in ("trying", "alerting"):
            self._sip_send(trunk.peer, SipMessage(method="ACK", call_id=trunk.sip_id,
                                                  to_number=trunk.number))
            if caller is None or not caller.registered:
                return
            call.state, call.connected_at = "connected", self._now()
            trunk.media, trunk.name = msg.media, msg.to_name or trunk.name
            if not trunk.ringback_sent:
                trunk.ringback_sent = True
                self._send(caller.ip, VoiceMessage("ringback", call_id=call.id,
                                                   number=trunk.number, name=trunk.name))
            self._send(caller.ip, VoiceMessage("connect", call_id=call.id, peer=msg.media,
                                               number=trunk.number, name=trunk.name))
        elif msg.status >= 300:
            self._sip_send(trunk.peer, SipMessage(method="ACK", call_id=trunk.sip_id,
                                                  to_number=trunk.number))
            if msg.status == 487:
                return          # our CANCEL took effect; the call is already gone
            reason = {404: "unassigned number", 480: "not registered", 486: "busy",
                      603: "declined"}.get(msg.status, "call failed")
            self._far_end_released(call, reason)

    def _far_end_released(self, call: "Call", reason: str) -> None:
        """The far call server ended the call (or refused it)."""
        self.calls.pop(call.id, None)
        tag = call.caller if call.trunk.direction == "out" else call.called
        ephone = self.ephones.get(tag)
        if ephone is None or ephone.call_id != call.id:
            return
        ephone.call_id = None
        if self._idle_after_release(call, ephone):
            ephone.offhook = False
        if ephone.registered:
            self._release_phone(ephone, call, reason)

    # ------------------------------------------------------------------
    # Our side answers or ends the call
    # ------------------------------------------------------------------

    def _trunk_answer(self, ephone: "Ephone", call: "Call") -> None:
        """The called phone answered a call that came in over the trunk."""
        call.state, call.connected_at = "connected", self._now()
        ephone.offhook = True
        trunk = call.trunk
        dn = self.dns.get(call.called_dn)
        self._sip_send(trunk.peer, SipMessage(
            status=200, cseq="INVITE", call_id=trunk.sip_id, to_number=dn.number if dn else "",
            to_name=dn.name if dn else "", media=ephone.ip))
        self._send(ephone.ip, VoiceMessage("connect", call_id=call.id, peer=trunk.media,
                                           number=trunk.number, name=trunk.name))

    def _trunk_end(self, call: "Call", reason: str) -> None:
        """Our phone ended a trunk call: tell the far call server."""
        trunk = call.trunk
        if call.state == "connected":
            self._sip_send(trunk.peer, SipMessage(method="BYE", call_id=trunk.sip_id,
                                                  to_number=trunk.number))
        elif trunk.direction == "out":
            self._sip_send(trunk.peer, SipMessage(method="CANCEL", call_id=trunk.sip_id,
                                                  to_number=trunk.number))
        else:
            status = 603 if reason == "declined" else 480
            self._sip_send(trunk.peer, SipMessage(status=status, cseq="INVITE",
                                                  call_id=trunk.sip_id))

    def _release_phone(self, ephone: "Ephone", call: "Call", reason: str) -> None:
        """Tell a phone its call is over (before ringback it has no call id yet)."""
        trunk = call.trunk
        known = trunk is None or trunk.direction == "in" or trunk.ringback_sent
        self._send(ephone.ip, VoiceMessage(
            "release", call_id=call.id if known else 0,
            number=trunk.number if trunk is not None else "", reason=reason))

    def _trunk_tick(self, now: float) -> bool:
        """INVITEs nobody answered fail the call."""
        sent = False
        for call in list(self.trunk_calls()):
            if (call.trunk.direction == "out" and call.state == "trying"
                    and now - call.started > INVITE_TIMEOUT):
                self._far_end_released(call, "trunk timeout")
                sent = True
        return sent

    # ------------------------------------------------------------------
    # Plumbing
    # ------------------------------------------------------------------

    @staticmethod
    def _reply(request: SipMessage, status: int, cseq: Optional[str] = None,
               to_name: str = "") -> SipMessage:
        return SipMessage(status=status, cseq=cseq or request.method, call_id=request.call_id,
                          to_number=request.to_number, to_name=to_name)

    def _sip_source(self, dst: IPv4Address) -> Optional[IPv4Address]:
        """bind control source-interface, else the interface towards *dst*."""
        router = self._router
        if self.voip.bind_control:
            iface = router._device.interfaces.get(self.voip.bind_control)
            if iface is not None and iface.ip_config is not None:
                return iface.ip_config.address
        egress = router._egress_for(dst)
        return None if isinstance(egress, str) else egress.ip_config.address

    def _sip_send(self, dst: IPv4Address, msg: SipMessage) -> Optional[str]:
        """Send SIP to *dst*; why it cannot be sent, or None."""
        source = self._sip_source(dst)
        if source is None:
            return "no route to the destination"
        return self._router._send_routed(IPv4Packet(
            src=source, dst=dst, protocol=IPv4Packet.PROTOCOL_UDP, ttl=255, payload=msg))

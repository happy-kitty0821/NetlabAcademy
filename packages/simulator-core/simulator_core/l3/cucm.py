"""
simulator_core.l3.cucm
~~~~~~~~~~~~~~~~~~~~~~
The CUCM appliance: Cisco Unified Communications Manager on a server of
its own, configured from the web app's CUCM Administration panel (as on a
real CUCM's web pages, not from a CLI).

It runs the same call server as CME on a router (l3/telephony.py, with
its SIP trunks, l3/sip_trunk.py) on the server's single interface:

- **TFTP**: phones find CUCM with DHCP option 150 and fetch their
  configuration from it, which names CUCM as their call server.
- **Phones** (Skinny, TCP 2000) register by MAC.  With **auto-registration**
  on, a phone CUCM has never seen is added with the next free directory
  number in the auto-registration range; with it off, only the phones in
  the phone list may register.
- **Directory numbers** are the lines; each phone has one, on button 1.
- **SIP trunks** reach other call servers (another CUCM, or CME on a
  router): each has a destination address and the **route patterns**
  (``2XXX``, ``[2-3]XXX``, ``9!`` ...) whose calls it carries.  CUCM's
  ``X`` (any digit) becomes a dial-peer's ``.``, and a final ``!`` (more
  digits, ended with ``#``) its ``T``.
- **Reset** sends a phone (or every phone) its new configuration: it
  registers again, as with CUCM's *Apply Config*.

The panel's form and the saved lab state are the same dictionary
(``config()`` / ``configure()``); ``status()`` adds what is registered and
the calls in progress.

No host I/O, no socket imports.
"""

from __future__ import annotations

import re
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Any, Optional

from simulator_core.frames import IPv4Packet
from simulator_core.l3.sip_trunk import DialPeer, pattern_tokens
from simulator_core.l3.telephony import (
    MAX_DN, MAX_EPHONES, Ephone, EphoneDN, TelephonyService, cisco_mac,
)

if TYPE_CHECKING:
    from simulator_core.devices.host import Host

MAX_TRUNKS = 10
MAX_PATTERNS = 10
_NUMBER_RE = re.compile(r"^[0-9]{1,16}$")
_TRUNK_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")


class _HostPort:
    """
    What the call server needs from the device it runs on (a router gives
    it the same names): the simulation, the device, sending a packet it
    originates and the interface towards an address.  On the CUCM server
    every packet leaves its one interface, through the default gateway.
    """

    def __init__(self, host: "Host") -> None:
        self._host = host

    @property
    def _sim(self):
        return self._host._sim

    @property
    def _device(self):
        return self._host._device

    @property
    def device_id(self) -> str:
        return self._host.device_id

    def _send_routed(self, pkt: IPv4Packet) -> Optional[str]:
        return self._host._send_packet(pkt)

    def _egress_for(self, dst: IPv4Address):
        iface = self._host._primary_interface()
        if iface is None or iface.ip_config is None:
            return "no IP address configured"
        return iface


def phone_mac(text: str) -> Optional[str]:
    """A phone's MAC in Cisco form, from ``SEP001E4A000011`` or any usual notation."""
    raw = str(text or "").strip().upper()
    return cisco_mac(raw[3:] if raw.startswith("SEP") else raw)


def route_pattern_to_dial_peer(pattern: str) -> str:
    """CUCM's ``2XXX`` / ``9!`` as a dial-peer destination-pattern (``2...`` / ``9T``)."""
    return pattern.upper().replace("X", ".").replace("!", "T")


class CallManager:
    """CUCM on one server (see the module docstring)."""

    def __init__(self, host: "Host") -> None:
        self._host = host
        self.tel = TelephonyService(_HostPort(host))
        self.tel.enabled = True
        self.tel.max_ephones, self.tel.max_dn = MAX_EPHONES, MAX_DN
        self.tel.auto_reg = False      # unknown phones are handled here (auto-registration)
        self.auto_registration = True
        self.auto_start, self.auto_end = "1000", "1099"
        self.descriptions: dict[str, str] = {}          # MAC -> description
        #: SIP trunks: name -> (destination, [route patterns]).
        self.trunks: dict[str, tuple[IPv4Address, list[str]]] = {}

    # ------------------------------------------------------------------
    # Packets for the server
    # ------------------------------------------------------------------

    def receive(self, pkt: IPv4Packet, own_ip: IPv4Address) -> None:
        """Skinny, TFTP or SIP addressed to the server."""
        self.tel.source_ip = own_ip            # CUCM listens on its own address
        if pkt.sip is not None:
            self.tel.receive_sip(pkt)
            return
        msg = pkt.voice
        if msg is None:
            return
        if msg.kind == "register" and pkt.dst == own_ip:
            mac = cisco_mac(msg.mac) or msg.mac
            if self.tel.ephone_by_mac(mac) is None and not self._auto_register(pkt.src, mac):
                return
        self.tel.receive(pkt)

    def tick(self, now: float, own_ip: Optional[IPv4Address]) -> bool:
        if own_ip is not None:
            self.tel.source_ip = own_ip
        return self.tel.tick(now)

    def _auto_register(self, src: IPv4Address, mac: str) -> bool:
        """A phone CUCM does not know: add it, or refuse it.  True if added."""
        tel = self.tel
        if not self.auto_registration:
            tel._reject(src, mac, "not in the CUCM database (auto-registration is off)")
            return False
        if len(tel.ephones) >= MAX_EPHONES:
            tel._reject(src, mac, f"the CUCM is full ({MAX_EPHONES} phones)")
            return False
        number = self._free_auto_number()
        if number is None:
            tel._reject(src, mac, f"no free number in the auto-registration range "
                                  f"{self.auto_start}-{self.auto_end}")
            return False
        dn = self._dn_for(number) or self._add_dn(number, "")
        if dn is None:
            tel._reject(src, mac, f"the CUCM is full ({MAX_DN} directory numbers)")
            return False
        tag = next(t for t in range(1, MAX_EPHONES + 2) if t not in tel.ephones)
        tel.ephones[tag] = Ephone(tag=tag, mac=mac, buttons={1: dn.tag})
        self.descriptions.setdefault(mac, f"Auto {number}")
        return True

    def _free_auto_number(self) -> Optional[str]:
        width = len(self.auto_start)
        used = {dn.number for dn in self.tel.dns.values()
                if any(dn.tag in e.buttons.values() for e in self.tel.ephones.values())}
        for n in range(int(self.auto_start), int(self.auto_end) + 1):
            number = str(n).zfill(width)
            if number not in used:
                return number
        return None

    # ------------------------------------------------------------------
    # Directory numbers
    # ------------------------------------------------------------------

    def _dn_for(self, number: str) -> Optional[EphoneDN]:
        return next((d for d in self.tel.dns.values() if d.number == number), None)

    def _add_dn(self, number: str, name: str) -> Optional[EphoneDN]:
        tag = next((t for t in range(1, MAX_DN + 1) if t not in self.tel.dns), None)
        if tag is None:
            return None
        dn = self.tel.dns[tag] = EphoneDN(tag=tag, number=number, name=name)
        return dn

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def reset(self, mac: Optional[str] = None) -> int:
        """Reset one phone (by MAC) or all: they register again (Apply Config)."""
        if mac is None:
            return self.tel.restart(kind="reset")
        mac = phone_mac(mac)
        ephone = self.tel.ephone_by_mac(mac) if mac else None
        return self.tel.restart(ephone.tag, "reset") if ephone is not None else 0

    # ------------------------------------------------------------------
    # The panel's form (and the lab's saved state)
    # ------------------------------------------------------------------

    def config(self) -> dict[str, Any]:
        tel = self.tel
        phones = []
        for e in sorted(tel.ephones.values(), key=lambda e: e.tag):
            lines = tel.lines_of(e)
            phones.append({"mac": e.mac, "description": self.descriptions.get(e.mac, ""),
                           "number": lines[0][1].number if lines else ""})
        return {
            "auto_registration": {"enabled": self.auto_registration,
                                  "start": self.auto_start, "end": self.auto_end},
            "directory_numbers": [{"number": d.number, "name": d.name}
                                  for d in sorted(tel.dns.values(), key=lambda d: d.number)],
            "phones": phones,
            "sip_trunks": [{"name": name, "destination": str(dst), "route_patterns": list(pats)}
                           for name, (dst, pats) in sorted(self.trunks.items())],
        }

    def configure(self, data: dict[str, Any]) -> None:
        """
        Replace the configuration with *data* (``config()``'s shape).
        Raises ValueError naming the field when something is invalid;
        nothing changes then.  Registered phones keep their registration;
        a changed line reaches a phone when it is reset.
        """
        auto = data.get("auto_registration") or {}
        auto_on = bool(auto.get("enabled"))
        start = str(auto.get("start") or "").strip()
        end = str(auto.get("end") or "").strip()
        if not _NUMBER_RE.match(start) or not _NUMBER_RE.match(end):
            raise ValueError("Auto-registration: the start and end numbers must be digits.")
        if len(start) != len(end) or int(end) < int(start):
            raise ValueError("Auto-registration: the end number must be after the start "
                             "number, with as many digits.")

        dns: dict[str, str] = {}
        for item in data.get("directory_numbers") or []:
            number = str(item.get("number") or "").strip()
            if not _NUMBER_RE.match(number):
                raise ValueError(f"Directory number {number!r}: use 1-16 digits.")
            if number in dns:
                raise ValueError(f"Directory number {number} is listed twice.")
            dns[number] = str(item.get("name") or "").strip()[:30]
        if len(dns) > MAX_DN:
            raise ValueError(f"At most {MAX_DN} directory numbers.")

        phones: dict[str, tuple[str, str]] = {}
        for item in data.get("phones") or []:
            raw = str(item.get("mac") or "").strip()
            mac = phone_mac(raw)
            if mac is None:
                raise ValueError(f"Phone {raw!r}: the MAC address is not valid "
                                 "(for example 001E.4A00.0011 or SEP001E4A000011).")
            if mac in phones:
                raise ValueError(f"Phone {mac} is listed twice.")
            number = str(item.get("number") or "").strip()
            if number and number not in dns:
                raise ValueError(f"Phone {mac}: directory number {number} is not in the list.")
            if number and number in {n for n, _ in phones.values()}:
                raise ValueError(f"Directory number {number} is on two phones.")
            phones[mac] = (number, str(item.get("description") or "").strip()[:50])
        if len(phones) > MAX_EPHONES:
            raise ValueError(f"At most {MAX_EPHONES} phones.")

        trunks: dict[str, tuple[IPv4Address, list[str]]] = {}
        for item in data.get("sip_trunks") or []:
            name = str(item.get("name") or "").strip()
            if not _TRUNK_NAME_RE.match(name):
                raise ValueError("SIP trunk name: use 1-32 letters, digits, '.', '_' or '-'.")
            if name in trunks:
                raise ValueError(f"SIP trunk {name} is listed twice.")
            try:
                dst = IPv4Address(str(item.get("destination") or "").strip())
            except ValueError:
                raise ValueError(f"SIP trunk {name}: the destination is not an IPv4 address.") \
                    from None
            patterns = [str(p).strip().upper() for p in item.get("route_patterns") or []
                        if str(p).strip()]
            if not patterns:
                raise ValueError(f"SIP trunk {name}: add at least one route pattern.")
            if len(patterns) > MAX_PATTERNS:
                raise ValueError(f"SIP trunk {name}: at most {MAX_PATTERNS} route patterns.")
            for p in patterns:
                if pattern_tokens(route_pattern_to_dial_peer(p)) is None:
                    raise ValueError(f"SIP trunk {name}: route pattern {p!r} is not valid "
                                     "(digits, X for any digit, [1-3], and a final ! for more digits).")
            trunks[name] = (dst, patterns)
        if len(trunks) > MAX_TRUNKS:
            raise ValueError(f"At most {MAX_TRUNKS} SIP trunks.")

        # Valid: apply it.
        tel = self.tel
        self.auto_registration, self.auto_start, self.auto_end = auto_on, start, end
        for tag, dn in list(tel.dns.items()):
            if dn.number not in dns:
                tel.remove_dn(tag)
        for number, name in dns.items():
            dn = self._dn_for(number) or self._add_dn(number, name)
            dn.name = name
        for tag, e in list(tel.ephones.items()):
            if e.mac not in phones:
                tel.remove_ephone(tag)
        for mac, (number, description) in phones.items():
            ephone = tel.ephone_by_mac(mac)
            if ephone is None:
                tag = next(t for t in range(1, MAX_EPHONES + 2) if t not in tel.ephones)
                ephone = tel.ephones[tag] = Ephone(tag=tag, mac=mac)
            dn = self._dn_for(number) if number else None
            ephone.buttons = {1: dn.tag} if dn is not None else {}
        self.descriptions = {mac: d for mac, (_, d) in phones.items()}
        self.trunks = trunks
        tel.dial_peers.clear()
        tag = 1
        for name, (dst, patterns) in sorted(trunks.items()):
            for p in patterns:
                tel.dial_peers[tag] = DialPeer(tag=tag, pattern=route_pattern_to_dial_peer(p),
                                               target=dst, protocol="sipv2",
                                               description=f"SIP trunk {name}")
                tag += 1

    def status(self, own_ip: Optional[IPv4Address]) -> dict[str, Any]:
        """The form plus what is happening: registrations and calls."""
        tel = self.tel
        out = self.config()
        by_mac = {e.mac: e for e in tel.ephones.values()}
        for phone in out["phones"]:
            e = by_mac[phone["mac"]]
            phone["status"] = "registered" if e.registered else "unregistered"
            phone["ip"] = str(e.ip) if e.registered and e.ip else None
            phone["line_state"] = tel.dn_state(e.buttons[1]) if 1 in e.buttons else None
        def number(dn_tag: Optional[int]) -> str:
            dn = tel.dns.get(dn_tag) if dn_tag is not None else None
            return dn.number if dn else ""

        calls = []
        for call in sorted(tel.calls.values(), key=lambda c: c.id):
            if call.trunk is None:
                a, b = number(call.caller_dn), number(call.called_dn)
            elif call.trunk.direction == "out":
                a, b = number(call.caller_dn), call.trunk.number
            else:
                a, b = call.trunk.number, number(call.called_dn)
            trunk = None
            if call.trunk is not None:
                trunk = next((n for n, (d, _) in self.trunks.items() if d == call.trunk.peer),
                             str(call.trunk.peer))
            calls.append({"id": call.id, "calling": a, "called": b, "state": call.state,
                          "trunk": trunk})
        out["server"] = {"address": str(own_ip) if own_ip else None,
                         "registered": tel.registered_count(), "phones": len(tel.ephones),
                         "max_phones": MAX_EPHONES}
        out["calls"] = calls
        return out


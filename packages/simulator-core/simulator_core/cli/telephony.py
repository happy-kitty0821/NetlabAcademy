"""
The call server on a router (Cisco Unified CME): ``telephony-service``,
``ephone-dn`` and ``ephone``, their show commands and running-config lines.
The call server itself is l3/telephony.py.

    (config)# telephony-service
    (config-telephony)# max-ephones 5
    (config-telephony)# max-dn 5
    (config-telephony)# ip source-address 10.150.0.1 port 2000
    (config-telephony)# auto assign 1 to 5
    (config)# ephone-dn 1
    (config-ephone-dn)# number 1001
    (config)# ephone 1
    (config-ephone)# mac-address 7E41.A2CD.5AC9
    (config-ephone)# button 1:1

SIP trunks to other call servers (l3/sip_trunk.py)::

    (config)# voice service voip
    (conf-voi-serv)# allow-connections sip to sip
    (conf-voi-serv)# sip
    (conf-serv-sip)# bind control source-interface GigabitEthernet0/1
    (config)# dial-peer voice 100 voip
    (config-dial-peer)# destination-pattern 2...
    (config-dial-peer)# session protocol sipv2
    (config-dial-peer)# session target ipv4:10.0.0.2
"""

from __future__ import annotations

import re
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.cli.engine import CLIMode, Cmd, _invalid_at
from simulator_core.cli.helpers import _join_iface_tokens, _match_iface
from simulator_core.l3.sip_trunk import CODECS, DialPeer, VoiceServiceConfig, pattern_tokens
from simulator_core.l3.telephony import (
    DEFAULT_PORT, KEEPALIVE, MAX_DN, MAX_EPHONES, Ephone, EphoneDN, TelephonyService, cisco_mac,
)

_NOT_ROUTER = "% Telephony service is supported on routers only."

#: The prompt in each voice sub-mode.
VOICE_PROMPTS = {
    "telephony": "(config-telephony)#",
    "ephone-dn": "(config-ephone-dn)#",
    "ephone": "(config-ephone)#",
    "dial-peer": "(config-dial-peer)#",
    "voice-service": "(conf-voi-serv)#",
    "voice-sip": "(conf-serv-sip)#",
}

MAX_DIAL_PEER = 2147483647
_ALLOW = ("h323", "sip")


def _int(tok: str, low: int, high: int) -> Optional[int]:
    return int(tok) if tok.isdigit() and low <= int(tok) <= high else None


def voice_global_cmds(negate: bool) -> list[Cmd]:
    """``[no] telephony-service | ephone-dn <n> | ephone <n>`` (routers)."""
    if negate:
        return [
            Cmd("telephony-service", "Configure Cisco Unified CME",
                handler=lambda s, t: s._cmd_no_telephony(t)),
            Cmd("ephone-dn", "Configure ephone-dn (directory number)",
                args_hint=f"<1-{MAX_DN}>", handler=lambda s, t: s._cmd_no_ephone_dn(t)),
            Cmd("ephone", "Configure ephone (IP phone)",
                args_hint=f"<1-{MAX_EPHONES}>", handler=lambda s, t: s._cmd_no_ephone(t)),
            Cmd("dial-peer", "Dial plan configuration", children=[
                Cmd("voice", "Voice dial-peer", args_hint=f"<1-{MAX_DIAL_PEER}>",
                    handler=lambda s, t: s._cmd_no_dial_peer(t)),
            ]),
            Cmd("voice", "Global voice configuration", children=[
                Cmd("service", "Voice service", children=[
                    Cmd("voip", "Voice over IP", handler=lambda s, t: s._cmd_no_voice_service(t)),
                ]),
            ]),
        ]
    return [
        Cmd("telephony-service", "Configure Cisco Unified CME",
            handler=lambda s, t: s._cmd_telephony_service(t)),
        Cmd("ephone-dn", "Configure ephone-dn (directory number)",
            args_hint=f"<1-{MAX_DN}>", handler=lambda s, t: s._cmd_ephone_dn(t)),
        Cmd("ephone", "Configure ephone (IP phone)",
            args_hint=f"<1-{MAX_EPHONES}>", handler=lambda s, t: s._cmd_ephone(t)),
        Cmd("dial-peer", "Dial plan configuration", children=[
            Cmd("voice", "Voice dial-peer", args_hint=f"<1-{MAX_DIAL_PEER}> voip",
                handler=lambda s, t: s._cmd_dial_peer(t)),
        ]),
        Cmd("voice", "Global voice configuration", children=[
            Cmd("service", "Voice service", children=[
                Cmd("voip", "Voice over IP (SIP trunks)",
                    handler=lambda s, t: s._cmd_voice_service(t)),
            ]),
        ]),
    ]


def voice_show_cmds() -> list[Cmd]:
    return [
        Cmd("telephony-service", "Cisco Unified CME configuration",
            handler=lambda s, t: s._cmd_show_telephony(t)),
        Cmd("ephone", "IP phone status", handler=lambda s, t: s._cmd_show_ephone(t, False),
            children=[
                Cmd("registered", "Registered phones",
                    handler=lambda s, t: s._cmd_show_ephone(t, True)),
            ]),
        Cmd("ephone-dn", "Directory numbers", children=[
            Cmd("summary", "Summary of all directory numbers",
                handler=lambda s, t: s._cmd_show_ephone_dn(t)),
        ]),
        Cmd("dial-peer", "Dial plan mapping table", children=[
            Cmd("voice", "Voice dial-peers", children=[
                Cmd("summary", "Summary of all voice dial-peers",
                    handler=lambda s, t: s._cmd_show_dial_peers(t)),
            ]),
        ]),
        Cmd("sip-ua", "SIP user agent", children=[
            Cmd("calls", "Calls over SIP trunks", handler=lambda s, t: s._cmd_show_sip_calls(t)),
        ]),
    ]


def telephony_running_config(tel: TelephonyService) -> list[str]:
    """The voice blocks of a router's running-config."""
    lines: list[str] = []
    voip = tel.voip
    if voip.entered:
        lines += ["!", "voice service voip"]
        lines += [f" allow-connections {a}" for a in voip.allow]
        if voip.bind_control or voip.bind_media:
            lines.append(" sip")
            if voip.bind_control:
                lines.append(f"  bind control source-interface {voip.bind_control}")
            if voip.bind_media:
                lines.append(f"  bind media source-interface {voip.bind_media}")
    for tag, peer in sorted(tel.dial_peers.items()):
        lines += ["!", f"dial-peer voice {tag} voip"]
        if peer.description:
            lines.append(f" description {peer.description}")
        if peer.pattern:
            lines.append(f" destination-pattern {peer.pattern}")
        if peer.protocol == "sipv2":
            lines.append(" session protocol sipv2")
        if peer.target is not None:
            lines.append(f" session target ipv4:{peer.target}")
        if peer.codec:
            lines.append(f" codec {peer.codec}")
    if tel.enabled:
        lines += ["!", "telephony-service"]
        if not tel.auto_reg:
            lines.append(" no auto-reg-ephone")
        if tel.max_ephones:
            lines.append(f" max-ephones {tel.max_ephones}")
        if tel.max_dn:
            lines.append(f" max-dn {tel.max_dn}")
        if tel.source_ip is not None:
            lines.append(f" ip source-address {tel.source_ip} port {tel.port}")
        if tel.auto_assign is not None:
            lines.append(f" auto assign {tel.auto_assign[0]} to {tel.auto_assign[1]}")
    for tag, dn in sorted(tel.dns.items()):
        lines += ["!", f"ephone-dn  {tag}"]
        if dn.number:
            lines.append(f" number {dn.number}")
        if dn.name:
            lines.append(f" name {dn.name}")
    for tag, ephone in sorted(tel.ephones.items()):
        lines += ["!", f"ephone  {tag}"]
        if ephone.mac:
            lines.append(f" mac-address {ephone.mac}")
        if ephone.buttons:
            lines.append(" button  " + " ".join(f"{b}:{dn}" for b, dn in
                                                 sorted(ephone.buttons.items())))
    return lines + (["!"] if lines else [])


class TelephonyCommands:
    """Call server commands (mixed into ``CLISession``)."""

    # ------------------------------------------------------------------
    # Entering the sub-modes
    # ------------------------------------------------------------------

    def _tel(self) -> Optional[TelephonyService]:
        router = self._get_router()
        return router.telephony if router is not None else None

    def _cmd_telephony_service(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) > 1:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        tel.enabled = True
        self.mode, self.current_voice = CLIMode.VOICE_CONFIG, ("telephony", 0)
        return ""

    def _cmd_ephone_dn(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) < 2:
            return "% Incomplete command."
        tag = _int(tokens[1], 1, MAX_DN)
        if tag is None:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        if tag not in tel.dns and tag > tel.max_dn:
            return (f"% ephone-dn {tag} exceeds max-dn {tel.max_dn}: "
                    "raise max-dn under telephony-service first.")
        tel.dns.setdefault(tag, EphoneDN(tag=tag))
        self.mode, self.current_voice = CLIMode.VOICE_CONFIG, ("ephone-dn", tag)
        return ""

    def _cmd_ephone(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) < 2:
            return "% Incomplete command."
        tag = _int(tokens[1], 1, MAX_EPHONES)
        if tag is None:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        if tag not in tel.ephones and tag > tel.max_ephones:
            return (f"% ephone {tag} exceeds max-ephones {tel.max_ephones}: "
                    "raise max-ephones under telephony-service first.")
        tel.ephones.setdefault(tag, Ephone(tag=tag))
        self.mode, self.current_voice = CLIMode.VOICE_CONFIG, ("ephone", tag)
        return ""

    def _cmd_no_telephony(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        tel.disable()
        return ""

    def _cmd_no_ephone_dn(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) < 3:
            return "% Incomplete command."
        tag = _int(tokens[2], 1, MAX_DN)
        if tag is None:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        tel.remove_dn(tag)
        return ""

    def _cmd_no_ephone(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) < 3:
            return "% Incomplete command."
        tag = _int(tokens[2], 1, MAX_EPHONES)
        if tag is None:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        tel.remove_ephone(tag)
        return ""

    # ------------------------------------------------------------------
    # The sub-mode trees
    # ------------------------------------------------------------------

    def _voice_tree(self) -> list[Cmd]:
        kind = self.current_voice[0] if self.current_voice else "telephony"
        common = [
            Cmd("do", "To run exec commands in config mode", args_hint="<exec-command>",
                handler=lambda s, t: s._cmd_do(t)),
            Cmd("exit", "Exit from this configuration mode",
                handler=lambda s, t: s._cmd_end(t)),
            Cmd("end", "End and return to privileged EXEC",
                handler=lambda s, t: s._cmd_end(t)),
        ]
        if kind == "dial-peer":
            return [
                Cmd("destination-pattern", "A number pattern this dial-peer reaches",
                    args_hint="WORD", handler=lambda s, t: s._cmd_peer_pattern(t)),
                Cmd("session", "Session configuration", children=[
                    Cmd("protocol", "Session protocol", children=[
                        Cmd("sipv2", "IETF Session Initiation Protocol",
                            handler=lambda s, t: s._cmd_peer_set("protocol", "sipv2")),
                    ]),
                    Cmd("target", "Where calls go: the far call server",
                        args_hint="ipv4:<A.B.C.D>", handler=lambda s, t: s._cmd_peer_target(t)),
                ]),
                Cmd("codec", "Voice codec", children=[
                    Cmd(c, f"{c} codec", handler=lambda s, t, c=c: s._cmd_peer_set("codec", c))
                    for c in CODECS
                ]),
                Cmd("description", "Describe this dial-peer", args_hint="LINE",
                    handler=lambda s, t: s._cmd_peer_description(t)),
                Cmd("no", "Negate a command or set its defaults", children=[
                    Cmd("destination-pattern", "A number pattern this dial-peer reaches",
                        handler=lambda s, t: s._cmd_peer_set("pattern", "")),
                    Cmd("session", "Session configuration", children=[
                        Cmd("protocol", "Session protocol",
                            handler=lambda s, t: s._cmd_peer_set("protocol", "h323")),
                        Cmd("target", "Where calls go",
                            handler=lambda s, t: s._cmd_peer_set("target", None)),
                    ]),
                    Cmd("codec", "Voice codec",
                        handler=lambda s, t: s._cmd_peer_set("codec", None)),
                    Cmd("description", "Describe this dial-peer",
                        handler=lambda s, t: s._cmd_peer_set("description", "")),
                ]),
            ] + common
        if kind == "voice-service":
            return [
                Cmd("allow-connections", "Which calls may connect through this router",
                    args_hint="sip to sip", handler=lambda s, t: s._cmd_voip_allow(t, True)),
                Cmd("sip", "SIP configuration", handler=lambda s, t: s._cmd_voip_sip(t)),
                Cmd("no", "Negate a command or set its defaults", children=[
                    Cmd("allow-connections", "Which calls may connect through this router",
                        args_hint="sip to sip", handler=lambda s, t: s._cmd_voip_allow(t, False)),
                ]),
            ] + common
        if kind == "voice-sip":
            bind = [
                Cmd("control", "SIP signalling", children=[
                    Cmd("source-interface", "The interface SIP is sent from",
                        args_hint="<interface>",
                        handler=lambda s, t: s._cmd_sip_bind(t, "bind_control")),
                ]),
                Cmd("media", "Voice (RTP)", children=[
                    Cmd("source-interface", "The interface voice is sent from",
                        args_hint="<interface>",
                        handler=lambda s, t: s._cmd_sip_bind(t, "bind_media")),
                ]),
            ]
            return [
                Cmd("bind", "Source interface for SIP", children=bind),
                Cmd("no", "Negate a command or set its defaults", children=[
                    Cmd("bind", "Source interface for SIP", children=[
                        Cmd("control", "SIP signalling",
                            handler=lambda s, t: s._cmd_sip_unbind("bind_control")),
                        Cmd("media", "Voice (RTP)",
                            handler=lambda s, t: s._cmd_sip_unbind("bind_media")),
                    ]),
                ]),
            ] + common
        if kind == "ephone-dn":
            return [
                Cmd("number", "Define E.164 telephone number", args_hint="WORD",
                    handler=lambda s, t: s._cmd_dn_number(t)),
                Cmd("name", "Define the name shown to the called phone", args_hint="LINE",
                    handler=lambda s, t: s._cmd_dn_name(t)),
                Cmd("no", "Negate a command or set its defaults", children=[
                    Cmd("number", "Define E.164 telephone number",
                        handler=lambda s, t: s._cmd_dn_clear("number")),
                    Cmd("name", "Define the name shown to the called phone",
                        handler=lambda s, t: s._cmd_dn_clear("name")),
                ]),
            ] + common
        if kind == "ephone":
            return [
                Cmd("mac-address", "Define the MAC address of the IP phone",
                    args_hint="H.H.H", handler=lambda s, t: s._cmd_ephone_mac(t)),
                Cmd("button", "Define button to line (ephone-dn) mapping",
                    args_hint="<button>:<dn> [<button>:<dn> ...]",
                    handler=lambda s, t: s._cmd_ephone_button(t)),
                Cmd("restart", "Restart the phone (it registers again)",
                    handler=lambda s, t: s._cmd_ephone_restart("restart")),
                Cmd("reset", "Reset the phone (it reboots and registers again)",
                    handler=lambda s, t: s._cmd_ephone_restart("reset")),
                Cmd("no", "Negate a command or set its defaults", children=[
                    Cmd("mac-address", "Define the MAC address of the IP phone",
                        handler=lambda s, t: s._cmd_ephone_clear("mac")),
                    Cmd("button", "Define button to line (ephone-dn) mapping",
                        handler=lambda s, t: s._cmd_ephone_clear("buttons")),
                ]),
            ] + common
        return [
            Cmd("max-ephones", "Define the maximum number of IP phones",
                args_hint=f"<1-{MAX_EPHONES}>",
                handler=lambda s, t: s._cmd_tel_max(t, "max_ephones", MAX_EPHONES)),
            Cmd("max-dn", "Define the maximum number of directory numbers",
                args_hint=f"<1-{MAX_DN}>",
                handler=lambda s, t: s._cmd_tel_max(t, "max_dn", MAX_DN)),
            Cmd("ip", "IP settings", children=[
                Cmd("source-address", "Address phones register with (Skinny, TCP 2000)",
                    args_hint="<A.B.C.D> [port <2000-9999>]",
                    handler=lambda s, t: s._cmd_tel_source(t)),
            ]),
            Cmd("auto", "Automatic configuration", children=[
                Cmd("assign", "Give registering phones free ephone-dns",
                    args_hint="<first-dn> to <last-dn>",
                    handler=lambda s, t: s._cmd_tel_auto_assign(t)),
            ]),
            Cmd("auto-reg-ephone", "Let phones with no ephone entry register",
                handler=lambda s, t: s._cmd_tel_auto_reg(True)),
            Cmd("create", "Create configuration files", children=[
                Cmd("cnf-files", "Build the phones' XML configuration files",
                    handler=lambda s, t: ""),
            ]),
            Cmd("reset", "Reset phones (they reboot and register again)", children=[
                Cmd("all", "All phones", handler=lambda s, t: s._cmd_tel_restart_all("reset")),
            ]),
            Cmd("restart", "Restart phones (they register again)", children=[
                Cmd("all", "All phones",
                    handler=lambda s, t: s._cmd_tel_restart_all("restart")),
            ]),
            Cmd("no", "Negate a command or set its defaults", children=[
                Cmd("max-ephones", "Define the maximum number of IP phones",
                    handler=lambda s, t: s._cmd_tel_clear("max_ephones")),
                Cmd("max-dn", "Define the maximum number of directory numbers",
                    handler=lambda s, t: s._cmd_tel_clear("max_dn")),
                Cmd("ip", "IP settings", children=[
                    Cmd("source-address", "Address phones register with",
                        handler=lambda s, t: s._cmd_tel_clear("source_ip")),
                ]),
                Cmd("auto", "Automatic configuration", children=[
                    Cmd("assign", "Give registering phones free ephone-dns",
                        handler=lambda s, t: s._cmd_tel_clear("auto_assign")),
                ]),
                Cmd("auto-reg-ephone", "Let phones with no ephone entry register",
                    handler=lambda s, t: s._cmd_tel_auto_reg(False)),
            ]),
        ] + common

    def _voice_prompt(self) -> str:
        kind = self.current_voice[0] if self.current_voice else "telephony"
        return VOICE_PROMPTS[kind]

    # ------------------------------------------------------------------
    # (config-telephony)#
    # ------------------------------------------------------------------

    def _cmd_tel_max(self, tokens: list[str], attr: str, high: int) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) < 2:
            return "% Incomplete command."
        value = _int(tokens[1], 1, high)
        if value is None:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        setattr(tel, attr, value)
        return ""

    def _cmd_tel_source(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) < 3:
            return "% Incomplete command."
        try:
            address = IPv4Address(tokens[2])
        except ValueError:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        port = DEFAULT_PORT
        if len(tokens) > 3:
            if not "port".startswith(tokens[3].lower()):
                return _invalid_at(" ".join(tokens[:4]), tokens[3])
            if len(tokens) < 5:
                return "% Incomplete command."
            value = _int(tokens[4], 2000, 9999)
            if value is None:
                return _invalid_at(" ".join(tokens[:5]), tokens[4])
            port = value
        if tel.source_ip != address:
            tel.restart()       # phones registered at the old address start again
        tel.source_ip, tel.port = address, port
        return ""

    def _cmd_tel_auto_assign(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) < 5:
            return "% Incomplete command."
        low = _int(tokens[2], 1, MAX_DN)
        if low is None:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        if not "to".startswith(tokens[3].lower()):
            return _invalid_at(" ".join(tokens[:4]), tokens[3])
        high = _int(tokens[4], 1, MAX_DN)
        if high is None or high < low:
            return _invalid_at(" ".join(tokens[:5]), tokens[4])
        tel.auto_assign = (low, high)
        return ""

    def _cmd_tel_auto_reg(self, on: bool) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        tel.auto_reg = on
        return ""

    def _cmd_tel_restart_all(self, kind: str) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        tel.restart(kind=kind)
        self.simulation.run()
        return ""

    def _cmd_tel_clear(self, attr: str) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if attr == "source_ip":
            tel.restart()
            tel.source_ip, tel.port = None, DEFAULT_PORT
            self.simulation.run()
        else:
            setattr(tel, attr, None if attr == "auto_assign" else 0)
        return ""

    # ------------------------------------------------------------------
    # (config-ephone-dn)#
    # ------------------------------------------------------------------

    def _current_dn(self) -> Optional[EphoneDN]:
        tel = self._tel()
        if tel is None or not self.current_voice or self.current_voice[0] != "ephone-dn":
            return None
        return tel.dns.get(self.current_voice[1])

    def _cmd_dn_number(self, tokens: list[str]) -> str:
        dn = self._current_dn()
        if dn is None:
            return "% Not in ephone-dn configuration mode."
        if len(tokens) < 2:
            return "% Incomplete command."
        number = tokens[1]
        if not re.fullmatch(r"[0-9*#]{1,16}", number):
            return _invalid_at(" ".join(tokens[:2]), number)
        tel = self._tel()
        other = next((d for d in tel.dns.values() if d.number == number and d.tag != dn.tag),
                     None)
        if other is not None:
            return f"% Number {number} is already used by ephone-dn {other.tag}."
        dn.number = number
        return ""

    def _cmd_dn_name(self, tokens: list[str]) -> str:
        dn = self._current_dn()
        if dn is None:
            return "% Not in ephone-dn configuration mode."
        if len(tokens) < 2:
            return "% Incomplete command."
        dn.name = " ".join(tokens[1:])[:30]
        return ""

    def _cmd_dn_clear(self, attr: str) -> str:
        dn = self._current_dn()
        if dn is None:
            return "% Not in ephone-dn configuration mode."
        setattr(dn, attr, "")
        return ""

    # ------------------------------------------------------------------
    # (config-ephone)#
    # ------------------------------------------------------------------

    def _current_ephone(self) -> Optional[Ephone]:
        tel = self._tel()
        if tel is None or not self.current_voice or self.current_voice[0] != "ephone":
            return None
        return tel.ephones.get(self.current_voice[1])

    def _cmd_ephone_mac(self, tokens: list[str]) -> str:
        ephone = self._current_ephone()
        if ephone is None:
            return "% Not in ephone configuration mode."
        if len(tokens) < 2:
            return "% Incomplete command."
        mac = cisco_mac(tokens[1]) if tokens[1].count(".") == 2 else None
        if mac is None:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        other = self._tel().ephone_by_mac(mac)
        if other is not None and other.tag != ephone.tag:
            return f"% MAC address {mac} is already used by ephone {other.tag}."
        if ephone.mac != mac and ephone.registered:
            self._tel().restart(ephone.tag)
            self.simulation.run()
        ephone.mac = mac
        return ""

    def _cmd_ephone_button(self, tokens: list[str]) -> str:
        ephone = self._current_ephone()
        if ephone is None:
            return "% Not in ephone configuration mode."
        if len(tokens) < 2:
            return "% Incomplete command."
        tel = self._tel()
        buttons: dict[int, int] = {}
        for i, tok in enumerate(tokens[1:], start=2):
            m = re.fullmatch(r"(\d+):(\d+)", tok)
            if m is None or not 1 <= int(m.group(1)) <= 10:
                return _invalid_at(" ".join(tokens[:i]), tok)
            dn = int(m.group(2))
            if dn not in tel.dns:
                return f"% ephone-dn {dn} is not configured."
            buttons[int(m.group(1))] = dn
        ephone.buttons = buttons
        return ""

    def _cmd_ephone_clear(self, attr: str) -> str:
        ephone = self._current_ephone()
        if ephone is None:
            return "% Not in ephone configuration mode."
        if attr == "mac":
            if ephone.registered:
                self._tel().restart(ephone.tag)
                self.simulation.run()
            ephone.mac = ""
        else:
            ephone.buttons = {}
        return ""

    def _cmd_ephone_restart(self, kind: str) -> str:
        ephone = self._current_ephone()
        if ephone is None:
            return "% Not in ephone configuration mode."
        if not ephone.registered:
            return f"ephone {ephone.tag} is not registered."
        self._tel().restart(ephone.tag, kind)
        self.simulation.run()
        return ""

    # ------------------------------------------------------------------
    # show
    # ------------------------------------------------------------------

    def _cmd_show_telephony(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if not tel.enabled:
            return "telephony-service is not configured."
        lines = [
            "CONFIG (Version=12.1)",
            "=====================",
            "Version 12.1",
            "Cisco Unified Communications Manager Express (NetLab Academy simulator)",
            "",
            (f"ip source-address {tel.source_ip} port {tel.port}" if tel.source_ip
             else "ip source-address is not set: phones cannot register"),
            f"max-ephones {tel.max_ephones}",
            f"max-dn {tel.max_dn}",
            (f"auto assign {tel.auto_assign[0]} to {tel.auto_assign[1]}" if tel.auto_assign
             else "auto assign is not set"),
            f"auto-reg-ephone is {'enabled' if tel.auto_reg else 'disabled'}",
            f"keepalive {KEEPALIVE} seconds",
            f"Number of ephones: {len(tel.ephones)}, registered: {tel.registered_count()}",
            f"Number of ephone-dns: {len(tel.dns)}",
            f"Calls in progress: {len(tel.calls)}",
        ]
        return "\n".join(lines)

    def _cmd_show_ephone(self, tokens: list[str], registered_only: bool) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        out: list[str] = []
        for tag, e in sorted(tel.ephones.items()):
            if registered_only and not e.registered:
                continue
            state = "REGISTERED in SCCP ver 22/17" if e.registered else "UNREGISTERED"
            socket = tag if e.registered else -1
            call = tel.calls.get(e.call_id) if e.call_id else None
            ringing = int(call is not None and call.state == "alerting" and call.called == tag)
            out += [
                "",
                f"ephone-{tag}[{tag - 1}] Mac:{e.mac or '0000.0000.0000'} TCP socket:[{socket}] "
                f"activeLine:{1 if call else 0} {state}",
                f"mediaActive:{int(call is not None and call.state == 'connected')} "
                f"offhook:{int(e.offhook)} ringing:{ringing} reset:0",
                (f"IP:{e.ip} * 8841  keepalive 30 max_line 10" if e.registered
                 else "IP:0.0.0.0 Unknown 0  keepalive 0 max_line 0"),
            ]
            for button, dn in tel.lines_of(e):
                out.append(f"button {button}: dn {dn.tag}  number {dn.number or '-'} "
                           f"CH1   {tel.dn_state(dn.tag)}")
            if e.buttons and not tel.lines_of(e):
                out.append("button: (no configured ephone-dn)")
        return "\n".join(out).lstrip("\n")

    def _cmd_show_ephone_dn(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        rows = [f"{'DN':<5}{'Number':<12}{'Name':<20}{'State':<11}Ephone",
                f"{'-' * 4:<5}{'-' * 10:<12}{'-' * 18:<20}{'-' * 9:<11}------"]
        for tag, dn in sorted(tel.dns.items()):
            owner = next((e.tag for e in tel.ephones.values() if tag in e.buttons.values()), None)
            rows.append(f"{tag:<5}{dn.number or '-':<12}{(dn.name or '-')[:18]:<20}"
                        f"{tel.dn_state(tag):<11}{owner if owner is not None else '-'}")
        return "\n".join(rows)

    def _cmd_show_dial_peers(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        rows = [f"{'TAG':<11}{'TYPE':<6}{'ADMIN':<7}{'OPER':<6}{'DEST-PATTERN':<17}"
                f"{'SESS-TARGET':<22}{'SESS-PROTO':<11}CODEC"]
        for tag, peer in sorted(tel.dial_peers.items()):
            # Like IOS: a voip dial-peer is operationally down until it has
            # both a destination-pattern and a session target.
            oper = "up" if peer.pattern and peer.target is not None else "down"
            target = f"ipv4:{peer.target}" if peer.target is not None else ""
            rows.append(f"{tag:<11}{'voip':<6}{'up':<7}{oper:<6}{peer.pattern:<17}"
                        f"{target:<22}{peer.protocol:<11}{peer.codec or 'g711ulaw'}")
        return "\n".join(rows)

    def _cmd_show_sip_calls(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        calls = tel.trunk_calls()
        out = [f"Total SIP call legs:{len(calls)}"]
        for call in sorted(calls, key=lambda c: c.id):
            trunk = call.trunk
            dn = tel.dns.get(call.caller_dn if trunk.direction == "out" else call.called_dn)
            local = dn.number if dn is not None else "-"
            calling, called = ((local, trunk.number) if trunk.direction == "out"
                               else (trunk.number, local))
            state = {"trying": "STATE_SENT_INVITE", "alerting": "STATE_RECD_PROCEEDING"
                     if trunk.direction == "out" else "STATE_SENT_ALERTING",
                     "connected": "STATE_ACTIVE"}.get(call.state, call.state)
            out += [
                "",
                f"Call {call.id}",
                f"SIP Call ID                : {trunk.sip_id}",
                f"   State of the call       : {state}",
                f"   Direction               : {'Outbound' if trunk.direction == 'out' else 'Inbound'}",
                f"   Calling Number          : {calling}",
                f"   Called Number           : {called}",
                f"   Remote call server      : {trunk.peer}",
                f"   Dial-peer               : {trunk.dial_peer if trunk.dial_peer else '-'}",
                f"   Remote media address    : {trunk.media or '-'}",
            ]
        return "\n".join(out)

    # ------------------------------------------------------------------
    # dial-peer voice <n> voip
    # ------------------------------------------------------------------

    def _cmd_dial_peer(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) < 4:
            return "% Incomplete command."
        tag = _int(tokens[2], 1, MAX_DIAL_PEER)
        if tag is None:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        if len(tokens) > 4:
            return _invalid_at(" ".join(tokens[:5]), tokens[4])
        if not "voip".startswith(tokens[3].lower()):
            if "pots".startswith(tokens[3].lower()):
                return "% Only voip dial-peers are supported (the simulator has no analog ports)."
            return _invalid_at(" ".join(tokens[:4]), tokens[3])
        tel.dial_peers.setdefault(tag, DialPeer(tag=tag))
        self.mode, self.current_voice = CLIMode.VOICE_CONFIG, ("dial-peer", tag)
        return ""

    def _cmd_no_dial_peer(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) < 4:
            return "% Incomplete command."
        tag = _int(tokens[3], 1, MAX_DIAL_PEER)
        if tag is None:
            return _invalid_at(" ".join(tokens[:4]), tokens[3])
        tel.dial_peers.pop(tag, None)
        return ""

    def _current_peer(self) -> Optional[DialPeer]:
        tel = self._tel()
        if tel is None or not self.current_voice or self.current_voice[0] != "dial-peer":
            return None
        return tel.dial_peers.get(self.current_voice[1])

    def _cmd_peer_pattern(self, tokens: list[str]) -> str:
        peer = self._current_peer()
        if peer is None:
            return "% Not in dial-peer configuration mode."
        if len(tokens) < 2:
            return "% Incomplete command."
        if len(tokens) > 2 or pattern_tokens(tokens[1]) is None:
            bad = tokens[2] if len(tokens) > 2 else tokens[1]
            return _invalid_at(" ".join(tokens[:3] if len(tokens) > 2 else tokens), bad)
        peer.pattern = tokens[1].upper() if tokens[1][-1:] in "Tt" else tokens[1]
        return ""

    def _cmd_peer_target(self, tokens: list[str]) -> str:
        peer = self._current_peer()
        if peer is None:
            return "% Not in dial-peer configuration mode."
        if len(tokens) < 3:
            return "% Incomplete command."
        value = tokens[2]
        if not value.lower().startswith("ipv4:"):
            return _invalid_at(" ".join(tokens[:3]), value)
        try:
            peer.target = IPv4Address(value[5:])
        except ValueError:
            return _invalid_at(" ".join(tokens[:3]), value)
        return ""

    def _cmd_peer_description(self, tokens: list[str]) -> str:
        peer = self._current_peer()
        if peer is None:
            return "% Not in dial-peer configuration mode."
        if len(tokens) < 2:
            return "% Incomplete command."
        peer.description = " ".join(tokens[1:])[:64]
        return ""

    def _cmd_peer_set(self, attr: str, value) -> str:
        peer = self._current_peer()
        if peer is None:
            return "% Not in dial-peer configuration mode."
        setattr(peer, attr, value)
        return ""

    # ------------------------------------------------------------------
    # voice service voip / sip
    # ------------------------------------------------------------------

    def _cmd_voice_service(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) > 3:
            return _invalid_at(" ".join(tokens[:4]), tokens[3])
        tel.voip.entered = True
        self.mode, self.current_voice = CLIMode.VOICE_CONFIG, ("voice-service", 0)
        return ""

    def _cmd_no_voice_service(self, tokens: list[str]) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        tel.voip = VoiceServiceConfig()
        return ""

    def _cmd_voip_allow(self, tokens: list[str], on: bool) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        args = tokens[1:] if on else tokens[2:]
        start = len(tokens) - len(args)
        if len(args) < 3:
            return "% Incomplete command."
        words = []
        for i, (tok, choices) in enumerate(zip(args[:3], (_ALLOW, ("to",), _ALLOW))):
            match = [c for c in choices if c.startswith(tok.lower())]
            if len(match) != 1:
                return _invalid_at(" ".join(tokens[:start + i + 1]), tok)
            words.append(match[0])
        if len(args) > 3:
            return _invalid_at(" ".join(tokens[:start + 4]), args[3])
        rule = " ".join(words)
        if on and rule not in tel.voip.allow:
            tel.voip.allow.append(rule)
        elif not on and rule in tel.voip.allow:
            tel.voip.allow.remove(rule)
        return ""

    def _cmd_voip_sip(self, tokens: list[str]) -> str:
        if len(tokens) > 1:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        self.current_voice = ("voice-sip", 0)
        return ""

    def _cmd_sip_bind(self, tokens: list[str], attr: str) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        if len(tokens) < 4:
            return "% Incomplete command."
        joined = _join_iface_tokens(tokens, 3)
        device = self.simulation.topology.devices[self.device_id]
        found = _match_iface(joined[3], list(device.interfaces))
        if len(found) != 1 or len(joined) > 4:
            return _invalid_at(" ".join(tokens), tokens[3])
        setattr(tel.voip, attr, found[0])
        return ""

    def _cmd_sip_unbind(self, attr: str) -> str:
        tel = self._tel()
        if tel is None:
            return _NOT_ROUTER
        setattr(tel.voip, attr, None)
        return ""

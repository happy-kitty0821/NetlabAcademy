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
"""

from __future__ import annotations

import re
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.cli.engine import CLIMode, Cmd, _invalid_at
from simulator_core.l3.telephony import (
    DEFAULT_PORT, KEEPALIVE, MAX_DN, MAX_EPHONES, Ephone, EphoneDN, TelephonyService, cisco_mac,
)

_NOT_ROUTER = "% Telephony service is supported on routers only."

#: The prompt in each voice sub-mode.
VOICE_PROMPTS = {
    "telephony": "(config-telephony)#",
    "ephone-dn": "(config-ephone-dn)#",
    "ephone": "(config-ephone)#",
}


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
        ]
    return [
        Cmd("telephony-service", "Configure Cisco Unified CME",
            handler=lambda s, t: s._cmd_telephony_service(t)),
        Cmd("ephone-dn", "Configure ephone-dn (directory number)",
            args_hint=f"<1-{MAX_DN}>", handler=lambda s, t: s._cmd_ephone_dn(t)),
        Cmd("ephone", "Configure ephone (IP phone)",
            args_hint=f"<1-{MAX_EPHONES}>", handler=lambda s, t: s._cmd_ephone(t)),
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
    ]


def telephony_running_config(tel: TelephonyService) -> list[str]:
    """The voice blocks of a router's running-config."""
    lines: list[str] = []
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

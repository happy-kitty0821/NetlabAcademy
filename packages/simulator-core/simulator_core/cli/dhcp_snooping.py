"""
DHCP snooping, dynamic ARP inspection and ``ip source binding`` (switch),
plus the router's ``ip dhcp relay information trusted | trust-all``.
"""

from __future__ import annotations

from ipaddress import IPv4Address
from typing import Optional

from simulator_core.cli.engine import (
    Cmd, _int_in, _invalid_at, _match, _parse_mac, _parse_vlan_ids, _vlan_arg,
)
from simulator_core.cli.helpers import (
    _cisco_mac, _display_order, _join_iface_tokens, _long_name, _match_iface,
)
from simulator_core.l2.dhcp_snooping import SnoopingBinding
from simulator_core.naming import short_name

_NOT_SWITCH = "% DHCP snooping and ARP inspection are supported on switches only."
_NOT_ROUTER = "% DHCP relay information is supported on routers only."
_VALIDATE = ("dst-mac", "ip", "src-mac")


# ---------------------------------------------------------------------------
# Command trees
# ---------------------------------------------------------------------------

def _snooping_global_tree(negate: bool) -> Cmd:
    on = not negate
    return Cmd("snooping", "DHCP Snooping", handler=lambda s, t: s._cmd_snooping(on), children=[
        Cmd("vlan", "DHCP Snooping vlan", children=[
            _vlan_arg([], handler=lambda s, t: s._cmd_snooping_vlan(t, on))]),
        Cmd("information", "DHCP Snooping information", children=[
            Cmd("option", "DHCP Snooping information option",
                handler=lambda s, t: s._cmd_snooping_option(on, allow=False), children=[
                    Cmd("allow-untrusted", "DHCP Snooping information option allow-untrusted",
                        handler=lambda s, t: s._cmd_snooping_option(on, allow=True)),
                ]),
        ]),
        Cmd("verify", "DHCP snooping verify", children=[
            Cmd("mac-address", "DHCP snooping verify mac-address",
                handler=lambda s, t: s._cmd_snooping_verify(on)),
        ]),
    ])


def _relay_global_tree(negate: bool) -> Cmd:
    on = not negate
    return Cmd("relay", "DHCP relay agent parameters", children=[
        Cmd("information", "DHCP relay agent information option", children=[
            Cmd("trust-all", "Received DHCP packets may contain relay info option with zero giaddr",
                handler=lambda s, t: s._cmd_relay_trust_all(on)),
        ]),
    ])


def _arp_global_tree(negate: bool) -> Cmd:
    on = not negate
    validate = Cmd("validate", "Validate addresses", args_hint="{src-mac | dst-mac | ip} ...",
                   handler=lambda s, t: s._cmd_dai_validate(t, on))
    return Cmd("arp", "IP ARP global configuration", children=[
        Cmd("inspection", "Arp Inspection configuration", children=[
            Cmd("vlan", "Enable/Disable ARP Inspection on vlans", children=[
                _vlan_arg([], handler=lambda s, t: s._cmd_dai_vlan(t, on))]),
            validate,
        ]),
    ])


def _source_binding_tree(negate: bool) -> Cmd:
    on = not negate
    return Cmd("source", "IP source", children=[
        Cmd("binding", "Static IP source binding",
            args_hint="<H.H.H> vlan <1-4094> <A.B.C.D> interface <interface>",
            handler=lambda s, t: s._cmd_source_binding(t, on)),
    ])


def _iface_dhcp_tree(negate: bool) -> Cmd:
    on = not negate
    rate = Cmd("rate", "DHCP snooping rate limit",
               handler=lambda s, t: s._cmd_if_snooping_rate(t, on))
    if on:
        rate = Cmd("rate", "DHCP snooping rate limit", children=[
            Cmd("<1-2048>", "DHCP snooping rate limit", arg=_int_in(1, 2048),
                handler=lambda s, t: s._cmd_if_snooping_rate(t, True))])
    return Cmd("dhcp", "Configure DHCP parameters for this interface", children=[
        Cmd("snooping", "DHCP Snooping", children=[
            Cmd("trust", "DHCP Snooping trust config",
                handler=lambda s, t: s._cmd_if_snooping_trust(on)),
            Cmd("limit", "DHCP Snooping limit", children=[rate]),
        ]),
        Cmd("relay", "DHCP relay agent parameters", children=[
            Cmd("information", "DHCP relay agent information option", children=[
                Cmd("trusted", "Received DHCP packet may contain relay info option with zero giaddr",
                    handler=lambda s, t: s._cmd_if_relay_trusted(on)),
            ]),
        ]),
    ])


def _iface_arp_tree(negate: bool) -> Cmd:
    on = not negate
    if on:
        rate = Cmd("rate", "Rate Limit", children=[
            Cmd("<0-2048>", "Packets per second", arg=_int_in(0, 2048),
                handler=lambda s, t: s._cmd_if_dai_rate(t, True)),
            Cmd("none", "No limit", handler=lambda s, t: s._cmd_if_dai_rate(t, True)),
        ])
    else:
        rate = Cmd("rate", "Rate Limit", handler=lambda s, t: s._cmd_if_dai_rate(t, False))
    return Cmd("arp", "Configure ARP features", children=[
        Cmd("inspection", "Arp Inspection configuration", children=[
            Cmd("trust", "Configure Trust state", handler=lambda s, t: s._cmd_if_dai_trust(on)),
            Cmd("limit", "Configure Rate limit of incoming ARP packets", children=[rate]),
        ]),
    ])


def _show_snooping_tree() -> Cmd:
    return Cmd("snooping", "DHCP snooping", handler=lambda s, t: s._cmd_show_snooping(t),
               children=[Cmd("binding", "Show DHCP snooping binding table",
                             handler=lambda s, t: s._cmd_show_source_binding(t, dhcp_only=True))])


def _show_arp_inspection_tree() -> Cmd:
    return Cmd("inspection", "Show ARP Inspection", handler=lambda s, t: s._cmd_show_dai(t, None),
               children=[
                   Cmd("vlan", "Show ARP Inspection for vlans", children=[
                       _vlan_arg([], handler=lambda s, t: s._cmd_show_dai(t, "vlan"))]),
                   Cmd("interfaces", "Show ARP Inspection interface config",
                       handler=lambda s, t: s._cmd_show_dai_interfaces(t)),
                   Cmd("statistics", "Show ARP Inspection statistics",
                       handler=lambda s, t: s._cmd_show_dai(t, "statistics")),
               ])


def _show_source_tree() -> Cmd:
    return Cmd("source", "IP source information", children=[
        Cmd("binding", "IP source bindings",
            handler=lambda s, t: s._cmd_show_source_binding(t, dhcp_only=False))])


def _clear_snooping_tree() -> Cmd:
    return Cmd("snooping", "DHCP snooping", children=[
        Cmd("binding", "Clear DHCP snooping binding table", args_hint="[*]",
            handler=lambda s, t: s._cmd_clear_snooping_bindings(t))])


def _clear_arp_inspection_tree() -> Cmd:
    return Cmd("arp", "IP ARP", children=[
        Cmd("inspection", "Clear ARP Inspection information", children=[
            Cmd("statistics", "Clear ARP Inspection statistics",
                handler=lambda s, t: s._cmd_clear_dai_stats(t))])])


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

def _vlan_list(vlans) -> str:
    from simulator_core.cli.vlan import VlanCommands
    return VlanCommands._format_vlan_list(sorted(vlans)) if vlans else ""


class DhcpSnoopingCommands:
    """DHCP snooping, DAI and source bindings (mixed into ``CLISession``)."""

    # ── global configuration ───────────────────────────────────────────

    def _cmd_snooping(self, on: bool) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        switch.snooping.enabled = on
        return ""

    def _cmd_snooping_vlan(self, tokens: list[str], on: bool) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        vlans = _parse_vlan_ids(tokens[-1]) or []
        if on:
            switch.snooping.vlans.update(vlans)
        else:
            switch.snooping.vlans.difference_update(vlans)
        return ""

    def _cmd_snooping_option(self, on: bool, allow: bool) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        if allow:
            switch.snooping.allow_untrusted = on
        else:
            switch.snooping.option82 = on
        return ""

    def _cmd_snooping_verify(self, on: bool) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        switch.snooping.verify_mac = on
        return ""

    def _cmd_relay_trust_all(self, on: bool) -> str:
        router = self._get_router()
        if router is None:
            return _NOT_ROUTER
        router.dhcp.relay_trust_all = on
        return ""

    def _cmd_dai_vlan(self, tokens: list[str], on: bool) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        vlans = _parse_vlan_ids(tokens[-1]) or []
        if on:
            switch.dai.vlans.update(vlans)
        else:
            switch.dai.vlans.difference_update(vlans)
        return ""

    def _cmd_dai_validate(self, tokens: list[str], on: bool) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        start = 5 if not on else 4
        args = tokens[start:]
        chosen: set[str] = set()
        for i, tok in enumerate(args):
            found = _match(tok, list(_VALIDATE))
            if len(found) != 1:
                return _invalid_at(" ".join(tokens[:start + i + 1]), tok)
            chosen.add(found[0])
        if on:
            if not chosen:
                return "% Incomplete command."
            switch.dai.validate = chosen
        elif chosen:
            switch.dai.validate -= chosen
        else:
            switch.dai.validate = set()
        return ""

    def _cmd_source_binding(self, tokens: list[str], on: bool) -> str:
        """[no] ip source binding <H.H.H> vlan <1-4094> <A.B.C.D> interface <name>"""
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        start = 4 if on else 5
        args = tokens[start - 1:]
        if len(args) < 6:
            return "% Incomplete command."
        mac = _parse_mac(args[0])
        if mac is None:
            return _invalid_at(" ".join(tokens[:start]), args[0])
        if not "vlan".startswith(args[1].lower()):
            return _invalid_at(" ".join(tokens[:start + 1]), args[1])
        if not args[2].isdigit() or not 1 <= int(args[2]) <= 4094:
            return _invalid_at(" ".join(tokens[:start + 2]), args[2])
        try:
            ip = IPv4Address(args[3])
        except ValueError:
            return _invalid_at(" ".join(tokens[:start + 3]), args[3])
        if not "interface".startswith(args[4].lower()):
            return _invalid_at(" ".join(tokens[:start + 4]), args[4])
        device = self.simulation.topology.devices[self.device_id]
        joined = _join_iface_tokens(args[4:], 1)
        found = _match_iface(joined[1], list(device.interfaces))
        if len(found) != 1:
            return _invalid_at(" ".join(tokens), args[5])
        vlan = int(args[2])
        key = (mac, vlan)
        if on:
            switch.snooping.static[key] = SnoopingBinding(
                mac=mac, ip=ip, vlan=vlan, port=found[0], expires=None, kind="static")
        else:
            switch.snooping.static.pop(key, None)
        return ""

    # ── interface configuration ────────────────────────────────────────

    def _snoop_port(self):
        switch = self._get_switch()
        iface = self._get_current_iface()
        if switch is None or iface is None:
            return None, None
        return switch, self.current_iface

    def _cmd_if_snooping_trust(self, on: bool) -> str:
        switch, port = self._snoop_port()
        if switch is None:
            return _NOT_SWITCH
        (switch.snooping.trusted.add if on else switch.snooping.trusted.discard)(port)
        return ""

    def _cmd_if_snooping_rate(self, tokens: list[str], on: bool) -> str:
        switch, port = self._snoop_port()
        if switch is None:
            return _NOT_SWITCH
        if on:
            switch.snooping.rate_limit[port] = int(tokens[-1])
        else:
            switch.snooping.rate_limit.pop(port, None)
        return ""

    def _cmd_if_relay_trusted(self, on: bool) -> str:
        if self._get_router() is None:
            return _NOT_ROUTER
        iface = self._get_current_iface()
        if iface is None:
            return "% No interface selected."
        iface.dhcp_relay_trusted = on
        return ""

    def _cmd_if_dai_trust(self, on: bool) -> str:
        switch, port = self._snoop_port()
        if switch is None:
            return _NOT_SWITCH
        (switch.dai.trusted.add if on else switch.dai.trusted.discard)(port)
        return ""

    def _cmd_if_dai_rate(self, tokens: list[str], on: bool) -> str:
        switch, port = self._snoop_port()
        if switch is None:
            return _NOT_SWITCH
        if not on:
            switch.dai.rate_limit.pop(port, None)
        elif tokens[-1].lower().startswith("n"):
            switch.dai.rate_limit[port] = None
        else:
            switch.dai.rate_limit[port] = int(tokens[-1])
        return ""

    # ── show ───────────────────────────────────────────────────────────

    def _cmd_show_snooping(self, tokens: list[str]) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        sn = switch.snooping
        operational = [v for v in sorted(sn.vlans) if v in switch.vlans] if sn.enabled else []
        lines = [
            f"Switch DHCP snooping is {'enabled' if sn.enabled else 'disabled'}",
            "Switch DHCP gleaning is disabled",
            "DHCP snooping is configured on following VLANs:",
            _vlan_list(sn.vlans) or "none",
            "DHCP snooping is operational on following VLANs:",
            _vlan_list(operational) or "none",
            "DHCP snooping is configured on the following L3 Interfaces:",
            "",
            f"Insertion of option 82 is {'enabled' if sn.option82 else 'disabled'}",
            "   circuit-id default format: vlan-mod-port",
            f"   remote-id: {_cisco_mac(switch._base_mac)} (MAC)",
            f"Option 82 on untrusted port is {'allowed' if sn.allow_untrusted else 'not allowed'}",
            f"Verification of hwaddr field is {'enabled' if sn.verify_mac else 'disabled'}",
            "Verification of giaddr field is enabled",
            "DHCP snooping trust/rate is configured on the following Interfaces:",
            "",
            "Interface                  Trusted    Allow option    Rate limit (pps)",
            "-----------------------    -------    ------------    ----------------   ",
        ]
        device = self.simulation.topology.devices[self.device_id]
        for name in _display_order(device):
            trusted = sn.is_trusted(name)
            rate = sn.rate_limit.get(name)
            if not trusted and rate is None:
                continue
            allow = "yes" if trusted or sn.allow_untrusted else "no"
            lines.append(f"{_long_name(name):<27}{'yes' if trusted else 'no':<11}{allow:<16}"
                         f"{rate if rate is not None else 'unlimited'}")
            lines.append("  Custom circuit-ids:")
        return "\n".join(lines)

    def _cmd_show_source_binding(self, tokens: list[str], dhcp_only: bool) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        now = self.simulation.lab_time
        rows = [b for b in switch.snooping.all_bindings(now)
                if not dhcp_only or b.kind == "dhcp-snooping"]
        lines = [
            "MacAddress          IpAddress        Lease(sec)  Type           VLAN  Interface",
            "------------------  ---------------  ----------  -------------  ----  --------------------",
        ]
        for b in rows:
            lease = "infinite" if b.expires is None else str(max(0, int(b.expires - now)))
            lines.append(f"{b.mac.upper():<20}{str(b.ip):<17}{lease:<12}{b.kind:<15}"
                         f"{b.vlan:<6}{_long_name(b.port)}")
        lines.append(f"Total number of bindings: {len(rows)}")
        return "\n".join(lines)

    def _cmd_show_dai(self, tokens: list[str], what: Optional[str]) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        dai = switch.dai
        if what == "vlan":
            vlans = _parse_vlan_ids(tokens[-1]) or []
        else:
            vlans = sorted(dai.vlans)
        lines: list[str] = []
        if what != "statistics":
            on = lambda k: "Enabled" if k in dai.validate else "Disabled"  # noqa: E731
            lines += ["",
                      f"Source Mac Validation      : {on('src-mac')}",
                      f"Destination Mac Validation : {on('dst-mac')}",
                      f"IP Address Validation      : {on('ip')}",
                      "",
                      " Vlan     Configuration    Operation   ACL Match          Static ACL",
                      " ----     -------------    ---------   ---------          ----------"]
            for v in vlans:
                enabled = v in dai.vlans
                active = enabled and v in switch.vlans
                lines.append(f" {v:>4}     {'Enabled' if enabled else 'Disabled':<17}"
                             f"{'Active' if active else 'Inactive'}")
            lines += ["",
                      " Vlan     ACL Logging      DHCP Logging      Probe Logging",
                      " ----     -----------      ------------      -------------"]
            lines += [f" {v:>4}     {'Deny':<17}{'Deny':<18}Off" for v in vlans]
            if what == "vlan":
                return "\n".join(lines)
            lines.append("")
        stats = [(v, dai.stats_for(v)) for v in vlans]
        lines += [" Vlan      Forwarded        Dropped     DHCP Drops      ACL Drops",
                  " ----      ---------        -------     ----------      ---------"]
        lines += [f" {v:>4} {s.forwarded:>14} {s.dropped:>14} {s.dhcp_drops:>14} {s.acl_drops:>14}"
                  for v, s in stats]
        lines += ["",
                  " Vlan   DHCP Permits    ACL Permits  Probe Permits   Source MAC Failures",
                  " ----   ------------    -----------  -------------   -------------------"]
        lines += [f" {v:>4} {s.dhcp_permits:>14} {0:>14} {0:>14} {s.src_mac_failures:>21}"
                  for v, s in stats]
        lines += ["",
                  " Vlan   Dest MAC Failures   IP Validation Failures   Invalid Protocol Data",
                  " ----   -----------------   ----------------------   ---------------------"]
        lines += [f" {v:>4} {s.dst_mac_failures:>19} {s.ip_failures:>24} {0:>23}" for v, s in stats]
        return "\n".join(lines)

    def _cmd_show_dai_interfaces(self, tokens: list[str]) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        device = self.simulation.topology.devices[self.device_id]
        lines = [" Interface        Trust State     Rate (pps)    Burst Interval",
                 " ---------------  -----------     ----------    --------------"]
        for name in _display_order(device):
            iface = device.interfaces[name]
            if not (iface.is_physical_switchport or iface.is_port_channel):
                continue
            trusted = switch.dai.is_trusted(name)
            rate = switch.dai.rate_for(name)
            burst = "N/A" if rate is None else "1"
            lines.append(f" {short_name(name):<17}{'Trusted' if trusted else 'Untrusted':<16}"
                         f"{'None' if rate is None else rate:>10}{burst:>18}")
        return "\n".join(lines)

    # ── clear ──────────────────────────────────────────────────────────

    def _cmd_clear_snooping_bindings(self, tokens: list[str]) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        switch.snooping.bindings.clear()
        return ""

    def _cmd_clear_dai_stats(self, tokens: list[str]) -> str:
        switch = self._get_switch()
        if switch is None:
            return _NOT_SWITCH
        switch.dai.stats.clear()
        return ""


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------

def snooping_global_lines(switch) -> list[str]:
    """Global DAI / DHCP snooping lines of a switch, in IOS order."""
    sn, dai = switch.snooping, switch.dai
    lines: list[str] = []
    if dai.vlans:
        lines.append(f"ip arp inspection vlan {_vlan_list(dai.vlans)}")
    if dai.validate:
        lines.append("ip arp inspection validate " + " ".join(
            k for k in ("src-mac", "dst-mac", "ip") if k in dai.validate))
    if lines:
        lines.append("!")
    snoop: list[str] = []
    if sn.vlans:
        snoop.append(f"ip dhcp snooping vlan {_vlan_list(sn.vlans)}")
    if not sn.option82:
        snoop.append("no ip dhcp snooping information option")
    if sn.allow_untrusted:
        snoop.append("ip dhcp snooping information option allow-untrusted")
    if not sn.verify_mac:
        snoop.append("no ip dhcp snooping verify mac-address")
    if sn.enabled:
        snoop.append("ip dhcp snooping")
    for b in sorted(sn.static.values(), key=lambda b: (b.vlan, b.ip)):
        snoop.append(f"ip source binding {_cisco_mac(b.mac)} vlan {b.vlan} {b.ip} "
                     f"interface {short_name(_long_name(b.port))}")
    return lines + snoop


def dai_iface_lines(switch, name: str) -> list[str]:
    """Interface DAI lines (non-default settings); IOS puts them before spanning-tree."""
    lines: list[str] = []
    if switch.dai.is_trusted(name):
        lines.append(" ip arp inspection trust")
    if name in switch.dai.rate_limit:
        rate = switch.dai.rate_limit[name]
        lines.append(f" ip arp inspection limit rate {'none' if rate is None else rate}")
    return lines


def snooping_iface_lines(switch, name: str) -> list[str]:
    """Interface DHCP snooping lines; IOS puts them after spanning-tree."""
    lines: list[str] = []
    if name in switch.snooping.rate_limit:
        lines.append(f" ip dhcp snooping limit rate {switch.snooping.rate_limit[name]}")
    if switch.snooping.is_trusted(name):
        lines.append(" ip dhcp snooping trust")
    return lines

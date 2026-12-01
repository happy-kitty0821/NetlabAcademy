"""
VTP configuration and ``show vtp`` (mixed into ``CLISession``).

    vtp mode server | client | transparent | off     (no vtp mode: server)
    vtp domain <name> | password <pw> | version <1-2> | pruning
    show vtp status | password | counters
"""

from __future__ import annotations

import hashlib

from simulator_core.cli.engine import Cmd, _invalid_at
from simulator_core.l2.vtp import MAX_NORMAL_VLAN, MODE_NAMES

CLIENT_REFUSED = "VTP VLAN configuration not allowed when device is in CLIENT mode."
EXTENDED_REFUSED = ("Failed to create VLANs {vlans}\n"
                    "Extended VLAN(s) not allowed in current VTP mode.")


def _vtp_time(seconds: float) -> str:
    """Lab time as "show vtp status" prints it: ``3-1-93 00:02:10``."""
    from datetime import timedelta
    from simulator_core.l3.dhcp import LAB_EPOCH
    t = LAB_EPOCH + timedelta(seconds=int(seconds))
    return f"{t.month}-{t.day}-{t.year % 100:02d} {t:%H:%M:%S}"


class VtpCommands:
    """VTP (mixed into ``CLISession``)."""

    def _vtp_switch(self):
        switch = self._get_switch()
        return switch

    def _vtp_updater(self, switch) -> str:
        """The management address VTP reports as the updater."""
        device = self.simulation.topology.devices[self.device_id]
        for name, iface in sorted(device.interfaces.items()):
            if iface.is_svi and iface.ip_config is not None:
                return str(iface.ip_config.address)
        return "0.0.0.0"

    # ── Guarding VLAN changes (called around every command) ──────────────────

    def _vtp_after_command(self, before: tuple, revision_before: int, output: str) -> str:
        """
        A command changed the VLAN database: a client refuses it; a server
        refuses extended VLANs, otherwise raises its revision and
        advertises; transparent and off keep the change local.  A change
        that arrived by VTP during the command (its revision changed with
        it, e.g. after "vtp password") is not the student's.
        """
        from simulator_core.cli.engine import CLIMode
        switch = self._get_switch()
        if (switch is None or switch.vlan_database() == before
                or switch.vtp.revision != revision_before):
            return output
        vtp = switch.vtp
        added = sorted(set(switch.vlans) - set(before[0]))
        refused = None
        if vtp.mode == "client":
            refused = CLIENT_REFUSED
        elif vtp.mode == "server" and any(v > MAX_NORMAL_VLAN for v in added):
            extended = [str(v) for v in added if v > MAX_NORMAL_VLAN]
            refused = EXTENDED_REFUSED.format(vlans=",".join(extended))
        if refused is not None:
            switch.load_vlan_database(before)
            if self.mode == CLIMode.VLAN_CONFIG:
                self.mode, self.current_vlan = CLIMode.GLOBAL_CONFIG, None
            self.simulation.refresh_interface_states()
            return refused
        if vtp.mode == "server":
            vtp.revision += 1
            vtp.updater = self._vtp_updater(switch)
            vtp.last_modified = self.simulation.lab_time
            self.simulation.run_vtp()
        return output

    # ── Configuration ────────────────────────────────────────────────────────

    def _cmd_vtp_mode(self, tokens: list[str], mode: str) -> str:
        switch = self._vtp_switch()
        if switch is None:
            return "% VTP is only available on switches."
        vtp = switch.vtp
        if mode in ("transparent", "off") or (mode == "client" and vtp.mode not in ("server",)):
            vtp.revision = 0
        vtp.mode = mode
        self.simulation.run_vtp()
        return f"Setting device to VTP {MODE_NAMES[mode]} mode for VLANS."

    def _cmd_vtp_domain(self, tokens: list[str]) -> str:
        if len(tokens) < 3:
            return "% Incomplete command."
        switch = self._vtp_switch()
        if switch is None:
            return "% VTP is only available on switches."
        name = tokens[2][:32]
        vtp = switch.vtp
        old = vtp.domain or "NULL"
        if name != vtp.domain:
            vtp.domain = name
            vtp.revision = 0            # a new domain starts at revision 0
        self.simulation.run_vtp()
        return f"Changing VTP domain name from {old} to {name}"

    def _cmd_vtp_password(self, tokens: list[str], clear: bool = False) -> str:
        switch = self._vtp_switch()
        if switch is None:
            return "% VTP is only available on switches."
        if clear:
            switch.vtp.password = ""
            self.simulation.run_vtp()
            return "Clearing device VTP password."
        if len(tokens) < 3:
            return "% Incomplete command."
        switch.vtp.password = tokens[2][:64]
        self.simulation.run_vtp()
        return f"Setting device VTP password to {switch.vtp.password}"

    def _cmd_vtp_version(self, tokens: list[str]) -> str:
        if len(tokens) < 3:
            return "% Incomplete command."
        switch = self._vtp_switch()
        if switch is None:
            return "% VTP is only available on switches."
        if tokens[2] not in ("1", "2", "3"):
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        if tokens[2] == "3":
            return "% VTP version 3 is not supported in this simulator (use 1 or 2)."
        switch.vtp.version = int(tokens[2])
        self.simulation.run_vtp()
        return ""

    def _cmd_vtp_pruning(self, tokens: list[str], enabled: bool) -> str:
        switch = self._vtp_switch()
        if switch is None:
            return "% VTP is only available on switches."
        switch.vtp.pruning = enabled
        return "Pruning switched on" if enabled else "Pruning switched off"

    # ── show vtp ─────────────────────────────────────────────────────────────

    def _cmd_show_vtp_status(self, tokens: list[str]) -> str:
        switch = self._vtp_switch()
        if switch is None:
            return "% VTP is only available on switches."
        vtp = switch.vtp
        updater = self._vtp_updater(switch)
        local = (f"Local updater ID is {updater} on interface Vl1 (lowest numbered VLAN interface found)"
                 if updater != "0.0.0.0" else
                 "Local updater ID is 0.0.0.0 (no valid interface found)")
        digits = switch._base_mac.replace(":", "").lower()
        digest = hashlib.md5(
            f"{vtp.domain}|{vtp.password}|{vtp.revision}|{sorted(switch.vlans.items())}".encode()
        ).hexdigest().upper()
        pairs = " ".join("0x" + digest[i:i + 2] for i in range(0, 32, 2))
        return "\n".join([
            "VTP Version capable             : 1 to 2",
            f"VTP version running             : {vtp.version}",
            f"VTP Domain Name                 : {vtp.domain}",
            f"VTP Pruning Mode                : {'Enabled' if vtp.pruning else 'Disabled'}",
            "VTP Traps Generation            : Disabled",
            f"Device ID                       : {'.'.join(digits[i:i + 4] for i in range(0, 12, 4))}",
            f"Configuration last modified by {vtp.updater} at {_vtp_time(vtp.last_modified)}",
            local,
            "",
            "Feature VLAN:",
            "--------------",
            f"VTP Operating Mode                : {MODE_NAMES[vtp.mode]}",
            "Maximum VLANs supported locally   : 255",
            f"Number of existing VLANs          : {len(switch.vlans) + 4}",
            f"Configuration Revision            : {vtp.revision}",
            f"MD5 digest                        : {pairs[:47]}",
            f"                                    {pairs[48:]}",
        ])

    def _cmd_show_vtp_password(self, tokens: list[str]) -> str:
        switch = self._vtp_switch()
        if switch is None:
            return "% VTP is only available on switches."
        if not switch.vtp.password:
            return "The VTP password is not configured."
        return f"VTP Password: {switch.vtp.password}"

    def _cmd_show_vtp_counters(self, tokens: list[str]) -> str:
        switch = self._vtp_switch()
        if switch is None:
            return "% VTP is only available on switches."
        vtp = switch.vtp
        return "\n".join([
            "VTP statistics:",
            f"Summary advertisements received    : {vtp.summary_in}",
            f"Subset advertisements received     : {vtp.subset_in}",
            "Request advertisements received    : 0",
            f"Summary advertisements transmitted : {vtp.summary_out}",
            f"Subset advertisements transmitted  : {vtp.subset_out}",
            "Request advertisements transmitted : 0",
            "Number of config revision errors   : 0",
            "Number of config digest errors     : 0",
            "Number of V1 summary errors        : 0",
        ])


def vtp_running_config(switch) -> list[str]:
    """
    VTP in the running-config.  Server and client settings live in vlan.dat
    only; a transparent (or off) switch shows its mode, domain and VLANs.
    """
    vtp = switch.vtp
    if vtp.mode not in ("transparent", "off"):
        return []
    lines = []
    if vtp.domain:
        lines.append(f"vtp domain {vtp.domain}")
    lines += [f"vtp mode {vtp.mode}", "!"]
    for vid in sorted(switch.vlans):
        if vid == 1:
            continue
        lines.append(f"vlan {vid}")
        name = switch.vlans[vid]
        if name and name != f"VLAN{vid:04d}":
            lines.append(f" name {name}")
        if vid in switch._vlan_suspended:
            lines.append(" state suspend")
        if vid in switch._vlan_shut:
            lines.append(" shutdown")
        lines.append("!")
    return lines


# ── Command trees ────────────────────────────────────────────────────────────

def vtp_global_tree() -> Cmd:
    return Cmd("vtp", "Configure global VTP state", children=[
        Cmd("mode", "Configure VTP device mode", children=[
            Cmd(m, f"Set the device to {MODE_NAMES[m]} mode.",
                handler=(lambda mode: lambda s, t: s._cmd_vtp_mode(t, mode))(m))
            for m in ("server", "client", "transparent", "off")
        ]),
        Cmd("domain", "Set the name of the VTP administrative domain.", args_hint="<WORD>",
            handler=lambda s, t: s._cmd_vtp_domain(t)),
        Cmd("password", "Set the password for the VTP administrative domain.", args_hint="<WORD>",
            handler=lambda s, t: s._cmd_vtp_password(t)),
        Cmd("version", "Set the administrative domain to VTP version", args_hint="<1-3>",
            handler=lambda s, t: s._cmd_vtp_version(t)),
        Cmd("pruning", "Set the administrative domain to permit pruning",
            handler=lambda s, t: s._cmd_vtp_pruning(t, True)),
    ])


def no_vtp_global_tree() -> Cmd:
    return Cmd("vtp", "Configure global VTP state", children=[
        Cmd("mode", "Reset to server mode", handler=lambda s, t: s._cmd_vtp_mode(t, "server")),
        Cmd("password", "Clear the VTP password", handler=lambda s, t: s._cmd_vtp_password(t, clear=True)),
        Cmd("pruning", "Disable pruning", handler=lambda s, t: s._cmd_vtp_pruning(t, False)),
        Cmd("version", "Back to version 1", handler=lambda s, t: s._cmd_vtp_version(["vtp", "version", "1"])),
    ])


def show_vtp_tree() -> Cmd:
    return Cmd("vtp", "VTP information", children=[
        Cmd("status", "VTP domain status", handler=lambda s, t: s._cmd_show_vtp_status(t)),
        Cmd("password", "VTP password", handler=lambda s, t: s._cmd_show_vtp_password(t)),
        Cmd("counters", "VTP statistics", handler=lambda s, t: s._cmd_show_vtp_counters(t)),
    ])

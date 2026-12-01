"""
LLDP configuration and ``show lldp`` (mixed into ``CLISession``).

    lldp run | timer <5-65534> | holdtime <0-65535> | reinit <2-5>
    interface: [no] lldp transmit | receive
    show lldp [neighbors [detail] | interface [<if>] | traffic]
    clear lldp table | counters
"""

from __future__ import annotations

from simulator_core.cli.engine import Cmd, _invalid_at
from simulator_core.l2.lldp import DEFAULT_HOLDTIME, DEFAULT_REINIT, DEFAULT_TIMER
from simulator_core.naming import short_name

_CAPABILITY_CODES = (
    "Capability codes:\n"
    "    (R) Router, (B) Bridge, (T) Telephone, (C) DOCSIS Cable Device\n"
    "    (W) WLAN Access Point, (P) Repeater, (S) Station, (O) Other"
)

_NOT_ENABLED = "% LLDP is not enabled"


class LldpCommands:
    """LLDP (mixed into ``CLISession``)."""

    def _lldp(self):
        switch = self._get_switch()
        if switch is not None:
            return switch.lldp
        router = self._get_router()
        return router.lldp if router is not None else None

    # ── Global configuration ─────────────────────────────────────────────────

    def _cmd_lldp_run(self, tokens: list[str], enabled: bool) -> str:
        lldp = self._lldp()
        if lldp is None:
            return "% LLDP is not supported on this device."
        lldp.enabled = enabled
        if not enabled:
            lldp.clear()
        return ""

    def _cmd_lldp_value(self, tokens: list[str], attr: str, low: int, high: int) -> str:
        # tokens: ['lldp', '<timer|holdtime|reinit>', '<value>']
        if len(tokens) < 3:
            return "% Incomplete command."
        lldp = self._lldp()
        if lldp is None:
            return "% LLDP is not supported on this device."
        if not tokens[2].isdigit() or not low <= int(tokens[2]) <= high:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        setattr(lldp, attr, int(tokens[2]))
        return ""

    def _cmd_no_lldp_value(self, tokens: list[str], attr: str, default: int) -> str:
        lldp = self._lldp()
        if lldp is not None:
            setattr(lldp, attr, default)
        return ""

    # ── Interface configuration ──────────────────────────────────────────────

    def _cmd_lldp_iface(self, tokens: list[str], attr: str, value: bool) -> str:
        iface = self._get_current_iface()
        if iface is None:
            return "% No interface selected."
        for name in self.current_range or [iface.name]:
            target = self.simulation.topology.devices[self.device_id].interfaces.get(name)
            if target is not None:
                setattr(target, attr, value)
        return ""

    # ── show / clear ─────────────────────────────────────────────────────────

    def _cmd_show_lldp(self, tokens: list[str]) -> str:
        lldp = self._lldp()
        if lldp is None:
            return "% LLDP is not supported on this device."
        if not lldp.enabled:
            return _NOT_ENABLED
        return (
            "\nGlobal LLDP Information:\n"
            "    Status: ACTIVE\n"
            f"    LLDP advertisements are sent every {lldp.timer} seconds\n"
            f"    LLDP hold time advertised is {lldp.holdtime} seconds\n"
            f"    LLDP interface reinitialisation delay is {lldp.reinit} seconds"
        )

    def _cmd_show_lldp_neighbors(self, tokens: list[str]) -> str:
        lldp = self._lldp()
        if lldp is None:
            return "% LLDP is not supported on this device."
        if not lldp.enabled:
            return _NOT_ENABLED
        now = self.simulation.lab_time
        rows = [
            f"{entry.system_name[:20]:<20}{short_name(port):<15}{lldp.remaining(port, now):<11}"
            f"{','.join(entry.capabilities):<16}{entry.port_id}"
            for port, entry in lldp.neighbors()
        ]
        return "\n".join([
            _CAPABILITY_CODES, "",
            f"{'Device ID':<20}{'Local Intf':<15}{'Hold-time':<11}{'Capability':<16}Port ID",
            *rows, "", f"Total entries displayed: {len(rows)}",
        ])

    def _cmd_show_lldp_neighbors_detail(self, tokens: list[str]) -> str:
        lldp = self._lldp()
        if lldp is None:
            return "% LLDP is not supported on this device."
        if not lldp.enabled:
            return _NOT_ENABLED
        now = self.simulation.lab_time
        blocks = []
        for port, entry in lldp.neighbors():
            caps = ",".join(entry.capabilities)
            blocks.append("\n".join([
                "------------------------------------------------",
                f"Local Intf: {short_name(port)}",
                f"Chassis id: {entry.chassis_id}",
                f"Port id: {entry.port_id}",
                f"Port Description: {entry.port_description}",
                f"System Name: {entry.system_name}",
                "",
                "System Description: ",
                entry.system_description,
                "",
                f"Time remaining: {lldp.remaining(port, now)} seconds",
                f"System Capabilities: {caps}",
                f"Enabled Capabilities: {caps}",
                "Management Addresses:",
                f"    IP: {entry.mgmt_ip}" if entry.mgmt_ip else "    - not advertised",
                "Auto Negotiation - supported, enabled",
                "Vlan ID: - not advertised",
            ]))
        return "\n".join(blocks + ["", f"Total entries displayed: {len(blocks)}"])

    def _cmd_show_lldp_interface(self, tokens: list[str]) -> str:
        lldp = self._lldp()
        if lldp is None:
            return "% LLDP is not supported on this device."
        if not lldp.enabled:
            return _NOT_ENABLED
        device = self.simulation.topology.devices[self.device_id]
        wanted = None
        if len(tokens) > 3:
            from simulator_core.cli.helpers import _match_iface
            matches = _match_iface("".join(tokens[3:]), list(device.interfaces))
            if len(matches) != 1:
                return _invalid_at(" ".join(tokens[:4]), tokens[3])
            wanted = matches[0]
        lines = []
        for name, iface in device.interfaces.items():
            if iface.is_svi or iface.is_loopback or iface.is_subinterface or iface.is_port_channel:
                continue
            if wanted is not None and name != wanted:
                continue
            from simulator_core.naming import long_name
            lines += [
                f"\n{long_name(name)}:",
                f"    Tx: {'enabled' if iface.lldp_transmit else 'disabled'}",
                f"    Rx: {'enabled' if iface.lldp_receive else 'disabled'}",
                "    Tx state: IDLE",
                f"    Rx state: {'WAIT FOR FRAME' if iface.lldp_receive else 'INIT'}",
            ]
        return "\n".join(lines)

    def _cmd_show_lldp_traffic(self, tokens: list[str]) -> str:
        lldp = self._lldp()
        if lldp is None:
            return "% LLDP is not supported on this device."
        if not lldp.enabled:
            return _NOT_ENABLED
        return "\n".join([
            "", "LLDP traffic statistics: ",
            f"    Total frames out: {lldp.frames_out}",
            f"    Total entries aged: {lldp.entries_aged}",
            f"    Total frames in: {lldp.frames_in}",
            "    Total frames received in error: 0",
            "    Total frames discarded: 0",
            "    Total TLVs discarded: 0",
            "    Total TLVs unrecognized: 0",
        ])

    def _cmd_clear_lldp(self, tokens: list[str], what: str) -> str:
        lldp = self._lldp()
        if lldp is None:
            return "% LLDP is not supported on this device."
        lldp.clear() if what == "table" else lldp.clear_counters()
        return ""


# ── Command trees ────────────────────────────────────────────────────────────

def lldp_global_tree() -> Cmd:
    return Cmd("lldp", "Global LLDP configuration subcommands", children=[
        Cmd("run", "Enable LLDP", handler=lambda s, t: s._cmd_lldp_run(t, True)),
        Cmd("timer", "Specify the rate at which LLDP packets are sent (in sec)",
            args_hint="<5-65534>", handler=lambda s, t: s._cmd_lldp_value(t, "timer", 5, 65534)),
        Cmd("holdtime", "Specify the holdtime (in sec) to be sent in packets",
            args_hint="<0-65535>", handler=lambda s, t: s._cmd_lldp_value(t, "holdtime", 0, 65535)),
        Cmd("reinit", "Delay (in sec) for LLDP initialization on any interface",
            args_hint="<2-5>", handler=lambda s, t: s._cmd_lldp_value(t, "reinit", 2, 5)),
    ])


def no_lldp_global_tree() -> Cmd:
    return Cmd("lldp", "Global LLDP configuration subcommands", children=[
        Cmd("run", "Disable LLDP", handler=lambda s, t: s._cmd_lldp_run(t, False)),
        Cmd("timer", "Restore the default rate (30 s)",
            handler=lambda s, t: s._cmd_no_lldp_value(t, "timer", DEFAULT_TIMER)),
        Cmd("holdtime", "Restore the default holdtime (120 s)",
            handler=lambda s, t: s._cmd_no_lldp_value(t, "holdtime", DEFAULT_HOLDTIME)),
        Cmd("reinit", "Restore the default delay (2 s)",
            handler=lambda s, t: s._cmd_no_lldp_value(t, "reinit", DEFAULT_REINIT)),
    ])


def lldp_iface_tree(negate: bool) -> Cmd:
    value = not negate
    return Cmd("lldp", "LLDP interface subcommands", children=[
        Cmd("transmit", "Enable LLDP transmission on interface",
            handler=lambda s, t: s._cmd_lldp_iface(t, "lldp_transmit", value)),
        Cmd("receive", "Enable LLDP reception on interface",
            handler=lambda s, t: s._cmd_lldp_iface(t, "lldp_receive", value)),
    ])


def show_lldp_tree() -> Cmd:
    return Cmd("lldp", "LLDP information", children=[
        Cmd("neighbors", "LLDP neighbor entries", children=[
            Cmd("detail", "Show detailed information",
                handler=lambda s, t: s._cmd_show_lldp_neighbors_detail(t)),
        ], handler=lambda s, t: s._cmd_show_lldp_neighbors(t)),
        Cmd("interface", "LLDP interface status and configuration", args_hint="[<interface>]",
            handler=lambda s, t: s._cmd_show_lldp_interface(t)),
        Cmd("traffic", "LLDP statistics", handler=lambda s, t: s._cmd_show_lldp_traffic(t)),
    ], handler=lambda s, t: s._cmd_show_lldp(t))


def clear_lldp_tree() -> Cmd:
    return Cmd("lldp", "Clear LLDP information", children=[
        Cmd("table", "Clear the LLDP neighbor table", handler=lambda s, t: s._cmd_clear_lldp(t, "table")),
        Cmd("counters", "Clear the LLDP traffic counters",
            handler=lambda s, t: s._cmd_clear_lldp(t, "counters")),
    ])

"""
Storm control (mixed into ``CLISession``).

    interface: [no] storm-control {broadcast | multicast | unicast} level
                   {<0.00-100.00> [<falling>] | bps <bps> [<falling>]
                    | pps <pps> [<falling>]}
               [no] storm-control action {shutdown | trap}
    show storm-control [<interface>] [broadcast | multicast | unicast]
"""

from __future__ import annotations

from simulator_core.cli.engine import Cmd, _invalid_at
from simulator_core.l2.storm_control import TRAFFIC_TYPES, StormLevel, format_rate, parse_rate
from simulator_core.naming import short_name

_TYPE_HELP = {
    "broadcast": "Broadcast address storm control",
    "multicast": "Multicast address storm control",
    "unicast": "Unicast address storm control",
}

def _is_percent(token: str) -> bool:
    try:
        return 0 <= float(token) <= 100
    except ValueError:
        return False


def _kind(token: str) -> str:
    return next(k for k in TRAFFIC_TYPES if k.startswith(token.lower()))


def format_threshold(level: StormLevel, value: float) -> str:
    """How show storm-control prints a threshold or rate."""
    if level.unit == "level":
        return f"{value:.2f}%"
    return f"{format_rate(value)} {level.unit}"


def storm_control_lines(iface) -> list[str]:
    """Running-configuration lines for an interface, in IOS order."""
    lines = []
    for kind in TRAFFIC_TYPES:
        level = iface.storm_control.get(kind)
        if level is None:
            continue
        if level.unit == "level":
            values = f"{level.rising:.2f}"
            if level.falling != level.rising:
                values += f" {level.falling:.2f}"
        else:
            values = f"{level.unit} {format_rate(level.rising)}"
            if level.falling != level.rising:
                values += f" {format_rate(level.falling)}"
        lines.append(f" storm-control {kind} level {values}")
    lines += [f" storm-control action {action}" for action in ("shutdown", "trap")
              if action in iface.storm_action]
    return lines


class StormControlCommands:
    """Storm control (mixed into ``CLISession``)."""

    def _storm_iface(self):
        """The interface being configured, or an error message."""
        if self._get_switch() is None:
            return None, "% Storm control is only available on switch devices."
        iface = self._get_current_iface()
        if iface is None:
            return None, "% No interface selected."
        if not iface.is_physical_switchport or iface.is_port_channel:
            return None, "% Storm control is not supported on this interface."
        return iface, None

    def _cmd_storm_level(self, tokens: list[str]) -> str:
        # storm-control <type> level {<rising> [<falling>] | bps|pps <rising> [<falling>]}
        iface, error = self._storm_iface()
        if error:
            return error
        kind = _kind(tokens[1])
        args = tokens[3:]
        if not args:
            return "% Incomplete command."
        unit = "level"
        if "bps".startswith(args[0].lower()) or "pps".startswith(args[0].lower()):
            unit = "bps" if args[0].lower().startswith("b") else "pps"
            args = args[1:]
            if not args:
                return "% Incomplete command."
        values = []
        for i, token in enumerate(args[:2]):
            value = _parse_threshold(token, unit)
            if value is None:
                typed = " ".join(tokens[:len(tokens) - len(args) + i + 1])
                return _invalid_at(typed, token)
            values.append(value)
        if len(args) > 2:
            return _invalid_at(" ".join(tokens), args[2])
        rising = values[0]
        falling = values[1] if len(values) > 1 else rising
        if falling > rising:
            return "% Falling threshold must be less than or equal to the rising threshold"
        iface.storm_control[kind] = StormLevel(unit=unit, rising=rising, falling=falling)
        # A new level starts from forwarding, as when it is first applied.
        self.simulation.storm_control.reset_port(self.device_id, iface.name)
        self.simulation.storm_control.evaluate()
        return ""

    def _cmd_no_storm_level(self, tokens: list[str]) -> str:
        # no storm-control <type> level [...]
        iface, error = self._storm_iface()
        if error:
            return error
        iface.storm_control.pop(_kind(tokens[2]), None)
        self.simulation.storm_control.reset_port(self.device_id, iface.name)
        return ""

    def _cmd_storm_action(self, tokens: list[str], action: str, enable: bool) -> str:
        iface, error = self._storm_iface()
        if error:
            return error
        if enable:
            iface.storm_action.add(action)
        else:
            iface.storm_action.discard(action)
        return ""

    def _cmd_show_storm_control(self, tokens: list[str]) -> str:
        # show storm-control [<interface>] [broadcast | multicast | unicast]
        if self._get_switch() is None:
            return "% Storm control is only available on switch devices."
        device = self.simulation.topology.devices[self.device_id]
        args = tokens[2:]
        kind = "broadcast"
        if args and any(k.startswith(args[-1].lower()) for k in TRAFFIC_TYPES) \
                and not args[-1][-1:].isdigit():
            kind = _kind(args[-1])
            args = args[:-1]
        wanted = None
        if args:
            from simulator_core.cli.helpers import _match_iface
            matches = _match_iface("".join(args), list(device.interfaces))
            port = device.interfaces.get(matches[0]) if len(matches) == 1 else None
            if port is None or not port.is_physical_switchport or port.is_port_channel:
                return _invalid_at(" ".join(tokens[:3]), tokens[2])
            wanted = matches[0]
        storm = self.simulation.storm_control
        lines = ["Interface  Filter State   Upper        Lower        Current",
                 "---------  -------------  -----------  -----------  ----------"]
        from simulator_core.cli.helpers import _display_order
        for name in _display_order(device):
            iface = device.interfaces[name]
            if wanted is not None and name != wanted:
                continue
            level = iface.storm_control.get(kind)
            if level is None:
                if wanted is None:
                    continue
                lines.append(f"{short_name(name):<11}{'Inactive':<15}{'100.00%':>11}  "
                             f"{'100.00%':>11}  {'N/A':>10}")
                continue
            current = storm.current(self.device_id, name, kind, level.unit)
            lines.append(
                f"{short_name(name):<11}{storm.state(self.device_id, name, kind):<15}"
                f"{format_threshold(level, level.rising):>11}  "
                f"{format_threshold(level, level.falling):>11}  "
                f"{format_threshold(level, current):>10}")
        return "\n".join(lines)


def _parse_threshold(token: str, unit: str):
    if unit == "level":
        return float(token) if _is_percent(token) else None
    value = parse_rate(token)
    return value if value is not None and value <= 10_000_000_000 else None


def storm_control_iface_tree(negate: bool) -> Cmd:
    """``[no] storm-control ...`` in interface configuration."""
    kinds = []
    for kind in TRAFFIC_TYPES:
        if negate:
            level = Cmd("level", "Set storm suppression level on this interface",
                        fallback=True, children=[],
                        handler=lambda s, t: s._cmd_no_storm_level(t))
        else:
            set_level = lambda s, t: s._cmd_storm_level(t)  # noqa: E731
            level = Cmd("level", "Set storm suppression level on this interface", children=[
                Cmd("<0.00 - 100.00>", "Enter rising threshold", arg=_is_percent,
                    handler=set_level),
                Cmd("bps", "Enter suppression level in bits per second", handler=set_level),
                Cmd("pps", "Enter suppression level in packets per second", handler=set_level),
            ])
        kinds.append(Cmd(kind, _TYPE_HELP[kind], children=[level]))
    actions = [
        Cmd("shutdown", "Shutdown this interface if a storm occurs",
            handler=lambda s, t: s._cmd_storm_action(t, "shutdown", not negate)),
        Cmd("trap", "Send SNMP trap if storm occurs",
            handler=lambda s, t: s._cmd_storm_action(t, "trap", not negate)),
    ]
    return Cmd("storm-control", "storm configuration", children=[
        Cmd("action", "Action to take for storm-control", children=actions),
        *kinds,
    ])


def show_storm_control_tree() -> Cmd:
    return Cmd("storm-control", "Show storm control configuration",
               args_hint="[<interface>] [broadcast | multicast | unicast]",
               handler=lambda s, t: s._cmd_show_storm_control(t))

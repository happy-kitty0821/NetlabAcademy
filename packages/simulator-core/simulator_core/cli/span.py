"""
SPAN commands (mixed into ``CLISession``).

    global: monitor session <1-66> source {interface <list> | vlan <list>} [both | rx | tx]
            monitor session <1-66> destination interface <list> [encapsulation replicate]
            no monitor session {<1-66> | all | local}
            no monitor session <1-66> source {interface <list> | vlan <list>} [both | rx | tx]
            no monitor session <1-66> destination interface <list>
    exec:   show monitor [session {<1-66> | all | local}]
"""

from __future__ import annotations

from typing import Optional

from simulator_core.cli.engine import Cmd, _invalid_at
from simulator_core.l2.span import (
    DIRECTIONS, SESSION_MAX, SESSION_MIN, SpanSession, format_ports, format_vlans,
    parse_vlan_list,
)
from simulator_core.naming import short_name

_DIRECTION_WORDS = {"rx": "RX Only", "tx": "TX Only", "both": "Both"}


def _is_session(token: str) -> bool:
    return token.isdigit() and SESSION_MIN <= int(token) <= SESSION_MAX


def _direction(token: str) -> Optional[str]:
    matches = [d for d in DIRECTIONS if d.startswith(token.lower())]
    return matches[0] if len(matches) == 1 else None


def _ordered(device, ports) -> list[str]:
    from simulator_core.cli.helpers import _display_order
    order = {name: i for i, name in enumerate(_display_order(device))}
    return sorted(ports, key=lambda p: order.get(p, len(order)))


def span_running_config(switch, device) -> list[str]:
    """``monitor session`` lines of the running-config."""
    lines: list[str] = []
    for number in sorted(switch.span_sessions):
        session = switch.span_sessions[number]
        prefix = f"monitor session {number}"
        for direction in ("both", "rx", "tx"):
            suffix = "" if direction == "both" else f" {direction}"
            ports = [p for p, d in session.source_ports.items() if d == direction]
            if ports:
                names = [short_name(p) for p in _ordered(device, ports)]
                lines.append(f"{prefix} source interface {format_ports(names, config=True)}{suffix}")
            vlans = [v for v, d in session.source_vlans.items() if d == direction]
            if vlans:
                lines.append(f"{prefix} source vlan {format_vlans(vlans, config=True)}{suffix}")
        if session.destinations:
            names = [short_name(p) for p in _ordered(device, session.destinations)]
            encap = (" encapsulation replicate"
                     if session.encapsulation == "replicate" else "")
            lines.append(f"{prefix} destination interface "
                         f"{format_ports(names, config=True)}{encap}")
    return lines


class SpanCommands:
    """SPAN port mirroring (mixed into ``CLISession``)."""

    def _span_switch(self):
        switch = self._get_switch()
        if switch is None:
            return None, "% SPAN is only available on switch devices."
        return switch, None

    def _span_changed(self, switch) -> None:
        # Destination ports leave (or rejoin) switching and spanning tree.
        switch.span_refresh()
        self.simulation.refresh_interface_states()

    def _span_ports(self, tokens: list[str], start: int, allow_po: bool
                    ) -> tuple[list[str], Optional[str], list[str]]:
        """
        The interface list from ``tokens[start:]`` up to a trailing keyword:
        (ports, error, the remaining tokens).
        """
        from simulator_core.cli.helpers import _expand_iface_range
        device = self.simulation.topology.devices[self.device_id]
        args = tokens[start:]
        rest: list[str] = []
        while args and args[-1].isalpha() and not any(c.isdigit() for c in args[-1]):
            rest.insert(0, args.pop())
        if not args:
            return [], "% Incomplete command.", rest
        ports, error = _expand_iface_range(" ".join(args), list(device.interfaces))
        if error:
            return [], _invalid_at(" ".join(tokens[:start + 1]), tokens[start]), rest
        for port in ports:
            iface = device.interfaces[port]
            ok = iface.is_physical_switchport and not iface.is_port_channel
            if allow_po and iface.is_port_channel:
                ok = True
            if not ok:
                return [], _invalid_at(" ".join(tokens[:start + 1]), tokens[start]), rest
        return ports, None, rest

    def _span_session(self, switch, tokens: list[str], index: int) -> SpanSession:
        number = int(tokens[index])
        return switch.span_sessions.setdefault(number, SpanSession(number=number))

    # ------------------------------------------------------------------

    def _cmd_monitor_source(self, tokens: list[str]) -> str:
        # monitor session N source {interface <list> | vlan <list>} [both | rx | tx]
        switch, error = self._span_switch()
        if error:
            return error
        number = int(tokens[2])
        is_vlan = "vlan".startswith(tokens[4].lower())
        if len(tokens) < 6:
            return "% Incomplete command."
        direction = "both"
        args = tokens[5:]
        if args and args[-1].isalpha():
            direction = _direction(args[-1])
            if direction is None:
                return _invalid_at(" ".join(tokens), args[-1])
            args = args[:-1]
        if not args:
            return "% Incomplete command."
        existing = switch.span_sessions.get(number)
        if is_vlan:
            vlans = parse_vlan_list(" ".join(args))
            if vlans is None:
                return _invalid_at(" ".join(tokens[:6]), tokens[5])
            if existing is not None and existing.source_ports:
                return ("% Cannot add VLAN sources to a session with interface sources: "
                        "use one or the other")
            session = self._span_session(switch, tokens, 2)
            for vlan in vlans:
                session.source_vlans[vlan] = direction
        else:
            ports, error, rest = self._span_ports(tokens[:5] + args, 5, allow_po=True)
            if error:
                return error
            if rest:
                return _invalid_at(" ".join(tokens), rest[0])
            dests = [p for p in ports if switch._device.interfaces[p].span_destination is not None]
            if dests:
                names = ",".join(short_name(p) for p in dests)
                return f"% Interface(s) {names} already configured as monitor destinations"
            if existing is not None and existing.source_vlans:
                return ("% Cannot add interface sources to a session with VLAN sources: "
                        "use one or the other")
            session = self._span_session(switch, tokens, 2)
            for port in ports:
                session.source_ports[port] = direction
        self._span_changed(switch)
        return ""

    def _cmd_monitor_destination(self, tokens: list[str]) -> str:
        # monitor session N destination interface <list> [encapsulation replicate]
        switch, error = self._span_switch()
        if error:
            return error
        number = int(tokens[2])
        ports, error, rest = self._span_ports(tokens, 5, allow_po=False)
        if error:
            return error
        encapsulation = "native"
        if rest:
            if not "encapsulation".startswith(rest[0].lower()):
                return _invalid_at(" ".join(tokens), rest[0])
            if len(rest) == 1:
                return "% Incomplete command."
            if not "replicate".startswith(rest[1].lower()) or len(rest) > 2:
                return _invalid_at(" ".join(tokens), rest[1] if len(rest) == 2 else rest[2])
            encapsulation = "replicate"
        device = switch._device
        members = [p for p in ports if device.interfaces[p].channel_group is not None]
        if members:
            return (f"% Interface(s) {','.join(short_name(p) for p in members)} "
                    f"are EtherChannel members and cannot be monitor destinations")
        sources = [p for p in ports
                   if any(p in s.source_ports for s in switch.span_sessions.values())]
        if sources:
            return (f"% Interface(s) {','.join(short_name(p) for p in sources)} "
                    f"already configured as monitor sources")
        taken = [p for p in ports if device.interfaces[p].span_destination not in (None, number)]
        if taken:
            return (f"% Interface(s) {','.join(short_name(p) for p in taken)} "
                    f"already configured as monitor destinations")
        session = self._span_session(switch, tokens, 2)
        for port in ports:
            if port not in session.destinations:
                session.destinations.append(port)
        session.encapsulation = encapsulation
        self._span_changed(switch)
        return ""

    def _cmd_no_monitor_session(self, tokens: list[str]) -> str:
        # no monitor session {<1-66> | all | local}
        switch, error = self._span_switch()
        if error:
            return error
        target = tokens[3]
        if _is_session(target):
            switch.span_sessions.pop(int(target), None)
        else:
            switch.span_sessions.clear()        # all / local: every session here is local
        self._span_changed(switch)
        return ""

    def _cmd_no_monitor_source(self, tokens: list[str]) -> str:
        # no monitor session N source {interface <list> | vlan <list>} [both | rx | tx]
        switch, error = self._span_switch()
        if error:
            return error
        if len(tokens) < 7:
            return "% Incomplete command."
        session = switch.span_sessions.get(int(tokens[3]))
        args = tokens[6:]
        remove = "both"
        if args and args[-1].isalpha():
            remove = _direction(args[-1])
            if remove is None:
                return _invalid_at(" ".join(tokens), args[-1])
            args = args[:-1]
        if not args:
            return "% Incomplete command."
        if "vlan".startswith(tokens[5].lower()):
            keys = parse_vlan_list(" ".join(args))
            if keys is None:
                return _invalid_at(" ".join(tokens[:7]), tokens[6])
            table = session.source_vlans if session is not None else {}
        else:
            keys, error, rest = self._span_ports(tokens[:6] + args, 6, allow_po=True)
            if error:
                return error
            if rest:
                return _invalid_at(" ".join(tokens), rest[0])
            table = session.source_ports if session is not None else {}
        for key in keys:
            current = table.get(key)
            if current is None:
                continue
            if remove == "both" or current == remove:
                del table[key]
            elif current == "both":
                table[key] = "tx" if remove == "rx" else "rx"
        self._span_drop_if_empty(switch, session)
        self._span_changed(switch)
        return ""

    def _cmd_no_monitor_destination(self, tokens: list[str]) -> str:
        # no monitor session N destination interface <list> [...]
        switch, error = self._span_switch()
        if error:
            return error
        if len(tokens) < 7:
            return "% Incomplete command."
        session = switch.span_sessions.get(int(tokens[3]))
        ports, error, _rest = self._span_ports(tokens, 6, allow_po=False)
        if error:
            return error
        if session is not None:
            session.destinations = [p for p in session.destinations if p not in ports]
            if not session.destinations:
                session.encapsulation = "native"
        self._span_drop_if_empty(switch, session)
        self._span_changed(switch)
        return ""

    @staticmethod
    def _span_drop_if_empty(switch, session) -> None:
        if (session is not None and not session.source_ports
                and not session.source_vlans and not session.destinations):
            switch.span_sessions.pop(session.number, None)

    # ------------------------------------------------------------------

    def _cmd_show_monitor(self, tokens: list[str]) -> str:
        # show monitor [session {<1-66> | all | local}]
        switch, error = self._span_switch()
        if error:
            return error
        args = tokens[2:]
        numbers = sorted(switch.span_sessions)
        if args:
            if not "session".startswith(args[0].lower()):
                return _invalid_at(" ".join(tokens[:3]), args[0])
            if len(args) == 1:
                return "% Incomplete command."
            which = args[1].lower()
            if _is_session(which):
                numbers = [n for n in numbers if n == int(which)]
            elif not ("all".startswith(which) or "local".startswith(which)):
                return _invalid_at(" ".join(tokens[:4]), args[1])
            if len(args) > 2:
                return _invalid_at(" ".join(tokens), args[2])
        device = switch._device
        blocks = []
        for number in numbers:
            session = switch.span_sessions[number]
            lines = [f"Session {number}", "---------",
                     f"{'Type':<23}: Local Session"]
            sources = session.source_ports or session.source_vlans
            if sources:
                title = "Source Ports" if session.source_ports else "Source VLANs"
                lines.append(f"{title:<23}:")
                for direction in ("rx", "tx", "both"):
                    if session.source_ports:
                        ports = [p for p, d in session.source_ports.items() if d == direction]
                        text = format_ports([short_name(p) for p in _ordered(device, ports)])
                    else:
                        text = format_vlans([v for v, d in session.source_vlans.items()
                                             if d == direction])
                    if text:
                        lines.append(f"    {_DIRECTION_WORDS[direction]:<19}: {text}")
            if session.destinations:
                names = [short_name(p) for p in _ordered(device, session.destinations)]
                lines.append(f"{'Destination Ports':<23}: {format_ports(names)}")
                lines.append(f"    {'Encapsulation':<19}: {session.encapsulation.capitalize()}")
                lines.append(f"          {'Ingress':<13}: Disabled")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# Command trees
# ---------------------------------------------------------------------------

_DIR_HINT = "[both | rx | tx]"


def _session_children(negate: bool) -> list[Cmd]:
    source = (lambda s, t: s._cmd_no_monitor_source(t)) if negate \
        else (lambda s, t: s._cmd_monitor_source(t))
    dest = (lambda s, t: s._cmd_no_monitor_destination(t)) if negate \
        else (lambda s, t: s._cmd_monitor_destination(t))
    return [
        Cmd("destination", "SPAN destination interface or VLAN", children=[
            Cmd("interface", "SPAN destination interface",
                args_hint="<interface> [encapsulation replicate]", handler=dest),
        ]),
        Cmd("source", "SPAN source interface, VLAN", children=[
            Cmd("interface", "SPAN source interface",
                args_hint=f"<interface-list> {_DIR_HINT}", handler=source),
            Cmd("vlan", "SPAN source VLAN",
                args_hint=f"<1-4094> {_DIR_HINT}", handler=source),
        ]),
    ]


def monitor_global_tree() -> Cmd:
    """``monitor session ...`` in global configuration."""
    return Cmd("monitor", "SPAN information and configuration", children=[
        Cmd("session", "Configure a SPAN session", children=[
            Cmd("<1-66>", "SPAN session number", arg=_is_session,
                children=_session_children(negate=False)),
        ]),
    ])


def no_monitor_global_tree() -> Cmd:
    """``no monitor session ...`` in global configuration."""
    remove = lambda s, t: s._cmd_no_monitor_session(t)  # noqa: E731
    return Cmd("monitor", "SPAN information and configuration", children=[
        Cmd("session", "Configure a SPAN session", children=[
            Cmd("<1-66>", "SPAN session number", arg=_is_session,
                handler=remove, children=_session_children(negate=True)),
            Cmd("all", "Remove all SPAN sessions in the box", handler=remove),
            Cmd("local", "Remove Local SPAN sessions in the box", handler=remove),
        ]),
    ])


def show_monitor_tree() -> Cmd:
    return Cmd("monitor", "SPAN information and configuration",
               args_hint="[session {<1-66> | all | local}]",
               handler=lambda s, t: s._cmd_show_monitor(t))

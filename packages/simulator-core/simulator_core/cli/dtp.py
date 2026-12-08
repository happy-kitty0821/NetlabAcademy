"""
``show dtp`` and ``show dtp interface [<name>]`` (mixed into ``CLISession``).

Only the lines that carry meaning in the simulator are printed: the
trunk status words (TOS/TAS/TNS), encapsulations (TOT/TAT/TNT), the
neighbour's MAC address and the state machine's state.
"""

from __future__ import annotations

from simulator_core.cli.engine import Cmd
from simulator_core.cli.helpers import _join_iface_tokens, _match_iface
from simulator_core.l2 import dtp
from simulator_core.naming import long_name
from simulator_core.types import InterfaceState

NO_NEIGHBOUR = "000000000000"


def _admin_word(iface) -> str:
    """TAS: how the port is configured to trunk."""
    if iface.switchport_mode == "dynamic_desirable":
        return "DESIRABLE"
    if iface.switchport_mode == "dynamic_auto":
        return "AUTO"
    if iface.switchport_mode == "trunk":
        return "NONEGOTIATE" if iface.dtp_nonegotiate else "ON"
    return "OFF"


class DtpCommands:
    """DTP show commands (mixed into ``CLISession``)."""

    def _dtp_ports(self) -> list[str]:
        device = self.simulation.topology.devices[self.device_id]
        return [n for n, i in device.interfaces.items()
                if i.is_physical_switchport and not i.is_port_channel]

    def _cmd_show_dtp(self, tokens: list[str]) -> str:
        if self._get_switch() is None:
            return "% DTP is only available on switches."
        device = self.simulation.topology.devices[self.device_id]
        using = sum(1 for n in self._dtp_ports() if dtp.runs_dtp(device.interfaces[n]))
        return "\n".join([
            "Global DTP information",
            "\tSending DTP Hello packets every 30 seconds",
            "\tDynamic Trunk timeout is 300 seconds",
            f"\t{using} interfaces using DTP",
        ])

    def _cmd_show_dtp_interface(self, tokens: list[str]) -> str:
        if self._get_switch() is None:
            return "% DTP is only available on switches."
        device = self.simulation.topology.devices[self.device_id]
        # tokens: ['show', 'dtp', 'interface', '<name>']
        tokens = _join_iface_tokens(tokens, 3)
        if len(tokens) > 3:
            matches = _match_iface(tokens[3], self._dtp_ports())
            if len(matches) != 1:
                return f"% Interface {tokens[3]!r} not found."
            names = matches
        else:
            names = self._dtp_ports()
        return "\n\n".join(self._dtp_block(device, n) for n in names)

    def _dtp_block(self, device, name: str) -> str:
        iface = device.interfaces[name]
        trunk = iface.is_trunk
        oper = "TRUNK" if trunk else "ACCESS"
        admin = _admin_word(iface)
        sends = dtp.runs_dtp(iface)
        neighbour = NO_NEIGHBOUR
        peer = dtp.dtp_peer(self.simulation, device.id, name, iface)
        if sends and peer is not None and dtp.runs_dtp(peer):
            neighbour = str(peer.mac).replace(":", "").replace(".", "").upper()
        if not sends:
            fsm = "S1:OFF"
        elif iface.oper_state != InterfaceState.UP:
            fsm = "S1:OFF"
        else:
            fsm = "S6:TRUNK" if trunk else "S2:ACCESS"
        encap = "802.1Q/802.1Q/802.1Q" if trunk else "NATIVE/802.1Q/NATIVE"
        w = 42
        return "\n".join([
            f"DTP information for {long_name(name)}:",
            f"  {'TOS/TAS/TNS:':<{w}}{oper}/{admin}/{oper}",
            f"  {'TOT/TAT/TNT:':<{w}}{encap}",
            f"  {'Neighbor address 1:':<{w}}{neighbour}",
            f"  {'Neighbor address 2:':<{w}}{NO_NEIGHBOUR}",
            f"  {'FSM state:':<{w}}{fsm}",
            f"  {'# times multi & trunk':<{w}}0",
            f"  {'Enabled:':<{w}}{'yes' if sends else 'no'}",
            f"  {'In STP:':<{w}}no",
        ])


def show_dtp_tree() -> Cmd:
    return Cmd("dtp", "DTP information", children=[
        Cmd("interface", "DTP interface status", args_hint="<interface-name>",
            handler=lambda s, t: s._cmd_show_dtp_interface(t)),
    ], handler=lambda s, t: s._cmd_show_dtp(t))

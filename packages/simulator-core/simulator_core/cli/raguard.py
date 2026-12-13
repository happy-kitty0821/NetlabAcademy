"""
IPv6 RA guard commands on switches (l2/raguard.py)::

    ipv6 nd raguard policy NAME           -> (config-ra-guard)#
      device-role {host | router}
      trusted-port
    interface ...
      ipv6 nd raguard attach-policy [NAME]
      ipv6 nd raguard
    show ipv6 nd raguard policy [NAME]

The policy mode reuses ROUTER_CONFIG with ``current_router = ("raguard", NAME)``,
as OSPFv3 does with ``("v3", pid)``, so ``exit``, ``end`` and falling back to
global configuration need nothing new.
"""

from __future__ import annotations

import re

from simulator_core.cli.engine import CLIMode, Cmd, _invalid_at
from simulator_core.l2 import raguard as RG
from simulator_core.naming import long_name, short_name

_INCOMPLETE = "% Incomplete command."
_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,32}$")


# ---------------------------------------------------------------------------
# Command trees
# ---------------------------------------------------------------------------

def _child(nodes: list[Cmd], keyword: str, help_str: str) -> Cmd:
    """The node *keyword* in *nodes*, added when the tree has none (a 2960 has no ``ipv6``)."""
    for c in nodes:
        if c.keyword == keyword:
            return c
    node = Cmd(keyword, help_str)
    nodes.append(node)
    return node


def _nd(nodes: list[Cmd], ipv6_help: str) -> Cmd:
    ipv6 = _child(nodes, "ipv6", ipv6_help)
    return _child(ipv6.children, "nd", "IPv6 Neighbor Discovery")


def graft_global(tree: list[Cmd]) -> None:
    for negate, nodes in ((False, tree), (True, _child(tree, "no", "Negate a command or set its defaults").children)):
        nd = _nd(nodes, "Global IPv6 configuration commands")
        nd.children = nd.children + [Cmd("raguard", "RA_Guard Feature", children=[
            Cmd("policy", "Configure a policy", args_hint="WORD  (Policy name)",
                handler=lambda s, t, n=negate: s._cmd_raguard_policy(t, n)),
        ])]


def graft_iface(tree: list[Cmd]) -> None:
    for negate, nodes in ((False, tree), (True, _child(tree, "no", "Negate a command or set its defaults").children)):
        nd = _nd(nodes, "IPv6 interface subcommands")
        nd.children = nd.children + [Cmd(
            "raguard", "RA_Guard Feature", handler=lambda s, t, n=negate: s._cmd_raguard_attach(t, n, True),
            children=[Cmd("attach-policy", "Apply a policy to feature", args_hint="[WORD  (policy name)]",
                          handler=lambda s, t, n=negate: s._cmd_raguard_attach(t, n, False))])]


def graft_show(cmds: list[Cmd]) -> None:
    nd = _nd(cmds, "IPv6 information")
    nd.children = nd.children + [Cmd("raguard", "RA guard information", children=[
        Cmd("policy", "Show raguard policy", args_hint="[WORD  (Policy name)]",
            handler=lambda s, t: s._cmd_show_raguard_policy(t)),
    ])]


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------

def raguard_global_lines(switch) -> list[str]:
    st = RG.peek(switch)
    if st is None or not st.policies:
        return []
    lines: list[str] = []
    for name in sorted(st.policies):
        p = st.policies[name]
        if name == RG.DEFAULT and p.role is None and not p.trusted:
            continue                        # the implicit default policy
        lines.append(f"ipv6 nd raguard policy {name}")
        if p.role is not None:
            lines.append(f" device-role {p.role}")
        if p.trusted:
            lines.append(" trusted-port")
        lines.append("!")
    return lines


def raguard_iface_lines(switch, name: str) -> list[str]:
    st = RG.peek(switch)
    entry = st.attached.get(name) if st is not None else None
    if entry is None:
        return []
    policy, form = entry
    if form == "short":
        return [" ipv6 nd raguard"]
    return [" ipv6 nd raguard attach-policy" + ("" if policy == RG.DEFAULT else f" {policy}")]


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

class RaGuardCommands:
    """RA guard commands (mixed into ``CLISession``)."""

    def _raguard_switch(self):
        return self._get_switch()

    # ── policies ────────────────────────────────────────────────────────────

    def _cmd_raguard_policy(self, tokens: list[str], negate: bool) -> str:
        args = tokens[5:] if negate else tokens[4:]
        if not args:
            return _INCOMPLETE
        name = args[0]
        if len(args) > 1:
            return _invalid_at(" ".join(tokens), args[1])
        if not _NAME.match(name):
            return _invalid_at(" ".join(tokens), name)
        st = RG.state_of(self._raguard_switch())
        if negate:
            if name in st.policies and st.ports_of(name):
                ports = ", ".join(short_name(p) for p in st.ports_of(name))
                return f"% Policy {name} is attached to {ports}: remove it from the interface first"
            st.policies.pop(name, None)
            return ""
        st.policies.setdefault(name, RG.Policy(name))
        self.mode = CLIMode.ROUTER_CONFIG
        self.current_router = ("raguard", name)
        return ""

    def _raguard_policy_tree(self) -> list[Cmd]:
        def role(negate):
            return lambda s, t: s._cmd_raguard_role(t, negate)

        def trusted(on):
            return lambda s, t: s._cmd_raguard_trusted(on)

        roles = [Cmd("host", "Attach a host", handler=role(False)),
                 Cmd("router", "Attach a router", handler=role(False))]
        return [
            Cmd("device-role", "Sets the role of the device attached to the port", children=roles),
            Cmd("trusted-port", "Setup trusted port", handler=trusted(True)),
            Cmd("no", "Negate a command or set its defaults", children=[
                Cmd("device-role", "Sets the role of the device attached to the port", handler=role(True),
                    children=[Cmd("host", "Attach a host", handler=role(True)),
                              Cmd("router", "Attach a router", handler=role(True))]),
                Cmd("trusted-port", "Setup trusted port", handler=trusted(False)),
            ]),
            Cmd("exit", "Exit from RA guard policy configuration mode",
                handler=lambda s, t: s._cmd_end(t)),
            Cmd("end", "Exit to privileged EXEC mode", handler=lambda s, t: s._cmd_end(t)),
        ]

    def _raguard_policy(self) -> RG.Policy:
        st = RG.state_of(self._raguard_switch())
        name = self.current_router[1]
        return st.policies.setdefault(name, RG.Policy(name))

    def _cmd_raguard_role(self, tokens: list[str], negate: bool) -> str:
        p = self._raguard_policy()
        p.role = None if negate else tokens[-1].lower()
        if p.role is not None:
            p.role = "router" if "router".startswith(p.role) else "host"
        return ""

    def _cmd_raguard_trusted(self, on: bool) -> str:
        self._raguard_policy().trusted = on
        return ""

    # ── interfaces ──────────────────────────────────────────────────────────

    def _cmd_raguard_attach(self, tokens: list[str], negate: bool, short: bool) -> str:
        start = (4 if negate else 3) + (0 if short else 1)
        args = tokens[start:]
        if short and args:
            return _invalid_at(" ".join(tokens), args[0])
        if len(args) > 1:
            return _invalid_at(" ".join(tokens), args[1])
        switch = self._raguard_switch()
        st = RG.state_of(switch)
        targets = self.current_range or ([self.current_iface] if self.current_iface else [])
        device = self.simulation.topology.devices[self.device_id]
        for name in targets:
            iface = device.interfaces.get(name)
            if iface is not None and (iface.is_svi or iface.is_loopback):
                return "% RA guard is not supported on this interface"
        if negate:
            for name in targets:
                st.attached.pop(name, None)
            return ""
        policy = args[0] if args else RG.DEFAULT
        if not _NAME.match(policy):
            return _invalid_at(" ".join(tokens), policy)
        if policy != RG.DEFAULT and policy not in st.policies:
            return f"% Policy {policy} not found"
        st.policies.setdefault(policy, RG.Policy(policy))
        for name in targets:
            st.attached[name] = (policy, "short" if short else "attach")
        return ""

    # ── show ────────────────────────────────────────────────────────────────

    def _cmd_show_raguard_policy(self, tokens: list[str]) -> str:
        switch = self._raguard_switch()
        if switch is None:
            return _invalid_at(" ".join(tokens), "raguard")
        st = RG.state_of(switch)
        args = tokens[5:]
        if len(args) > 1:
            return _invalid_at(" ".join(tokens), args[1])
        names = [args[0]] if args else sorted(st.policies)
        if args and args[0] not in st.policies:
            return f"% Policy {args[0]} not found"
        blocks = []
        for name in names:
            p = st.policies[name]
            lines = [f"Policy {name} configuration: "]
            if p.trusted:
                lines.append("  trusted-port ")
            lines.append(f"  device-role {p.device_role}")
            ports = st.ports_of(name)
            if ports:
                lines.append("Policy applied on the following interfaces:")
                lines += [f"  {short_name(port):<17}vlan all" for port in self._raguard_order(ports)]
            blocks.append("\n".join(lines))
        return "\n".join(blocks)

    def _raguard_order(self, ports: list[str]) -> list[str]:
        order = list(self.simulation.topology.devices[self.device_id].interfaces)
        return sorted(ports, key=lambda p: order.index(p) if p in order else len(order))


__all__ = ["RaGuardCommands", "graft_global", "graft_iface", "graft_show",
           "raguard_global_lines", "raguard_iface_lines", "long_name"]

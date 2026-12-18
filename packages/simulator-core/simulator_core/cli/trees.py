"""
The command tree of every CLI mode (user, privileged, global,
interface, VLAN and line configuration) and of ``show``.
"""

from __future__ import annotations

from simulator_core.cli.etherchannel import (
    _channel_group_tree,
    _load_balance_tree,
    _no_interface_tree,
)
from simulator_core.cli.dhcp import (
    _clear_ip_dhcp_tree,
    _helper_cmd,
    _ip_dhcp_global_tree,
    _service_dhcp_cmd,
    _show_ip_dhcp_tree,
)
from simulator_core.cli.dhcp_snooping import (
    _arp_global_tree,
    _clear_arp_inspection_tree,
    _iface_arp_tree,
    _iface_dhcp_tree,
    _show_arp_inspection_tree,
    _show_source_tree,
    _source_binding_tree,
)
from simulator_core.cli.engine import Cmd, _PRIVILEGED_SHOW, _int_in, _vlan_arg
from simulator_core.cli.system import line_privilege_arg_help, username_arg_help
from simulator_core.cli.dtp import show_dtp_tree
from simulator_core.cli.vtp import no_vtp_global_tree, show_vtp_tree, vtp_global_tree
from simulator_core.cli.lldp import (
    clear_lldp_tree,
    lldp_global_tree,
    lldp_iface_tree,
    no_lldp_global_tree,
    show_lldp_tree,
)
from simulator_core.cli.names import name_global_cmds, show_hosts_cmd
from simulator_core.cli.stp import _no_stp_iface_value_cmds, _stp_global_vlan_tree, _stp_iface_vlan_tree
from simulator_core.cli.span import monitor_global_tree, no_monitor_global_tree, show_monitor_tree
from simulator_core.cli.storm_control import show_storm_control_tree, storm_control_iface_tree
from simulator_core.cli.traceroute import traceroute_cmd
from simulator_core.cli.switching import _errdisable_tree, _mac_table_tree, _port_security_tree


# Interface commands only a switch port has.
#: Cisco Unified CME commands: routers whose platform runs CME only.
_CME_ONLY = ("telephony-service", "ephone-dn", "ephone")

_SWITCH_ONLY_IFACE = frozenset({
    "switchport", "spanning-tree", "channel-group", "channel-protocol", "storm-control",
})



def _service_timestamps(session, tokens: list[str], on: bool) -> str:
    """[no] service timestamps [log | debug] ...: log lines carry the device clock."""
    config = session._get_config()
    if config is None:
        return ""
    rest = [t.lower() for t in tokens[(2 if on else 3):]]
    kind = rest[0] if rest else ""
    if not kind or "log".startswith(kind):
        config.service_timestamps_log = on
    if not kind or "debug".startswith(kind):
        config.service_timestamps_debug = on
    return ""

class CommandTrees:
    """The command tree of every CLI mode (user, privileged, global, (mixed into ``CLISession``)."""

    def _user_tree(self) -> list[Cmd]:
        from simulator_core.cli.remote import exec_cmds as remote_exec_cmds
        return remote_exec_cmds() + [
            Cmd("enable",    "Enter privileged EXEC mode",
                handler=lambda s, t: s._cmd_enable(t)),
            Cmd("ping",      "Send ICMP echo messages",
                args_hint="<ip-address> [repeat <n>]",
                handler=lambda s, t: s._cmd_ping(t)),
            traceroute_cmd(),
            Cmd("show",      "Show running system information",
                children=[c for c in self._show_subcmds()
                          if c.keyword not in _PRIVILEGED_SHOW],
                handler=None),
            Cmd("exit",      "Exit from the EXEC",
                handler=lambda s, t: s._logout()),
            Cmd("logout",    "Exit from the EXEC",
                handler=lambda s, t: s._logout()),
            Cmd("terminal",  "Set terminal line parameters",
                children=[
                    Cmd("length", "Set number of lines on a screen",
                        args_hint="<0-512>", handler=lambda s, t: s._cmd_terminal(t)),
                    Cmd("width",  "Set width of the display terminal",
                        args_hint="<0-512>", handler=lambda s, t: s._cmd_terminal(t)),
                    Cmd("monitor", "Copy debug output to the current terminal line",
                        handler=lambda s, t: ""),
                    Cmd("no",     "Negate a command or set its defaults",
                        children=[
                            Cmd("monitor", "Stop copying debug output",
                                handler=lambda s, t: ""),
                        ]),
                ]),
        ]

    def _priv_tree(self) -> list[Cmd]:
        tree = self._priv_tree_base()
        # Telnet / SSH clients, clear line (cli/remote.py); clock set (cli/ntp.py).
        from simulator_core.cli import ntp as ntp_cli, remote as remote_cli
        tree += remote_cli.exec_cmds() + ntp_cli.exec_cmds()
        if self._aaa_owner() is not None:
            from simulator_core.cli import file_transfer as ft_cli     # delete flash: (cli/file_transfer.py)
            tree += ft_cli.exec_cmds()
        if self._aaa_owner() is not None:
            from simulator_core.cli import aaa as aaa_cli      # test aaa (cli/aaa.py)
            tree += aaa_cli.exec_cmds()
        self._graft(tree, ("clear",), remote_cli.clear_cmds())
        from simulator_core.cli.acl import acl_clear_cmd
        self._graft(tree, ("clear",), [acl_clear_cmd()])
        self._graft(tree, ("clear", "ip"), [acl_clear_cmd()])
        if self._is_router_device():
            from simulator_core.cli.nat import nat_clear_cmd
            self._graft(tree, ("clear", "ip"), [nat_clear_cmd()])
        if self._ospf_capable():
            # IPv6: routers and multilayer switches (l3/ipv6.py)
            from simulator_core.cli.ipv6 import ipv6_clear_cmd
            self._graft(tree, ("clear",), [ipv6_clear_cmd()])
            from simulator_core.cli.ospf import ospf_clear_cmd
            self._graft(tree, ("clear", "ip"), [ospf_clear_cmd()])
            from simulator_core.cli.prefix_list import prefix_list_clear_cmd
            self._graft(tree, ("clear", "ip"), [prefix_list_clear_cmd()])
            self._graft(tree, ("clear", "ipv6"), [prefix_list_clear_cmd(v6=True)])
        return tree

    def _priv_tree_base(self) -> list[Cmd]:
        from simulator_core.cli.file_transfer import copy_children

        def to_running() -> list[Cmd]:
            return [Cmd("running-config", "Update (merge with) current system configuration",
                        handler=lambda s, t: s._cmd_copy(t)),
                    Cmd("system:running-config", "Update (merge with) current system configuration",
                        handler=lambda s, t: s._cmd_copy(t))]
        return [
            Cmd("configure", "Enter configuration mode",
                children=[
                    Cmd("terminal", "Enter global configuration mode",
                        handler=lambda s, t: s._cmd_conf_terminal(t)),
                ],
                # IOS: bare 'configure' asks where to configure from
                handler=lambda s, t: s._cmd_conf_prompt(t)),
            Cmd("enable",    "Enter privileged EXEC mode (already enabled)",
                handler=lambda s, t: ""),
            Cmd("terminal",  "Set terminal line parameters",
                children=[
                    Cmd("length", "Set number of lines on a screen",
                        args_hint="<0-512>", handler=lambda s, t: s._cmd_terminal(t)),
                    Cmd("width",  "Set width of the display terminal",
                        args_hint="<0-512>", handler=lambda s, t: s._cmd_terminal(t)),
                    Cmd("monitor", "Copy debug output to the current terminal line",
                        handler=lambda s, t: ""),
                    Cmd("no",     "Negate a command or set its defaults",
                        children=[
                            Cmd("monitor", "Stop copying debug output",
                                handler=lambda s, t: ""),
                        ]),
                ]),
            Cmd("disable",   "Exit privileged EXEC mode",
                handler=lambda s, t: s._cmd_disable(t)),
            Cmd("ping",      "Send ICMP echo messages",
                args_hint="<ip-address> [repeat <n>]",
                handler=lambda s, t: s._cmd_ping(t)),
            traceroute_cmd(),
            Cmd("show",      "Show running system information",
                children=self._show_subcmds(), handler=None),
            Cmd("debug",     "Debugging functions (not supported)",
                handler=lambda s, t: "% debug: not supported in this simulator."),
            Cmd("undebug",   "Disable debugging",
                handler=lambda s, t: "% undebug: not supported in this simulator."),
            Cmd("reload",    "Halt and perform a cold restart",
                handler=lambda s, t: s._cmd_reload(t)),
            Cmd("dir",       "List files on a filesystem",
                args_hint="[flash:]",
                handler=lambda s, t: s._cmd_dir(t)),
            Cmd("rename",    "Rename a file",
                args_hint="flash:<source> flash:<destination>",
                handler=lambda s, t: s._cmd_rename(t)),
            Cmd("write",     "Write running configuration to memory",
                children=[
                    Cmd("memory",   "Write to NV memory",
                        handler=lambda s, t: s._save_startup_config()),
                    Cmd("terminal", "Write to terminal",
                        handler=lambda s, t: s._cmd_show_running(t)),
                    Cmd("erase",    "Erase the startup configuration",
                        handler=lambda s, t: s._cmd_erase_startup(t)),
                ],
                # 'write' alone defaults to 'write memory'
                handler=lambda s, t: s._save_startup_config()),
            # running-config, startup-config, flash:, tftp:, ftp:, scp: (cli/file_transfer.py)
            Cmd("copy",      "Copy from one file to another",
                children=copy_children(to_running)),
            Cmd("erase",     "Erase a filesystem",
                children=[
                    Cmd("startup-config", "Erase the startup configuration",
                        handler=lambda s, t: s._cmd_erase_startup(t)),
                ]),
            Cmd("logout",    "Exit from the EXEC",
                handler=lambda s, t: s._logout()),
            Cmd("clear",     "Reset functions",
                children=[
                    Cmd("port-security", "Deletes secure addresses",
                        handler=lambda s, t: s._cmd_clear_port_security(t)),
                    clear_lldp_tree(),
                    Cmd("counters", "Clear counters on one or all interfaces",
                        handler=lambda s, t: s._cmd_clear_counters(t)),
                    Cmd("arp",  "Delete entries from the ARP table",
                        handler=lambda s, t: ""),
                    Cmd("ip",   "IP", children=[_clear_ip_dhcp_tree(),
                                                _clear_arp_inspection_tree()]),
                    Cmd("mac",  "MAC forwarding table",
                        children=[
                            Cmd("address-table", "MAC forwarding table",
                                children=[
                                    Cmd("dynamic", "Dynamic entries",
                                        handler=lambda s, t: s._cmd_clear_mac(t)),
                                ],
                                handler=lambda s, t: s._cmd_clear_mac(t)),
                        ]),
                ]),
            Cmd("exit",      "Exit from the EXEC",
                handler=lambda s, t: s._logout()),
        ]

    def _ospf_capable(self) -> bool:
        """A router, or a switch that can route (Catalyst 3650 / 9300 / 9500)."""
        device = self.simulation.topology.devices.get(self.device_id)
        return device is not None and (self._is_router_device() or bool(device.supports_l3_routing))

    @staticmethod
    def _graft(tree: list[Cmd], path: tuple, extra: list[Cmd]) -> None:
        """Add *extra* under the node at keyword *path* (e.g. ("no", "ip"))."""
        nodes = tree
        node = None
        for word in path:
            node = next(c for c in nodes if c.keyword == word)
            nodes = node.children
        node.children = node.children + extra

    def _global_tree(self) -> list[Cmd]:
        tree = self._global_tree_common()
        # SSH, login block-for, security passwords (cli/remote.py); clock, NTP (cli/ntp.py).
        from simulator_core.cli import ntp as ntp_cli, remote as remote_cli
        tree += remote_cli.global_cmds(negate=False) + ntp_cli.global_cmds(negate=False)
        self._graft(tree, ("no",), remote_cli.global_cmds(negate=True)
                    + ntp_cli.global_cmds(negate=True))
        self._graft(tree, ("ip",), remote_cli.ip_global_cmds(negate=False))
        self._graft(tree, ("no", "ip"), remote_cli.ip_global_cmds(negate=True))
        if self._aaa_owner() is not None:
            # ip ftp | tftp | scp (cli/file_transfer.py)
            from simulator_core.cli import file_transfer as ft_cli
            self._graft(tree, ("ip",), ft_cli.ip_global_cmds(negate=False))
            self._graft(tree, ("no", "ip"), ft_cli.ip_global_cmds(negate=True))
        if self._aaa_owner() is not None:
            # aaa, tacacs / radius servers (cli/aaa.py)
            from simulator_core.cli import aaa as aaa_cli
            tree += aaa_cli.global_cmds(negate=False)
            self._graft(tree, ("no",), aaa_cli.global_cmds(negate=True))
            self._graft(tree, ("ip",), aaa_cli.ip_global_cmds(negate=False))
            self._graft(tree, ("no", "ip"), aaa_cli.ip_global_cmds(negate=True))
            # snmp-server (cli/snmp.py)
            from simulator_core.cli import snmp as snmp_cli
            tree += snmp_cli.global_cmds(negate=False)
            self._graft(tree, ("no",), snmp_cli.global_cmds(negate=True))
        from simulator_core.cli.acl import acl_global_cmds, acl_ip_global_cmd
        tree += acl_global_cmds(negate=False)
        self._graft(tree, ("no",), acl_global_cmds(negate=True))
        self._graft(tree, ("ip",), [acl_ip_global_cmd(negate=False)])
        self._graft(tree, ("no", "ip"), [acl_ip_global_cmd(negate=True)])
        if self._is_router_device():
            from simulator_core.cli.nat import nat_global_cmd
            self._graft(tree, ("ip",), [nat_global_cmd(negate=False)])
            self._graft(tree, ("no", "ip"), [nat_global_cmd(negate=True)])
        if self._ospf_capable():
            from simulator_core.cli.ipv6 import ipv6_global_cmd
            tree.append(ipv6_global_cmd(negate=False))
            self._graft(tree, ("no",), [ipv6_global_cmd(negate=True)])
            from simulator_core.cli.ospf import ospf_global_cmds
            tree += ospf_global_cmds(negate=False)
            self._graft(tree, ("no",), ospf_global_cmds(negate=True))
            from simulator_core.cli.prefix_list import prefix_list_ip_cmd
            self._graft(tree, ("ip",), [prefix_list_ip_cmd(negate=False)])
            self._graft(tree, ("no", "ip"), [prefix_list_ip_cmd(negate=True)])
            self._graft(tree, ("ipv6",), [prefix_list_ip_cmd(negate=False, v6=True)])
            self._graft(tree, ("no", "ipv6"), [prefix_list_ip_cmd(negate=True, v6=True)])
        if self._is_router_device():
            from simulator_core.cli.telephony import voice_global_cmds
            tree.append(Cmd("config-register", "Define the configuration register",
                            args_hint="<0x0-0xFFFF>",
                            handler=lambda s, t: s._cmd_config_register(t)))
            tree += self._voice_cmds(voice_global_cmds(negate=False))
            no = next(c for c in tree if c.keyword == "no")
            no.children = no.children + self._voice_cmds(voice_global_cmds(negate=True))
        if self._get_switch() is not None:
            from simulator_core.cli.raguard import graft_global
            graft_global(tree)
        if self._ospf_capable():
            # First hop redundancy: track objects, fhrp version (cli/fhrp.py).
            from simulator_core.cli.fhrp import global_cmds
            tree += global_cmds(negate=False, xe=self._fhrp_xe())
            self._graft(tree, ("no",), global_cmds(negate=True, xe=self._fhrp_xe()))
        return tree

    def _voice_cmds(self, cmds: list[Cmd]) -> list[Cmd]:
        """Voice commands this router runs: no CME on an ASR 1001-X (CUBE only)."""
        if self._router_platform().cme:
            return cmds
        return [c for c in cmds if c.keyword not in _CME_ONLY]

    def _global_tree_common(self) -> list[Cmd]:
        return [
            _errdisable_tree(negate=False),
            _load_balance_tree(negate=False),
            _mac_table_tree(negate=False),
            Cmd("hostname",   "Set system's network name",
                args_hint="<hostname>",
                handler=lambda s, t: s._cmd_hostname(t)),
            Cmd("spanning-tree", "Spanning tree configuration",
                children=[
                    # Always on in this simulator (and on IOS 12.2+): accepted,
                    # so a saved configuration that lists it loads cleanly.
                    Cmd("extend",  "Spanning Tree 802.1t extensions",
                        children=[
                            Cmd("system-id", "Extend system-id into priority portion of the bridge id",
                                handler=lambda s, t: ""),
                        ]),
                    Cmd("mode",    "Set STP mode",
                        children=[
                            Cmd("pvst",       "PVST+ mode",
                                handler=lambda s, t: s._cmd_stp_mode(t, "pvst")),
                            Cmd("rapid-pvst", "Rapid PVST+ mode",
                                handler=lambda s, t: s._cmd_stp_mode(t, "rapid-pvst")),
                            Cmd("mst",        "MSTP mode",
                                handler=lambda s, t: s._cmd_stp_mode(t, "mst")),
                        ]),
                    _stp_global_vlan_tree(negate=False),
                    Cmd("portfast", "Global PortFast settings",
                        children=[
                            Cmd("default", "Enable PortFast on all access ports",
                                handler=lambda s, t: s._cmd_stp_portfast_default(t)),
                            Cmd("bpduguard", "Enable BPDU Guard globally",
                                children=[
                                    Cmd("default", "Enable bpdu guard by default on all portfast edge ports",
                                        handler=lambda s, t: s._cmd_stp_default(t, "bpduguard", True)),
                                ]),
                            Cmd("bpdufilter", "Enable BPDU Filter globally",
                                children=[
                                    Cmd("default", "Enable bpdu filter by default on all portfast edge ports",
                                        handler=lambda s, t: s._cmd_stp_default(t, "bpdufilter", True)),
                                ]),
                        ]),
                    Cmd("loopguard", "Spanning tree loopguard options",
                        children=[
                            Cmd("default", "Enable loopguard by default on all ports",
                                handler=lambda s, t: s._cmd_stp_default(t, "loopguard", True)),
                        ]),
                    Cmd("backbonefast", "BackboneFast (no-op in sim)",
                        handler=lambda s, t: ""),
                    Cmd("uplinkfast",   "UplinkFast (no-op in sim)",
                        handler=lambda s, t: ""),
                    Cmd("pathcost",     "Global path-cost method",
                        children=[
                            Cmd("method", "Path-cost method",
                                children=[
                                    Cmd("short", "16-bit short method",
                                        handler=lambda s, t: ""),
                                    Cmd("long",  "32-bit long method",
                                        handler=lambda s, t: ""),
                                ]),
                        ]),
                ]),
            Cmd("interface",  "Select an interface to configure",
                args_hint="<interface-name> | range | vlan | loopback",
                handler=lambda s, t: s._cmd_enter_iface(t)),
            Cmd("vlan",       "Configure a VLAN",
                args_hint="<vlan-list e.g. 10,20-25>",
                handler=lambda s, t: s._cmd_enter_vlan(t)),
            Cmd("line",       "Configure a terminal line",
                args_hint="[console|vty|aux] <first> [last]",
                handler=lambda s, t: s._cmd_enter_line(t)),
            Cmd("username",   "Establish User Name Authentication",
                args_hint="<name> privilege <0-15> secret <password>",
                handler=lambda s, t: s._cmd_username(t),
                arg_help=username_arg_help),
            Cmd("enable",     "Modify enable password parameters",
                children=[
                    Cmd("secret",   "Assign the privileged level secret",
                        args_hint="<password>",
                        handler=lambda s, t: s._cmd_enable_secret(t)),
                    Cmd("password", "Assign the privileged level password",
                        args_hint="<password>",
                        handler=lambda s, t: s._cmd_enable_password(t)),
                ]),
            Cmd("no",         "Negate a command or set its defaults",
                children=[
                    Cmd("spanning-tree", "Spanning Tree Subsystem",
                        children=[
                            Cmd("mode", "Spanning tree operating mode",
                                handler=lambda s, t: s._cmd_no_stp_mode(t), children=[
                                    Cmd(m, h, handler=lambda s, t: s._cmd_no_stp_mode(t))
                                    for m, h in (("pvst", "Per-Vlan spanning tree mode"),
                                                 ("rapid-pvst", "Per-Vlan rapid spanning tree mode"),
                                                 ("mst", "Multiple spanning tree mode"))]),
                            _stp_global_vlan_tree(negate=True),
                            Cmd("portfast", "Spanning tree portfast options", children=[
                                Cmd("default", "Disable portfast by default",
                                    handler=lambda s, t: s._cmd_stp_default(t, "portfast", False)),
                                Cmd("bpduguard", "Spanning tree bpduguard", children=[
                                    Cmd("default", "Disable bpdu guard by default",
                                        handler=lambda s, t: s._cmd_stp_default(t, "bpduguard", False))]),
                                Cmd("bpdufilter", "Spanning tree bpdufilter", children=[
                                    Cmd("default", "Disable bpdu filter by default",
                                        handler=lambda s, t: s._cmd_stp_default(t, "bpdufilter", False))]),
                            ]),
                            Cmd("loopguard", "Spanning tree loopguard options", children=[
                                Cmd("default", "Disable loopguard by default",
                                    handler=lambda s, t: s._cmd_stp_default(t, "loopguard", False))]),
                        ]),
                    _no_interface_tree(),
                    _load_balance_tree(negate=True),
                    _errdisable_tree(negate=True),
                    _mac_table_tree(negate=True),
                    Cmd("vlan", "Delete a VLAN",
                        args_hint="<vlan-list e.g. 10,20-25>",
                        handler=lambda s, t: s._cmd_no_vlan(t)),
                    Cmd("ip",   "Negate IP configuration",
                        children=[
                            Cmd("route", "Remove a static route",
                                args_hint="<network> <mask> <next-hop>",
                                handler=lambda s, t: s._cmd_no_ip_route(t)),
                            Cmd("routing", "Disable IP routing",
                                handler=lambda s, t: s._cmd_ip_routing(t, False)),
                            Cmd("default-gateway", "Remove default gateway",
                                handler=lambda s, t: s._cmd_no_ip_default_gateway(t)),
                            *name_global_cmds(negate=True),
                            Cmd("domain-lookup", "Disable DNS lookups",
                                handler=lambda s, t: s._cmd_no_ip_domain_lookup(t)),
                            Cmd("domain", "IP DNS Resolver", children=[
                                Cmd("lookup", "Disable DNS lookups",
                                    handler=lambda s, t: s._cmd_no_ip_domain_lookup(t)),
                                Cmd("name", "Remove the default domain name",
                                    handler=lambda s, t: s._cmd_no_ip_domain_name(t)),
                            ]),
                            _ip_dhcp_global_tree(negate=True),
                            _arp_global_tree(negate=True),
                            _source_binding_tree(negate=True),
                        ]),
                    Cmd("service", "Modify use of network based services",
                        children=[_service_dhcp_cmd(False),
                                  Cmd("timestamps", "Timestamp debug/log messages",
                                      handler=lambda s, t: _service_timestamps(s, t, False))]),
                    Cmd("hostname", "Reset hostname",
                        handler=lambda s, t: s._cmd_hostname(["hostname", "Router"])),
                    Cmd("enable", "Remove enable password",
                        children=[
                            Cmd("secret",   "Remove enable secret",
                                handler=lambda s, t: s._cmd_no_enable_secret(t)),
                            Cmd("password", "Remove enable password",
                                handler=lambda s, t: s._cmd_no_enable_password(t)),
                        ]),
                    Cmd("username", "Remove a user account",
                        args_hint="<name>",
                        handler=lambda s, t: s._cmd_no_username(t)),
                    Cmd("logging", "Remove a logging destination",
                        args_hint="<host>",
                        handler=lambda s, t: s._cmd_no_logging(t)),
                    Cmd("cdp",    "Disable CDP",
                        children=[
                            Cmd("run",  "Disable CDP globally",
                                handler=lambda s, t: s._cmd_cdp_run(t, False)),
                        ]),
                    no_lldp_global_tree(),
                    no_vtp_global_tree(),
                    no_monitor_global_tree(),
                ]),
            Cmd("ip",         "IP configuration",
                children=[
                    Cmd("routing", "Enable IP routing",
                        handler=lambda s, t: s._cmd_ip_routing(t, True)),
                    Cmd("route",   "Establish a static route",
                        args_hint="<network> <mask> <next-hop>",
                        handler=lambda s, t: s._cmd_ip_route(t)),
                    Cmd("default-gateway", "Specify default gateway (for L2 switches)",
                        args_hint="<ip-address>",
                        handler=lambda s, t: s._cmd_ip_default_gateway(t)),
                    *name_global_cmds(negate=False),
                    Cmd("domain-lookup", "Enable DNS lookups",
                        handler=lambda s, t: s._cmd_ip_domain_lookup(t)),
                    Cmd("domain-name", "Define the default domain name",
                        args_hint="<name>",
                        handler=lambda s, t: s._cmd_ip_domain_name(t)),
                    Cmd("domain", "IP DNS Resolver", children=[
                        Cmd("lookup", "Enable DNS lookups",
                            handler=lambda s, t: s._cmd_ip_domain_lookup(t)),
                        Cmd("name", "Define the default domain name", args_hint="<name>",
                            handler=lambda s, t: s._cmd_ip_domain_name(["ip", "domain-name"] + t[3:])),
                    ]),
                    _ip_dhcp_global_tree(negate=False),
                    _arp_global_tree(negate=False),
                    _source_binding_tree(negate=False),
                ]),
            Cmd("logging",    "Modify message logging facilities",
                args_hint="[buffered|console|host|on|synchronous] ...",
                handler=lambda s, t: s._cmd_logging(t)),
            Cmd("service",    "Modify use of network based services",
                children=[
                    Cmd("password-encryption", "Encrypt system passwords",
                        handler=lambda s, t: s._cmd_service_password_encryption(t)),
                    Cmd("timestamps",          "Timestamp debug/log messages",
                        handler=lambda s, t: _service_timestamps(s, t, True)),
                    _service_dhcp_cmd(True),
                ]),
            Cmd("cdp",        "Configure CDP",
                children=[
                    Cmd("run",      "Enable CDP globally",
                        handler=lambda s, t: s._cmd_cdp_run(t, True)),
                    Cmd("timer",    "Set CDP advertisement interval",
                        args_hint="<seconds>",
                        handler=lambda s, t: s._cmd_cdp_timer(t)),
                    Cmd("holdtime", "Set CDP holdtime",
                        args_hint="<seconds>",
                        handler=lambda s, t: s._cmd_cdp_holdtime(t)),
                ]),
            lldp_global_tree(),
            vtp_global_tree(),
            monitor_global_tree(),
            Cmd("banner",     "Define a login banner",
                args_hint="motd | login | exec",
                handler=lambda s, t: s._cmd_banner(t)),
            Cmd("do",         "Run an EXEC command from config mode",
                args_hint="<exec-command>",
                handler=lambda s, t: s._cmd_do(t)),
            Cmd("exit",       "Exit from current mode",
                handler=lambda s, t: s._cmd_end(t)),
            Cmd("end",        "End and return to privileged EXEC",
                handler=lambda s, t: s._cmd_end(t)),
        ]

    def _iface_tree(self) -> list[Cmd]:
        tree = self._iface_tree_common()
        if self._ospf_capable():
            from simulator_core.cli.ospf import mtu_iface_cmds, ospf_iface_cmd
            self._graft(tree, ("ip",), [ospf_iface_cmd(negate=False)])
            self._graft(tree, ("no", "ip"), [ospf_iface_cmd(negate=True)])
            mtu, ip_mtu = mtu_iface_cmds(negate=False)
            no_mtu, no_ip_mtu = mtu_iface_cmds(negate=True)
            tree.append(mtu)
            self._graft(tree, ("no",), [no_mtu])
            self._graft(tree, ("ip",), [ip_mtu])
            self._graft(tree, ("no", "ip"), [no_ip_mtu])
            from simulator_core.cli.acl import acl_iface_cmd
            self._graft(tree, ("ip",), [acl_iface_cmd(negate=False)])
            self._graft(tree, ("no", "ip"), [acl_iface_cmd(negate=True)])
            from simulator_core.cli.ipv6 import ipv6_iface_cmd
            tree.append(ipv6_iface_cmd(negate=False))
            self._graft(tree, ("no",), [ipv6_iface_cmd(negate=True)])
        if self._is_router_device():
            from simulator_core.cli.nat import nat_iface_cmd
            self._graft(tree, ("ip",), [nat_iface_cmd(negate=False)])
            self._graft(tree, ("no", "ip"), [nat_iface_cmd(negate=True)])
            # A router's ports are routed: no switchport, spanning-tree,
            # EtherChannel or storm control (IOS: "% Invalid input").
            tree = [c for c in tree if c.keyword not in _SWITCH_ONLY_IFACE]
            no = next(c for c in tree if c.keyword == "no")
            no.children = [c for c in no.children if c.keyword not in _SWITCH_ONLY_IFACE]
        if self._get_switch() is not None:
            from simulator_core.cli.raguard import graft_iface
            graft_iface(tree)
        if self._ospf_capable():
            # HSRP, VRRP and GLBP (cli/fhrp.py).
            from simulator_core.cli.fhrp import iface_cmds
            tree += iface_cmds(negate=False, glbp=self._fhrp_glbp())
            self._graft(tree, ("no",), iface_cmds(negate=True, glbp=self._fhrp_glbp()))
        return tree

    def _iface_tree_common(self) -> list[Cmd]:
        return [
            Cmd("ip",          "Interface IP commands",
                children=[
                    Cmd("address",   "Set the IP address of an interface",
                        children=[
                            Cmd("dhcp", "IP Address negotiated via DHCP",
                                handler=lambda s, t: s._cmd_ip_address_dhcp(t)),
                            Cmd("A.B.C.D", "IP address", arg=lambda t: t[:1].isdigit(),
                                children=[
                                    Cmd("A.B.C.D", "IP subnet mask", arg=lambda t: True,
                                        handler=lambda s, t: s._cmd_ip_address(t)),
                                ]),
                        ]),
                    _helper_cmd(negate=False),
                    _iface_dhcp_tree(negate=False),
                    _iface_arp_tree(negate=False),
                ]),
            Cmd("no",          "Negate or reset to default",
                children=[
                    Cmd("ip",        "Remove IP configuration",
                        children=[
                            Cmd("address", "Remove IP address",
                                handler=lambda s, t: s._cmd_no_ip_address(t)),
                            _helper_cmd(negate=True),
                            _iface_dhcp_tree(negate=True),
                            _iface_arp_tree(negate=True),
                        ]),
                    Cmd("shutdown",  "Enable interface",
                        handler=lambda s, t: s._cmd_no_shutdown(t)),
                    Cmd("description","Remove description",
                        handler=lambda s, t: s._cmd_no_description(t)),
                    Cmd("switchport", "Reset switchport to default VLAN",
                        children=[
                            Cmd("nonegotiate", "Re-enable DTP negotiation",
                                handler=lambda s, t: s._cmd_switchport_nonegotiate(t, False)),
                            Cmd("voice", "Voice appliance attributes",
                                children=[
                                    Cmd("vlan", "Remove the voice VLAN",
                                        fallback=True, children=[],
                                        handler=lambda s, t: s._cmd_no_switchport_voice_vlan(t)),
                                ]),
                            _port_security_tree(negate=True),
                        ],
                        fallback=True,
                        handler=lambda s, t: s._cmd_no_switchport(t)),
                    Cmd("channel-group", "Etherchannel/port bundling configuration",
                        handler=lambda s, t: s._cmd_no_channel_group(t)),
                    Cmd("spanning-tree", "Spanning Tree Subsystem",
                        children=[
                            Cmd("portfast", "Disable PortFast on this interface",
                                fallback=True, children=[],
                                handler=lambda s, t: s._cmd_stp_portfast(t, False)),
                            Cmd("bpduguard", "Disable BPDU guard on this interface",
                                children=[Cmd("enable", "Disable BPDU guard",
                                              handler=lambda s, t: s._cmd_stp_bpduguard(t, False))],
                                handler=lambda s, t: s._cmd_stp_bpduguard(t, False)),
                            Cmd("bpdufilter", "Disable BPDU filter on this interface",
                                children=[Cmd("enable", "Disable BPDU filter",
                                              handler=lambda s, t: s._cmd_stp_bpdufilter(t, False))],
                                handler=lambda s, t: s._cmd_stp_bpdufilter(t, False)),
                            Cmd("guard", "Disable root/loop guard on this interface",
                                fallback=True, children=[],
                                handler=lambda s, t: s._cmd_stp_guard(t, "none")),
                            *_no_stp_iface_value_cmds(),
                        ]),
                    Cmd("cdp",       "Disable CDP on this interface",
                        children=[
                            Cmd("enable", "Disable CDP on this interface",
                                handler=lambda s, t: s._cmd_cdp_iface_enable(t, False)),
                        ]),
                    lldp_iface_tree(negate=True),
                    storm_control_iface_tree(negate=True),
                ]),
            Cmd("encapsulation", "Set encapsulation type for a subinterface",
                children=[
                    Cmd("dot1Q", "IEEE 802.1Q Virtual LAN",
                        args_hint="<vlan-id> [native]",
                        handler=lambda s, t: s._cmd_encapsulation_dot1q(t)),
                ]),
            Cmd("shutdown",    "Shutdown the selected interface",
                handler=lambda s, t: s._cmd_shutdown(t)),
            Cmd("description", "Interface specific description",
                args_hint="<description-text>",
                handler=lambda s, t: s._cmd_description(t)),
            Cmd("switchport",  "Switch port configuration",
                children=[
                    Cmd("mode",   "Set interface mode",
                        children=[
                            Cmd("access",  "Set access mode",
                                handler=lambda s, t: s._cmd_switchport_mode_access(t)),
                            Cmd("trunk",   "Set trunk mode",
                                handler=lambda s, t: s._cmd_switchport_mode_trunk(t)),
                            Cmd("dynamic", "Set dynamic negotiation mode",
                                children=[
                                    Cmd("auto",      "Set to dynamic auto",
                                        handler=lambda s, t: s._cmd_switchport_mode_dynamic(t, "auto")),
                                    Cmd("desirable", "Set to dynamic desirable",
                                        handler=lambda s, t: s._cmd_switchport_mode_dynamic(t, "desirable")),
                                ]),
                        ]),
                    Cmd("access", "Set access VLAN",
                        children=[
                            Cmd("vlan", "Assign access VLAN",
                                args_hint="<vlan-id>",
                                handler=lambda s, t: s._cmd_switchport_access_vlan(t)),
                        ]),
                    Cmd("voice",  "Voice appliance attributes",
                        children=[
                            Cmd("vlan", "VLAN for voice application",
                                args_hint="<1-4094> | dot1p | none | untagged",
                                handler=lambda s, t: s._cmd_switchport_voice_vlan(t)),
                        ]),
                    Cmd("trunk",  "Trunk configuration",
                        children=[
                            Cmd("native",  "Set native VLAN on trunk",
                                children=[
                                    Cmd("vlan", "Native VLAN",
                                        args_hint="<vlan-id>",
                                        handler=lambda s, t: s._cmd_switchport_trunk_native_vlan(t)),
                                ]),
                            Cmd("allowed", "Set allowed VLANs on trunk",
                                children=[
                                    Cmd("vlan", "Allowed VLANs",
                                        args_hint="<vlan-list>",
                                        handler=lambda s, t: s._cmd_switchport_trunk_allowed_vlan(t)),
                                ]),
                            Cmd("encapsulation", "Set trunk encapsulation",
                                children=[
                                    Cmd("dot1q", "IEEE 802.1Q encapsulation",
                                        handler=lambda s, t: s._cmd_switchport_trunk_encap(t, "dot1q")),
                                    Cmd("isl",   "ISL encapsulation (not simulated)",
                                        handler=lambda s, t: "% ISL encapsulation is not supported."),
                                ]),
                            Cmd("pruning", "Prune VLANs from trunk (no-op in sim)",
                                handler=lambda s, t: ""),
                        ]),
                    Cmd("nonegotiate", "Device will not engage in negotiation protocol on this interface",
                        handler=lambda s, t: s._cmd_switchport_nonegotiate(t, True)),
                    _port_security_tree(negate=False),
                ],
                # Bare "switchport": a routed port becomes a switch port again.
                handler=lambda s, t: s._cmd_switchport(t)),
            Cmd("spanning-tree", "Spanning tree configuration",
                children=[
                    Cmd("portfast",    "Enable PortFast on this interface",
                        children=[
                            Cmd("disable", "Disable PortFast",
                                handler=lambda s, t: s._cmd_stp_portfast(t, False)),
                            Cmd("trunk",   "Enable PortFast on trunk (no-op)",
                                handler=lambda s, t: ""),
                        ],
                        handler=lambda s, t: s._cmd_stp_portfast(t, True)),
                    Cmd("bpduguard",   "BPDU guard",
                        children=[
                            Cmd("enable",  "Enable BPDU guard",
                                handler=lambda s, t: s._cmd_stp_bpduguard(t, True)),
                            Cmd("disable", "Disable BPDU guard",
                                handler=lambda s, t: s._cmd_stp_bpduguard(t, False)),
                        ]),
                    Cmd("bpdufilter",  "BPDU filter",
                        children=[
                            Cmd("enable",  "Enable BPDU filter",
                                handler=lambda s, t: s._cmd_stp_bpdufilter(t, True)),
                            Cmd("disable", "Disable BPDU filter",
                                handler=lambda s, t: s._cmd_stp_bpdufilter(t, False)),
                        ]),
                    Cmd("guard",       "Spanning tree guard",
                        children=[
                            Cmd("root", "Enable root guard",
                                handler=lambda s, t: s._cmd_stp_guard(t, "root")),
                            Cmd("loop", "Enable loop guard",
                                handler=lambda s, t: s._cmd_stp_guard(t, "loop")),
                            Cmd("none", "Disable guard",
                                handler=lambda s, t: s._cmd_stp_guard(t, "none")),
                        ]),
                    Cmd("cost",        "Port path cost", children=[
                        Cmd("<1-200000000>", "port path cost", arg=_int_in(1, 200000000),
                            handler=lambda s, t: s._cmd_stp_port_cost(t))]),
                    Cmd("port-priority", "Port priority", children=[
                        Cmd("<0-240>", "port priority in increments of 16", arg=_int_in(0, 240),
                            handler=lambda s, t: s._cmd_stp_port_priority_iface(t))]),
                    _stp_iface_vlan_tree(),
                ]),
            _channel_group_tree(),
            Cmd("channel-protocol", "EtherChannel protocol (lacp/pagp)",
                args_hint="<lacp|pagp>",
                handler=lambda s, t: ""),
            Cmd("cdp",         "CDP interface configuration",
                children=[
                    Cmd("enable", "Enable CDP on this interface",
                        handler=lambda s, t: s._cmd_cdp_iface_enable(t, True)),
                ]),
            lldp_iface_tree(negate=False),
            storm_control_iface_tree(negate=False),
            Cmd("speed",       "Configure interface speed",
                args_hint="<10|100|1000|10000|auto>",
                handler=lambda s, t: s._cmd_iface_speed(t)),
            Cmd("duplex",      "Configure duplex operation",
                children=[
                    Cmd("auto", "Auto-duplex",
                        handler=lambda s, t: s._cmd_iface_duplex(t, "auto")),
                    Cmd("full", "Full-duplex",
                        handler=lambda s, t: s._cmd_iface_duplex(t, "full")),
                    Cmd("half", "Half-duplex",
                        handler=lambda s, t: s._cmd_iface_duplex(t, "half")),
                ]),
            Cmd("do",          "Run an EXEC command from config mode",
                args_hint="<exec-command>",
                handler=lambda s, t: s._cmd_do(t)),
            Cmd("exit",        "Exit from interface configuration mode",
                handler=lambda s, t: s._cmd_end(t)),
            Cmd("end",         "End and return to privileged EXEC",
                handler=lambda s, t: s._cmd_end(t)),
        ]

    def _vlan_tree(self) -> list[Cmd]:
        return [
            Cmd("name",    "Set the VLAN name",
                args_hint="<vlan-name>",
                handler=lambda s, t: s._cmd_vlan_name(t)),
            Cmd("no",      "Negate a command or set its defaults",
                children=[
                    Cmd("name", "Reset VLAN name to default",
                        handler=lambda s, t: s._cmd_no_vlan_name(t)),
                    Cmd("shutdown", "Turn VLAN switching back on",
                        handler=lambda s, t: s._cmd_vlan_shutdown(t, False)),
                    Cmd("state", "Make the VLAN active again",
                        handler=lambda s, t: s._cmd_vlan_state(t, False)),
                ]),
            Cmd("shutdown", "Shutdown VLAN switching",
                handler=lambda s, t: s._cmd_vlan_shutdown(t, True)),
            Cmd("state",   "Operational state of the VLAN",
                children=[
                    Cmd("active",  "VLAN Active State",
                        handler=lambda s, t: s._cmd_vlan_state(t, False)),
                    Cmd("suspend", "VLAN Suspended State",
                        handler=lambda s, t: s._cmd_vlan_state(t, True)),
                ]),
            Cmd("do",      "Run an EXEC command from config mode",
                args_hint="<exec-command>",
                handler=lambda s, t: s._cmd_do(t)),
            Cmd("exit",    "Exit from VLAN configuration mode",
                handler=lambda s, t: s._cmd_end(t)),
            Cmd("end",     "End and return to privileged EXEC",
                handler=lambda s, t: s._cmd_end(t)),
        ]

    def _line_tree(self) -> list[Cmd]:
        from simulator_core.cli.remote import line_cmds
        tree = self._line_tree_base()
        tree += line_cmds(negate=False)
        self._graft(tree, ("no",), line_cmds(negate=True))
        if self._aaa_owner() is not None:
            # login authentication, authorization exec, accounting exec (cli/aaa.py)
            from simulator_core.cli import aaa as aaa_cli
            tree += aaa_cli.line_cmds(negate=False)
            self._graft(tree, ("no",), aaa_cli.line_cmds(negate=True))
            self._graft(tree, ("login",), aaa_cli.line_login_cmds(negate=False) + [
                Cmd("local", "Local password checking", handler=lambda s, t: s._cmd_line_login(t))])
            self._graft(tree, ("no", "login"), aaa_cli.line_login_cmds(negate=True))
        return tree

    def _line_tree_base(self) -> list[Cmd]:
        return [
            Cmd("login",          "Enable password checking",
                handler=lambda s, t: s._cmd_line_login(t)),
            Cmd("password",       "Set a password on the line",
                args_hint="<password>",
                handler=lambda s, t: s._cmd_line_password(t)),
            Cmd("exec-timeout",   "Set the EXEC command-line idle timeout",
                args_hint="<minutes> [seconds]",
                handler=lambda s, t: s._cmd_line_exec_timeout(t)),
            Cmd("logging",        "Control logging to this line",
                children=[
                    Cmd("synchronous", "Synchronous logging output",
                        handler=lambda s, t: s._cmd_line_logging_sync(t)),
                ]),
            Cmd("transport",      "Define transport protocols for a line",
                children=[
                    Cmd("input", "Define input transport protocols",
                        args_hint="<protocol>",
                        handler=lambda s, t: s._cmd_line_transport(t)),
                ]),
            Cmd("privilege",      "Change privilege level for line",
                args_hint="level <0-15>",
                handler=lambda s, t: s._cmd_line_privilege(t),
                arg_help=line_privilege_arg_help),
            Cmd("no",            "Negate a command",
                children=[
                    Cmd("login", "Disable password checking",
                        handler=lambda s, t: s._cmd_line_no_login(t)),
                    Cmd("privilege", "Change privilege level for line",
                        children=[Cmd("level", "Assign default privilege level for line",
                                      handler=lambda s, t: s._cmd_line_no_privilege())]),
                    Cmd("password", "Remove password",
                        handler=lambda s, t: s._cmd_line_no_password(t)),
                    Cmd("exec-timeout", "Remove timeout",
                        handler=lambda s, t: s._cmd_line_no_exec_timeout(t)),
                    Cmd("logging",  "Disable logging",
                        children=[
                            Cmd("synchronous", "Disable synchronous logging",
                                handler=lambda s, t: s._cmd_line_no_logging_sync(t)),
                        ]),
                ]),
            Cmd("do",            "Run an EXEC command from config mode",
                args_hint="<exec-command>",
                handler=lambda s, t: s._cmd_do(t)),
            Cmd("exit",          "Exit from line configuration mode",
                handler=lambda s, t: s._cmd_end(t)),
            Cmd("end",           "End and return to privileged EXEC",
                handler=lambda s, t: s._cmd_end(t)),
        ]

    def _show_subcmds(self) -> list[Cmd]:
        cmds = self._show_subcmds_all()
        # SSH, login, keys (cli/remote.py); clock, NTP (cli/ntp.py).
        from simulator_core.cli import ntp as ntp_cli, remote as remote_cli
        cmds = [c for c in cmds if c.keyword != "clock"] + ntp_cli.show_cmds() + remote_cli.show_cmds()
        if self._aaa_owner() is not None:
            from simulator_core.cli import aaa as aaa_cli      # show aaa, show tacacs
            cmds += aaa_cli.show_cmds()
            from simulator_core.cli import snmp as snmp_cli    # show snmp
            cmds += snmp_cli.show_cmds()
            if not any(c.keyword == "flash:" for c in cmds):
                from simulator_core.cli import file_transfer as ft_cli     # show flash:
                cmds += ft_cli.show_cmds()
        self._graft(cmds, ("ip",), remote_cli.show_ip_cmds())
        from simulator_core.cli.acl import acl_show_cmd
        cmds.append(acl_show_cmd())
        self._graft(cmds, ("ip",), [acl_show_cmd()])
        if self._is_router_device():
            from simulator_core.cli.nat import nat_show_cmd
            self._graft(cmds, ("ip",), [nat_show_cmd()])
        if self._ospf_capable():
            from simulator_core.cli.ipv6 import ipv6_show_cmd
            cmds.append(ipv6_show_cmd())
            from simulator_core.cli.ospf import ospf_show_cmds
            self._graft(cmds, ("ip",), ospf_show_cmds())
            from simulator_core.cli.prefix_list import prefix_list_show_cmd
            self._graft(cmds, ("ip",), [prefix_list_show_cmd()])
            self._graft(cmds, ("ipv6",), [prefix_list_show_cmd(v6=True)])
        if self._is_router_device():
            from simulator_core.cli.telephony import voice_show_cmds
            cmds += self._voice_cmds(voice_show_cmds())
        if self._get_switch() is not None:
            from simulator_core.cli.raguard import graft_show
            graft_show(cmds)
        if self._ospf_capable():
            from simulator_core.cli.fhrp import show_cmds
            cmds += show_cmds(glbp=self._fhrp_glbp())
        return cmds

    def _show_subcmds_all(self) -> list[Cmd]:
        return [
            Cmd("version",     "System hardware and software status",
                handler=lambda s, t: s._cmd_show_version(t)),
            Cmd("ip",          "IP information",
                children=[
                    Cmd("interface", "IP interface status and configuration",
                        children=[
                            Cmd("brief", "Brief summary of IP status",
                                handler=lambda s, t: s._cmd_show_ip_int_brief(t)),
                        ] + [
                            Cmd(name, f"Interface {name}",
                                handler=lambda s, t, n=name: s._cmd_show_ip_iface(t, n))
                            for name in self._iface_names()
                        ],
                        # Also handle abbreviated name via the parent handler
                        handler=lambda s, t: s._show_ip_iface_dispatch(t),
                        fallback=True),
                    Cmd("route",     "IP routing table",
                        handler=lambda s, t: s._cmd_show_ip_route(t)),
                    Cmd("arp",       "IP ARP table",
                        handler=lambda s, t: s._cmd_show_arp(t),
                        children=[_show_arp_inspection_tree()]),
                    _show_ip_dhcp_tree(),
                    _show_source_tree(),
                ]),
            show_hosts_cmd(),
            Cmd("arp",         "ARP table",
                handler=lambda s, t: s._cmd_show_arp(t)),
            Cmd("mac",         "MAC forwarding table commands",
                children=[
                    Cmd("address-table", "MAC address forwarding table",
                        handler=lambda s, t: s._cmd_show_mac(t)),
                ]),
            Cmd("running-config", "Current operating configuration",
                children=[
                    Cmd("interface", "Interface configuration",
                        args_hint="<interface-name>",
                        handler=lambda s, t: s._show_running_iface_dispatch(t)),
                ],
                handler=lambda s, t: s._cmd_show_running(t)),
            Cmd("startup-config", "Contents of startup configuration",
                handler=lambda s, t: s._cmd_show_startup(t)),
            Cmd("vlan",        "VTP VLAN status",
                children=[
                    Cmd("brief", "VTP management domain status",
                        handler=lambda s, t: s._cmd_show_vlan_brief(t)),
                    Cmd("internal", "VLAN internal usage",
                        children=[
                            Cmd("usage", "VLAN internal usage",
                                handler=lambda s, t: s._cmd_show_vlan_internal(t)),
                        ]),
                ],
                handler=lambda s, t: s._cmd_show_vlan(t)),
            Cmd("cdp",         "CDP information",
                children=[
                    Cmd("neighbors", "CDP neighbor information",
                        children=[
                            Cmd("detail", "Show detailed CDP neighbor information",
                                handler=lambda s, t: s._cmd_show_cdp_neighbors_detail(t)),
                        ],
                        handler=lambda s, t: s._cmd_show_cdp_neighbors(t)),
                    Cmd("interface", "CDP interface status",
                        handler=lambda s, t: s._cmd_show_cdp_interface(t)),
                    Cmd("entry",     "CDP entry for a specific neighbor",
                        args_hint="*",
                        handler=lambda s, t: s._cmd_show_cdp_neighbors_detail(t)),
                ],
                handler=lambda s, t: s._cmd_show_cdp(t)),
            show_lldp_tree(),
            show_storm_control_tree(),
            show_monitor_tree(),
            show_vtp_tree(),
            show_dtp_tree(),
            Cmd("clock",       "Display the system clock",
                handler=lambda s, t: f"% Logical clock: tick {self.simulation.clock}"),
            Cmd("history",     "Display the session command history",
                handler=lambda s, t: "\n".join(f"  {c}" for c in s.history[-10:])),
            Cmd("logging",     "Display logging information",
                handler=lambda s, t: s._cmd_show_logging(t)),
            Cmd("users",        "Display information about terminal lines",
                handler=lambda s, t: s._cmd_show_users(t)),
            Cmd("spanning-tree", "Spanning tree information",
                children=[
                    Cmd("summary", "Summary of port states",
                        handler=lambda s, t: s._cmd_show_stp_summary(t)),
                    Cmd("detail",  "Detailed STP state",
                        handler=lambda s, t: s._cmd_show_stp_detail(t)),
                    Cmd("inconsistentports", "Show inconsistent ports",
                        handler=lambda s, t: s._cmd_show_stp_inconsistent(t)),
                    Cmd("vlan",    "VLAN Switch Spanning Trees", children=[
                        _vlan_arg([], handler=lambda s, t: s._cmd_show_stp_vlan_dispatch(t))]),
                    Cmd("active",  "Active ports in spanning tree",
                        handler=lambda s, t: s._cmd_show_stp_summary(t)),
                ],
                handler=lambda s, t: s._cmd_show_stp_vlan(t, None)),
            Cmd("port-security", "Show secure port information",
                handler=lambda s, t: s._cmd_show_port_security(t)),
            Cmd("errdisable", "Error disable", children=[
                Cmd("recovery", "Error disable recovery",
                    handler=lambda s, t: s._cmd_show_errdisable_recovery(t)),
                Cmd("detect", "Error disable detection",
                    handler=lambda s, t: s._cmd_show_errdisable_detect(t)),
            ]),
            Cmd("lacp", "Port channel/lacp information", children=[
                Cmd("neighbor", "Display LACP neighbor information",
                    handler=lambda s, t: s._cmd_show_lacp_neighbor(t)),
            ]),
            Cmd("pagp", "Port channel/pagp information", children=[
                Cmd("neighbor", "Display PAgP neighbor information",
                    handler=lambda s, t: s._cmd_show_pagp_neighbor(t)),
            ]),
            Cmd("etherchannel", "EtherChannel information",
                children=[
                    Cmd("summary",      "EtherChannel summary",
                        handler=lambda s, t: s._cmd_show_etherchannel_summary(t)),
                    Cmd("detail",       "EtherChannel detail",
                        handler=lambda s, t: s._cmd_show_etherchannel_detail(t)),
                    Cmd("port-channel", "Port-channel information",
                        handler=lambda s, t: s._cmd_show_etherchannel_port_channel(t)),
                    Cmd("load-balance", "Load-balance/frame-distribution scheme among ports in port-channel",
                        handler=lambda s, t: s._cmd_show_etherchannel_load_balance(t)),
                    Cmd("neighbors",    "LACP/PAgP neighbor information",
                        handler=lambda s, t: s._cmd_show_etherchannel_neighbors(t)),
                    Cmd("protocol",     "EtherChannel protocol",
                        handler=lambda s, t: s._cmd_show_etherchannel_summary(t)),
                ],
                handler=lambda s, t: s._cmd_show_etherchannel_summary(t)),
            Cmd("port-channel", "EtherChannel info (alias)",
                handler=lambda s, t: s._cmd_show_etherchannel_summary(t)),
            Cmd("interfaces",   "Show interfaces (with trunk support)",
                children=[
                    Cmd("trunk",   "Show trunk interfaces",
                        handler=lambda s, t: s._cmd_show_interfaces_trunk(t)),
                    Cmd("switchport", "Show interface switchport information",
                        handler=lambda s, t: s._cmd_show_switchport(None)),
                    Cmd("status",  "Brief interface status",
                        handler=lambda s, t: s._cmd_show_interfaces_status(t)),
                    Cmd("brief",   "Brief IP interface summary",
                        handler=lambda s, t: s._cmd_show_ip_int_brief(t)),
                ] + [
                    Cmd(name, f"Interface {name}",
                        handler=lambda s, t, n=name: s._cmd_show_interface(t, n))
                    for name in self._iface_names()
                ],
                handler=lambda s, t: s._show_interfaces_dispatch(t),
                fallback=True),
        ]

    def _iface_names(self) -> list[str]:
        """Return sorted interface names for the current device."""
        device = self.simulation.topology.devices.get(self.device_id)
        if not device:
            return []
        return sorted(device.interfaces.keys())

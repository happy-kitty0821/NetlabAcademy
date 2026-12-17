"""
simulator_core.cli
~~~~~~~~~~~~~~~~~~
Educational Cisco-style CLI for the NetLab Academy simulator.

Design:
- Command tree with prefix expansion (abbreviation) exactly as Cisco IOS.
- `?`  at any point lists completions with descriptions.
- Tab  completes the current token if unambiguous, returns the completed
  line; if ambiguous returns the partial line unchanged (IOS behaviour).
- Ambiguous abbreviations produce "% Ambiguous command: ..." like IOS.
- Per-interface show commands:
    show interfaces <iface>
    show running-config interface <iface>
- `show interfaces` shows ALL interfaces when no name is given.
- Full mode stack: USER_EXEC → PRIV_EXEC → GLOBAL_CONFIG → IFACE_CONFIG.
- No eval, no shell, no subprocess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional, TYPE_CHECKING

from simulator_core.cli.boot import BOOT_PROMPTS, BootCommands
from simulator_core.cli.cdp import CdpCommands
from simulator_core.cli.dhcp import DhcpCommands
from simulator_core.cli.dhcp_snooping import DhcpSnoopingCommands
from simulator_core.cli.engine import (
    _ambiguous,
    CLIMode,
    Cmd,
    _CONFIG_MODES,
    _format_help,
    arg_word_help,
    format_arg_help,
    _invalid,
    _invalid_at,
    _INVALID_HEADER,
    _match,
    _render_invalid,
    _step,
)
from simulator_core.cli.etherchannel import EtherChannelCommands
from simulator_core.cli.interfaces import InterfaceCommands
from simulator_core.cli.lldp import LldpCommands
from simulator_core.cli.names import NameCommands
from simulator_core.cli.ospf import OspfCommands
from simulator_core.cli.ospfv3 import Ospfv3Commands
from simulator_core.cli.raguard import RaGuardCommands
from simulator_core.cli.remote import RemoteCommands, host_cmds as _remote_host_cmds
from simulator_core.cli.ntp import NtpCommands
from simulator_core.cli.aaa import AAACommands
from simulator_core.cli.file_transfer import FileTransferCommands
from simulator_core.cli.snmp import SnmpCommands
from simulator_core.cli.fhrp import FhrpCommands
from simulator_core.cli.acl import AclCommands
from simulator_core.cli.nat import NatCommands
from simulator_core.cli.ipv6 import Ipv6Commands
from simulator_core.cli.phone import PhoneCommands
from simulator_core.cli.span import SpanCommands
from simulator_core.cli.storm_control import StormControlCommands
from simulator_core.cli.telephony import TelephonyCommands
from simulator_core.cli.traceroute import TracerouteCommands, tracert_cmd
from simulator_core.cli.dtp import DtpCommands
from simulator_core.cli.vtp import VtpCommands
from simulator_core.cli.routing import RoutingCommands
from simulator_core.cli.stp import StpCommands
from simulator_core.cli.switching import SwitchingCommands
from simulator_core.cli.system import SystemCommands
from simulator_core.cli.trees import CommandTrees
from simulator_core.cli.vlan import VlanCommands


if TYPE_CHECKING:
    from simulator_core.simulation import Simulation


# IOS commands a student may type on a PC out of habit.
_IOS_ONLY = ("enable", "disable", "configure", "write", "copy", "do", "show",
             "reload", "erase", "hostname")

_HOST_HINT = (
    "% This is an end device (PC or server): it has no enable or configure\n"
    "% mode and nothing to save. Set its address with\n"
    "%   ipconfig <ip> <mask> [<gateway>]   or   ipconfig /renew   (DHCP)\n"
    "% The lab keeps it when you stop or save. Type ? for the commands."
)



def _is_iface_keyword(token: str) -> bool:
    """``int``, ``interface``, ``interfaces``: the next word is an interface name."""
    t = token.lower()
    return len(t) >= 2 and ("interface".startswith(t) or "interfaces".startswith(t))


def _iface_context(before: list[str]) -> bool:
    """True when the word after *before* is an interface name."""
    last = before[-1].lower()
    if _is_iface_keyword(last):
        return True
    # interface range Fa0/1 - 2 , Gi0/1
    if last == "," or ("range".startswith(last) and len(before) >= 2
                       and _is_iface_keyword(before[-2])):
        return True
    return False


#: Output modifiers after "|", as IOS lists them (the ones the simulator runs).
_PIPE_FILTERS = (
    ("begin", "Begin with the line that matches"),
    ("count", "Count number of lines which match regular expression"),
    ("exclude", "Exclude lines that match"),
    ("include", "Include lines that match"),
    ("section", "Filter a section of output"),
)


def _format_pipe_help(items) -> str:
    width = max(len(k) for k, _ in items)
    return "\n".join(f"  {k:<{width}}  {h}" for k, h in items)


@dataclass
class CLISession(
    RemoteCommands,
    NtpCommands,
    AAACommands,
    CommandTrees,
    BootCommands,
    SystemCommands,
    InterfaceCommands,
    VlanCommands,
    StpCommands,
    SwitchingCommands,
    EtherChannelCommands,
    CdpCommands,
    LldpCommands,
    StormControlCommands,
    SpanCommands,
    TracerouteCommands,
    VtpCommands,
    DtpCommands,
    RoutingCommands,
    DhcpCommands,
    DhcpSnoopingCommands,
    PhoneCommands,
    TelephonyCommands,
    OspfCommands,
    Ospfv3Commands,
    RaGuardCommands,
    FhrpCommands,
    AclCommands,
    NatCommands,
    Ipv6Commands,
    NameCommands,
    FileTransferCommands,
    SnmpCommands,
):
    """
    Active terminal session on one simulated device.
    One session per open terminal window.
    """
    device_id: str
    simulation: "Simulation"
    mode: CLIMode = CLIMode.USER_EXEC
    current_iface: Optional[str] = None
    current_vlan: Optional[int] = None
    # Every VLAN of "vlan 10,20-25" (VLAN mode applies name/shutdown/state to each).
    current_vlans: list = field(default_factory=list)
    current_line: Optional[str] = None  # e.g. "console 0", "vty 0 4"
    current_pool: Optional[str] = None  # "ip dhcp pool <name>"
    # ("telephony", 0), ("ephone-dn", n), ("ephone", n), ("dial-peer", n),
    # ("voice-service", 0) or ("voice-sip", 0) in VOICE_CONFIG
    current_voice: Optional[tuple[str, int]] = None
    # "router ospf <pid>": the pid; "ipv6 router ospf <pid>": ("v3", pid)
    current_router: Optional[int | tuple[str, int | str]] = None
    current_acl: Optional[str] = None     # "ip access-list standard | extended <name>"
    # Pending interactive input (IOS prompts that read the next line):
    #   "press_return"  — session ended; waiting for RETURN to start a new one
    #   "login_user"    — "Username:" (login local)
    #   "login_pw"      — "Password:" for console login
    #   "enable_pw"     — "Password:" after enable
    #   "copy_dest"     — "Destination filename [startup-config]?"
    #   reload and boot prompts (cli/boot.py BOOT_PROMPTS): "reload_save",
    #   "reload_confirm", "boot_window", "setup_dialog", "copy_run_dest"
    pending_input: Optional[str] = None
    # Boot loader the device is stopped in: "rommon" (router, after Break)
    # or "switch" (2960, after the Mode button); None while IOS runs.
    boot_loader: Optional[str] = None
    _rommon_seq: int = 1
    _flash_ready: bool = False
    _pending_arg: Optional[str] = None
    _attempts: int = 0
    _login_user: Optional[str] = None
    _session_started: bool = False
    _exec_depth: int = 0
    # Highest syslog sequence already shown on this console.
    _syslog_cursor: int = 0
    # Commands typed in this session (show history)
    history: list[str] = field(default_factory=list)
    # Interfaces selected by 'interface range'; empty for a single interface.
    current_range: list[str] = field(default_factory=list)
    # The terminal line this session runs on: ("con", 0), or ("vty", n) for
    # a Telnet / SSH login (cli/remote.py); "transport" is "telnet" / "ssh".
    line: tuple = ("con", 0)
    transport: str = ""
    # A Telnet / SSH session opened from here: every line goes to it.
    remote: Optional["CLISession"] = None
    _remote_conn: object = None
    _remote_label: str = ""
    _depth: int = 0
    # On a vty session: the server end of its connection, and whether it ended.
    _vty_key: Optional[tuple] = None
    _peer_address: str = ""
    _ssh_local: bool = True
    _closed: bool = False
    # Console output produced without a command (a boot that finished on
    # its own), printed by the next drain_console.
    _console_backlog: list[str] = field(default_factory=list)

    def drain_console(self) -> list[str]:
        """
        Syslog messages for this device not yet shown on this console, in
        order (IOS prints them asynchronously on the console line).  Returns
        nothing when console logging is off ("no logging console").
        """
        backlog, self._console_backlog = self._console_backlog, []
        entries = self.simulation.syslog_since(self._syslog_cursor, self.device_id)
        self._syslog_cursor = self.simulation.syslog_last_seq
        if self.booting:
            return backlog   # IOS is not running: nothing logs to the console
        config = self._get_config()
        if config is not None and not config.logging_enabled:
            return backlog
        return backlog + [e.text for e in entries]

    @property
    def booting(self) -> bool:
        """True while the device is in its boot window or a boot loader."""
        return self.boot_loader is not None or self.pending_input == "boot_window"

    @property
    def boot_window(self) -> bool:
        """The device is booting and Break / the Mode button would stop it."""
        return self.pending_input == "boot_window"

    @property
    def input_hidden(self) -> bool:
        """True while the terminal must not echo what the user types."""
        if self.remote is not None:
            return self.remote.input_hidden
        if self.pending_input == "xfer":
            return self._xfer_hidden()          # copy ... scp: asks for a password
        return self.pending_input in ("login_pw", "enable_pw")

    def prompt(self) -> str:
        if self.remote is not None:
            return self.remote.prompt()
        if self.boot_loader is not None:
            return self._loader_prompt()
        pending_prompts = {
            **BOOT_PROMPTS,
            "press_return": "",
            "login_user": "Username: ",
            "login_pw": "Password: ",
            "enable_pw": "Password: ",
            "copy_dest": "Destination filename [startup-config]? ",
            "conf_source": "Configuring from terminal, memory, or network [terminal]? ",
            "ospf_clear": "Reset ALL OSPF processes? [no]: ",
            "ospfv3_clear": "Reset ALL OSPF processes? [no]: ",
            "ping6_iface": "Output Interface: ",
            "rsa_modulus": "How many bits in the modulus [512]: ",
            "rsa_replace": "% Do you really want to replace them? [yes/no]: ",
            "rsa_zeroize": "% Do you really want to remove these keys? [yes/no]: ",
        }
        if self.pending_input in pending_prompts:
            return pending_prompts[self.pending_input]
        if self.pending_input == "xfer":
            return self._xfer_prompt()          # copy / delete dialogs (cli/file_transfer.py)
        device = self.simulation.topology.devices.get(self.device_id)
        hostname = device.hostname if device else self.device_id
        suffixes = {
            CLIMode.USER_EXEC:     ">",
            CLIMode.PRIV_EXEC:     "#",
            CLIMode.GLOBAL_CONFIG: "(config)#",
            CLIMode.IFACE_CONFIG:  "(config-if)#",
            CLIMode.VLAN_CONFIG:   "(config-vlan)#",
            CLIMode.LINE_CONFIG:   "(config-line)#",
            CLIMode.DHCP_CONFIG:   "(dhcp-config)#",
            CLIMode.ROUTER_CONFIG: "(config-router)#",
        }
        if self.mode == CLIMode.VOICE_CONFIG:
            return f"{hostname}{self._voice_prompt()}"
        if self.mode == CLIMode.ACL_CONFIG:
            return f"{hostname}{self._acl_prompt()}"
        if self.mode == CLIMode.ROUTER_CONFIG and isinstance(self.current_router, tuple):
            from simulator_core.cli import aaa as aaa_cli
            if aaa_cli.submode(self.current_router):
                return f"{hostname}{aaa_cli.prompt_suffix(self.current_router[0])}"
            if self.current_router[0] == "raguard":
                return f"{hostname}(config-ra-guard)#"
            if self.current_router[0] == "vrrp":
                return f"{hostname}(config-if-vrrp)#"
            if self.current_router[0] == "track":
                return f"{hostname}(config-track)#"
            return f"{hostname}(config-rtr)#"
        if self.mode == CLIMode.IFACE_CONFIG and device is not None:
            iface = device.interfaces.get(self.current_iface or "")
            if iface is not None and iface.is_subinterface:
                return f"{hostname}(config-subif)#"
        return f"{hostname}{suffixes.get(self.mode, '>')}"

    def execute(self, raw: str) -> str:
        """
        Parse and execute a command line; returns the output text.

        Invalid-input errors are rendered IOS-style here, at the outermost
        call, with the caret aligned to the prompt the user typed at.
        """
        if self.remote is not None:
            # A Telnet / SSH session is open: the line is for the remote device.
            return self._remote_execute(raw)
        device = self.simulation.topology.devices.get(self.device_id)
        if device is not None and getattr(device, "is_cloud", False):
            return "% The Internet cloud has no console: it is the ISP and the hosts beyond it."
        prompt = self.prompt()
        # Record commands (IOS includes "show history" itself) but never a
        # line typed at an interactive prompt such as a password.
        is_command = self.pending_input is None and (
            self._session_started or not self._line_requires_login()
        )
        if self._exec_depth == 0 and raw.strip() and is_command:
            # Passwords in a URL or an snmp-server user line are hidden.
            from simulator_core.cli.file_transfer import mask_url_password
            from simulator_core.cli.snmp import mask_snmp_passwords
            line = mask_snmp_passwords(mask_url_password(raw.strip()))
            self.history.append(line)
            if self._aaa_user is not None:
                self._aaa_command(line)             # aaa accounting commands (cli/aaa.py)
        # VTP: a command that changes the VLAN database is refused on a
        # client and raises a server's revision (cli/vtp.py).
        switch = self._get_switch() if self._exec_depth == 0 else None
        vlans_before = switch.vlan_database() if switch is not None else None
        revision_before = switch.vtp.revision if switch is not None else None
        self._exec_depth += 1
        try:
            output = self._execute(raw)
        finally:
            self._exec_depth -= 1
        if vlans_before is not None:
            output = self._vtp_after_command(vlans_before, revision_before, output)
        if self._exec_depth == 0:
            output = _render_invalid(output, raw, prompt)
        return output

    def _execute(self, raw: str) -> str:
        """
        Parse and execute a command line.

        Returns the output string.  Never raises — unknown input returns
        the standard Cisco invalid-input error.

        Pipe filters (``| include``, ``| exclude``, ``| section``) are
        intercepted here before dispatch and applied to the output of the
        base command.  This means they work transparently for any command,
        including inside ``do`` from configuration mode.
        """
        # A device stopped in ROMMON / switch: runs boot-loader commands.
        if self.boot_loader is not None:
            return self._loader_execute(raw)
        # A new console session (or one waiting for RETURN after logout)
        # starts with the banner and, if configured, line login.
        if self.pending_input == "press_return":
            return self._start_session()
        if not self._session_started:
            # First input on a fresh terminal.  With console login configured
            # it only opens the login prompt (as pressing RETURN would);
            # otherwise the session starts silently and the command runs.
            greeting = self._start_session()
            if self.pending_input is not None:
                return greeting
        if self.pending_input is not None:
            return self._handle_pending_input(raw)

        line = raw.rstrip()
        stripped = line.strip()

        # Ctrl+Z is identical to 'end'
        if stripped == "\x1a" or stripped.lower() == "end":
            return self._cmd_end(["end"])

        if not stripped:
            return ""

        # Inline ?-help (can appear anywhere on the line)
        if stripped.endswith("?"):
            if "|" in stripped and stripped.partition("|")[0].strip():
                return self._pipe_help(stripped.partition("|")[2])
            return self._inline_help(stripped)

        # ── Pipe filter extraction ────────────────────────────────────────────
        # Split on the first '|' to separate the command from its filter
        # ("show run | include ip|vlan": the rest is the expression).  The
        # filter keyword may be abbreviated as on IOS: "| i", "| inc",
        # "| exc", "| sec", "| beg".
        pipe_filter: Optional[tuple[str, str]] = None  # (filter_type, pattern)
        if "|" in stripped and stripped.partition("|")[0].strip():
            cmd_part, _, filter_part = line.lstrip().partition("|")
            word = filter_part.split(None, 1)
            if not word:
                return "% Incomplete command."
            found = [k for k, _ in _PIPE_FILTERS if k.startswith(word[0].lower())]
            if len(found) != 1:
                col = len(cmd_part) + 1 + (len(filter_part) - len(filter_part.lstrip()))
                if len(found) > 1:
                    return _ambiguous(word[0], found)
                return " " * (len(self.prompt()) + col) + "^\n% Invalid input detected at '^' marker."
            pattern = word[1].strip() if len(word) > 1 else ""
            if not pattern:
                return "% Incomplete command."
            pipe_filter = (found[0], pattern)
            stripped = cmd_part.strip()

        tokens = stripped.split()

        # exit/end are universal; in EXEC modes exit/logout end the session
        first = tokens[0].lower()
        if first in ("exit", "quit", "logout") and self.mode in (CLIMode.USER_EXEC, CLIMode.PRIV_EXEC):
            return self._logout()
        if first in ("exit", "end", "quit"):
            return self._cmd_end(tokens)

        was_config = self.mode in _CONFIG_MODES
        tree = self._tree()
        if self.mode == CLIMode.IFACE_CONFIG and len(self.current_range) > 1:
            output = self._dispatch_on_range(tokens, tree)
        else:
            output = self._dispatch(tokens, tree)
        if output.startswith("% Invalid input") and self._is_host():
            fallback = self._phone_fallback if self._is_phone() else self._host_fallback
            output = fallback(tokens) or output
        elif output.startswith("% Invalid input"):
            output = self._maybe_telnet(tokens) or output   # "R1# 10.1.1.2" (cli/remote.py)

        # IOS: a command that is not valid in a sub-mode (interface, VLAN,
        # line) but is a valid global-configuration command runs in global
        # configuration, and the session leaves the sub-mode.  So
        # "interface g0/1" or "ip route ..." typed at (config-if)# work
        # instead of being rejected — a rejection would leave the following
        # commands applied to the previous interface.  An invalid-input
        # result has no side effects, so retrying in global mode is safe.
        if (self.mode in (CLIMode.IFACE_CONFIG, CLIMode.VLAN_CONFIG, CLIMode.LINE_CONFIG,
                          CLIMode.DHCP_CONFIG, CLIMode.VOICE_CONFIG, CLIMode.ROUTER_CONFIG,
                          CLIMode.ACL_CONFIG)
                and output.startswith("% Invalid input")):
            saved = (self.mode, self.current_iface, self.current_vlan,
                     self.current_line, self.current_range, self.current_pool,
                     self.current_voice, self.current_router, self.current_acl)
            self.mode = CLIMode.GLOBAL_CONFIG
            self.current_iface = None
            self.current_vlan = None
            self.current_line = None
            self.current_range = []
            self.current_pool = None
            self.current_voice = None
            self.current_router = None
            self.current_acl = None
            global_output = self._dispatch(tokens, self._global_tree())
            if global_output.startswith("%"):
                # Not a usable global command either: stay in the sub-mode.
                (self.mode, self.current_iface, self.current_vlan,
                 self.current_line, self.current_range, self.current_pool,
                 self.current_voice, self.current_router, self.current_acl) = saved
                if not global_output.startswith("% Invalid input"):
                    output = global_output  # e.g. a bad argument to a global command
            else:
                output = global_output

        if self.mode != CLIMode.IFACE_CONFIG:
            self.current_range = []
        if was_config or self.mode in _CONFIG_MODES:
            self._refresh_l3()

        # Apply pipe filter to the output if one was specified.
        if pipe_filter:
            output = self._apply_pipe_filter(output, pipe_filter[0], pipe_filter[1])

        return output

    def _dispatch_on_range(self, tokens: list[str], tree: list[Cmd]) -> str:
        """
        Run an interface-configuration command on every interface selected
        by ``interface range`` (IOS applies the command to each member).
        Identical per-interface messages are reported once.
        """
        outputs: list[str] = []
        members = list(self.current_range)
        for name in members:
            self.current_iface = name
            out = self._dispatch(tokens, tree)
            if out and out not in outputs:
                outputs.append(out)
            if self.mode != CLIMode.IFACE_CONFIG:
                break  # the command left interface mode
        if self.mode == CLIMode.IFACE_CONFIG:
            self.current_iface = members[0]
        return "\n".join(outputs)

    def complete(self, partial: str) -> str:
        """
        Tab-complete *partial*.

        Returns the completed line if exactly one match exists,
        or the original line unchanged if zero or multiple matches.
        Mirrors Cisco IOS tab behaviour.
        """
        return self.complete_line(partial)[0]

    def complete_line(self, partial: str) -> tuple[str, bool]:
        """
        Tab-complete *partial*: ``(line, word_done)``.

        With a Telnet / SSH session open, the remote device completes it.

        Keywords complete as before.  After ``interface`` / ``interfaces``
        (and in an ``interface range`` list) the last word also completes as
        an interface name, as on IOS: ``gi`` → ``GigabitEthernet`` (the word
        is not done: the number follows with no space), ``fa0/1`` →
        ``FastEthernet0/1``, ``r`` → ``range``.
        """
        if self.remote is not None:
            return self.remote.complete_line(partial)
        keyword = self._complete_keywords(partial)
        if not partial.strip() or partial.endswith(" "):
            return keyword, True
        tokens = partial.split()
        if len(tokens) < 2 or self._is_host() or self._is_phone() or not _iface_context(tokens[:-1]):
            return keyword, True
        found = self._complete_iface_word(tokens[-1], tokens[:-1])
        if found is None:
            return keyword, True
        word, done = found
        kw_tokens = keyword.split()
        head = tokens[:-1]
        if len(kw_tokens) == len(tokens):
            head = kw_tokens[:-1]
            kw_last = kw_tokens[-1]
            device = self.simulation.topology.devices.get(self.device_id)
            names = set(device.interfaces) if device else set()
            if kw_last != tokens[-1] and kw_last not in names:
                # Both a keyword ("status") and an interface type fit: ambiguous.
                return partial.rstrip(), True
        return " ".join(head + [word]), done

    def _iface_types(self) -> list[str]:
        """Full IOS interface-type names this device accepts after ``interface``."""
        from simulator_core.naming import long_name
        from simulator_core.types import DeviceModel
        device = self.simulation.topology.devices.get(self.device_id)
        if device is None:
            return []
        types: list[str] = []
        for name in device.interfaces:
            m = re.match(r"^([A-Za-z-]+)\d", long_name(name))
            if m and m.group(1) not in types:
                types.append(m.group(1))
        extra = ["Loopback"]
        if getattr(device, "supports_svi", False):
            extra.append("Vlan")
        if device.model == DeviceModel.SWITCH:
            extra.append("Port-channel")
        return types + [t for t in extra if t not in types]

    def _complete_iface_word(self, word: str, before: list[str]) -> Optional[tuple[str, bool]]:
        """An interface name for *word* (or ``range``), or None if none or several fit."""
        m = re.match(r"^([A-Za-z-]+)(.*)$", word)
        if not m:
            return None
        alpha, rest = m.group(1).lower(), m.group(2)
        candidates = [t for t in self._iface_types() if t.lower().startswith(alpha)]
        if (not rest and self.mode in _CONFIG_MODES and _is_iface_keyword(before[-1])
                and "range".startswith(alpha)):
            candidates.append("range")
        if len(candidates) != 1:
            return None
        found = candidates[0]
        if found == "range":
            return "range", True
        if not rest:
            return found, False                 # the number follows with no space
        if not rest[0].isdigit():
            return None
        return found + rest, True

    def _complete_keywords(self, partial: str) -> str:
        """Keyword completion (see :meth:`complete`)."""
        if not partial.strip():
            return partial

        tokens = partial.rstrip().split()
        # If line ends with a space, user is starting a new token
        ends_with_space = partial.endswith(" ")

        tree = self._tree()
        node_list = tree
        completed_tokens: list[str] = []

        # Walk as far as we can with full matches
        for i, tok in enumerate(tokens):
            is_last = (i == len(tokens) - 1) and not ends_with_space
            keywords = [c.keyword for c in node_list if c.arg is None]
            matches = _match(tok, keywords)
            if not is_last and not matches:
                # A value typed for an argument placeholder ("1-100").
                _, arg_node = _step(tok, node_list)
                if arg_node is not None:
                    completed_tokens.append(tok)
                    node_list = arg_node.children
                    continue

            if is_last:
                if len(matches) == 1:
                    completed_tokens.append(matches[0])
                    return " ".join(completed_tokens)
                else:
                    # Zero or ambiguous — return unchanged
                    completed_tokens.append(tok)
                    return " ".join(completed_tokens)
            else:
                if len(matches) == 1:
                    completed_tokens.append(matches[0])
                    child = next(c for c in node_list
                                 if c.keyword == matches[0] and c.arg is None)
                    node_list = child.children
                elif len(matches) == 0:
                    # No match — return unchanged
                    return partial.rstrip()
                else:
                    completed_tokens.append(tok)
                    return " ".join(completed_tokens)

        return partial.rstrip()

    def _tree(self) -> list[Cmd]:
        """Return the command list for the current mode."""
        if self.mode in (CLIMode.USER_EXEC, CLIMode.PRIV_EXEC):
            if self._is_phone():
                return self._phone_tree()
            if self._is_host():
                return self._host_tree()
            return self._user_tree() if self.mode == CLIMode.USER_EXEC else self._priv_tree()
        if self.mode == CLIMode.GLOBAL_CONFIG:
            return self._global_tree()
        if self.mode == CLIMode.IFACE_CONFIG:
            return self._iface_tree()
        if self.mode == CLIMode.VLAN_CONFIG:
            return self._vlan_tree()
        if self.mode == CLIMode.LINE_CONFIG:
            return self._line_tree()
        if self.mode == CLIMode.DHCP_CONFIG:
            return self._dhcp_pool_tree()
        if self.mode == CLIMode.VOICE_CONFIG:
            return self._voice_tree()
        if self.mode == CLIMode.ROUTER_CONFIG:
            if isinstance(self.current_router, tuple):
                from simulator_core.cli import aaa as aaa_cli
                if aaa_cli.submode(self.current_router):
                    return aaa_cli.sub_tree(self.current_router[0])
                if self.current_router[0] == "raguard":
                    return self._raguard_policy_tree()
                if self.current_router[0] == "vrrp":
                    return self._vrrp3_tree()
                if self.current_router[0] == "track":
                    return self._track_tree()
                return self._ospfv3_router_tree()
            return self._ospf_router_tree()
        if self.mode == CLIMode.ACL_CONFIG:
            return self._acl_mode_tree()
        return []

    def _host_tree(self) -> list[Cmd]:
        """
        A PC or server: a command prompt, not IOS.  There is no enable or
        configuration mode and no startup-config; the lab keeps the PC's
        address itself (see _HOST_HINT).
        """
        return [
            Cmd("arp", "Show the ARP cache",
                args_hint="-a",
                handler=lambda s, t: s._cmd_arp(t)),
            Cmd("curl", "Get a web page",
                args_hint="[-I] [-k] [-4 | -6] <url>",
                handler=lambda s, t: s._cmd_curl(t)),
            Cmd("exit", "Close this console",
                handler=lambda s, t: s._logout()),
            Cmd("help", "List the commands",
                handler=lambda s, t: s._inline_help("?")),
            Cmd("ipconfig", "Show or set this PC's IP configuration",
                args_hint="[/all | /renew | /release | /dns <server> | none | <ip> <mask> [<gateway>]]",
                handler=lambda s, t: s._cmd_ipconfig(t)),
            Cmd("ipv6config", "Show or set this PC's IPv6 configuration",
                args_hint="[<address>/<prefix-length> [<gateway>] | autoconfig | /clear]",
                handler=lambda s, t: s._cmd_ipv6config(t)),
            Cmd("nslookup", "Look up a host name with the DNS server",
                args_hint="[-type=<type>] <name | address> [<server>]",
                handler=lambda s, t: s._cmd_nslookup(t)),
            Cmd("ping", "Send ICMP echo requests",
                args_hint="<address | name> [-n <count>] [-4 | -6]",
                handler=lambda s, t: s._cmd_ping(t)),
            *_remote_host_cmds(),
            tracert_cmd(),
        ]

    def _host_fallback(self, tokens: list[str]) -> Optional[str]:
        """
        A word a PC does not know: "traceroute" (IOS habit) runs tracert,
        and an IOS command gets an explanation instead of invalid input.
        Neither is listed in ? (and "tr" stays short for tracert).
        """
        word = tokens[0].lower()
        if len(word) >= 7 and "traceroute".startswith(word):
            return self._cmd_tracert(["tracert", *tokens[1:]])
        if len(word) >= 2 and any(k.startswith(word) for k in _IOS_ONLY):  # "wr", "en", "conf"
            return _HOST_HINT
        return None

    def _dispatch(self, tokens: list[str], tree: list[Cmd]) -> str:
        """
        Walk the command tree matching tokens with prefix expansion.
        Returns the handler output or an error string.
        """
        node_list = tree
        matched_path: list[str] = []
        parent_fallback: Optional[Cmd] = None

        for depth, tok in enumerate(tokens):
            matches, cmd_node = _step(tok, node_list)

            if len(matches) == 0:
                if depth > 0 and parent_fallback is not None:
                    return parent_fallback.handler(self, tokens)
                if depth == 0:
                    return _invalid(tok)
                # Unknown sub-command after a valid prefix
                bad = " ".join(tokens[:depth] + [tok])
                return _invalid_at(bad, tok)

            if cmd_node is None:
                return _ambiguous(tok, matches)

            matched_path.append(cmd_node.keyword)

            remaining = tokens[depth + 1:]

            # If this node has a handler and no children (leaf), run it.
            if cmd_node.handler and not cmd_node.children:
                return cmd_node.handler(self, tokens)

            # If this node has a handler AND children, check remaining tokens.
            if cmd_node.handler and cmd_node.children:
                if not remaining:
                    # No more tokens — run the handler.
                    return cmd_node.handler(self, tokens)
                # There are more tokens — try children first.
                node_list = cmd_node.children
                parent_fallback = cmd_node if cmd_node.fallback else None
                continue

            # Node has only children (no handler).
            if not cmd_node.children:
                # Dead end with no handler
                return _invalid(" ".join(tokens))

            if not remaining:
                # Stopped mid-tree with no handler
                return f"% Incomplete command."

            node_list = cmd_node.children
            parent_fallback = None

        # Fell off the end of tokens mid-tree
        return "% Incomplete command."

    def _inline_help(self, line: str) -> str:
        """
        Generate context-sensitive help for a line ending with '?'.
        Mirrors IOS: 'show ?' lists sub-commands of show.
        """
        # Remove trailing ?
        word_help = not line[:-1].endswith(" ") and line[:-1].strip() != ""
        before = line.rstrip("?").rstrip()
        tokens = before.split() if before else []

        tree = self._tree()
        node_list = tree

        if not tokens:
            # '?' at the start of a blank line
            return _format_help(node_list)

        if word_help:
            # IOS: "sh?" lists the keywords that start with "sh" at that
            # position (word help), not the arguments of the command.
            for depth, tok in enumerate(tokens[:-1]):
                _, node = _step(tok, node_list)
                if node is None:
                    return "% Unrecognized command"
                if node.arg_help is not None:
                    return arg_word_help(node.arg_help(self, tokens[:-1], depth + 1), tokens[-1])
                node_list = node.children
            partial = tokens[-1].lower()
            words = [c.keyword for c in node_list
                     if c.arg is None and c.keyword.lower().startswith(partial)]
            return "  ".join(words) if words else "% Unrecognized command"

        # Walk tree to find current context
        for depth, tok in enumerate(tokens):
            matches, cmd_node = _step(tok, node_list)

            if len(matches) == 0:
                if any(c.arg is not None for c in node_list):
                    return _invalid_at(" ".join(tokens[:depth + 1]), tok)
                if depth == 0:
                    return "% Unrecognized command"      # IOS, e.g. "switchport ?" on a router
                return f"% No help available for {tok!r}"
            if cmd_node is None:
                return _format_help([c for c in node_list if c.keyword in matches])

            if cmd_node.arg_help is not None:
                return format_arg_help(cmd_node.arg_help(self, tokens, depth + 1))

            if depth == len(tokens) - 1:
                # Last token — show children of this node, and <cr> when the
                # command is already complete here.
                if cmd_node.children:
                    help_text = _format_help(cmd_node.children)
                    if cmd_node.handler is not None:
                        help_text += "\n  <cr>"
                    return help_text
                if cmd_node.arg is not None:
                    return "  <cr>"
                if cmd_node.args_hint:
                    return f"  {cmd_node.args_hint:<30} {cmd_node.help_str}"
                return f"  <cr>{'':26} {cmd_node.help_str}"

            node_list = cmd_node.children
            if not node_list:
                return f"  <cr>"

        # Should not reach here
        return _format_help(node_list)

    def _pipe_help(self, after: str) -> str:
        """IOS ? help after the pipe: the filters, a filter word, or the expression."""
        word_help = not after[:-1].endswith(" ") and after[:-1].strip() != ""
        words = after[:-1].split()
        if not words:
            return _format_pipe_help(_PIPE_FILTERS)
        if word_help and len(words) == 1:
            found = [k for k, _ in _PIPE_FILTERS if k.startswith(words[0].lower())]
            return "  ".join(found) if found else "% Unrecognized command"
        found = [k for k, _ in _PIPE_FILTERS if k.startswith(words[0].lower())]
        if len(found) != 1:
            return "% Unrecognized command"
        return "  LINE  Regular Expression"

    def _apply_pipe_filter(self, output: str, ftype: str, pattern: str) -> str:
        """
        Apply a Cisco-style output filter to a command's output.

        Supported filters:
          include <pattern>  — keep only lines containing pattern
          exclude <pattern>  — remove lines containing pattern
          section <pattern>  — keep the section header matching pattern
                               plus all indented lines following it
          begin   <pattern>  — keep lines from the first match onward

        The pattern is a case-sensitive regular expression, as on IOS, so
        ``include ip|vlan`` keeps lines matching either word and
        ``include Vlan`` does not match ``vlan``.  An invalid expression
        falls back to a plain substring match.
        """
        if not output:
            return output
        lines = output.splitlines()
        try:
            rx = re.compile(pattern)
            matches = lambda line: rx.search(line) is not None  # noqa: E731
        except re.error:
            matches = lambda line: pattern in line  # noqa: E731

        if ftype == "include":
            return "\n".join(l for l in lines if matches(l))

        if ftype == "exclude":
            return "\n".join(l for l in lines if not matches(l))

        if ftype == "count":
            return f"Number of lines which match regexp = {sum(1 for l in lines if matches(l))}"

        if ftype == "begin":
            result: list[str] = []
            started = False
            for l in lines:
                if not started and matches(l):
                    started = True
                if started:
                    result.append(l)
            return "\n".join(result)

        if ftype == "section":
            result = []
            in_section = False
            for l in lines:
                if matches(l) and not l.startswith(" "):
                    in_section = True
                    result.append(l)
                elif in_section:
                    if l.startswith(" ") or l.startswith("\t") or not l.strip():
                        result.append(l)
                    else:
                        in_section = False
            return "\n".join(result)

        return output

    def _cmd_end(self, tokens: list[str]) -> str:
        cmd = tokens[0].lower() if tokens else "exit"

        # `end` (and Ctrl+Z) jumps to PRIV_EXEC from any *config* submode.
        # It must NOT elevate privileges from USER_EXEC.
        if cmd == "end":
            if self.mode in (
                CLIMode.GLOBAL_CONFIG,
                CLIMode.IFACE_CONFIG,
                CLIMode.VLAN_CONFIG,
                CLIMode.LINE_CONFIG,
                CLIMode.DHCP_CONFIG,
                CLIMode.VOICE_CONFIG,
                CLIMode.ROUTER_CONFIG,
                CLIMode.ACL_CONFIG,
            ):
                self._log_config_exit()
                self.mode = CLIMode.PRIV_EXEC
                self.current_iface = None
                self.current_vlan  = None
                self.current_line  = None
                self.current_pool  = None
                self.current_voice = None
                self.current_router = None
                self.current_acl = None
            # In USER_EXEC or PRIV_EXEC, 'end' is a no-op (matches IOS: ignored
            # in EXEC modes rather than raising an error).
            return ""

        # `exit` goes one level back.
        if self.mode == CLIMode.IFACE_CONFIG:
            self.mode = CLIMode.GLOBAL_CONFIG
            self.current_iface = None
        elif self.mode == CLIMode.VLAN_CONFIG:
            self.mode = CLIMode.GLOBAL_CONFIG
            self.current_vlan = None
        elif self.mode == CLIMode.LINE_CONFIG:
            self.mode = CLIMode.GLOBAL_CONFIG
            self.current_line = None
        elif self.mode == CLIMode.DHCP_CONFIG:
            self.mode = CLIMode.GLOBAL_CONFIG
            self.current_pool = None
        elif self.mode == CLIMode.ROUTER_CONFIG:
            if isinstance(self.current_router, tuple) and self.current_router[0] == "vrrp":
                # VRRPv3 group mode is under the interface: back to it.
                self.mode = CLIMode.IFACE_CONFIG
            else:
                self.mode = CLIMode.GLOBAL_CONFIG
            self.current_router = None
        elif self.mode == CLIMode.ACL_CONFIG:
            self.mode = CLIMode.GLOBAL_CONFIG
            self.current_acl = None
        elif self.mode == CLIMode.VOICE_CONFIG:
            if self.current_voice and self.current_voice[0] == "voice-sip":
                self.current_voice = ("voice-service", 0)     # sip is under voice service
            else:
                self.mode = CLIMode.GLOBAL_CONFIG
                self.current_voice = None
        elif self.mode == CLIMode.GLOBAL_CONFIG:
            self._log_config_exit()
            self.mode = CLIMode.PRIV_EXEC
        elif self.mode == CLIMode.PRIV_EXEC:
            self.mode = CLIMode.USER_EXEC
        # USER_EXEC exit: caller decides (close terminal); no mode change here.
        return ""

    def _cmd_enable(self, tokens: list[str]) -> str:
        config = self._get_config()
        if (self.mode == CLIMode.USER_EXEC and config is not None and config.aaa.new_model
                and config.aaa.enable_list):
            return self._aaa_enable()           # aaa authentication enable default (cli/aaa.py)
        if (self.mode == CLIMode.USER_EXEC and config is not None
                and (config.enable_secret_hash or config.enable_password_hash)):
            self.pending_input = "enable_pw"
            self._attempts = 0
            return ""
        if self.mode == CLIMode.USER_EXEC and config is not None and (
                self._line_requires_login() or self.line[0] == "vty"):
            # IOS: with a line login (and always on a vty) but no enable
            # password, enable is refused
            return "% No password set"
        self.mode = CLIMode.PRIV_EXEC
        return ""

    def _line_config(self):
        """The LineConfig of the line this session runs on (console or vty)."""
        config = self._get_config()
        if config is None:
            return None
        if self.line[0] == "vty":
            return next((v for v in config.vty_lines if v.line_num == self.line[1]),
                        config.console_line)
        return config.console_line

    def _line_requires_login(self) -> bool:
        con = self._line_config()
        if con is None:
            return False
        return bool(con.login_local or (con.login and con.password_hash))

    def _banner(self) -> str:
        config = self._get_config()
        if config is not None and config.banner_motd:
            return config.banner_motd + "\n"
        return ""

    def _start_session(self) -> str:
        """
        Begin a console session: show the MOTD banner, then ask for line
        credentials when the console line has ``login`` (with a password)
        or ``login local``.  Configuration changes apply to new sessions,
        as on IOS.
        """
        self._session_started = True
        self.pending_input = None
        self.mode = CLIMode.USER_EXEC
        self.current_iface = self.current_vlan = self.current_line = None
        self.current_range = []
        self._attempts = 0
        out = self._banner()
        con = self._line_config()
        config = self._get_config()
        if config is not None and config.aaa.new_model:
            # aaa new-model: the method lists decide (cli/aaa.py).
            if self._aaa_begin(None):
                return out + "\nUser Access Verification\n"
            return out.rstrip("\n")
        if con is not None and con.login_local:
            self.pending_input = "login_user"
            return out + "\nUser Access Verification\n"
        if con is not None and con.login and con.password_hash:
            self.pending_input = "login_pw"
            return out + "\nUser Access Verification\n"
        if con is not None and con.privilege >= 15:
            # "privilege level 15" on the console without login: straight to Router#.
            self.mode = CLIMode.PRIV_EXEC
        return out.rstrip("\n")

    def _log_config_exit(self) -> None:
        """IOS logs %SYS-5-CONFIG_I when a user leaves configuration mode."""
        from simulator_core.types import DeviceModel
        device = self.simulation.topology.devices.get(self.device_id)
        if device is not None and device.model in (DeviceModel.SWITCH, DeviceModel.ROUTER):
            device.config.config_modified = True   # "reload" offers to save
            self.simulation.log_event(self.device_id, "SYS", 5, "CONFIG_I",
                                      "Configured from console by console")

    def _logout(self) -> str:
        self._aaa_stop()                        # accounting stop (cli/aaa.py)
        if self.line[0] == "vty":
            # A Telnet / SSH session ends: the client prints the close.
            self._closed = True
            return ""
        device = self.simulation.topology.devices.get(self.device_id)
        hostname = device.hostname if device else self.device_id
        self.mode = CLIMode.USER_EXEC
        self.pending_input = "press_return"
        return f"\n{hostname} con0 is now available\n\n\n\n\nPress RETURN to get started."

    def _handle_pending_input(self, raw: str) -> str:
        config = self._get_config()
        kind = self.pending_input
        value = raw.strip()

        boot_output = self._handle_boot_input(kind, value)
        if boot_output is not None:
            return boot_output

        if kind == "xfer":
            return self._xfer_input(raw)        # copy / delete dialogs (cli/file_transfer.py)

        if kind == "ospf_clear":
            return self._ospf_clear_confirm(value)

        if kind == "ospfv3_clear":
            return self._ospfv3_clear_confirm(value)

        if kind == "ping6_iface":
            return self._ping6_output_interface(value)

        if kind in ("rsa_modulus", "rsa_replace", "rsa_zeroize"):
            return self._rsa_pending(kind, value)

        if kind == "conf_source":
            self.pending_input = None
            if value == "" or "terminal".startswith(value.lower()):
                return self._cmd_conf_terminal([])
            return "% Only configuring from the terminal is supported in this simulator."

        if kind == "copy_dest":
            self.pending_input = None
            if value and value != "startup-config":
                return f"% Only startup-config is supported as a destination in this simulator."
            return self._save_startup_config()

        if kind == "enable_pw":
            if config is not None and config.check_enable(value):
                self.pending_input = None
                self.mode = CLIMode.PRIV_EXEC
                return ""
            self._attempts += 1
            if self._attempts >= 3:
                self.pending_input = None
                return "% Bad secrets\n"
            return ""

        if kind == "login_user":
            self._login_user = value
            self.pending_input = "login_pw"
            return ""

        if kind == "login_pw" and self._aaa_methods is not None and config is not None:
            return self._aaa_password(value)    # aaa new-model (cli/aaa.py)

        if kind == "login_pw":
            con = self._line_config()
            ok = False
            privilege = con.privilege if con is not None else 1
            if con is not None and con.login_local:
                user = config.users.get(self._login_user or "")
                ok = user is not None and user.check_password(value)
                if ok:
                    privilege = user.privilege
            elif self.transport == "ssh":
                ok = False          # SSH needs a username: login local (or AAA)
            elif con is not None:
                ok = con.check_password(value)
            if ok:
                self.pending_input = None
                self._attempts = 0
                self.mode = CLIMode.PRIV_EXEC if privilege >= 15 else CLIMode.USER_EXEC
                if self.line[0] == "vty":
                    self._vty_login_ok(self._login_user or "")
                    return config.banner_exec if config is not None and config.banner_exec else ""
                return ""
            self._attempts += 1
            if self.line[0] == "vty":
                self._vty_login_failed()
                if self.transport == "ssh":
                    if self._attempts >= max(1, config.ssh_retries):
                        return "% Authentication failed." + self._logout()
                    return ""
            if self._attempts >= 3:
                return "% Bad passwords\n" + self._logout()
            if con is not None and con.login_local:
                self.pending_input = "login_user"
                return "% Login invalid\n"
            return ""

        self.pending_input = None
        return ""

    def _cmd_conf_prompt(self, tokens: list[str]) -> str:
        self.pending_input = "conf_source"
        return ""

    def _cmd_disable(self, tokens: list[str]) -> str:
        self.mode = CLIMode.USER_EXEC
        return ""

    def _cmd_conf_terminal(self, tokens: list[str]) -> str:
        self.mode = CLIMode.GLOBAL_CONFIG
        return "Enter configuration commands, one per line.  End with CNTL/Z."

    def _cmd_do(self, tokens: list[str]) -> str:
        """do <exec-command> — run EXEC command from config mode."""
        if len(tokens) < 2:
            return "% Incomplete command."
        # Reconstruct the original command string after 'do' — this preserves
        # any pipe filters (| include, | exclude, etc.) that would be lost if
        # we only forwarded the pre-split token list.
        saved_mode = self.mode
        saved_iface = self.current_iface
        self.mode = CLIMode.PRIV_EXEC
        # Re-join everything after 'do' and run it through the full execute()
        # pipeline, which handles pipe filters correctly.
        sub_command = " ".join(tokens[1:])
        result = self.execute(sub_command)
        self.mode = saved_mode
        self.current_iface = saved_iface
        # Keep caret positions relative to the whole "do ..." line
        return result.replace(_INVALID_HEADER + "\x00", _INVALID_HEADER + "\x00do ")

    def _get_current_iface(self):
        device = self.simulation.topology.devices.get(self.device_id)
        return device.interfaces.get(self.current_iface) if device and self.current_iface else None

    def _refresh_l3(self) -> None:
        """
        Recompute interface line-protocol state and rebuild router connected
        routes (re-resolving static routes) after a configuration change.

        A change on one device can change line protocol on its neighbour
        (``shutdown`` takes the peer port down too), so the whole
        simulation is refreshed, not just this device.
        """
        self.simulation.refresh_interface_states()

    def _require_physical_switchport(self, allow_routed: bool = False) -> Optional[str]:
        """
        Return an IOS-style error string if the current interface is NOT a
        physical switchport (i.e. it is an SVI or loopback).  Return None
        if the check passes.

        Call this at the top of every switchport command handler.
        """
        iface = self._get_current_iface()
        if iface is None:
            return "% No interface selected."
        if iface.is_svi:
            # IOS positions the caret under the first invalid token.
            return (
                _invalid("switchport")
                + "\n% SVI interfaces (Vlan) do not support switchport commands."
            )
        if iface.is_loopback:
            return (
                _invalid("switchport")
                + "\n% Loopback interfaces do not support switchport commands."
            )
        if iface.is_routed_port and not allow_routed:
            return (f"% {iface.name} is a routed port (no switchport).\n"
                    "  Enter 'switchport' first to make it a switch port again.")
        return None

    def _is_l3_switch(self) -> bool:
        """A multilayer switch (Catalyst 9500): routed ports, SVIs that route."""
        from simulator_core.types import DeviceModel
        device = self.simulation.topology.devices.get(self.device_id)
        return (device is not None and device.model == DeviceModel.SWITCH
                and bool(device.supports_l3_routing))

    def _is_host(self) -> bool:
        from simulator_core.types import DeviceModel
        device = self.simulation.topology.devices.get(self.device_id)
        return device is not None and device.model == DeviceModel.HOST

    def _get_switch(self):
        """Return the Switch object for this session, or None."""
        try:
            return self.simulation.get_switch(self.device_id)
        except KeyError:
            return None

    def _get_router(self):
        """Return the Router object for this session, or None."""
        try:
            return self.simulation.get_router(self.device_id)
        except KeyError:
            return None

    def _get_config(self):
        """Return the DeviceConfig for this session's device."""
        device = self.simulation.topology.devices.get(self.device_id)
        return device.config if device else None

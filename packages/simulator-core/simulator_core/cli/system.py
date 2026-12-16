"""
System commands: hostname, users and passwords, lines, logging,
banners, saving the configuration, ``show version / running-config``.
"""

from __future__ import annotations

from ipaddress import IPv4Address

from simulator_core.cli.engine import CLIMode, _ambiguous, _invalid_at
from simulator_core.device_config import UserAccount, decode_secret

# IOS refuses an encrypted value it cannot decode.
_BAD_SECRET = "ERROR: The secret you entered is not a valid encrypted secret."
from simulator_core.cli.helpers import _join_iface_tokens, _long_name, _match_iface
from simulator_core.cli.running_config import (
    _iface_config_lines,
    _stp_global_lines,
    _switch_global_lines,
)


#: The keywords after "username <name>", matched by unique prefix.
_USERNAME_WORDS = ("algorithm-type", "password", "privilege", "secret")


def username_arg_help(session, tokens: list[str], start: int):
    """IOS ? help for "username <name> [privilege <0-15>] [algorithm-type ...] secret|password ..."."""
    from simulator_core.cli import arghelp as H

    def walk(w):
        w.take([("WORD", "User name")])
        while True:
            tok = w.take([
                ("algorithm-type", "Algorithm to use for hashing the plaintext 'secret' for the user"),
                ("password", "Specify the password for the user"),
                ("privilege", "Set user privilege level"),
                ("secret", "Specify the secret for the user"),
            ])
            word = H.pick(tok, _USERNAME_WORDS)
            if word is None:
                raise w.bad()
            if word == "privilege":
                level = w.take([("<0-15>", "User privilege level")])
                if not level.isdigit() or int(level) > 15:
                    raise w.bad()
            elif word == "algorithm-type":
                kind = w.take([("md5", "Encode the password using the MD5 algorithm"),
                               ("scrypt", "Encode the password using the SCRYPT hashing algorithm"),
                               ("sha256", "Encode the password using the PBKDF2 hashing algorithm")])
                if H.pick(kind, ("md5", "scrypt", "sha256")) is None:
                    raise w.bad()
            else:
                what = "secret" if word == "secret" else "password"
                choices = [("0", f"Specifies an UNENCRYPTED {what} will follow")]
                choices += ([("5", "Specifies a MD5 HASHED secret will follow")] if word == "secret"
                            else [("7", "Specifies a HIDDEN password will follow")])
                choices.append(("LINE", f"The UNENCRYPTED (cleartext) user {what}"))
                value = w.take(choices)
                if value in ("0", "5", "7"):
                    w.take([("LINE", f"The {'UNENCRYPTED (cleartext)' if value == '0' else 'encrypted'} user {what}")])
                w.end()

    return H.run(walk, tokens, start)


def line_privilege_arg_help(session, tokens: list[str], start: int):
    """IOS ? help for "privilege level <0-15>" under a line."""
    from simulator_core.cli import arghelp as H

    def walk(w):
        if H.pick(w.take([("level", "Assign default privilege level for line")]), ("level",)) is None:
            raise w.bad()
        level = w.take([("<0-15>", "Default privilege level for line")])
        if not level.isdigit() or int(level) > 15:
            raise w.bad()
        w.end()

    return H.run(walk, tokens, start)


class SystemCommands:
    """System commands: hostname, users and passwords, lines, logging, (mixed into ``CLISession``)."""

    def _running_config_text(self) -> str:
        text = self._cmd_show_running([])
        return text.split("\n", 2)[2] if text.startswith("Building configuration") else text

    def _cmd_copy(self, tokens: list[str]) -> str:
        # copy running-config startup-config | copy run start
        # copy startup-config running-config | copy flash:config.old running-config
        if len(tokens) < 3:
            return "% Incomplete command."
        transfer = self._xfer_copy(tokens)      # tftp: ftp: scp: flash: (cli/file_transfer.py)
        if transfer is not None:
            return transfer
        src, dst = tokens[1].lower(), tokens[2].lower()
        to_running = "running-config".startswith(dst) or dst == "system:running-config"
        if "running-config".startswith(src) and "startup-config".startswith(dst):
            self.pending_input = "copy_dest"
            return ""
        if to_running and not "running-config".startswith(src):
            return self._copy_to_running(tokens[1])
        return _invalid_at(" ".join(tokens[:2]), tokens[1])

    def _cmd_terminal(self, tokens: list[str]) -> str:
        # terminal length|width <0-512> — accepted; output is never paged here
        if len(tokens) < 3:
            return "% Incomplete command."
        if not tokens[2].isdigit() or not 0 <= int(tokens[2]) <= 512:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        return ""

    def _cmd_hostname(self, tokens: list[str]) -> str:
        if len(tokens) < 2:
            return "% Incomplete command."
        device = self.simulation.topology.devices.get(self.device_id)
        if device:
            device.hostname = tokens[1]
        return ""

    def _cmd_username(self, tokens: list[str]) -> str:
        # tokens: ['username', '<name>', 'privilege', '<level>', 'secret', '<password>']
        # or simplified: ['username', '<name>', 'secret', '<password>']
        if len(tokens) < 2:
            return "% Incomplete command."
        config = self._get_config()
        if config is None:
            return "% Device not found."
        username = tokens[1]
        privilege = 1
        password = ""
        encrypted_hash = None
        # Parse: [privilege <level>] [algorithm-type ...] secret|password <password>.
        # Keywords may be abbreviated as on IOS ("priv 15", "sec cisco").
        i = 2
        while i < len(tokens):
            word = tokens[i].lower()
            found = [k for k in _USERNAME_WORDS if k.startswith(word)]
            if len(found) > 1:
                return _ambiguous(tokens[i], found)
            if not found:
                return _invalid_at(" ".join(tokens[:i + 1]), tokens[i])
            word = found[0]
            if word == "algorithm-type":
                if i + 1 >= len(tokens):
                    return "% Incomplete command."
                if not any(a.startswith(tokens[i + 1].lower()) for a in ("md5", "scrypt", "sha256")):
                    return _invalid_at(" ".join(tokens[:i + 2]), tokens[i + 1])
                i += 2
                continue
            if word == "privilege" and i + 1 >= len(tokens):
                return "% Incomplete command."
            if word in ("secret", "password") and i + 1 >= len(tokens):
                return "% Incomplete command."
            if word == "privilege" and i + 1 < len(tokens):
                try:
                    privilege = int(tokens[i + 1])
                    if not (0 <= privilege <= 15):
                        return f"% Privilege level must be 0-15."
                except ValueError:
                    return f"% Invalid privilege level: {tokens[i + 1]!r}"
                i += 2
            elif word in ("secret", "password") and i + 1 < len(tokens):
                kind, value = tokens[i + 1], tokens[i + 2] if i + 2 < len(tokens) else None
                if kind in ("0", "5", "7") and value is not None:
                    # "secret 5 <encrypted>" (a saved configuration) or "0 <plain>"
                    if kind == "0":
                        password = value
                    else:
                        encrypted_hash = decode_secret(kind, value)
                        if encrypted_hash is None:
                            return _BAD_SECRET
                    i += 3
                else:
                    password = tokens[i + 1]
                    i += 2
                break                       # the password ends the command
        if encrypted_hash is not None:
            config.users[username] = UserAccount(username=username, password_hash=encrypted_hash,
                                                 privilege=privilege)
            return ""
        if not password:
            return "% Incomplete command. Usage: username <name> [privilege <level>] secret <password>"
        if self._password_too_short(password):
            return self._password_too_short(password)
        config.add_user(username, password, privilege)
        return ""

    def _cmd_no_username(self, tokens: list[str]) -> str:
        if len(tokens) < 3:
            return "% Incomplete command."
        config = self._get_config()
        if config is None:
            return "% Device not found."
        username = tokens[2]
        if not config.remove_user(username):
            return f"% User {username!r} not found."
        return ""

    def _cmd_enable_secret(self, tokens: list[str]) -> str:
        # tokens: ['enable', 'secret', ['0' | '5'], '<password>']
        if len(tokens) < 3:
            return "% Incomplete command."
        config = self._get_config()
        if config is None:
            return ""
        plain = tokens[3] if tokens[2] == "0" and len(tokens) > 3 else (
            None if tokens[2] in ("0", "5") and len(tokens) > 3 else tokens[2])
        if plain is not None and self._password_too_short(plain):
            return self._password_too_short(plain)
        if tokens[2] in ("0", "5") and len(tokens) > 3:
            if tokens[2] == "0":
                config.set_enable_secret(tokens[3])
                return ""
            hashed = decode_secret("5", tokens[3])
            if hashed is None:
                return _BAD_SECRET
            config.enable_secret_hash = hashed
            config.enable_auth_required = True
            return ""
        config.set_enable_secret(tokens[2])
        return ""

    def _cmd_no_enable_secret(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config:
            config.enable_secret_hash = None
            config.enable_auth_required = config.enable_password_hash is not None
        return ""

    def _cmd_enable_password(self, tokens: list[str]) -> str:
        # tokens: ['enable', 'password', ['0' | '7'], '<password>']
        if len(tokens) < 3:
            return "% Incomplete command."
        config = self._get_config()
        if config is None:
            return ""
        plain = tokens[3] if tokens[2] == "0" and len(tokens) > 3 else (
            None if tokens[2] in ("0", "7") and len(tokens) > 3 else tokens[2])
        if plain is not None and self._password_too_short(plain):
            return self._password_too_short(plain)
        if tokens[2] in ("0", "7") and len(tokens) > 3:
            if tokens[2] == "0":
                config.set_enable_password(tokens[3])
                return ""
            hashed = decode_secret("7", tokens[3])
            if hashed is None:
                return _BAD_SECRET
            config.enable_password_hash, config.enable_password_text = hashed, None
            config.enable_auth_required = True
            return ""
        config.set_enable_password(tokens[2])
        return ""

    def _cmd_no_enable_password(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config:
            config.enable_password_hash = None
            config.enable_auth_required = config.enable_secret_hash is not None
        return ""

    def _cmd_enter_line(self, tokens: list[str]) -> str:
        # tokens: ['line', '<console|vty|aux>', '<first>', '[last]']
        if len(tokens) < 3:
            return "% Incomplete command."
        config = self._get_config()
        if config is None:
            return "% Device not found."
        typed = tokens[1].lower()
        kinds = [k for k in ("console", "vty", "aux") if k.startswith(typed)]
        if len(kinds) != 1:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        kind = kinds[0]
        from simulator_core.types import DeviceModel
        device = self.simulation.topology.devices.get(self.device_id)
        if kind == "aux" and device is not None and device.model != DeviceModel.ROUTER:
            # A Catalyst 2960 has a console port but no AUX port.
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        if not tokens[2].isdigit() or (len(tokens) > 3 and not tokens[3].isdigit()):
            return _invalid_at(" ".join(tokens), tokens[2])
        first = int(tokens[2])
        last = int(tokens[3]) if len(tokens) > 3 else first
        if kind in ("console", "aux"):
            if first != 0 or last != 0:
                return _invalid_at(" ".join(tokens[:3]), tokens[2])
            self.mode = CLIMode.LINE_CONFIG
            self.current_line = f"{kind} 0"
            return ""
        if not (0 <= first <= last <= 15):
            return _invalid_at(" ".join(tokens), tokens[-1])
        self.mode = CLIMode.LINE_CONFIG
        self.current_line = f"vty {first} {last}" if last > first else f"vty {first}"
        return ""

    def _cmd_line_login(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        if "local" in [t.lower() for t in tokens]:
            for line in self._get_current_lines(config):
                line.login_local = True
                line.login = False
        else:
            for line in self._get_current_lines(config):
                line.login = True
                line.login_local = False
        return ""

    def _cmd_line_no_login(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        for line in self._get_current_lines(config):
            line.login = False
            line.login_local = False
        return ""

    def _cmd_line_password(self, tokens: list[str]) -> str:
        if len(tokens) < 2:
            return "% Incomplete command."
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        plain = tokens[2] if tokens[1] == "0" and len(tokens) > 2 else (
            None if tokens[1] in ("0", "7") and len(tokens) > 2 else tokens[1])
        if plain is not None and self._password_too_short(plain):
            return self._password_too_short(plain)
        if tokens[1] in ("0", "7") and len(tokens) > 2:
            if tokens[1] == "0":
                for line in self._get_current_lines(config):
                    line.set_password(tokens[2])
                return ""
            hashed = decode_secret("7", tokens[2])
            if hashed is None:
                return _BAD_SECRET
            for line in self._get_current_lines(config):
                line.password_hash = hashed
            return ""
        for line in self._get_current_lines(config):
            line.set_password(tokens[1])
        return ""

    def _cmd_line_no_password(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        for line in self._get_current_lines(config):
            line.password_hash = None
        return ""

    def _cmd_line_exec_timeout(self, tokens: list[str]) -> str:
        # tokens: ['exec-timeout', '<minutes>', '[seconds]']
        if len(tokens) < 2:
            return "% Incomplete command."
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        try:
            minutes = int(tokens[1])
            seconds = int(tokens[2]) if len(tokens) > 2 else 0
        except ValueError:
            return "% Invalid timeout value."
        for line in self._get_current_lines(config):
            line.exec_timeout = minutes * 60 + seconds
        return ""

    def _cmd_line_no_exec_timeout(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        for line in self._get_current_lines(config):
            line.exec_timeout = 0  # 0 = never timeout
        return ""

    def _cmd_line_logging_sync(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        for line in self._get_current_lines(config):
            line.logging_synchronous = True
        return ""

    def _cmd_line_no_logging_sync(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        for line in self._get_current_lines(config):
            line.logging_synchronous = False
        return ""

    def _cmd_line_transport(self, tokens: list[str]) -> str:
        # tokens: ['transport', 'input', '<protocol>...']
        if len(tokens) < 3:
            return "% Incomplete command."
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        # Keywords may be abbreviated ("transport input ss tel").
        words = ("all", "none", "ssh", "telnet")
        protocols = []
        for i, tok in enumerate(tokens[2:], start=2):
            found = [w for w in words if w.startswith(tok.lower())]
            if len(found) != 1:
                return _invalid_at(" ".join(tokens[:i + 1]), tok)
            if found[0] not in protocols:
                protocols.append(found[0])
        for line in self._get_current_lines(config):
            line.transport_input = protocols
        return ""

    def _cmd_line_privilege(self, tokens: list[str]) -> str:
        # privilege level <0-15>
        if len(tokens) < 2:
            return "% Incomplete command."
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        if not "level".startswith(tokens[1].lower()):
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        if len(tokens) < 3:
            return "% Incomplete command."
        if not tokens[2].isdigit() or not 0 <= int(tokens[2]) <= 15:
            return _invalid_at(" ".join(tokens[:3]), tokens[2])
        if len(tokens) > 3:
            return _invalid_at(" ".join(tokens[:4]), tokens[3])
        level = int(tokens[2])
        for line in self._get_current_lines(config):
            line.privilege = level
        return ""

    def _cmd_line_no_privilege(self) -> str:
        config = self._get_config()
        if config is None or self.current_line is None:
            return "% Not in line configuration mode."
        for line in self._get_current_lines(config):
            line.privilege = 1
        return ""

    def _get_current_lines(self, config):
        """Return the LineConfig objects matching self.current_line."""
        from simulator_core.device_config import LineType
        if not self.current_line:
            return []
        parts = self.current_line.split()
        if parts[0] == "console":
            return [config.console_line]
        elif parts[0] == "vty":
            if len(parts) >= 3:
                first, last = int(parts[1]), int(parts[2])
            else:
                first = last = int(parts[1])
            return config.get_vty_range(first, last)
        elif parts[0] == "aux":
            return [config.aux_line]
        return []

    def _cmd_logging(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config is None:
            return "% Device not found."
        if len(tokens) < 2:
            return "% Incomplete command."
        sub = tokens[1].lower()
        if sub == "buffered":
            # logging buffered [<size>] [<level>]
            if len(tokens) > 2:
                t2 = tokens[2]
                if t2.isdigit():
                    config.logging_buffered_size = int(t2)
                    if len(tokens) > 3:
                        try:
                            config.logging_buffered_level = __import__(
                                "simulator_core.device_config", fromlist=["LogSeverity"]
                            ).LogSeverity.from_name(tokens[3])
                        except ValueError:
                            return f"% Invalid log level: {tokens[3]!r}"
                else:
                    try:
                        config.logging_buffered_level = __import__(
                            "simulator_core.device_config", fromlist=["LogSeverity"]
                        ).LogSeverity.from_name(t2)
                    except ValueError:
                        return f"% Invalid log level: {t2!r}"
            config.logging_enabled = True
            return ""
        if sub == "console":
            if len(tokens) > 2:
                try:
                    config.logging_console_level = __import__(
                        "simulator_core.device_config", fromlist=["LogSeverity"]
                    ).LogSeverity.from_name(tokens[2])
                except ValueError:
                    return f"% Invalid log level: {tokens[2]!r}"
            return ""
        if sub == "synchronous":
            config.logging_enabled = True
            return ""
        if sub == "on":
            config.logging_enabled = True
            return ""
        if sub == "trap":
            # logging trap <level>: what is sent to the syslog hosts
            if len(tokens) < 3:
                return "% Incomplete command."
            try:
                from simulator_core.device_config import LogSeverity
                config.logging_trap_level = LogSeverity.from_name(tokens[2])
            except ValueError:
                return _invalid_at(" ".join(tokens[:3]), tokens[2])
            return ""
        # logging host <ip> | logging <ip>: send syslog to a server
        if sub == "host":
            if len(tokens) < 3:
                return "% Incomplete command."
            host_token, shown = tokens[2], " ".join(tokens[:3])
        else:
            host_token, shown = tokens[1], " ".join(tokens[:2])
        try:
            host = str(IPv4Address(host_token))
        except ValueError:
            return _invalid_at(shown, host_token)
        if host not in config.logging_hosts:
            config.logging_hosts.append(host)
        return ""

    def _cmd_no_logging(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config is None:
            return "% Device not found."
        if len(tokens) < 3:
            return "% Incomplete command."
        if tokens[2].lower() == "trap":
            from simulator_core.device_config import LogSeverity
            config.logging_trap_level = LogSeverity.INFORMATIONAL
            return ""
        host = tokens[3] if tokens[2].lower() == "host" and len(tokens) > 3 else tokens[2]
        if host in config.logging_hosts:
            config.logging_hosts.remove(host)
        return ""

    def _cmd_service_password_encryption(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config:
            config.service_password_encryption = True
        return ""

    def _cmd_banner(self, tokens: list[str]) -> str:
        if len(tokens) < 2:
            return "% Incomplete command."
        config = self._get_config()
        if config is None:
            return "% Device not found."
        banner_type = tokens[1].lower()
        # IOS: the first character after the banner type is the delimiter;
        # the banner is the text up to the next occurrence of it
        # ("banner motd #Authorized only#").  "^C" is accepted as a
        # two-character delimiter, as in running-config output.
        raw = " ".join(tokens[2:]).strip()
        if raw.startswith("^C"):
            body = raw[2:]
            text = body.split("^C", 1)[0]
        elif raw and not raw[0].isalnum():
            delim, body = raw[0], raw[1:]
            text = body.split(delim, 1)[0]
        elif raw:
            # No delimiter typed (IOS would wait for more lines); accept the
            # rest of the line as the banner text.
            text = raw
        else:
            text = ""
        text = text.strip()
        if banner_type == "motd":
            config.banner_motd = text
        elif banner_type == "login":
            config.banner_login = text
        elif banner_type == "exec":
            config.banner_exec = text
        else:
            return f"% Unknown banner type: {banner_type!r}"
        return ""

    def _cmd_ip_domain_lookup(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config:
            config.no_ip_domain_lookup = False
        return ""

    def _cmd_no_ip_domain_lookup(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config:
            config.no_ip_domain_lookup = True
        return ""

    def _cmd_ip_domain_name(self, tokens: list[str]) -> str:
        if len(tokens) < 3:
            return "% Incomplete command."
        config = self._get_config()
        if config:
            config.ip_domain_name = tokens[2]
        return ""

    def _show_running_iface_dispatch(self, tokens: list[str]) -> str:
        """Dispatch 'show running-config interface <name>' with fuzzy match."""
        # tokens: ['show', 'running-config', 'interface', '<name>']
        tokens = _join_iface_tokens(tokens, 3)
        if len(tokens) < 4:
            return "% Incomplete command."
        iface_name = tokens[3]
        device = self.simulation.topology.devices.get(self.device_id)
        if device:
            matches = _match_iface(iface_name, list(device.interfaces.keys()))
            if len(matches) == 1:
                return self._cmd_show_running_iface(tokens, matches[0])
        return f"% Interface {iface_name!r} not found."

    def _cmd_show_version(self, tokens: list[str]) -> str:
        device = self.simulation.topology.devices.get(self.device_id)
        switch = self._get_switch()
        if device is not None and switch is not None and getattr(device, "platform", None) == "C9500":
            from simulator_core.platforms import show_version_9500
            ports = sum(1 for n, i in device.interfaces.items()
                        if n.startswith("Te") and not i.is_svi)
            return "\n" + show_version_9500(device.hostname, device.id,
                                             self.simulation.lab_time, ports,
                                             switch._base_mac)
        if device is not None and switch is not None and getattr(device, "platform", None) == "C9300":
            from simulator_core.platforms import CATALYST_9300, port_counts, show_version_cat9k
            return "\n" + show_version_cat9k(CATALYST_9300, device.hostname, device.id,
                                              self.simulation.lab_time, port_counts(device),
                                              switch._base_mac)
        if device is not None and self._is_router_device() and self._router_platform().ios_xe:
            from simulator_core.platforms import port_counts, show_version_router_xe
            return "\n" + show_version_router_xe(self._router_platform(), device.hostname,
                                                  device.id, self.simulation.lab_time,
                                                  port_counts(device), self._config_register_line())
        return (
            "\nNetLab Academy Educational Simulator\n"
            "Version 0.1.0 (simulator-core)\n"
            "Copyright (c) NetLab Academy -- educational use only.\n"
            "This is not Cisco IOS. Supported commands are documented.\n\n"
            f"Uptime: {self.simulation.clock} logical ticks\n"
            "Processor board ID: EDUCATIONAL\n"
            + (f"\n{self._config_register_line()}\n" if self._is_router_device() else "")
        )

    def _cmd_show_running(self, tokens: list[str]) -> str:
        from simulator_core.cli.ospf import insert_iface_lines, ospf_iface_lines, ospf_running_config
        device = self.simulation.topology.devices.get(self.device_id)
        if not device:
            return "% Device not found."
        from simulator_core.types import InterfaceState
        from ipaddress import IPv4Network as _Net
        lines = [
            "Building configuration...\n",
            "Current configuration : (NetLab Academy simulator)",
            "!",
            "version 0.1 (educational)",
            "!",
        ]
        # Device-level config lines (users, logging, banner, etc.); the
        # line blocks come last, just before "end", as on IOS.
        lines += device.config.show_running_config_lines()
        lines += [
            "!",
            f"hostname {device.hostname}",
            "!",
        ]
        switch = self._get_switch()
        if switch is not None:
            lines += _stp_global_lines(switch.stp)
            lines += _switch_global_lines(switch)
            from simulator_core.cli.dhcp_snooping import snooping_global_lines
            lines += snooping_global_lines(switch)
            lines.append("!")
        router = self._get_router()
        dhcp_owner = self._dhcp_owner()
        if dhcp_owner is not None:
            from simulator_core.cli.dhcp import dhcp_running_config
            lines += dhcp_running_config(dhcp_owner)
        if switch is not None:
            from simulator_core.cli.vtp import vtp_running_config
            lines += vtp_running_config(switch)
        lldp = self._lldp()
        if lldp is not None and lldp.global_config_lines():
            lines += lldp.global_config_lines() + ["!"]
        from simulator_core.cli.ipv6 import ipv6_global_lines
        lines += ipv6_global_lines(router or switch)
        from simulator_core.cli.raguard import raguard_global_lines
        lines += raguard_global_lines(switch)
        from simulator_core.cli.fhrp import global_lines as fhrp_global_lines
        lines += fhrp_global_lines(self._route_owner())
        # IOS lists port-channel interfaces before the physical ports.
        ordered = sorted(device.interfaces.items(), key=lambda kv: not kv[1].is_port_channel)
        for name, iface in ordered:
            # Skip SVIs on devices that don't support them (e.g. L2-only switches).
            # They should not exist — but if one was created before the capability
            # check was enforced, exclude it from the running-config.
            if iface.is_svi and not device.supports_svi:
                continue
            lines.append("!")
            block = _iface_config_lines(device, name, iface, switch.stp if switch else None,
                                        switch.port_security_config(name) if switch else None,
                                        switch=switch)
            from simulator_core.cli.acl import acl_iface_lines
            from simulator_core.cli.nat import nat_iface_lines
            from simulator_core.cli.ipv6 import ipv6_iface_lines
            from simulator_core.cli.ospfv3 import ospfv3_iface_lines
            from simulator_core.cli.fhrp import iface_lines as fhrp_iface_lines
            lines += insert_iface_lines(block, acl_iface_lines(self._acl_owner(), name)
                                        + nat_iface_lines(router, name)
                                        + ospf_iface_lines(self._route_owner(), name)
                                        + (ipv6_iface_lines(iface)
                                           + ospfv3_iface_lines(router or switch, name)
                                           if getattr(router or switch, "ipv6", None) is not None
                                           else [])
                                        + fhrp_iface_lines(self._route_owner(), name))
        route_owner = self._route_owner()
        lines += ospf_running_config(route_owner)
        from simulator_core.cli.prefix_list import prefix_list_running_config
        from simulator_core.cli.nat import nat_running_config
        lines += nat_running_config(router)
        if route_owner is not None and route_owner.routing_table.static_routes:
            lines.append("!")
            for r in route_owner.routing_table.static_routes:
                target = " ".join(
                    part for part in (
                        _long_name(r.exit_interface) if r.exit_interface else "",
                        str(r.next_hop) if r.next_hop is not None else "",
                    ) if part
                )
                lines.append(f"ip route {r.network.network_address} {r.network.netmask} {target}")
        from simulator_core.cli.ipv6 import ipv6_route_lines
        from simulator_core.cli.ospfv3 import ospfv3_running_config
        lines += ipv6_route_lines(router or switch)
        lines += ospfv3_running_config(router or switch)
        lines += prefix_list_running_config(route_owner)
        lines += prefix_list_running_config(route_owner, v6=True)
        from simulator_core.cli.acl import acl_running_config
        lines += acl_running_config(self._acl_owner())
        if switch is not None and switch.span_sessions:
            from simulator_core.cli.span import span_running_config
            lines += ["!"] + span_running_config(switch, device)
        if router is not None and router.telephony.configured:
            from simulator_core.cli.telephony import telephony_running_config
            lines += telephony_running_config(router.telephony)
        from simulator_core.types import DeviceModel
        if device.model == DeviceModel.ROUTER and device.config.next_config_register != 0x2102:
            lines += ["!", f"config-register {device.config.next_config_register:#x}"]
        lines.append("!")
        lines += device.config.aaa_server_lines()        # tacacs / radius servers (cli/aaa.py)
        lines += device.config.line_config_lines(has_aux=device.model == DeviceModel.ROUTER)
        from simulator_core.cli.ntp import ntp_running_config
        lines += ntp_running_config(device.config)
        lines += ["!", "end"]
        # Blocks each open and close with "!"; IOS never prints two in a row.
        lines = [l for i, l in enumerate(lines) if not (l == "!" and lines[i - 1] == "!")]
        return "\n".join(lines)

    def _cmd_show_running_iface(self, tokens: list[str], iface_name: str) -> str:
        """show running-config interface <name>"""
        device = self.simulation.topology.devices.get(self.device_id)
        if not device:
            return "% Device not found."
        # Support abbreviations — try to match the name
        iface_names = list(device.interfaces.keys())
        matches = _match_iface(iface_name, iface_names)
        if not matches:
            return f"% Interface {iface_name!r} not found."
        iface = device.interfaces.get(matches[0])
        if not iface:
            return f"% Interface {matches[0]!r} not found."
        from simulator_core.types import InterfaceState
        from ipaddress import IPv4Network as _Net
        lines = [
            "Building configuration...\n",
            "Current configuration:",
            "!",
        ]
        switch = self._get_switch()
        block = _iface_config_lines(device, matches[0], iface, switch.stp if switch else None,
                                    switch.port_security_config(matches[0]) if switch else None,
                                    switch=switch)
        from simulator_core.cli.ospf import insert_iface_lines, ospf_iface_lines
        from simulator_core.cli.acl import acl_iface_lines
        from simulator_core.cli.nat import nat_iface_lines
        from simulator_core.cli.ipv6 import ipv6_iface_lines
        from simulator_core.cli.ospfv3 import ospfv3_iface_lines
        v6_owner = self._get_router() or switch
        from simulator_core.cli.fhrp import iface_lines as fhrp_iface_lines
        lines += insert_iface_lines(block, acl_iface_lines(self._acl_owner(), matches[0])
                                    + nat_iface_lines(self._get_router(), matches[0])
                                    + ospf_iface_lines(self._route_owner(), matches[0])
                                    + (ipv6_iface_lines(iface) + ospfv3_iface_lines(v6_owner, matches[0])
                                       if getattr(v6_owner, "ipv6", None) is not None
                                       else [])
                                    + fhrp_iface_lines(self._route_owner(), matches[0]))
        lines += ["end"]
        return "\n".join(lines)

    def _cmd_show_logging(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config is None:
            return "% Device not found."
        lines = [
            "Syslog logging: enabled (" + config.logging_console_level.name.lower() + ")",
            f"Logging buffer size: {config.logging_buffered_size}",
            f"Logging hosts: {', '.join(config.logging_hosts) or 'none'}",
            f"Facility: {config.logging_facility}",
            "",
            "Log Buffer:",
        ]
        if not config.log_buffer:
            lines.append("(empty)")
        else:
            for entry in config.log_buffer[-20:]:  # last 20 entries
                lines.append(str(entry))
        return "\n".join(lines)

    def _cmd_show_users(self, tokens: list[str]) -> str:
        """IOS show users: the console and the vty lines in use (cli/remote.py)."""
        if self._get_config() is None:
            return "% Device not found."
        return self._remote_show_users()

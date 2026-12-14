"""
simulator_core.device_config
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Shared device configuration state — applies equally to switches and routers.

This module defines DeviceConfig, a single object that lives on every
simulated device (switch, router, host) and holds:

  - enable secret / enable password
  - local user accounts
  - console / VTY / AUX line configuration
  - syslog / logging configuration
  - banner MOTD

No host I/O, no sockets, no subprocess.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional


# ---------------------------------------------------------------------------
# Syslog severity levels (RFC 5424)
# ---------------------------------------------------------------------------

class LogSeverity(Enum):
    EMERGENCIES   = 0   # System unusable
    ALERTS        = 1   # Immediate action required
    CRITICAL      = 2   # Critical conditions
    ERRORS        = 3   # Error conditions
    WARNINGS      = 4   # Warning conditions
    NOTIFICATIONS = 5   # Normal but significant
    INFORMATIONAL = 6   # Informational
    DEBUGGING     = 7   # Debug messages

    @classmethod
    def from_name(cls, name: str) -> "LogSeverity":
        """Case-insensitive lookup by name or alias."""
        aliases = {
            "emergencies": cls.EMERGENCIES,
            "alerts":      cls.ALERTS,
            "critical":    cls.CRITICAL,
            "errors":      cls.ERRORS,
            "error":       cls.ERRORS,
            "warnings":    cls.WARNINGS,
            "warning":     cls.WARNINGS,
            "notifications": cls.NOTIFICATIONS,
            "informational": cls.INFORMATIONAL,
            "info":          cls.INFORMATIONAL,
            "debugging":   cls.DEBUGGING,
            "debug":       cls.DEBUGGING,
        }
        result = aliases.get(name.lower())
        if result is None and name.isdigit() and int(name) <= 7:
            result = cls(int(name))        # "logging trap 4"
        if result is None:
            raise ValueError(f"Unknown log severity: {name!r}")
        return result


# ---------------------------------------------------------------------------
# Log entry
# ---------------------------------------------------------------------------

@dataclass
class LogEntry:
    tick: int
    severity: LogSeverity
    facility: str   # e.g. "SYS", "LINE", "STP"
    message: str
    # IOS message mnemonic (e.g. "UPDOWN"); defaults to the severity name.
    mnemonic: str = ""
    # The device clock when it was logged ("*Mar  1 00:02:13.412:", l3/ntp.py);
    # empty with "no service timestamps log".
    stamp: str = ""

    def __str__(self) -> str:
        mnemonic = self.mnemonic or self.severity.name
        prefix = f"{self.stamp} " if self.stamp else ""
        return f"{prefix}%{self.facility}-{self.severity.value}-{mnemonic}: {self.message}"


# ---------------------------------------------------------------------------
# User account
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Encrypted passwords in the configuration
# ---------------------------------------------------------------------------
#
# The simulator keeps SHA-256 hashes, never passwords.  The configuration
# shows them as IOS shows encrypted values ("enable secret 5 $1$...",
# "password 7 ..."), in full, so a saved configuration loads back with the
# same passwords: "enable secret 5 <that string>" sets the hash itself.

_TYPE5_PREFIX = "$1$nlab$"


def encode_type5(hash_hex: str) -> str:
    """A hash as an IOS type 5 secret: ``$1$nlab$<hash>``."""
    return _TYPE5_PREFIX + hash_hex


def encode_type7(hash_hex: str) -> str:
    """A hash as an IOS type 7 password (upper-case hex)."""
    return hash_hex.upper()


def decode_secret(kind: str, text: str) -> Optional[str]:
    """
    The hash in an encrypted value from a configuration: type 5
    (``$1$...$<hash>``) or type 7 (the hash in hex).  None if *text* is not
    one the simulator wrote.
    """
    value = text.rsplit("$", 1)[-1] if kind == "5" and text.startswith("$1$") else text
    if kind not in ("5", "7") or len(value) != 64:
        return None
    try:
        int(value, 16)
    except ValueError:
        return None
    return value.lower()


@dataclass
class UserAccount:
    """
    Local user account.

    Password is stored as a salted SHA-256 hash (never in plaintext).
    Privilege level 0–15; level 15 = full admin (like ``privilege 15``).
    """
    username: str
    password_hash: str   # hex SHA-256
    privilege: int = 1   # 1 = user, 15 = privileged

    @staticmethod
    def hash_password(password: str) -> str:
        return hashlib.sha256(password.encode()).hexdigest()

    def check_password(self, password: str) -> bool:
        return self.password_hash == self.hash_password(password)

    @classmethod
    def create(cls, username: str, password: str, privilege: int = 1) -> "UserAccount":
        return cls(
            username=username,
            password_hash=cls.hash_password(password),
            privilege=privilege,
        )


# ---------------------------------------------------------------------------
# Line configuration (console, VTY 0–4, AUX)
# ---------------------------------------------------------------------------

class LineType(Enum):
    CONSOLE = auto()
    VTY     = auto()
    AUX     = auto()


@dataclass
class LineConfig:
    """
    Configuration for one terminal line (console 0, vty 0 4, aux 0).

    exec_timeout: idle timeout in seconds. 0 = disabled (never timeout).
    password:     line-level password (plain-text, stored hashed).
    login:        if True, require password before entering user EXEC.
    login_local:  if True, require local username/password.
    transport_input: list of allowed protocols (e.g. ["ssh", "telnet"]).
    logging_synchronous: if True, suppress log messages interrupting input.
    motd:         whether to show banner motd on this line.
    privilege:    privilege level for this line session.
    """
    line_type: LineType
    line_num: int
    exec_timeout: int = 600        # 10 minutes default
    password_hash: Optional[str] = None
    login: bool = False
    login_local: bool = False
    transport_input: list[str] = field(default_factory=lambda: ["all"])
    logging_synchronous: bool = False
    motd: bool = True
    privilege: int = 1
    access_class_in: str = ""       # "access-class <acl> in" (vty lines)

    def set_password(self, password: str) -> None:
        self.password_hash = hashlib.sha256(password.encode()).hexdigest()

    def check_password(self, password: str) -> bool:
        if self.password_hash is None:
            return True  # no password set
        return self.password_hash == hashlib.sha256(password.encode()).hexdigest()

    @property
    def label(self) -> str:
        if self.line_type == LineType.CONSOLE:
            return f"console {self.line_num}"
        if self.line_type == LineType.VTY:
            return f"vty {self.line_num}"
        return f"aux {self.line_num}"


# ---------------------------------------------------------------------------
# Saved configuration file
# ---------------------------------------------------------------------------

@dataclass
class SavedConfig:
    """
    A saved configuration: the text ``show startup-config`` prints and the
    device state it was saved from (a ``device_state.DeviceSnapshot``),
    which booting or ``copy startup-config running-config`` loads.
    """
    text: str
    snapshot: object = None


# Configuration register bit 6: ignore the startup-config when booting.
CONFREG_IGNORE_CONFIG = 0x0040


# ---------------------------------------------------------------------------
# DeviceConfig — the shared config object
# ---------------------------------------------------------------------------

@dataclass
class DeviceConfig:
    """
    All device-level configuration that is shared between switches and routers.

    One DeviceConfig lives on every simulated device.  The CLI reads and
    writes this object directly — no separate "running-config" string.
    """

    # ── Authentication ────────────────────────────────────────────────────────

    # enable secret (type 5 — MD5 hash simulated as SHA-256 for educational use)
    enable_secret_hash: Optional[str] = None
    # enable password (type 0 — stored as hash here for safety)
    enable_password_hash: Optional[str] = None
    # IOS keeps "enable password" in clear text (type 0) unless
    # "service password-encryption" is on, and shows it in running-config.
    # The simulator mirrors that so students can see why type 0 is weak.
    enable_password_text: Optional[str] = None
    # Whether the device requires enable secret/password to enter priv EXEC
    enable_auth_required: bool = False

    # Local user database: username → UserAccount
    users: dict[str, UserAccount] = field(default_factory=dict)

    # ── Lines ─────────────────────────────────────────────────────────────────

    console_line: LineConfig = field(
        default_factory=lambda: LineConfig(LineType.CONSOLE, 0)
    )
    # vty 0 15 (2960/2911).  IOS ships vty lines with "login" (and no
    # password), so remote logins are refused until a password is set.
    vty_lines: list[LineConfig] = field(
        default_factory=lambda: [
            LineConfig(LineType.VTY, i, login=True) for i in range(16)
        ]
    )
    aux_line: LineConfig = field(
        default_factory=lambda: LineConfig(LineType.AUX, 0)
    )

    # ── Logging / syslog ──────────────────────────────────────────────────────

    logging_enabled: bool = True
    logging_console_level: LogSeverity = LogSeverity.WARNINGS
    logging_buffered_level: LogSeverity = LogSeverity.DEBUGGING
    logging_buffered_size: int = 4096
    logging_hosts: list[str] = field(default_factory=list)   # syslog server IPs
    # "logging trap <level>": the most verbose severity sent to the hosts.
    logging_trap_level: LogSeverity = LogSeverity.INFORMATIONAL
    logging_facility: str = "local7"
    log_buffer: list[LogEntry] = field(default_factory=list)

    # ── Banner ────────────────────────────────────────────────────────────────

    banner_motd: str = ""
    banner_login: str = ""
    banner_exec: str = ""

    # ── Miscellaneous ─────────────────────────────────────────────────────────

    service_password_encryption: bool = False
    service_timestamps_log: bool = True
    service_timestamps_debug: bool = True
    no_ip_domain_lookup: bool = False
    ip_domain_name: str = ""
    # "ip host <name> <address> ...": name -> addresses.
    ip_hosts: dict[str, list[str]] = field(default_factory=dict)
    name_servers: list[str] = field(default_factory=list)    # "ip name-server"
    ip_default_gateway: str = ""    # L2 switch management default gateway
    ip_routing: bool = False        # multilayer switch: "ip routing" (routers always route)

    # ── SSH and remote access (cli/remote.py, l3/remote.py) ──────────────────
    # The RSA key pair is simulated: a modulus size and a label, no
    # cryptography.  Like IOS it is not shown in the running-config; it is
    # kept with the saved configuration (write memory) and the lab.
    rsa_modulus: Optional[int] = None
    rsa_created: Optional[float] = None     # device clock when generated (UTC seconds)
    ssh_version: int = 0            # 0: not set (SSH 1.99); 1 or 2: "ip ssh version N"
    ssh_timeout: int = 120          # "ip ssh time-out"
    ssh_retries: int = 3            # "ip ssh authentication-retries"
    # "login block-for <s> attempts <n> within <s>"
    login_block: Optional[tuple[int, int, int]] = None
    password_min_length: int = 0    # "security passwords min-length"

    # ── Clock and NTP (cli/ntp.py, l3/ntp.py) ────────────────────────────────
    clock_timezone: Optional[tuple[str, int, int]] = None   # (name, hours, minutes)
    ntp_master: Optional[int] = None                        # stratum
    ntp_servers: list[tuple[str, bool]] = field(default_factory=list)   # (address, prefer)
    ntp_source: str = ""                                    # interface name
    hostname_override: str = ""    # set by 'hostname' command

    # Set when the student leaves configuration mode; cleared by saving
    # and by booting ("reload" asks to save a modified configuration).
    config_modified: bool = False

    # ── NVRAM / flash (survives reload; see device_state.NVRAM_FIELDS) ────────

    # Saved configuration files by name: "startup-config" (router NVRAM) or
    # "config.text" (switch flash; password recovery renames it).
    saved_configs: dict[str, "SavedConfig"] = field(default_factory=dict)
    # Configuration register (routers): the value the device booted with
    # and the one it boots with next.  0x2142 ignores the startup-config.
    config_register: int = 0x2102
    next_config_register: int = 0x2102

    # ── Methods ───────────────────────────────────────────────────────────────

    def set_enable_secret(self, secret: str) -> None:
        """Set enable secret (type 5 equivalent)."""
        self.enable_secret_hash = hashlib.sha256(secret.encode()).hexdigest()
        self.enable_auth_required = True

    def set_enable_password(self, password: str) -> None:
        """Set enable password (type 7 equivalent — less secure)."""
        self.enable_password_hash = hashlib.sha256(password.encode()).hexdigest()
        self.enable_password_text = password
        self.enable_auth_required = True

    def check_enable(self, secret: str) -> bool:
        """Check enable secret first, then enable password."""
        if self.enable_secret_hash:
            return self.enable_secret_hash == hashlib.sha256(secret.encode()).hexdigest()
        if self.enable_password_hash:
            return self.enable_password_hash == hashlib.sha256(secret.encode()).hexdigest()
        return True  # no auth configured

    def add_user(self, username: str, password: str, privilege: int = 1) -> None:
        self.users[username] = UserAccount.create(username, password, privilege)

    def remove_user(self, username: str) -> bool:
        if username in self.users:
            del self.users[username]
            return True
        return False

    def check_user(self, username: str, password: str) -> bool:
        user = self.users.get(username)
        return user is not None and user.check_password(password)

    def add_log(self, tick: int, severity: LogSeverity,
                facility: str, message: str, mnemonic: str = "", stamp: str = "") -> None:
        """Add a log entry to the buffer if severity meets the threshold."""
        if severity.value <= self.logging_buffered_level.value:
            entry = LogEntry(tick=tick, severity=severity,
                             facility=facility, message=message, mnemonic=mnemonic,
                             stamp=stamp if self.service_timestamps_log else "")
            self.log_buffer.append(entry)
            # Cap buffer size
            if len(self.log_buffer) > self.logging_buffered_size // 100:
                self.log_buffer.pop(0)

    def get_vty_line(self, num: int) -> Optional[LineConfig]:
        for vty in self.vty_lines:
            if vty.line_num == num:
                return vty
        return None

    def get_vty_range(self, start: int, end: int) -> list[LineConfig]:
        return [v for v in self.vty_lines if start <= v.line_num <= end]

    def show_running_config_lines(self) -> list[str]:
        """Render device-level config lines for show running-config."""
        lines: list[str] = []

        # service commands
        if self.service_password_encryption:
            lines.append("service password-encryption")
        if self.service_timestamps_log:
            lines.append("service timestamps log datetime msec")
        if self.service_timestamps_debug:
            lines.append("service timestamps debug datetime msec")

        lines.append("!")

        if self.clock_timezone is not None:
            name, hours, minutes = self.clock_timezone
            lines.append(f"clock timezone {name} {hours} {minutes}".rstrip()
                         if minutes else f"clock timezone {name} {hours}")
            lines.append("!")
        if self.password_min_length:
            lines.append(f"security passwords min-length {self.password_min_length}")

        # enable secret / password — IOS shows both when both are set
        if self.enable_secret_hash:
            lines.append(f"enable secret 5 {encode_type5(self.enable_secret_hash)}")
        if self.enable_password_hash:
            if self.service_password_encryption or self.enable_password_text is None:
                lines.append(f"enable password 7 {encode_type7(self.enable_password_hash)}")
            else:
                lines.append(f"enable password {self.enable_password_text}")

        # users
        for username, user in self.users.items():
            pw_display = f"5 {encode_type5(user.password_hash)}"
            lines.append(f"username {username} privilege {user.privilege} secret {pw_display}")

        if self.login_block is not None:
            block_for, attempts, within = self.login_block
            lines.append(f"login block-for {block_for} attempts {attempts} within {within}")

        # ip settings
        if self.no_ip_domain_lookup:
            lines.append("no ip domain-lookup")
        if self.ip_domain_name:
            lines.append(f"ip domain-name {self.ip_domain_name}")
        for name, addresses in self.ip_hosts.items():
            lines.append(f"ip host {name} {' '.join(addresses)}")
        if self.name_servers:
            lines.append(f"ip name-server {' '.join(self.name_servers)}")
        if self.ip_routing:
            lines.append("ip routing")
        if self.ip_default_gateway:
            lines.append(f"ip default-gateway {self.ip_default_gateway}")
        if self.ssh_version:
            lines.append(f"ip ssh version {self.ssh_version}")
        if self.ssh_timeout != 120:
            lines.append(f"ip ssh time-out {self.ssh_timeout}")
        if self.ssh_retries != 3:
            lines.append(f"ip ssh authentication-retries {self.ssh_retries}")

        # logging
        if not self.logging_enabled:
            lines.append("no logging console")
        lines.append(f"logging buffered {self.logging_buffered_size} "
                     f"{self.logging_console_level.name.lower()}")
        if self.logging_trap_level != LogSeverity.INFORMATIONAL:
            lines.append(f"logging trap {self.logging_trap_level.name.lower()}")
        for host in self.logging_hosts:
            lines.append(f"logging host {host}")

        # banner
        if self.banner_motd:
            lines.append(f"banner motd ^C\n{self.banner_motd}\n^C")

        lines.append("!")

        return lines

    def line_config_lines(self, has_aux: bool) -> list[str]:
        """
        The ``line`` blocks that close the running-config, in IOS order:
        ``line con 0``, ``line aux 0`` (routers only; a Catalyst 2960 has no
        AUX port), then the vty lines.
        """
        out = self._render_line("con 0", self.console_line)
        if has_aux:
            out += self._render_line("aux 0", self.aux_line)
        out += self._render_vty_lines()
        return out

    @staticmethod
    def _line_body(line: LineConfig) -> list[str]:
        """Line sub-commands in the order IOS prints them."""
        out: list[str] = []
        if line.access_class_in:
            out.append(f" access-class {line.access_class_in} in")
        if line.exec_timeout != 600:
            m, s = divmod(line.exec_timeout, 60)
            out.append(f" exec-timeout {m} {s}")
        if line.privilege != 1:
            out.append(f" privilege level {line.privilege}")
        if line.password_hash:
            out.append(f" password 7 {encode_type7(line.password_hash)}")
        if line.logging_synchronous:
            out.append(" logging synchronous")
        if line.login_local:
            out.append(" login local")
        elif line.login:
            out.append(" login")
        if line.transport_input != ["all"]:
            out.append(f" transport input {' '.join(line.transport_input)}")
        return out

    def _render_line(self, header: str, line: LineConfig) -> list[str]:
        return [f"line {header}"] + self._line_body(line)

    def _render_vty_lines(self) -> list[str]:
        """
        Render VTY lines as IOS does: the default blocks are "line vty 0 4"
        and "line vty 5 15"; within each, consecutive lines with identical
        settings collapse into one range.
        """
        groups: list[tuple[int, int, list[str]]] = []
        for vty in self.vty_lines:
            body = self._line_body(vty)
            same_block = (vty.line_num <= 4) == (groups[-1][1] <= 4) if groups else False
            if (groups and same_block and groups[-1][2] == body
                    and groups[-1][1] == vty.line_num - 1):
                first, _, _ = groups[-1]
                groups[-1] = (first, vty.line_num, body)
            else:
                groups.append((vty.line_num, vty.line_num, body))
        out: list[str] = []
        for first, last, body in groups:
            header = f"line vty {first} {last}" if last > first else f"line vty {first}"
            out.append(header)
            out += body
        return out


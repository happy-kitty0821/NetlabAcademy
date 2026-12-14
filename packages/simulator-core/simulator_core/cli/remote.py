"""
Telnet and SSH: the clients, the vty logins they open, and the device
access commands around them (l3/tcp.py carries the connections, l3/remote.py
decides which vty line takes one).

    R1(config)# ip domain-name lab.local
    R1(config)# crypto key generate rsa [general-keys] [modulus <360-4096>]
    R1(config)# ip ssh version 2
    R1(config)# username admin privilege 15 secret cisco
    R1(config)# line vty 0 4
    R1(config-line)# login local
    R1(config-line)# transport input ssh
    R1(config-line)# access-class 10 in
    PC> ssh -l admin 10.1.1.1
    R1# telnet 10.1.1.2 | ssh -l admin 10.1.1.2 | 10.1.1.2
    R1# show users | show ssh | show ip ssh | show login | clear line vty 0

**The remote session.**  A connection opens a second ``CLISession`` on the
server, on its vty line (``line=("vty", n)``), held in this session's
``remote``.  While it is open every line typed (and the prompt, ? help,
tab completion and hidden password input) goes to it; each line is also
sent as one TCP data segment, so a path that broke ends the session.
``exit`` at the remote EXEC prompt closes it ("[Connection to ... closed by
foreign host]").  Sessions nest (ssh from inside an ssh session) up to 8
deep.  No real SSH runs: the RSA keys, key exchange and encryption are
represented, not computed.
"""

from __future__ import annotations

import base64
import hashlib
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.cli import arghelp as H
from simulator_core.cli.engine import CR, CLIMode, Cmd
from simulator_core.cli.fhrp import _walk
from simulator_core.l3 import remote as R
from simulator_core.l3 import tcp as T

MAX_DEPTH = 8
MODULUS_RANGE = (360, 4096)


def _parse_ip(text: str) -> Optional[IPv4Address]:
    try:
        return IPv4Address(text)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Grammar (? help and parsing share it)
# ---------------------------------------------------------------------------

def ssh_walk(w) -> dict:
    """ssh [-l user] [-v {1|2}] [-p port] [-c cipher] [-m hmac] <host> [command]"""
    opts = {"user": None, "version": None, "port": T.SSH_PORT}
    choices = [
        ("-c", "Select encryption algorithm"),
        ("-l", "Log in using this user name"),
        ("-m", "Select HMAC algorithm"),
        ("-p", "Connect to this port"),
        ("-v", "Specify SSH Protocol Version"),
        ("WORD", "IP address or hostname of a remote system"),
    ]
    while True:
        tok = w.take(choices)
        if tok is None:
            raise w.stop("% Incomplete command.")
        low = tok.lower()
        if low == "-l":
            opts["user"] = w.take([("WORD", "Login name")])
        elif low == "-v":
            version = w.take([("1", "Use SSH Version 1"), ("2", "Use SSH Version 2")])
            if version not in ("1", "2"):
                raise w.bad()
            opts["version"] = int(version)
        elif low == "-p":
            port = w.take([("<1-65535>", "Connect to this port")])
            if not port.isdigit() or not 1 <= int(port) <= 65535:
                raise w.bad()
            opts["port"] = int(port)
        elif low in ("-c", "-m"):
            w.take([("WORD", "Algorithm")])
        elif low.startswith("-"):
            raise w.bad()
        else:
            opts["host"] = tok
            w.take([("LINE", "IOS command line"), CR])  # a remote command: ignored
            return opts


def telnet_walk(w) -> dict:
    host = w.take([("WORD", "IP address or hostname of a remote system")])
    port = w.take([("<0-65535>", "Port number"), CR])
    if port is not None and (not port.isdigit() or int(port) > 65535):
        raise w.bad()
    if port is not None:
        w.end()
    return {"host": host, "port": int(port) if port else T.TELNET_PORT}


def crypto_walk(w, negate: bool) -> dict:
    w.word([("key", "Long term key operations")])
    if negate:
        raise w.bad()
    op = w.word([("generate", "Generate new keys"), ("zeroize", "Remove keys")])
    w.word([("rsa", "Generate RSA keys")])
    if op == "zeroize":
        w.end()
        return {"op": op}
    modulus = None
    while True:
        word = w.word([("general-keys", "Generate a general purpose RSA key pair for signing and encryption"),
                       ("modulus", "Provide number of modulus bits on the command line")], cr=True)
        if word is None:
            break
        if word == "modulus":
            modulus = w.num(f"<{MODULUS_RANGE[0]}-{MODULUS_RANGE[1]}>", "size of the key modulus",
                            *MODULUS_RANGE)
    return {"op": op, "modulus": modulus}


def ip_ssh_walk(w, negate: bool) -> dict:
    word = w.word([("authentication-retries", "Specify number of authentication retries"),
                   ("time-out", "Specify SSH time-out interval"),
                   ("version", "Specify protocol version supported")])
    value = None
    if word == "version":
        value = w.num("<1-2>", "Protocol version", 1, 2, cr=negate)
    elif word == "time-out":
        value = w.num("<1-120>", "SSH time-out interval (secs)", 1, 120, cr=negate)
    else:
        value = w.num("<0-5>", "Number of authentication retries", 0, 5, cr=negate)
    if value is not None:
        w.end()
    return {"what": word, "value": value}


def login_walk(w, negate: bool) -> dict:
    word = w.word([("block-for", "Set quiet-mode active time period"),
                   ("on-failure", "Set options for failed login attempt"),
                   ("on-success", "Set options for successful login attempt")])
    if word in ("on-failure", "on-success"):
        # login on-success / on-failure log (cli/aaa.py, SEC_LOGIN messages)
        w.word([("log", "Generate syslogs on login events")])
        w.end()
        return {"log": word}
    if negate:
        w.end()
        return {}
    block = w.num("<1-65535>", "Time period in seconds", 1, 65535)
    w.word([("attempts", "Set max number of fail attempts")])
    attempts = w.num("<1-65535>", "Fail attempts", 1, 65535)
    w.word([("within", "Watch period for repeated login failures")])
    within = w.num("<1-65535>", "Time period in seconds", 1, 65535)
    w.end()
    return {"block": (block, attempts, within)}


def security_walk(w, negate: bool) -> dict:
    w.word([("passwords", "Security password related commands")])
    w.word([("min-length", "Minimum length of passwords")])
    if negate:
        w.num("<0-16>", "Minimum length of all user/enable passwords", 0, 16, cr=True)
        return {"length": 0}
    length = w.num("<0-16>", "Minimum length of all user/enable passwords", 0, 16)
    w.end()
    return {"length": length}


def access_class_walk(w, negate: bool) -> dict:
    tok = w.take([("<1-199>", "IP access list"), ("<1300-2699>", "IP expanded access list"),
                  ("WORD", "Access-list name")])
    w.word([("in", "Filter incoming connections"), ("out", "Filter outgoing connections")])
    w.end()
    return {"acl": tok}


def clear_line_walk(w) -> dict:
    tok = w.take([("<0-1000>", "Line number"), ("console", "Primary terminal line"),
                  ("vty", "Virtual terminal")])
    if tok.isdigit():
        w.end()
        return {"vty": None, "absolute": int(tok)}
    kind = H.pick(tok, ("console", "vty"))
    if kind is None:
        raise w.bad()
    num = w.num("<0-15>" if kind == "vty" else "<0-0>", "Line number", 0, 15 if kind == "vty" else 0)
    w.end()
    return {"vty": num if kind == "vty" else None, "absolute": None}


def _leaf(keyword: str, help_str: str, walker, what: str, depth: int) -> Cmd:
    return Cmd(keyword, help_str,
               handler=lambda s, t: s._remote_run(t, walker, depth, what),
               arg_help=lambda s, t, i: _walk(lambda w: walker(s, w), t, i, False))


def exec_cmds() -> list[Cmd]:
    return [
        _leaf("ssh", "Open a secure shell client connection", lambda s, w: ssh_walk(w), "ssh", 1),
        _leaf("telnet", "Open a telnet connection", lambda s, w: telnet_walk(w), "telnet", 1),
    ]


def host_cmds() -> list[Cmd]:
    """A PC's command prompt: ssh -l and telnet."""
    return exec_cmds()


def global_cmds(negate: bool) -> list[Cmd]:
    d = 2 if negate else 1
    n = negate
    return [
        _leaf("crypto", "Encryption module", lambda s, w, n=n: crypto_walk(w, n), "crypto", d),
        _leaf("login", "Enable secure login checking", lambda s, w, n=n: login_walk(w, n), "login", d),
        _leaf("security", "Infra Security CLIs", lambda s, w, n=n: security_walk(w, n), "security", d),
    ]


def ip_global_cmds(negate: bool) -> list[Cmd]:
    d = 3 if negate else 2
    n = negate
    return [_leaf("ssh", "Configure ssh options", lambda s, w, n=n: ip_ssh_walk(w, n), "ip_ssh", d)]


def line_cmds(negate: bool) -> list[Cmd]:
    d = 2 if negate else 1
    n = negate
    return [_leaf("access-class", "Filter connections based on an IP access list",
                  lambda s, w, n=n: access_class_walk(w, n), "access_class", d)]


def show_cmds() -> list[Cmd]:
    return [
        Cmd("ssh", "Status of SSH server connections",
            handler=lambda s, t: s._remote_show_ssh()),
        Cmd("login", "Display Secure Login Configurations and State",
            handler=lambda s, t: s._remote_show_login()),
        Cmd("crypto", "Encryption module", children=[
            Cmd("key", "Show long term public keys", children=[
                Cmd("mypubkey", "Show public keys associated with this router", children=[
                    Cmd("rsa", "Show RSA public keys", handler=lambda s, t: s._remote_show_key()),
                ]),
            ]),
        ]),
    ]


def show_ip_cmds() -> list[Cmd]:
    return [Cmd("ssh", "Information on SSH", handler=lambda s, t: s._remote_show_ip_ssh())]


def clear_cmds() -> list[Cmd]:
    return [_leaf("line", "Reset a terminal line", lambda s, w: clear_line_walk(w), "clear_line", 2)]


def key_bytes(label: str, modulus: int) -> bytes:
    """Stand-in key material: derived from the key's name and size, not computed."""
    seed = hashlib.sha256(f"{label}/{modulus}".encode()).digest()
    return (seed * (modulus // 256 + 1))[: modulus // 8]


def public_key(label: str, modulus: int) -> str:
    """A stand-in ssh-rsa public key in SECSH (base64) form."""
    return "AAAAB3NzaC1yc2EAAAADAQABAAAA" + base64.b64encode(key_bytes(label, modulus)).decode()


# ---------------------------------------------------------------------------
# Handlers (mixed into CLISession)
# ---------------------------------------------------------------------------

class RemoteCommands:

    # -- the remote session ----------------------------------------------

    def active(self):
        """The session the terminal is talking to: the innermost remote one."""
        session = self
        while session.remote is not None:
            session = session.remote
        return session

    def close(self) -> None:
        """Close every connection this terminal opened (the console went away)."""
        self._aaa_stop()                        # accounting stop (cli/aaa.py)
        if self.remote is not None:
            self.remote.close()
            self._remote_drop(notify=True)

    def _client_owner(self):
        router = self._get_router()
        if router is not None:
            return router
        switch = self._get_switch()
        if switch is not None:
            return switch
        try:
            return self.simulation.get_host(self.device_id)
        except KeyError:
            return None

    def _server_conn(self):
        child = self.remote
        if child is None or child._vty_key is None:
            return None
        if child.device_id not in self.simulation.topology.devices:
            return None
        if self.simulation.is_offline(child.device_id):
            return None
        owner = T.owner_of(self.simulation, child.device_id)
        if owner is None or "tcp" not in owner.__dict__:
            return None
        return owner.__dict__["tcp"].conns.get(child._vty_key)

    def _remote_drop(self, notify: bool) -> None:
        """Forget the remote session; with *notify*, close the connection (FIN)."""
        conn = self._remote_conn
        owner = self._client_owner()
        if conn is not None and owner is not None:
            T.close(self.simulation, owner, conn, notify=notify)
        self.remote = None
        self._remote_conn = None

    def _remote_execute(self, raw: str) -> str:
        child = self.remote
        label = self._remote_label
        if self._server_conn() is None:
            self._remote_drop(notify=False)
            return f"\n[Connection to {label} closed by foreign host]"
        owner = self._client_owner()
        if owner is None or not T.send_data(self.simulation, owner, self._remote_conn):
            gone = self._server_conn() is None
            self._remote_drop(notify=False)
            if gone:
                return f"\n[Connection to {label} closed by foreign host]"
            return f"\n[Connection to {label} lost]"
        out = child.execute(raw)
        if child._closed:
            server = self._server_conn()
            if server is not None:
                sowner = T.owner_of(self.simulation, child.device_id)
                T.close(self.simulation, sowner, server, notify=True)
            if self._remote_conn is not None and owner is not None:
                T.close(self.simulation, owner, self._remote_conn, notify=False)
            self.remote = None
            self._remote_conn = None
            sep = "\n" if out else ""
            return f"{out}{sep}\n[Connection to {label} closed by foreign host]"
        return out

    # -- opening one ----------------------------------------------------------

    def _remote_resolve(self, host: str):
        """(output so far, address or None)."""
        address = _parse_ip(host)
        if address is not None:
            return "", address
        if self._is_host():
            lookup, address = self._resolve(host)
            if address is not None:
                return "", address
            return "", None
        return self._ios_resolve(host)

    def _remote_open(self, host: str, app: str, port: int, user: Optional[str],
                     version: Optional[int] = None) -> str:
        if self._depth >= MAX_DEPTH:
            return "% Too many nested sessions"
        translated, address = self._remote_resolve(host)
        if address is None:
            return f"{translated}% Unknown command or computer name, or unable to find computer address"
        owner = self._client_owner()
        if owner is None:
            return "% Not supported on this device."
        trying = f"Trying {address} ... " if (app == "telnet" or self._is_host()) else ""
        own = T.own_addresses(owner)
        if address in own and not self._is_host():
            return f"{translated}{trying}\n% Connection refused by remote host"
        conn = T.open_connection(self.simulation, owner, address, port, app)
        if conn.state != "established":
            why = {
                T.REFUSED: "% Connection refused by remote host",
                T.UNREACHABLE: "% Destination unreachable; gateway or host down",
                T.NO_ROUTE: "% Destination unreachable; gateway or host down",
            }.get(conn.result, "% Connection timed out; remote host not responding")
            return f"{translated}{trying}\n{why}" if trying else f"{translated}{why}"
        # The server end: its vty line and device.
        server_id, server = T.find_server(self.simulation, conn)
        if server is None:
            T.close(self.simulation, owner, conn)
            return f"{translated}{trying}\n% Connection refused by remote host"
        server_owner = T.owner_of(self.simulation, server_id)
        return translated + self._remote_attach(owner, conn, server_owner, server, app, user,
                                                str(address), trying, version)

    def _remote_attach(self, owner, conn, server_owner, server, app: str, user: Optional[str],
                       label: str, trying: str, version: Optional[int] = None) -> str:
        from simulator_core.cli.session import CLISession
        device = server_owner._device
        config = device.config
        line = next(v for v in config.vty_lines if v.line_num == server.vty)
        child = CLISession(device_id=device.id, simulation=self.simulation,
                           line=("vty", server.vty), transport=app)
        child._session_started = True
        child._depth = self._depth + 1
        child._vty_key = server.key
        child._peer_address = str(conn.local_ip)
        head = f"{trying}Open\n" if trying else ""
        banner = f"{config.banner_motd}\n" if config.banner_motd else ""

        def refuse(message: str) -> str:
            T.close(self.simulation, server_owner, server, notify=True)
            T.close(self.simulation, owner, conn, notify=False)
            return f"{head}{banner}\n{message}\n\n[Connection to {label} closed by foreign host]"

        if app == "ssh" and version is not None and config.ssh_version and version != config.ssh_version:
            return refuse("% Protocol major versions differ")
        if config.aaa.new_model and (app != "ssh" or user):
            # aaa new-model: the line's method lists decide (cli/aaa.py).
            child._aaa_begin(user if app == "ssh" else None)
        elif app == "ssh":
            if not user:
                T.close(self.simulation, owner, conn)
                server_owner.__dict__["tcp"].conns.pop(server.key, None)
                return "% No user specified nor available for SSH client"
            child._login_user = user
            child.pending_input = "login_pw"
            child._ssh_local = line.login_local
        elif line.login_local:
            child.pending_input = "login_user"
        elif line.login:
            if not line.password_hash:
                return refuse("Password required, but none set")
            child.pending_input = "login_pw"
        else:
            child.mode = CLIMode.PRIV_EXEC if line.privilege >= 15 else CLIMode.USER_EXEC
        self.remote = child
        self._remote_conn = conn
        self._remote_label = label
        access = "\nUser Access Verification\n" if child.pending_input is not None and app == "telnet" else ""
        return f"{head}{banner}{access}".rstrip("\n") if (head or banner or access) else ""

    # -- the vty login (called from the login prompts in cli/session.py) -------

    def _vty_login_ok(self, user: str) -> None:
        server = self._my_server_conn()
        if server is not None:
            server.user = user
        config = self._get_config()
        if config is not None and config.aaa.login_success_log:
            # login on-success log
            self.simulation.log_event(self.device_id, "SEC_LOGIN", 5, "LOGIN_SUCCESS",
                                      f"Login Success [user: {user}] "
                                      f"[Source: {server.remote_ip if server else ''}] "
                                      f"[localport: {server.local_port if server else 0}] "
                                      f"at {self._vty_when(config)}")

    def _vty_when(self, config) -> str:
        from simulator_core.l3 import ntp
        utc, _auth = ntp.clock_of(self.simulation, self.device_id)
        return ntp.clock_text(utc, config, True)

    def _my_server_conn(self):
        if self._vty_key is None:
            return None
        owner = T.owner_of(self.simulation, self.device_id)
        if owner is None or "tcp" not in owner.__dict__:
            return None
        return owner.__dict__["tcp"].conns.get(self._vty_key)

    def _vty_login_failed(self) -> None:
        owner = T.owner_of(self.simulation, self.device_id)
        config = self._get_config()
        server = self._my_server_conn()
        if owner is None or config is None:
            return
        T.state(owner).total_failures += 1
        from simulator_core.l3 import ntp
        utc, _auth = ntp.clock_of(self.simulation, self.device_id)
        when = ntp.clock_text(utc, config, True)
        if config.aaa.login_failure_log:
            # login on-failure log
            self.simulation.log_event(self.device_id, "SEC_LOGIN", 4, "LOGIN_FAILED",
                                      f"Login failed [user: {self._login_user or ''}] "
                                      f"[Source: {server.remote_ip if server else ''}] "
                                      f"[localport: {server.local_port if server else 0}] "
                                      f"[Reason: Login Authentication Failed] at {when}")
        message = R.login_failed(self.simulation, owner, config, self._login_user or "",
                                 server.remote_ip if server else "", server.local_port if server else 0,
                                 when)
        if message is not None:
            self.simulation.log_event(self.device_id, "SEC_LOGIN", 1, "QUIET_MODE_ON", message)

    # -- commands ---------------------------------------------------------------

    def _remote_run(self, tokens: list[str], walker, depth: int, what: str) -> str:
        negate = tokens[0].lower() == "no"
        cmd = _walk(lambda w: walker(self, w), tokens, depth, True)
        if isinstance(cmd, str):
            return cmd
        if isinstance(cmd, list):
            return "% Incomplete command."
        if what == "ssh":
            return self._remote_open(cmd["host"], "ssh", cmd["port"], cmd["user"],
                                     version=cmd.get("version"))
        if what == "telnet":
            return self._remote_open(cmd["host"], "telnet", cmd["port"], None)
        config = self._get_config()
        if config is None:
            return "% Not supported on this device."
        if what == "crypto":
            return self._cmd_crypto_key(cmd)
        if what == "ip_ssh":
            return self._cmd_ip_ssh(cmd, negate)
        if what == "login" and "log" in cmd:
            setattr(config.aaa, "login_success_log" if cmd["log"] == "on-success"
                    else "login_failure_log", not negate)
            return ""
        if what == "login":
            config.login_block = None if negate else cmd["block"]
            if negate:
                owner = T.owner_of(self.simulation, self.device_id)
                if owner is not None and "tcp" in owner.__dict__:
                    owner.__dict__["tcp"].quiet_until = 0.0
            return ""
        if what == "security":
            config.password_min_length = cmd["length"]
            return ""
        if what == "access_class":
            if self.current_line is None or not self.current_line.startswith("vty"):
                return "% Access-class is only supported on vty lines in this simulator"
            for line in self._get_current_lines(config):
                line.access_class_in = "" if negate else cmd["acl"]
            return ""
        if what == "clear_line":
            return self._cmd_clear_line(cmd)
        return ""

    def _maybe_telnet(self, tokens: list[str]) -> Optional[str]:
        """IOS: an address typed at the EXEC prompt opens a telnet connection."""
        if (len(tokens) == 1 and self.mode in (CLIMode.USER_EXEC, CLIMode.PRIV_EXEC)
                and _parse_ip(tokens[0]) is not None and not self._is_host()):
            return self._remote_open(tokens[0], "telnet", T.TELNET_PORT, None)
        return None

    # -- crypto key, ip ssh ------------------------------------------------------

    def _rsa_label(self) -> str:
        device = self.simulation.topology.devices.get(self.device_id)
        return f"{device.hostname}.{self._get_config().ip_domain_name}"

    def _cmd_crypto_key(self, cmd: dict) -> str:
        config = self._get_config()
        device = self.simulation.topology.devices.get(self.device_id)
        if cmd["op"] == "zeroize":
            if not config.rsa_modulus:
                return "% No Signature RSA Keys found in configuration."
            self.pending_input = "rsa_zeroize"
            return "% All keys will be removed.\n% All router certs issued using these keys will also be removed."
        if device.hostname in ("Router", "Switch"):
            return f"% Please define a hostname other than {device.hostname}."
        if not config.ip_domain_name:
            return "% Please define a domain-name first."
        self._pending_arg = str(cmd["modulus"] or "")
        head = f"The name for the keys will be: {self._rsa_label()}"
        if config.rsa_modulus:
            self.pending_input = "rsa_replace"
            return (f"% You already have RSA keys defined named {self._rsa_label()}.\n"
                    f"% They will be replaced.")
        if cmd["modulus"] is None:
            self.pending_input = "rsa_modulus"
            return (f"{head}\nChoose the size of the key modulus in the range of "
                    f"{MODULUS_RANGE[0]} to {MODULUS_RANGE[1]} for your\n"
                    "  General Purpose Keys. Choosing a key modulus greater than 512 may take\n"
                    "  a few minutes.\n")
        return f"{head}\n\n" + self._rsa_generate(cmd["modulus"])

    def _rsa_generate(self, modulus: int) -> str:
        config = self._get_config()
        from simulator_core.l3 import ntp
        utc, _auth = ntp.clock_of(self.simulation, self.device_id)
        config.rsa_modulus = modulus
        config.rsa_created = utc
        version = R.ssh_version_text(config)
        if R.ssh_enabled(config):
            self.simulation.log_event(self.device_id, "SSH", 5, "ENABLED",
                                      f"SSH {version} has been enabled")
        return (f"% Generating {modulus} bit RSA keys, keys will be non-exportable...\n"
                f"[OK] (elapsed time was {max(1, modulus // 1024)} seconds)")

    def _rsa_pending(self, kind: str, value: str) -> str:
        config = self._get_config()
        if kind == "rsa_zeroize":
            self.pending_input = None
            if value.lower() not in ("y", "yes"):
                return ""
            was = R.ssh_enabled(config)
            version = R.ssh_version_text(config)
            config.rsa_modulus = None
            if was:
                self.simulation.log_event(self.device_id, "SSH", 5, "DISABLED",
                                          f"SSH {version} has been disabled")
            return ""
        if kind == "rsa_replace":
            if value.lower() not in ("y", "yes"):
                self.pending_input = None
                return ""
            if self._pending_arg:
                self.pending_input = None
                return self._rsa_generate(int(self._pending_arg))
            self.pending_input = "rsa_modulus"
            return (f"Choose the size of the key modulus in the range of "
                    f"{MODULUS_RANGE[0]} to {MODULUS_RANGE[1]} for your\n"
                    "  General Purpose Keys. Choosing a key modulus greater than 512 may take\n"
                    "  a few minutes.\n")
        # rsa_modulus: "How many bits in the modulus [512]:"
        self.pending_input = None
        text = value or "512"
        if not text.isdigit() or not MODULUS_RANGE[0] <= int(text) <= MODULUS_RANGE[1]:
            return "% Invalid modulus size. Please enter a number in the range of 360 to 4096"
        return self._rsa_generate(int(text))

    def _cmd_ip_ssh(self, cmd: dict, negate: bool) -> str:
        config = self._get_config()
        what, value = cmd["what"], cmd["value"]
        if what == "version":
            config.ssh_version = 0 if negate else value
            if value == 2 and config.rsa_modulus and config.rsa_modulus < R.SSH_V2_MIN_MODULUS:
                return "Please create RSA keys (of atleast 768 bits size) to enable SSH v2."
            return ""
        if what == "time-out":
            config.ssh_timeout = 120 if negate else value
            return ""
        config.ssh_retries = 3 if negate else value
        return ""

    # -- show -----------------------------------------------------------------

    def _remote_show_ip_ssh(self) -> str:
        config = self._get_config()
        enabled = R.ssh_enabled(config)
        version = R.ssh_version_text(config)
        lines = [f"SSH {'Enabled' if enabled else 'Disabled'} - version {version}"]
        if not enabled:
            lines.append("%Please create RSA keys to enable SSH (and of atleast 768 bits for SSH v2).")
        lines += [
            "Authentication methods:publickey,keyboard-interactive,password",
            "Authentication Publickey Algorithms:x509v3-ssh-rsa,ssh-rsa",
            "Hostkey Algorithms:x509v3-ssh-rsa,ssh-rsa",
            "Encryption Algorithms:aes128-ctr,aes192-ctr,aes256-ctr",
            "MAC Algorithms:hmac-sha2-256,hmac-sha2-512,hmac-sha1,hmac-sha1-96",
            f"Authentication timeout: {config.ssh_timeout} secs; "
            f"Authentication retries: {config.ssh_retries}",
            "Minimum expected Diffie Hellman key size : "
            f"{2048 if enabled and config.rsa_modulus >= 2048 else 1024} bits",
        ]
        if config.rsa_modulus:
            label = self._rsa_label()
            lines.append(f"IOS Keys in SECSH format(ssh-rsa, base64 encoded): {label}")
            lines.append(f"ssh-rsa {public_key(label, config.rsa_modulus)}")
        else:
            lines.append("IOS Keys in SECSH format(ssh-rsa, base64 encoded): NONE")
        return "\n".join(lines)

    def _remote_show_key(self) -> str:
        config = self._get_config()
        if not config.rsa_modulus:
            return ""
        from simulator_core.l3 import ntp
        when = ntp.clock_text(config.rsa_created or ntp.EPOCH, config, True)
        hexes = key_bytes(self._rsa_label(), config.rsa_modulus).hex().upper()
        words = [hexes[i:i + 8] for i in range(0, min(len(hexes), 8 * 32), 8)]
        data = ["  " + " ".join(words[i:i + 8]) for i in range(0, len(words), 8)]
        return "\n".join([
            f"% Key pair was generated at: {when.split(' ', 1)[0]} {when.split(' ', 1)[1]}",
            f"Key name: {self._rsa_label()}",
            "Key type: RSA KEYS",
            " Storage Device: not specified",
            " Usage: General Purpose Key",
            " Key is not exportable.",
            " Key Data:",
            *data,
        ])

    def _remote_show_ssh(self) -> str:
        owner = T.owner_of(self.simulation, self.device_id)
        st = owner.__dict__.get("tcp") if owner is not None else None
        config = self._get_config()
        version = "2.0" if config.ssh_version != 1 else "1.5"
        rows = []
        if st is not None:
            for conn in st.servers():
                if conn.app != "ssh" or conn.state != "established":
                    continue
                state = "Session started" if conn.user else "Authenticating"
                for mode in ("IN", "OUT"):
                    rows.append(f"{conn.vty:<11}{version:<8}{mode:<5}aes128-ctr  hmac-sha2-256 "
                                f"{state:<22}{conn.user}")
        if not rows:
            return "%No SSHv2 server connections running.\n%No SSHv1 server connections running."
        return "\n".join(["Connection Version Mode Encryption  Hmac         State                 Username",
                          *rows, "%No SSHv1 server connections running."])

    def _remote_show_users(self) -> str:
        """IOS show users: the lines in use; '*' marks this one."""
        from simulator_core.types import DeviceModel
        device = self.simulation.topology.devices.get(self.device_id)
        vty_base = 2 if device is not None and device.model == DeviceModel.ROUTER else 1
        owner = T.owner_of(self.simulation, self.device_id)
        st = owner.__dict__.get("tcp") if owner is not None else None
        here_con = self.line[0] != "vty"
        lines = ["    Line       User       Host(s)              Idle       Location"]
        lines.append(f"{'*' if here_con else ' '}  0 con 0                idle                 00:00:00   ")
        if st is not None:
            for conn in st.servers():
                mark = "*" if (not here_con and self.line[1] == conn.vty) else " "
                idle = int(self.simulation.lab_time - conn.last_activity)
                idle_text = f"{idle // 3600:02d}:{idle // 60 % 60:02d}:{idle % 60:02d}"
                lines.append(f"{mark}{conn.vty + vty_base:>3} vty {conn.vty:<5} {conn.user:<10} "
                             f"idle                 {idle_text} {conn.remote_ip}")
        lines += ["", "  Interface    User               Mode         Idle     Peer Address", ""]
        return "\n".join(lines)

    def _remote_show_login(self) -> str:
        config = self._get_config()
        owner = T.owner_of(self.simulation, self.device_id)
        st = T.state(owner) if owner is not None else None
        device = self.simulation.topology.devices.get(self.device_id)
        kind = "Switch" if self._get_switch() is not None else "Router"
        if config.login_block is None:
            return "\n".join([
                "     No login delay has been applied.",
                "     No Quiet-Mode access list has been configured.",
                "",
                f"     {kind} NOT enabled to watch for login Attacks",
            ])
        block_for, attempts, within = config.login_block
        now = self.simulation.lab_time
        lines = [
            "     A login delay of 1 seconds is applied.",
            "     No Quiet-Mode access list has been configured.",
            "",
            f"     {kind} enabled to watch for login Attacks.",
            f"     If more than {attempts} login failures occur in {within} seconds or less,",
            f"     logins will be disabled for {block_for} seconds.",
            "",
        ]
        if st is not None and st.quiet_until > now:
            lines.append(f"     {kind} presently in Quiet-Mode.")
            lines.append(f"     Will remain in Quiet-Mode for {int(st.quiet_until - now)} seconds.")
        else:
            recent = [t for t in (st.failures if st else []) if now - t < within]
            lines.append(f"     {kind} presently in Normal-Mode.")
            lines.append("     Current Watch Window")
            left = int(within - (now - recent[0])) if recent else within
            lines.append(f"         Time remaining: {left} seconds.")
            lines.append(f"         Login failures for current window: {len(recent)}.")
        lines.append(f"     Total login failures: {st.total_failures if st else 0}.")
        return "\n".join(lines)

    def _cmd_clear_line(self, cmd: dict) -> str:
        from simulator_core.types import DeviceModel
        device = self.simulation.topology.devices.get(self.device_id)
        vty_base = 2 if device.model == DeviceModel.ROUTER else 1
        vty = cmd["vty"]
        if vty is None and cmd["absolute"] is not None:
            vty = cmd["absolute"] - vty_base
        if vty is None or vty < 0:
            return "% Not allowed to clear current line"
        if self.line[0] == "vty" and self.line[1] == vty:
            return "% Not allowed to clear current line"
        owner = T.owner_of(self.simulation, self.device_id)
        st = owner.__dict__.get("tcp") if owner is not None else None
        conn = next((c for c in st.servers() if c.vty == vty), None) if st else None
        if conn is not None:
            T.close(self.simulation, owner, conn, notify=True)
        return "[confirm]\n [OK]"

    # -- security passwords min-length --------------------------------------------

    def _password_too_short(self, password: str) -> Optional[str]:
        config = self._get_config()
        length = config.password_min_length if config is not None else 0
        if length and len(password) < length:
            return (f"% Password too short - must be at least {length} characters. "
                    "Password configuration failed")
        return None

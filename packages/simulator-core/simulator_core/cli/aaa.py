"""
AAA commands (l3/aaa.py):

    Router(config)# aaa new-model
    Router(config)# aaa authentication login default group tacacs+ local
    Router(config)# aaa authentication login VTY group RAD local
    Router(config)# aaa authentication enable default enable
    Router(config)# aaa authorization exec default group tacacs+ local
    Router(config)# aaa authorization console
    Router(config)# aaa accounting exec default start-stop group tacacs+
    Router(config)# aaa accounting commands 15 default start-stop group tacacs+
    Router(config)# aaa group server radius RAD
    Router(config-sg-radius)#  server name ISE
    Router(config)# tacacs server TAC1
    Router(config-server-tacacs)#  address ipv4 192.168.1.100
    Router(config-server-tacacs)#  key Cisco123
    Router(config)# radius server ISE
    Router(config-radius-server)#  address ipv4 192.168.1.100 auth-port 1812 acct-port 1813
    Router(config)# tacacs-server host 192.168.1.100 key Cisco123
    Router(config)# ip tacacs source-interface Loopback0
    Router(config)# login on-success log
    Router(config-line)# login authentication VTY
    Router(config-line)# authorization exec default
    Router# show aaa servers | method-lists all | sessions
    Router# show tacacs
    Router# test aaa group tacacs+ admin PASSWORD legacy
"""

from __future__ import annotations

from typing import Optional

from simulator_core.cli import arghelp as H
from simulator_core.cli.engine import CR, CLIMode, Cmd
from simulator_core.cli.fhrp import _walk
from simulator_core.device_config import AAAServer, type7_decode
from simulator_core.l3 import aaa as A

_LIST_NAME = [("WORD", "Named authentication list (max 31 characters, longer will be rejected)."),
              ("default", "The default authentication list.")]
_LOGIN_METHODS = [
    ("enable", "Use enable password for authentication."),
    ("group", "Use Server-group"),
    ("line", "Use line password for authentication."),
    ("local", "Use local username authentication."),
    ("local-case", "Use case-sensitive local username authentication."),
    ("none", "NO authentication."),
]
_AUTHOR_METHODS = [
    ("group", "Use server-group."),
    ("if-authenticated", "Succeed if user has authenticated."),
    ("local", "Use local database."),
    ("none", "No authorization (always succeeds)."),
]
_ENABLE_METHODS = [("enable", "Use enable password for authentication."),
                   ("none", "NO authentication.")]
_SUBMODES = ("tacacs", "radius", "sg-tacacs", "sg-radius")


# ---------------------------------------------------------------------------
# Grammar (? help and parsing share it)
# ---------------------------------------------------------------------------

def _name(w, choices) -> str:
    tok = w.take(choices)
    if len(tok) > 31:
        raise w.bad()
    return "default" if tok.lower() == "default" else tok


def _methods(w, choices, groups: list[str]) -> list[str]:
    """Up to four methods; ``group`` takes a server-group name."""
    methods: list[str] = []
    while len(methods) < 4:
        tok = w.take(choices + ([CR] if methods else []))
        if tok is None:
            break
        word = H.pick(tok, [k for k, _ in choices])
        if word is None:
            raise w.bad()
        if word == "group":
            gtok = w.take([("WORD", "Server-group name"),
                           ("radius", "Use list of all Radius hosts."),
                           ("tacacs+", "Use list of all Tacacs+ hosts.")])
            builtin = H.pick(gtok, ["radius", "tacacs+"])
            group = builtin if builtin is not None and gtok not in groups else gtok
            methods.append(f"group {group}")
        else:
            methods.append(word)
    if len(methods) == 4:
        w.end()
    return methods


def aaa_walk(w, negate: bool, groups: list[str]) -> dict:
    word = w.word([
        ("accounting", "Accounting configurations parameters."),
        ("authentication", "Authentication configurations parameters."),
        ("authorization", "Authorization configurations parameters."),
        ("group", "AAA group definitions"),
        ("new-model", "Enable NEW access control commands and functions.(Disables OLD commands.)"),
        ("session-id", "AAA Session ID"),
    ])
    if word == "new-model":
        w.end()
        return {"op": "new-model"}
    if word == "session-id":
        w.word([("common", "Common Session ID"), ("unique", "Unique Session ID")])
        w.end()
        return {"op": "session-id"}
    if word == "group":
        w.word([("server", "AAA Server group definitions")])
        kind = w.word([("radius", "Radius server-group definition"),
                       ("tacacs+", "Tacacs+ server-group definition.")])
        name = w.take([("WORD", "Server-group name")])
        w.end()
        return {"op": "group", "protocol": "tacacs" if kind == "tacacs+" else "radius", "name": name}
    if word == "authentication":
        which = w.word([("enable", "Set authentication list for enable."),
                        ("login", "Set authentication lists for logins.")])
        if which == "enable":
            w.word([("default", "The default enable authentication list.")])
            methods = [] if negate else _methods(w, _ENABLE_METHODS, groups)
            if negate:
                w.end()
            return {"op": "auth-enable", "methods": methods}
        name = _name(w, _LIST_NAME)
        methods = [] if negate else _methods(w, _LOGIN_METHODS, groups)
        if negate:
            w.end()
        return {"op": "auth-login", "name": name, "methods": methods}
    if word == "authorization":
        which = w.word([("console", "For enabling console authorization"),
                        ("exec", "For starting an exec (shell).")])
        if which == "console":
            w.end()
            return {"op": "author-console"}
        name = _name(w, [("WORD", "Named authorization list."), ("default", "The default authorization list.")])
        methods = [] if negate else _methods(w, _AUTHOR_METHODS, groups)
        if negate:
            w.end()
        return {"op": "author-exec", "name": name, "methods": methods}
    which = w.word([("commands", "For exec (shell) commands."),
                    ("exec", "For starting an exec (shell).")])
    level = None
    if which == "commands":
        level = w.num("<0-15>", "Enable level", 0, 15)
    name = _name(w, [("WORD", "Named Accounting list."), ("default", "The default accounting list.")])
    if negate:
        w.end()
        return {"op": "acct", "which": which, "level": level, "name": name, "methods": []}
    w.word([("start-stop", "Record start and stop without waiting")])
    methods = _methods(w, [("group", "Use Server-group")], groups)
    if not methods:
        raise w.bad()
    return {"op": "acct", "which": which, "level": level, "name": name, "methods": methods}


def _key(w) -> str:
    tok = w.take([("0", "Specifies an UNENCRYPTED key will follow"),
                  ("7", "Specifies HIDDEN key will follow"),
                  ("LINE", "The UNENCRYPTED (cleartext) server key")])
    if tok in ("0", "7") and w.i < len(w.tokens):
        text = w.take([("LINE", "The server key")])
        if tok == "7":
            plain = type7_decode(text)
            if plain is None:
                raise w.stop("% Invalid encrypted key")
            text = plain
    else:
        text = tok
    w.end()
    return text


def server_walk(w, negate: bool, protocol: str) -> dict:
    """tacacs server NAME / radius server NAME (enters the sub-mode)."""
    w.word([("server", "Server configuration")])
    name = w.take([("WORD", "Name for the " + ("tacacs" if protocol == "tacacs" else "radius") + " server configuration")])
    w.end()
    return {"name": name}


def legacy_walk(w, negate: bool, protocol: str) -> dict:
    """tacacs-server host A [port N] [key K] / radius-server host A [auth-port] [acct-port] [key K]"""
    w.word([("host", "Specify a " + ("TACACS" if protocol == "tacacs" else "RADIUS") + " server")])
    tok = w.take([("A.B.C.D", "IP address of " + ("TACACS" if protocol == "tacacs" else "RADIUS") + " server")])
    addr = H.ip(tok)
    if addr is None:
        raise w.bad()
    out = {"address": str(addr), "key": "", "port": 49 if protocol == "tacacs" else 1812,
           "acct_port": 1813}
    if negate:
        w.end()
        return out
    opts = ([("key", "per-server encryption key (overrides default)"),
             ("port", "TCP port for TACACS+ server (default is 49)")] if protocol == "tacacs" else
            [("acct-port", "UDP port for RADIUS accounting server (default is 1813)"),
             ("auth-port", "UDP port for RADIUS authentication server (default is 1812)"),
             ("key", "per-server encryption key (overrides default)")])
    while True:
        word = w.word(opts, cr=True)
        if word is None:
            break
        if word == "key":
            out["key"] = _key(w)
            break
        value = w.num("<0-65535>", "Port number", 0, 65535)
        out["acct_port" if word == "acct-port" else "port"] = value
    return out


def ip_source_walk(w, negate: bool, names: list[str]) -> dict:
    w.word([("source-interface", "Specify interface for source address in " + "packets")])
    if negate:
        w.end()
        return {"interface": ""}
    name = H.interface(w, names)
    w.end()
    return {"interface": name}


def sub_walk(w, negate: bool, kind: str) -> dict:
    """The words inside tacacs server / radius server / aaa group server."""
    if kind.startswith("sg-"):
        w.word([("name", "Name of radius server" if kind == "sg-radius" else "Name of tacacs server")])
        name = w.take([("WORD", "Name of the server")])
        w.end()
        return {"op": "member", "name": name}
    tok = w.tokens[w.i - 1].lower() if w.i else ""
    word = H.pick(tok, ["address", "key", "port", "timeout"])
    if word == "address":
        w.word([("ipv4", "IPv4 address or Hostname for radius server" if kind == "radius" else "IPv4 address")])
        if negate:
            w.end()
            return {"op": "address", "address": None}
        addr = H.ip(w.take([("Hostname or A.B.C.D", "IPv4 address or Hostname")]))
        if addr is None:
            raise w.bad()
        out = {"op": "address", "address": str(addr)}
        if kind == "radius":
            while True:
                opt = w.word([("acct-port", "UDP port for RADIUS accounting server (default is 1813)"),
                              ("auth-port", "UDP port for RADIUS authentication server (default is 1812)")],
                             cr=True)
                if opt is None:
                    break
                out[opt] = w.num("<0-65535>", "Port number", 0, 65535)
        else:
            w.end()
        return out
    if word == "key":
        if negate:
            w.end()
            return {"op": "key", "key": ""}
        return {"op": "key", "key": _key(w)}
    if word == "port":
        value = None if negate else w.num("<1-65535>", "TCP port for TACACS+ server", 1, 65535)
        w.end()
        return {"op": "port", "port": value}
    value = None if negate else w.num("<1-1000>", "Wait time (default 5 seconds)", 1, 1000)
    w.end()
    return {"op": "timeout", "timeout": value}


def line_walk(w, negate: bool, what: str) -> dict:
    if what in ("authorization", "accounting"):
        w.word([("exec", "For starting an exec (shell).")])
    choices = [("WORD", "Use an authentication list with this name."),
               ("default", "Use the default authentication list.")]
    name = w.take(choices + ([CR] if negate else []))
    if name is None:
        return {"name": "default"}
    w.end()
    return {"name": name}


def test_walk(w, groups: list[str]) -> dict:
    w.word([("group", "Server group to test")])
    gtok = w.take([("WORD", "Server-group name"), ("radius", "Use list of all Radius hosts."),
                   ("tacacs+", "Use list of all Tacacs+ hosts.")])
    builtin = H.pick(gtok, ["radius", "tacacs+"])
    group = builtin if builtin is not None and gtok not in groups else gtok
    user = w.take([("WORD", "user name")])
    password = w.take([("WORD", "password")])
    w.word([("legacy", "Use legacy test code"), ("new-code", "Use new code path")])
    w.end()
    return {"group": group, "user": user, "password": password}


def show_aaa_walk(w) -> dict:
    word = w.word([("method-lists", "Show method-list configuration"),
                   ("servers", "Show AAA server statistics"),
                   ("sessions", "Show AAA sessions as seen by AAA subsystem")])
    if word == "method-lists":
        w.word([("all", "All method lists")])
    w.end()
    return {"what": word}


# ---------------------------------------------------------------------------
# Trees
# ---------------------------------------------------------------------------

def _leaf(keyword: str, help_str: str, walker, what: str, depth: int) -> Cmd:
    return Cmd(keyword, help_str,
               handler=lambda s, t: s._aaa_run(t, walker, depth, what),
               arg_help=lambda s, t, i: _walk(lambda w: walker(s, w), t, i, False))


def global_cmds(negate: bool) -> list[Cmd]:
    d = 2 if negate else 1
    n = negate
    return [
        _leaf("aaa", "Authentication, Authorization and Accounting.",
              lambda s, w, n=n: aaa_walk(w, n, list(s._aaa_config().groups)), "aaa", d),
        _leaf("tacacs", "TACACS+ server configuration",
              lambda s, w, n=n: server_walk(w, n, "tacacs"), "tacacs", d),
        _leaf("radius", "RADIUS server configuration command",
              lambda s, w, n=n: server_walk(w, n, "radius"), "radius", d),
        _leaf("tacacs-server", "Modify TACACS query parameters",
              lambda s, w, n=n: legacy_walk(w, n, "tacacs"), "tacacs-server", d),
        _leaf("radius-server", "Modify RADIUS query parameters",
              lambda s, w, n=n: legacy_walk(w, n, "radius"), "radius-server", d),
    ]


def ip_global_cmds(negate: bool) -> list[Cmd]:
    d = 3 if negate else 2
    n = negate
    return [
        _leaf("tacacs", "TACACS configuration commands",
              lambda s, w, n=n: ip_source_walk(w, n, s._ntp_iface_names()), "ip-tacacs", d),
        _leaf("radius", "RADIUS configuration commands",
              lambda s, w, n=n: ip_source_walk(w, n, s._ntp_iface_names()), "ip-radius", d),
    ]


def line_cmds(negate: bool) -> list[Cmd]:
    d = 2 if negate else 1
    n = negate
    return [
        _leaf("authorization", "Authorization parameters.",
              lambda s, w, n=n: line_walk(w, n, "authorization"), "line-authorization", d),
        _leaf("accounting", "Accounting parameters.",
              lambda s, w, n=n: line_walk(w, n, "accounting"), "line-accounting", d),
    ]


def line_login_cmds(negate: bool) -> list[Cmd]:
    """login authentication NAME (a child of the line ``login``)."""
    d = 3 if negate else 2
    n = negate
    return [_leaf("authentication", "Authentication parameters.",
                  lambda s, w, n=n: line_walk(w, n, "login"), "line-login", d)]


def sub_tree(kind: str) -> list[Cmd]:
    def leaves(negate: bool) -> list[Cmd]:
        d = 2 if negate else 1
        n = negate
        if kind.startswith("sg-"):
            return [_leaf("server", "Specify a " + ("RADIUS" if kind == "sg-radius" else "TACACS+") + " server",
                          lambda s, w, n=n: sub_walk(w, n, kind), "sub", d)]
        out = [
            _leaf("address", "Address for " + kind.upper() + " server",
                  lambda s, w, n=n: sub_walk(w, n, kind), "sub", d),
            _leaf("key", "Per-server encryption key",
                  lambda s, w, n=n: sub_walk(w, n, kind), "sub", d),
        ]
        if kind == "tacacs":
            out.append(_leaf("port", "TCP port for TACACS+ server (default is 49)",
                             lambda s, w, n=n: sub_walk(w, n, kind), "sub", d))
        out.append(_leaf("timeout", "Time to wait for this " + kind.upper() + " server to reply",
                         lambda s, w, n=n: sub_walk(w, n, kind), "sub", d))
        return out
    return leaves(False) + [
        Cmd("no", "Negate a command or set its defaults", children=leaves(True)),
        Cmd("exit", "Exit from " + ("server-group" if kind.startswith("sg-") else kind.upper() + " server")
            + " configuration mode", handler=lambda s, t: s._cmd_end(t)),
        Cmd("end", "Exit to privileged EXEC mode", handler=lambda s, t: s._cmd_end(t)),
    ]


def exec_cmds() -> list[Cmd]:
    return [Cmd("test", "Test subsystems, memory, and interfaces", children=[
        _leaf("aaa", "AAA subsystem", lambda s, w: test_walk(w, list(s._aaa_config().groups)), "test", 2),
    ])]


def show_cmds() -> list[Cmd]:
    return [
        _leaf("aaa", "Show AAA values", lambda s, w: show_aaa_walk(w), "show-aaa", 2),
        Cmd("tacacs", "Shows tacacs+ server statistics", handler=lambda s, t: s._aaa_show_tacacs()),
    ]


_PROMPTS = {"tacacs": "(config-server-tacacs)#", "radius": "(config-radius-server)#",
            "sg-tacacs": "(config-sg-tacacs+)#", "sg-radius": "(config-sg-radius)#"}


def submode(current_router) -> Optional[str]:
    """The AAA sub-mode a ROUTER_CONFIG session is in, if any."""
    if isinstance(current_router, tuple) and current_router and current_router[0] in _SUBMODES:
        return current_router[0]
    return None


def prompt_suffix(kind: str) -> str:
    return _PROMPTS[kind]


def _method_text(method: str) -> str:
    if method.startswith("group "):
        return f"SERVER_GROUP {method.split(' ', 1)[1]}"
    return {"local": "LOCAL", "local-case": "LOCAL_CASE", "line": "LINE", "enable": "ENABLE",
            "none": "NONE", "if-authenticated": "IF_AUTHEN"}.get(method, method.upper())


# ---------------------------------------------------------------------------
# Handlers (mixed into CLISession)
# ---------------------------------------------------------------------------

class AAACommands:

    # Set when a login runs under aaa new-model (the methods it uses).
    _aaa_methods: Optional[list] = None
    # The login that AAA authenticated: an l3.aaa.Result, and its session.
    _aaa_result: Optional[object] = None
    _aaa_user: Optional[str] = None
    _aaa_session: Optional[int] = None

    def _aaa_owner(self):
        return self._get_router() or self._get_switch()

    def _aaa_config(self):
        config = self._get_config()
        if config is None:
            from simulator_core.device_config import AAAConfig
            return AAAConfig()
        return config.aaa

    def _aaa_run(self, tokens: list[str], walker, depth: int, what: str) -> str:
        negate = tokens[0].lower() == "no"
        cmd = _walk(lambda w: walker(self, w), tokens, depth, True)
        if isinstance(cmd, str):
            return cmd
        if isinstance(cmd, list):
            return "% Incomplete command."
        config = self._get_config()
        owner = self._aaa_owner()
        if config is None or owner is None:
            return "% Not supported on this device."
        aaa = config.aaa
        if what == "aaa":
            return self._aaa_global(aaa, cmd, negate)
        if what in ("tacacs", "radius"):
            name = cmd["name"]
            if negate:
                srv = aaa.servers.get(name)
                if srv is not None and srv.protocol == what and not srv.legacy:
                    del aaa.servers[name]
                return ""
            srv = aaa.servers.get(name)
            if srv is not None and (srv.protocol != what or srv.legacy):
                return f"% Server name {name} is already in use"
            if srv is None:
                aaa.servers[name] = AAAServer(name=name, protocol=what,
                                              port=49 if what == "tacacs" else 1812)
            self.mode = CLIMode.ROUTER_CONFIG
            self.current_router = (what, name)
            return ""
        if what in ("tacacs-server", "radius-server"):
            protocol = "tacacs" if what == "tacacs-server" else "radius"
            name = cmd["address"]
            key_name = f"{name}/{protocol}"
            if negate:
                aaa.servers.pop(key_name, None)
                return ""
            aaa.servers[key_name] = AAAServer(name=name, protocol=protocol, address=cmd["address"],
                                          key=cmd["key"], port=cmd["port"],
                                          acct_port=cmd["acct_port"], legacy=True)
            return ""
        if what in ("ip-tacacs", "ip-radius"):
            setattr(aaa, "tacacs_source" if what == "ip-tacacs" else "radius_source",
                    "" if negate else cmd["interface"])
            return ""
        if what == "sub":
            return self._aaa_sub(aaa, cmd, negate)
        if what.startswith("line-"):
            return self._aaa_line(config, what, cmd["name"], negate)
        if what == "test":
            self._aaa_hide_password()
            if not aaa.new_model:
                return "% AAA is not enabled (aaa new-model)"
            return A.test(self.simulation, owner, config, cmd["group"], cmd["user"], cmd["password"])
        if what == "show-aaa":
            if cmd["what"] == "servers":
                return self._aaa_show_servers(owner, config)
            if cmd["what"] == "sessions":
                return self._aaa_show_sessions(owner)
            return self._aaa_show_lists(aaa)
        return ""

    def _aaa_global(self, aaa, cmd: dict, negate: bool) -> str:
        op = cmd["op"]
        if op == "new-model":
            aaa.new_model = not negate
            return ""
        if not aaa.new_model and not negate:
            return "% AAA: aaa new-model is not configured"
        if op == "session-id":
            return ""
        if op == "group":
            name = cmd["name"]
            if negate:
                aaa.groups.pop(name, None)
                return ""
            existing = aaa.groups.get(name)
            if existing is not None and existing[0] != cmd["protocol"]:
                return f"% Server group {name} is already defined for another protocol"
            if existing is None:
                aaa.groups[name] = (cmd["protocol"], [])
            self.mode = CLIMode.ROUTER_CONFIG
            self.current_router = ("sg-" + cmd["protocol"], name)
            return ""
        if op == "auth-login":
            if negate:
                aaa.login_lists.pop(cmd["name"], None)
            else:
                aaa.login_lists[cmd["name"]] = cmd["methods"]
            return ""
        if op == "auth-enable":
            aaa.enable_list = None if negate else cmd["methods"]
            return ""
        if op == "author-console":
            aaa.console_author = not negate
            return ""
        if op == "author-exec":
            if negate:
                aaa.exec_author.pop(cmd["name"], None)
            else:
                aaa.exec_author[cmd["name"]] = cmd["methods"]
            return ""
        if cmd["which"] == "exec":
            if negate:
                aaa.exec_acct.pop(cmd["name"], None)
            else:
                aaa.exec_acct[cmd["name"]] = cmd["methods"]
            return ""
        if negate:
            aaa.command_acct.pop(cmd["name"], None)
        else:
            aaa.command_acct[cmd["name"]] = (cmd["level"], cmd["methods"])
        return ""

    def _aaa_sub(self, aaa, cmd: dict, negate: bool) -> str:
        kind = submode(self.current_router)
        if kind is None:
            return "% Not in server configuration mode."
        name = self.current_router[1]
        if kind.startswith("sg-"):
            group = aaa.groups.get(name)
            if group is None:
                return ""
            members = [m for m in group[1] if m != cmd["name"]]
            if not negate:
                members.append(cmd["name"])
            aaa.groups[name] = (group[0], members)
            return ""
        srv = aaa.servers.get(name)
        if srv is None:
            return ""
        op = cmd["op"]
        if op == "address":
            srv.address = None if negate else cmd["address"]
            if not negate and kind == "radius":
                srv.port = cmd.get("auth-port", 1812)
                srv.acct_port = cmd.get("acct-port", 1813)
        elif op == "key":
            srv.key = cmd["key"]
        elif op == "port":
            srv.port = cmd["port"] or 49
        elif op == "timeout":
            srv.timeout = cmd["timeout"] or 5
        return ""

    def _aaa_line(self, config, what: str, name: str, negate: bool) -> str:
        field_name = {"line-login": "login_authentication", "line-authorization": "authorization_exec",
                      "line-accounting": "accounting_exec"}[what]
        for line in self._get_current_lines(config):
            setattr(line, field_name, "" if negate or name == "default" else name)
        aaa = config.aaa
        if negate or name == "default":
            return ""
        lists, kind = {"line-login": (aaa.login_lists, "LOGIN"),
                       "line-authorization": (aaa.exec_author, "EXEC"),
                       "line-accounting": (aaa.exec_acct, "EXEC")}[what]
        if name not in lists:
            word = "authentication" if what == "line-login" else (
                "authorization" if what == "line-authorization" else "accounting")
            return f'AAA: Warning {word} list "{name}" is not defined for {kind}.'
        return ""

    def _aaa_hide_password(self) -> None:
        """test aaa: the password is not kept in the command history."""
        words = self.history[-1].split() if self.history else []
        if len(words) >= 6 and words[0].lower().startswith("te"):
            words[5] = "*" * 8
            self.history[-1] = " ".join(words)

    # -- the login (called from cli/session.py and cli/remote.py) ---------

    def _aaa_login_list(self) -> Optional[list]:
        """The login methods for this session's line, or None: no authentication."""
        config = self._get_config()
        con = self._line_config()
        aaa = config.aaa
        methods = A.list_for(aaa.login_lists, con.login_authentication if con is not None else "")
        if methods is not None:
            return methods
        if self.line[0] == "vty":
            return ["local"]            # aaa new-model with no default list: vty use local
        return None                     # ... and the console stays open

    def _aaa_begin(self, user: Optional[str]) -> bool:
        """
        Start an AAA login on this session (pending prompts).  False when
        no authentication applies (the session starts at once).
        """
        methods = self._aaa_login_list()
        if methods is None or methods[:1] == ["none"]:
            self._aaa_methods = None
            self._aaa_enter(A.Result(A.PASS, "none"), user or "")
            return False
        self._aaa_methods = methods
        if user is not None:
            self._login_user = user
            self.pending_input = "login_pw"
        elif methods[0] in ("line", "enable"):
            self._login_user = ""
            self.pending_input = "login_pw"
        else:
            self.pending_input = "login_user"
        return True

    def _aaa_password(self, password: str) -> str:
        config = self._get_config()
        owner = self._aaa_owner()
        user = self._login_user or ""
        result = A.authenticate(self.simulation, owner, config, self._aaa_methods or [],
                                user, password, line=self._line_config())
        if result.status == A.PASS:
            out = self._aaa_enter(result, user)
            if out is not None:
                return out
            self.pending_input = None
            self._attempts = 0
            if self.line[0] == "vty":
                self._vty_login_ok(user)
                return config.banner_exec if config.banner_exec else ""
            return ""
        self._attempts += 1
        if self.line[0] == "vty":
            self._vty_login_failed()
            if self.transport == "ssh":
                if self._attempts >= max(1, config.ssh_retries):
                    return "% Authentication failed." + self._logout()
                return ""
        if self._attempts >= 3:
            return "% Authentication failed\n" + self._logout()
        self.pending_input = "login_pw" if self._login_user == "" else "login_user"
        return "% Authentication failed\n"

    def _aaa_enter(self, result, user: str) -> Optional[str]:
        """
        Exec authorization and the session start.  Returns the refusal
        (the session ends) or None.
        """
        config = self._get_config()
        owner = self._aaa_owner()
        aaa = config.aaa
        con = self._line_config()
        privilege = con.privilege if con is not None else 1
        console = self.line[0] != "vty"
        author = None if console and not aaa.console_author else A.list_for(
            aaa.exec_author, con.authorization_exec if con is not None else "")
        if author is not None and result.method != "none":
            status, level = A.authorize_exec(self.simulation, owner, config, author, user, result)
            if status != A.PASS:
                self.pending_input = None
                return "% Authorization failed." + self._logout()
            privilege = level
        self.mode = CLIMode.PRIV_EXEC if privilege >= 15 else CLIMode.USER_EXEC
        self._aaa_result = result
        if result.method != "none" or user:
            rt = A.runtime(owner)
            self._aaa_user = user
            rt.sessions.append(A.Session(ident=rt.next_session, username=user,
                                         line=f"{self.line[0]} {self.line[1]}" if not console else "con 0",
                                         method=result.method, since=self.simulation.lab_time))
            self._aaa_session = rt.next_session
            rt.next_session += 1
            self._aaa_account_exec("start")
        return None

    def _aaa_account_exec(self, text: str) -> None:
        config = self._get_config()
        owner = self._aaa_owner()
        if config is None or owner is None or not config.aaa.new_model:
            return
        con = self._line_config()
        methods = A.list_for(config.aaa.exec_acct, con.accounting_exec if con is not None else "")
        if methods:
            A.account(self.simulation, owner, config, methods, self._aaa_user or "", text)

    def _aaa_stop(self) -> None:
        """The exec session ends: accounting stop, and the AAA session goes."""
        if self._aaa_user is None:
            return
        self._aaa_account_exec("stop")
        owner = self._aaa_owner()
        if owner is not None:
            rt = A.runtime(owner)
            ident = self._aaa_session
            rt.sessions = [s for s in rt.sessions if s.ident != ident]
        self._aaa_user = None
        self._aaa_result = None

    def _aaa_command(self, command: str) -> None:
        """Command accounting (aaa accounting commands <level>)."""
        config = self._get_config()
        if config is None or not config.aaa.new_model or not config.aaa.command_acct:
            return
        if command.split()[0].lower() in ("exit", "logout", "quit", "end"):
            return
        level = 15 if self.mode != CLIMode.USER_EXEC else 1
        entry = config.aaa.command_acct.get("default")
        if entry is None or entry[0] != level:
            return
        owner = self._aaa_owner()
        if owner is not None:
            A.account(self.simulation, owner, config, entry[1], self._aaa_user or "", command)

    def _aaa_enable(self) -> Optional[str]:
        """``enable`` under aaa authentication enable default: None to go on as usual."""
        config = self._get_config()
        for method in config.aaa.enable_list or []:
            if method == "none":
                self.mode = CLIMode.PRIV_EXEC
                return ""
            if method == "enable":
                if config.enable_secret_hash or config.enable_password_hash:
                    self.pending_input = "enable_pw"
                    self._attempts = 0
                    return ""
        return "% Error in authentication."

    # -- show --------------------------------------------------------------

    def _aaa_show_servers(self, owner, config) -> str:
        rt = A.runtime(owner)
        out: list[str] = []
        for n, srv in enumerate(config.aaa.servers.values(), start=1):
            st = rt.stats.get(srv.key_name) or A.ServerStats()
            if srv.protocol == "tacacs":
                out.append(f"TACACS+: id {n}, priority {n}, host {srv.address or 'not set'}, "
                           f"port {srv.port}, hostname {srv.name}")
            else:
                out.append(f"RADIUS: id {n}, priority {n}, host {srv.address or 'not set'}, "
                           f"auth-port {srv.port}, acct-port {srv.acct_port}, hostname {srv.name}")
            out.append(f"     State: current {st.state}")
            out.append(f"     Authen: request {st.requests}, timeouts {st.timeouts}, failover 0, "
                       f"retransmission 0")
            out.append(f"             Response: accept {st.accepts}, reject {st.rejects}, "
                       f"challenge 0, error {st.errors}")
            out.append(f"     Account: request {st.acct}")
            out.append("")
        return "\n".join(out).rstrip("\n") if out else ""

    def _aaa_show_tacacs(self) -> str:
        owner = self._aaa_owner()
        config = self._get_config()
        if owner is None or config is None:
            return ""
        rt = A.runtime(owner)
        out: list[str] = []
        for srv in config.aaa.servers.values():
            if srv.protocol != "tacacs":
                continue
            st = rt.stats.get(srv.key_name) or A.ServerStats()
            opens = st.requests + st.acct
            out += [
                "",
                "Tacacs+ Server -  public  :",
                f"               Server name: {srv.name}",
                f"            Server address: {srv.address or 'not set'}",
                f"               Server port: {srv.port}",
                f"              Socket opens: {opens:>10}",
                f"             Socket closes: {opens - st.timeouts:>10}",
                f"             Socket aborts: {0:>10}",
                f"             Socket errors: {st.errors:>10}",
                f"           Socket Timeouts: {0:>10}",
                f"   Failed Connect Attempts: {st.timeouts:>10}",
                f"        Total Packets Sent: {opens:>10}",
                f"        Total Packets Recv: {opens - st.timeouts:>10}",
            ]
        return "\n".join(out)

    def _aaa_show_sessions(self, owner) -> str:
        rt = A.runtime(owner)
        out = [f"Total sessions since last reload: {rt.next_session - 1}"]
        for s in rt.sessions:
            via = {"tacacs": "TACACS+", "radius": "RADIUS"}.get(s.method, s.method)
            out += [f"Session Id: {s.ident}", f"   Unique Id: {s.ident}", f"   User Name: {s.username or '*not available*'}",
                    f"   Line: {s.line}", f"   Authenticated by: {via}",
                    f"   Idle Time: {int(self.simulation.lab_time - s.since)}"]
        return "\n".join(out)

    def _aaa_show_lists(self, aaa) -> str:
        def rows(title: str, lists: dict) -> list[str]:
            out = [title]
            for n, (name, methods) in enumerate(lists.items()):
                out.append(f"  name={name} valid=TRUE id={n} :state=ALIVE : "
                           + " ".join(_method_text(m) for m in methods))
            return out
        enable = {"default": aaa.enable_list} if aaa.enable_list is not None else {}
        commands = {name: entry[1] for name, entry in aaa.command_acct.items()}
        out = (rows("authen queue=AAA_ML_AUTHEN_LOGIN", aaa.login_lists)
               + rows("authen queue=AAA_ML_AUTHEN_ENABLE", enable)
               + rows("author queue=AAA_ML_AUTHOR_EXEC", aaa.exec_author)
               + rows("acct queue=AAA_ML_ACCT_EXEC", aaa.exec_acct)
               + rows("acct queue=AAA_ML_ACCT_COMMAND", commands))
        out += ["", "Permanent lists"]
        for name, (protocol, members) in aaa.groups.items():
            out.append(f"  name = {name} type = {'TACACS+' if protocol == 'tacacs' else 'RADIUS'}")
            out += [f"      server name {m}" for m in members]
        return "\n".join(out)

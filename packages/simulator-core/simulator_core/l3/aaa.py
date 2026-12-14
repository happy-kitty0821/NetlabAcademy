"""
simulator_core.l3.aaa
~~~~~~~~~~~~~~~~~~~~~
AAA on routers and switches (``aaa new-model``): the method lists that
decide how a login is authenticated, what privilege level it gets
(exec authorization) and what is recorded (accounting), and the TACACS+
and RADIUS requests sent to the Server appliance (l3/aaa_server.py).

Method lists, as on IOS:

- the methods are tried in order; the next one is tried only when the
  previous one gives no answer (ERROR: no server replied, a key or client
  problem, an empty local database, no line password), never when it says
  no (FAIL: a wrong password);
- ``local`` uses the device's ``username`` database (``local-case``: the
  name's case matters), ``line`` the line password, ``enable`` the enable
  secret, ``none`` lets everyone in, ``group tacacs+ | radius | <name>``
  asks the servers of that group in order.

The requests run while the login is typed (a CLI command), through the
simulated network: no lab time passes, and a server "times out" when its
request gets no reply.  State is plain data on the device's protocol object
(``owner.__dict__["aaa"]``): statistics per server and the open sessions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.frames import AAAMessage, IPv4Packet
from simulator_core.l3 import aaa_server as S

PASS, FAIL, ERROR = "pass", "fail", "error"


@dataclass
class Result:
    status: str                     # PASS, FAIL or ERROR
    method: str = ""                # "local", "tacacs", "radius", "line", "enable", "none"
    server: str = ""                # the server's address that answered
    privilege: int = 0              # RADIUS: the priv-lvl in Access-Accept


@dataclass
class ServerStats:
    requests: int = 0
    accepts: int = 0
    rejects: int = 0
    timeouts: int = 0
    errors: int = 0
    acct: int = 0
    state: str = "UP"               # "UP" or "DEAD" (no reply to the last request)


@dataclass
class Session:
    """An AAA session (show aaa sessions)."""
    ident: int
    username: str
    line: str
    method: str
    since: float


@dataclass
class AAARuntime:
    next_ident: int = 1
    replies: dict = field(default_factory=dict)     # ident -> AAAMessage (RADIUS)
    stats: dict = field(default_factory=dict)       # server name -> ServerStats
    sessions: list = field(default_factory=list)
    next_session: int = 1

    def stat(self, name: str) -> ServerStats:
        return self.stats.setdefault(name, ServerStats())

    def clear_runtime(self) -> None:
        self.replies.clear()
        self.stats.clear()
        self.sessions.clear()


def runtime(owner) -> AAARuntime:
    rt = owner.__dict__.get("aaa")
    if rt is None:
        rt = owner.__dict__["aaa"] = AAARuntime()
    return rt


def receive(sim, owner, pkt: IPv4Packet) -> None:
    """A RADIUS reply for this device."""
    msg = pkt.aaa
    if msg is None or msg.code in ("Access-Request", "Accounting-Request"):
        return
    runtime(owner).replies[msg.ident] = msg


# ---------------------------------------------------------------------------
# Servers and groups
# ---------------------------------------------------------------------------

def group_servers(config, group: str) -> list:
    """The servers of ``group tacacs+``, ``group radius`` or a named group, in order."""
    aaa = config.aaa
    if group in ("tacacs+", "radius"):
        protocol = "tacacs" if group == "tacacs+" else "radius"
        return [s for s in aaa.servers.values() if s.protocol == protocol and s.address]
    if group not in aaa.groups:
        return []
    _protocol, members = aaa.groups[group]
    return [aaa.servers[m] for m in members if m in aaa.servers and aaa.servers[m].address]


def _source(owner, config, protocol: str) -> Optional[IPv4Address]:
    name = config.aaa.tacacs_source if protocol == "tacacs" else config.aaa.radius_source
    if not name:
        return None
    iface = owner._device.interfaces.get(name)
    if iface is None or iface.ip_config is None:
        return None
    return iface.ip_config.address


def ask(sim, owner, config, server, msg: AAAMessage):
    """Send *msg* to *server*: its reply, or None (no answer / reset)."""
    from simulator_core.l3 import tcp
    rt = runtime(owner)
    stat = rt.stat(server.key_name)
    try:
        dst = IPv4Address(server.address)
    except (TypeError, ValueError):
        return None
    ident = rt.next_ident
    rt.next_ident += 1
    msg = AAAMessage(**{**msg.__dict__, "ident": ident,
                        "key_tag": S.key_tag(server.key) if server.key else ""})
    source = _source(owner, config, server.protocol)
    if msg.kind == "acct":
        stat.acct += 1
    else:
        stat.requests += 1
    reply = None
    if server.protocol == "tacacs":
        conn = tcp.open_connection(sim, owner, dst, server.port or S.TACACS_PORT, "tacacs", source)
        if conn.state == "established":
            answer = tcp.request(sim, owner, conn, msg)
            reply = answer if isinstance(answer, AAAMessage) else None
            if conn.state == "established":
                tcp.close(sim, owner, conn)
    else:
        port = server.acct_port if msg.kind == "acct" else (server.port or S.RADIUS_AUTH_PORT)
        src_port = tcp.state(owner).allocate_port()
        msg = AAAMessage(**{**msg.__dict__, "src_port": src_port, "dst_port": port})
        if tcp.send(owner, source, dst, msg, protocol=IPv4Packet.PROTOCOL_UDP) is None:
            sim.run()
        reply = rt.replies.pop(ident, None)
    if reply is None:
        stat.timeouts += 1
        stat.state = "DEAD"
        return None
    stat.state = "UP"
    if reply.code.endswith("ERROR"):
        stat.errors += 1
    elif reply.code in ("REPLY FAIL", "Access-Reject", "RESPONSE FAIL"):
        stat.rejects += 1
    elif msg.kind != "acct":
        stat.accepts += 1
    return reply


# ---------------------------------------------------------------------------
# Authentication, authorization, accounting
# ---------------------------------------------------------------------------

def _local_user(config, username: str, case: bool):
    if case:
        return config.users.get(username)
    return next((u for n, u in config.users.items() if n.lower() == username.lower()), None)


def authenticate(sim, owner, config, methods: list, username: str, password: str,
                 line=None) -> Result:
    """Run a login method list (see the module docstring)."""
    for method in methods:
        if method in ("local", "local-case"):
            if not config.users:
                continue                            # empty database: ERROR
            user = _local_user(config, username, method == "local-case")
            if user is not None and user.check_password(password):
                return Result(PASS, "local", privilege=user.privilege)
            return Result(FAIL, "local")
        if method == "line":
            if line is None or line.password_hash is None:
                continue
            return Result(PASS if line.check_password(password) else FAIL, "line")
        if method == "enable":
            if not (config.enable_secret_hash or config.enable_password_hash):
                continue
            return Result(PASS if config.check_enable(password) else FAIL, "enable")
        if method == "none":
            return Result(PASS, "none")
        if method.startswith("group "):
            for server in group_servers(config, method.split(" ", 1)[1]):
                msg = AAAMessage(protocol=server.protocol, kind="authen",
                                 code="START" if server.protocol == "tacacs" else "Access-Request",
                                 username=username,
                                 proof=S.proof(server.key, S.password_hash(password)))
                reply = ask(sim, owner, config, server, msg)
                if reply is None or reply.code.endswith("ERROR"):
                    continue
                ok = reply.code in ("REPLY PASS", "Access-Accept")
                return Result(PASS if ok else FAIL, server.protocol, server.address,
                              privilege=reply.privilege)
    return Result(ERROR)


def authorize_exec(sim, owner, config, methods: list, username: str,
                   login: Result) -> tuple[str, int]:
    """(status, privilege level) from an exec authorization method list."""
    for method in methods:
        if method == "local":
            if not config.users:
                continue
            user = _local_user(config, username, False)
            return (PASS, user.privilege) if user is not None else (FAIL, 1)
        if method in ("none", "if-authenticated"):
            return PASS, 1
        if method.startswith("group "):
            for server in group_servers(config, method.split(" ", 1)[1]):
                if server.protocol == "radius":
                    # RADIUS authorizes in the Access-Accept it already sent.
                    if login.method == "radius":
                        return PASS, login.privilege or 1
                    continue
                msg = AAAMessage(protocol="tacacs", kind="author", code="REQUEST",
                                 username=username, text="exec")
                reply = ask(sim, owner, config, server, msg)
                if reply is None or reply.code.endswith("ERROR"):
                    continue
                if reply.code == "RESPONSE PASS_ADD":
                    return PASS, reply.privilege or 1
                return FAIL, 1
    return ERROR, 1


def account(sim, owner, config, methods: list, username: str, text: str) -> None:
    """Send an accounting record ("start", "stop" or a command) to the first server that answers."""
    for method in methods:
        if not method.startswith("group "):
            continue
        for server in group_servers(config, method.split(" ", 1)[1]):
            code = "RECORD" if server.protocol == "tacacs" else "Accounting-Request"
            msg = AAAMessage(protocol=server.protocol, kind="acct", code=code,
                             username=username, text=text)
            if ask(sim, owner, config, server, msg) is not None:
                return


def list_for(lists: dict, name: str) -> Optional[list]:
    """A named method list, else the default list, else None."""
    if name and name in lists:
        return lists[name]
    return lists.get("default")


def test(sim, owner, config, group: str, username: str, password: str) -> str:
    """``test aaa group ... legacy``: the IOS answer."""
    servers = group_servers(config, group)
    if not servers:
        return "% No usable servers in the group"
    result = authenticate(sim, owner, config, [f"group {group}"], username, password)
    if result.status == PASS:
        return ("Attempting authentication test to server-group "
                f"{group} using {'tacacs+' if servers[0].protocol == 'tacacs' else 'radius'}\n"
                "User was successfully authenticated.")
    if result.status == FAIL:
        return ("Attempting authentication test to server-group "
                f"{group} using {'tacacs+' if servers[0].protocol == 'tacacs' else 'radius'}\n"
                "User authentication request was rejected by server.")
    return ("Attempting authentication test to server-group "
            f"{group} using {'tacacs+' if servers[0].protocol == 'tacacs' else 'radius'}\n"
            "No authoritative response from any server.")

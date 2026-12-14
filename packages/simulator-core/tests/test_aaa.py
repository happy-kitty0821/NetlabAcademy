"""
AAA (l3/aaa.py, l3/aaa_server.py, cli/aaa.py): aaa new-model and its
method lists, TACACS+ and RADIUS on the Server appliance, fallback on
ERROR but not on FAIL, exec authorization, accounting, show commands and
the packets in the trace.

The lab: PC1 (192.168.1.10) and the Server SRV (192.168.1.100) on SW1
with R1 (192.168.1.1); R3 (10.0.13.3) behind R1.
"""

from __future__ import annotations

import json
import random

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.frames import AAAMessage, TCPSegment
from simulator_core.serialisation import trace_from_json, trace_to_json
from simulator_core.simulation import Simulation
from simulator_core.startup import apply_lab_state, lab_state
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel

from tests.test_ospf import cli, conf, logs, show
from tests.test_ssh_telnet import SSH_READY, pc, run

KEY = "Tac4Key"
USERS = [{"username": "netadmin", "password": "Adm1nPass", "privilege": 15},
         {"username": "helpdesk", "password": "Help1Pass", "privilege": 1}]


def aaa_lab(tacacs=True, radius=True, clients=None, users=USERS) -> Simulation:
    rng = random.Random(7)
    topo = Topology()
    for name in ("r1", "r3"):
        d = Device(id=name, model=DeviceModel.ROUTER, hostname=name.upper())
        d.supports_svi = d.supports_l3_routing = True
        for n in range(4):
            d.add_interface(Interface(name=f"Gi0/{n}", mac=MACAddress.generate(rng)))
        topo.add_device(d)
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    sw.supports_svi = True              # a 2960 has a management SVI
    for n in range(1, 9):
        sw.add_interface(Interface(name=f"Fa0/{n}", mac=MACAddress.generate(rng)))
    topo.add_device(sw)
    for name, ip, is_srv in (("pc1", "192.168.1.10/24", False), ("srv", "192.168.1.100/24", True)):
        d = Device(id=name, model=DeviceModel.HOST, hostname=name.upper(), is_server=is_srv)
        eth = Interface(name="eth0", mac=MACAddress.generate(rng))
        eth.set_ip(ip)
        eth.set_gateway("192.168.1.1")
        d.add_interface(eth)
        topo.add_device(d)
    for i, (a, b) in enumerate([("pc1:eth0", "sw1:Fa0/1"), ("srv:eth0", "sw1:Fa0/2"),
                                ("sw1:Fa0/7", "r1:Gi0/0"), ("r1:Gi0/1", "r3:Gi0/1")]):
        topo.add_link(Link(id=f"l{i}", endpoint_a=tuple(a.split(":")), endpoint_b=tuple(b.split(":"))))
    sim = Simulation(topo, seed=7)
    conf(sim, "r1", "interface gi0/1", "ip address 10.0.13.1 255.255.255.0", "no shutdown",
         "interface gi0/0", "ip address 192.168.1.1 255.255.255.0", "no shutdown")
    conf(sim, "r3", "interface gi0/1", "ip address 10.0.13.3 255.255.255.0", "no shutdown",
         "ip route 192.168.1.0 255.255.255.0 10.0.13.1")
    if clients is None:
        clients = [{"address": "192.168.1.1", "key": KEY}, {"address": "10.0.13.3", "key": KEY}]
    server(sim).configure({"aaa": {"tacacs": tacacs, "radius": radius, "clients": clients,
                                   "users": users}})
    return sim


def server(sim):
    return sim.get_host("srv").services


def aaa_log(sim):
    return [(r.protocol, r.client, r.username, r.kind, r.result, r.detail)
            for r in server(sim).aaa.log]


# The console keeps a "none" list (as real deployments do), so the helpers'
# console sessions need no login.
CON = ("aaa authentication login CON none", "line con 0", "login authentication CON", "exit")
TACACS = ("aaa new-model", CON[0], "tacacs server TAC1", "address ipv4 192.168.1.100", f"key {KEY}", "exit",
          "username local1 privilege 15 secret L0calPass", *CON[1:])
RADIUS = ("aaa new-model", CON[0], "radius server ISE", "address ipv4 192.168.1.100 auth-port 1812 acct-port 1813",
          f"key {KEY}", "exit", "username local1 privilege 15 secret L0calPass", *CON[1:])


def telnet_ready(sim, dev="r1", *extra):
    conf(sim, dev, "line vty 0 4", "transport input telnet ssh", "exit", *extra)
    return sim


def telnet(sim, user, password, dev_ip="192.168.1.1", session=None):
    """Telnet from PC1 and log in: (session, outputs, prompt)."""
    s = session or pc(sim)
    outs = [s.execute(f"telnet {dev_ip}")]
    if user is not None:
        outs.append(s.execute(user))
    outs.append(s.execute(password))
    return s, outs, s.active().prompt()


def console(sim, dev="r1") -> CLISession:
    return CLISession(device_id=dev, simulation=sim)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def test_aaa_commands_need_new_model_and_show_in_the_running_config():
    sim = aaa_lab()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    assert "new-model" in s.execute("aaa authentication login default local")
    run(s, *TACACS, "aaa authentication login default group tacacs+ local",
        "aaa authorization exec default group tacacs+ local",
        "aaa accounting exec default start-stop group tacacs+",
        "aaa accounting commands 15 default start-stop group tacacs+",
        "line vty 0 4", "login authentication default", "end")
    text = show(sim, "r1", "show running-config")
    for line in ("aaa new-model", "aaa authentication login default group tacacs+ local",
                 "aaa authorization exec default group tacacs+ local",
                 "aaa accounting exec default start-stop group tacacs+",
                 "aaa accounting commands 15 default start-stop group tacacs+",
                 "tacacs server TAC1", " address ipv4 192.168.1.100", f" key {KEY}"):
        assert line in text.splitlines(), line
    lines = text.splitlines()
    assert lines.index("aaa new-model") < lines.index("tacacs server TAC1") < lines.index("line con 0")


def test_server_key_is_type_7_with_password_encryption_and_reloads():
    sim = aaa_lab()
    conf(sim, "r1", *TACACS, "service password-encryption")
    text = show(sim, "r1", "show running-config")
    key_line = next(l for l in text.splitlines() if l.startswith(" key "))
    assert key_line.startswith(" key 7 ") and KEY not in key_line
    conf(sim, "r1", "tacacs server TAC1", key_line.strip(), "exit")
    assert sim.topology.devices["r1"].config.aaa.servers["TAC1"].key == KEY


def test_sub_mode_prompts_and_help():
    sim = aaa_lab()
    s = cli(sim, "r1")
    run(s, "configure terminal", "aaa new-model", "tacacs server TAC1")
    assert s.prompt() == "R1(config-server-tacacs)#"
    help_text = s.execute("?")
    assert "address" in help_text and "key" in help_text and "port" in help_text
    run(s, "exit", "radius server ISE")
    assert s.prompt() == "R1(config-radius-server)#"
    run(s, "exit", "aaa group server radius RAD")
    assert s.prompt() == "R1(config-sg-radius)#"
    run(s, "server name ISE", "exit")
    assert s.prompt() == "R1(config)#"
    assert "group" in s.execute("aaa authentication login default ?")
    assert "local-case" in s.execute("aaa authentication login default ?")
    assert sim.topology.devices["r1"].config.aaa.groups["RAD"] == ("radius", ["ISE"])


def test_legacy_server_commands():
    sim = aaa_lab()
    conf(sim, "r1", "aaa new-model", f"tacacs-server host 192.168.1.100 key {KEY}",
         f"radius-server host 192.168.1.100 auth-port 1645 acct-port 1646 key {KEY}")
    text = show(sim, "r1", "show running-config")
    assert f"tacacs-server host 192.168.1.100 key {KEY}" in text
    assert f"radius-server host 192.168.1.100 auth-port 1645 acct-port 1646 key {KEY}" in text
    conf(sim, "r1", "no tacacs-server host 192.168.1.100")
    assert "tacacs-server host" not in show(sim, "r1", "show running-config")


def test_undefined_list_on_a_line_warns():
    sim = aaa_lab()
    s = cli(sim, "r1")
    run(s, "configure terminal", "aaa new-model", "line vty 0 4")
    assert s.execute("login authentication VTY") == \
        'AAA: Warning authentication list "VTY" is not defined for LOGIN.'
    assert " login authentication VTY" in show(sim, "r1", "show running-config")


def test_running_config_replays_through_the_startup_config():
    sim = aaa_lab()
    conf(sim, "r1", *TACACS, "aaa group server tacacs+ TACS", "server name TAC1", "exit",
         "aaa authentication login VTY group TACS local", "aaa authorization exec default local",
         "ip tacacs source-interface gi0/0", "login on-success log",
         "line vty 0 4", "login authentication VTY")
    before = show(sim, "r1", "show running-config")
    show(sim, "r1", "write memory")
    state = lab_state(sim, "r1")
    sim2 = aaa_lab()
    apply_lab_state(sim2, "r1", state)
    assert show(sim2, "r1", "show running-config") == before


# ---------------------------------------------------------------------------
# Logins
# ---------------------------------------------------------------------------

def test_telnet_login_by_tacacs_lands_at_privilege_1_without_exec_authorization():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+ local")
    s, outs, prompt = telnet(sim, "netadmin", "Adm1nPass")
    assert "User Access Verification" in outs[0]
    assert prompt == "R1>"
    assert aaa_log(sim)[-1] == ("tacacs", "192.168.1.1", "netadmin", "authen", "pass", "")


def test_exec_authorization_gives_the_servers_privilege_level():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+ local",
                       "aaa authorization exec default group tacacs+ local")
    _s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass")
    assert prompt == "R1#"
    assert aaa_log(sim)[-1][3:5] == ("author", "pass")
    _s, _outs, prompt = telnet(sim, "helpdesk", "Help1Pass")
    assert prompt == "R1>"


def test_wrong_password_on_the_server_does_not_fall_back_to_local():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+ local")
    s, outs, _prompt = telnet(sim, "local1", "L0calPass")
    assert outs[-1].startswith("% Authentication failed")
    assert s.active() is not s and s.active().pending_input == "login_user"
    assert aaa_log(sim)[-1][4:] == ("fail", "unknown user")


def test_server_down_falls_back_to_local():
    sim = telnet_ready(aaa_lab(tacacs=False), "r1", *TACACS,
                       "aaa authentication login default group tacacs+ local",
                       "aaa authorization exec default group tacacs+ local")
    _s, _outs, prompt = telnet(sim, "local1", "L0calPass")
    assert prompt == "R1#"          # authorization falls back to local too
    st = sim._routers["r1"].__dict__["aaa"].stats["TAC1"]
    assert st.timeouts >= 1 and st.state == "DEAD"


def test_wrong_key_is_an_error_and_falls_back():
    sim = telnet_ready(aaa_lab(clients=[{"address": "192.168.1.1", "key": "Other"}]), "r1", *TACACS,
                       "aaa authentication login default group tacacs+ local")
    _s, _outs, prompt = telnet(sim, "local1", "L0calPass")
    assert prompt == "R1>"
    assert aaa_log(sim)[-1][4:] == ("error", "shared key mismatch")


def test_unknown_client_is_reset_and_falls_back():
    sim = telnet_ready(aaa_lab(clients=[]), "r1", *TACACS,
                       "aaa authentication login default group tacacs+ local")
    _s, _outs, prompt = telnet(sim, "local1", "L0calPass")
    assert prompt == "R1>"
    assert aaa_log(sim)[-1][4:] == ("dropped", "unknown client")


def test_radius_login_with_privilege_from_access_accept():
    sim = telnet_ready(aaa_lab(), "r1", *RADIUS, "aaa authentication login default group radius local",
                       "aaa authorization exec default group radius local")
    _s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass")
    assert prompt == "R1#"
    assert aaa_log(sim)[-1] == ("radius", "192.168.1.1", "netadmin", "authen", "pass", "")


def test_radius_wrong_key_is_dropped_and_times_out():
    sim = telnet_ready(aaa_lab(clients=[{"address": "192.168.1.1", "key": "Other"}]), "r1", *RADIUS,
                       "aaa authentication login default group radius local")
    _s, _outs, prompt = telnet(sim, "local1", "L0calPass")
    assert prompt == "R1>"
    st = sim._routers["r1"].__dict__["aaa"].stats["ISE"]
    assert st.timeouts == 1


def test_ssh_login_by_tacacs():
    sim = aaa_lab()
    conf(sim, "r1", *SSH_READY[:2], *TACACS, "aaa authentication login default group tacacs+ local",
         "aaa authorization exec default group tacacs+", ok=False)
    s = pc(sim)
    s.execute("ssh -l netadmin 192.168.1.1")
    assert s.execute("Adm1nPass") == ""
    assert s.active().prompt() == "R1#"


def test_ssh_wrong_password_counts_retries():
    sim = aaa_lab()
    conf(sim, "r1", *SSH_READY[:2], *TACACS, "aaa authentication login default group tacacs+", ok=False)
    s = pc(sim)
    s.execute("ssh -l netadmin 192.168.1.1")
    outs = [s.execute("bad") for _ in range(3)]
    assert "% Authentication failed." in outs[-1]
    assert s.active() is s


def test_named_list_on_the_line():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login VTY group tacacs+",
                       "line vty 0 4", "login authentication VTY")
    _s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass")
    assert prompt == "R1>"


def test_new_model_without_lists_uses_local_on_vty_and_leaves_console_open():
    sim = telnet_ready(aaa_lab(), "r1", "aaa new-model", "username local1 privilege 15 secret L0calPass",
                       "line con 0", "password ConPass", "login")
    _s, outs, prompt = telnet(sim, "local1", "L0calPass")
    assert prompt == "R1>"
    con = console(sim)
    assert con.execute("") == "" and con.prompt() == "R1>"


def test_console_uses_the_default_list_and_authorization_needs_aaa_authorization_console():
    sim = aaa_lab()
    conf(sim, "r1", *TACACS, "aaa authentication login default group tacacs+ local",
         "aaa authorization exec default group tacacs+ local", "line con 0", "no login authentication")
    con = console(sim)
    assert "User Access Verification" in con.execute("")
    assert con.prompt() == "Username: "
    con.execute("netadmin")
    con.execute("Adm1nPass")
    assert con.prompt() == "R1>"
    run(con, "enable", "configure terminal", "aaa authorization console", "end", "exit")
    con = console(sim)
    run(con, "", "netadmin", "Adm1nPass")
    assert con.prompt() == "R1#"


def test_line_method_prompts_password_only():
    sim = telnet_ready(aaa_lab(), "r1", "aaa new-model", "aaa authentication login default line",
                       "line vty 0 4", "password VtyPass")
    _s, outs, prompt = telnet(sim, None, "VtyPass")
    assert prompt == "R1>"


def test_none_method_lets_everyone_in():
    sim = telnet_ready(aaa_lab(), "r1", "aaa new-model", "aaa authentication login default none")
    s = pc(sim)
    s.execute("telnet 192.168.1.1")
    assert s.active().prompt() == "R1>"


def test_three_failures_close_the_telnet_session():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+")
    s = pc(sim)
    s.execute("telnet 192.168.1.1")
    for _ in range(2):
        s.execute("netadmin")
        assert s.execute("wrong") == "% Authentication failed\n"
    s.execute("netadmin")
    out = s.execute("wrong")
    assert "closed by foreign host" in out
    assert s.active() is s


def test_second_server_in_a_group_answers_when_the_first_is_dead():
    sim = telnet_ready(aaa_lab(), "r1", "aaa new-model", "tacacs server DEAD",
                       "address ipv4 192.168.1.200", f"key {KEY}", "exit",
                       "tacacs server TAC1", "address ipv4 192.168.1.100", f"key {KEY}", "exit",
                       "aaa group server tacacs+ TACS", "server name DEAD", "server name TAC1", "exit",
                       "aaa authentication login default group TACS")
    _s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass")
    assert prompt == "R1>"
    stats = sim._routers["r1"].__dict__["aaa"].stats
    assert stats["DEAD"].state == "DEAD" and stats["TAC1"].accepts == 1


def test_an_acl_blocking_tacacs_makes_r3_fall_back():
    sim = aaa_lab()
    conf(sim, "r3", *TACACS, "aaa authentication login default group tacacs+ local",
         "line vty 0 4", "transport input telnet")
    conf(sim, "r1", "access-list 101 deny tcp any any eq 49", "access-list 101 permit ip any any",
         "interface gi0/1", "ip access-group 101 in")
    _s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass", dev_ip="10.0.13.3")
    assert _outs[-1].startswith("% Authentication failed")    # local has no netadmin
    _s, _outs, prompt = telnet(sim, "local1", "L0calPass", dev_ip="10.0.13.3")
    assert prompt == "R3>"


def test_source_interface_changes_the_client_address():
    sim = aaa_lab(clients=[{"address": "10.0.13.3", "key": KEY}])
    conf(sim, "r3", "interface loopback0", "ip address 3.3.3.3 255.255.255.255",
         *TACACS, "aaa authentication login default group tacacs+", "line vty 0 4",
         "transport input telnet")
    conf(sim, "r1", "ip route 3.3.3.3 255.255.255.255 10.0.13.3")
    _s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass", dev_ip="10.0.13.3")
    assert prompt == "R3>"
    conf(sim, "r3", "ip tacacs source-interface loopback0")
    _s, outs, prompt = telnet(sim, "netadmin", "Adm1nPass", dev_ip="10.0.13.3")
    assert outs[-1].startswith("% Authentication failed")
    assert aaa_log(sim)[-1][1] == "3.3.3.3"


# ---------------------------------------------------------------------------
# Enable, accounting, logging, show, test
# ---------------------------------------------------------------------------

def test_aaa_authentication_enable():
    sim = aaa_lab()
    conf(sim, "r1", "aaa new-model", "aaa authentication enable default none")
    s = console(sim)
    run(s, "", "enable")
    assert s.prompt() == "R1#"
    run(s, "configure terminal", "aaa authentication enable default enable", "end", "disable")
    assert s.execute("enable") == "% Error in authentication."
    assert s.prompt() == "R1>"


def test_exec_and_command_accounting_reach_the_server():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+",
                       "aaa authorization exec default group tacacs+",
                       "aaa accounting exec default start-stop group tacacs+",
                       "aaa accounting commands 15 default start-stop group tacacs+")
    s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass")
    s.execute("show clock")
    s.execute("exit")
    records = [(r.username, r.detail) for r in server(sim).aaa.log if r.kind == "acct"]
    assert records == [("netadmin", "start"), ("netadmin", "show clock"), ("netadmin", "stop")]


def test_login_logging():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+",
                       "login on-success log", "login on-failure log")
    telnet(sim, "netadmin", "Adm1nPass")
    telnet(sim, "netadmin", "wrong")
    assert any("Login Success [user: netadmin] [Source: 192.168.1.10]" in m
               for m in logs(sim, "LOGIN_SUCCESS"))
    assert any("Login failed [user: netadmin]" in m for m in logs(sim, "LOGIN_FAILED"))
    assert "login on-success log" in show(sim, "r1", "show running-config")


def test_show_aaa_servers_sessions_and_method_lists():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+ local")
    telnet(sim, "netadmin", "Adm1nPass")
    out = show(sim, "r1", "show aaa servers")
    assert "TACACS+: id 1, priority 1, host 192.168.1.100, port 49, hostname TAC1" in out
    assert "State: current UP" in out and "accept 1" in out
    out = show(sim, "r1", "show aaa sessions")
    assert "User Name: netadmin" in out and "Authenticated by: TACACS+" in out
    out = show(sim, "r1", "show aaa method-lists all")
    assert "name=default valid=TRUE id=1 :state=ALIVE : SERVER_GROUP tacacs+ LOCAL" in out
    assert "name=CON valid=TRUE id=0 :state=ALIVE : NONE" in out
    assert "Server name: TAC1" in show(sim, "r1", "show tacacs")


def test_test_aaa_and_password_kept_out_of_history():
    sim = aaa_lab()
    conf(sim, "r1", *TACACS)
    s = cli(sim, "r1")
    assert s.execute("test aaa group tacacs+ netadmin Adm1nPass legacy").endswith(
        "User was successfully authenticated.")
    assert s.execute("test aaa group tacacs+ netadmin wrong legacy").endswith(
        "User authentication request was rejected by server.")
    assert all("Adm1nPass" not in h for h in s.history)


# ---------------------------------------------------------------------------
# Packets, trace, server state
# ---------------------------------------------------------------------------

def test_packets_never_carry_the_password_and_round_trip_in_json():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "radius server ISE",
                       "address ipv4 192.168.1.100 auth-port 1812 acct-port 1813", f"key {KEY}", "exit",
                       "aaa authentication login default group tacacs+ group radius")
    n = sim.trace_total
    telnet(sim, "netadmin", "Adm1nPass")
    events, _ = sim.trace_since(n)
    data = trace_to_json(events)
    text = json.dumps(data)
    assert "Adm1nPass" not in text and KEY not in text
    assert "TACACS+ Authentication START (netadmin)" in text
    assert trace_to_json(trace_from_json(data)) == data


def test_server_get_never_returns_passwords_and_saves_hashes():
    sim = aaa_lab()
    data = server(sim).to_dict(0.0)
    blob = json.dumps(data["aaa"])
    assert "Adm1nPass" not in blob and data["aaa"]["users"][0]["password_set"] is True
    state = lab_state(sim, "srv")
    assert "Adm1nPass" not in json.dumps(state)
    sim2 = aaa_lab(users=[])
    apply_lab_state(sim2, "srv", state)
    sim2 = telnet_ready(sim2, "r1", *TACACS, "aaa authentication login default group tacacs+")
    _s, _outs, prompt = telnet(sim2, "netadmin", "Adm1nPass")
    assert prompt == "R1>"


def test_server_configure_validates_and_keeps_passwords_when_omitted():
    sim = aaa_lab()
    srv = server(sim)
    try:
        srv.configure({"aaa": {"clients": [{"address": "nope", "key": "k"}]}})
        raise AssertionError("accepted a bad client")
    except ValueError as exc:
        assert "client" in str(exc)
    assert srv.aaa.clients            # nothing changed
    srv.configure({"aaa": {"tacacs": True, "clients": [{"address": "192.168.1.1", "key": KEY}],
                           "users": [{"username": "netadmin", "privilege": 15}]}})
    sim = telnet_ready(sim, "r1", *TACACS, "aaa authentication login default group tacacs+")
    _s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass")
    assert prompt == "R1>"


def test_tacacs_off_resets_the_connection():
    sim = telnet_ready(aaa_lab(tacacs=False), "r1", *TACACS, "aaa authentication login default group tacacs+")
    s, outs, _prompt = telnet(sim, "netadmin", "Adm1nPass")
    assert outs[-1].startswith("% Authentication failed")
    assert sim._routers["r1"].__dict__["aaa"].stats["TAC1"].timeouts == 1


def test_non_aaa_login_is_unchanged():
    sim = telnet_ready(aaa_lab(), "r1", "username local1 privilege 15 secret L0calPass",
                       "line vty 0 4", "login local")
    _s, _outs, prompt = telnet(sim, "local1", "L0calPass")
    assert prompt == "R1#"


# ---------------------------------------------------------------------------
# More paths: NAT, a switch as the NAS, RADIUS accounting, authorization
# ---------------------------------------------------------------------------

NAT = ("access-list 1 permit 10.0.13.0 0.0.0.255",
       "ip nat inside source list 1 interface gi0/0 overload",
       "interface gi0/1", "ip nat inside", "interface gi0/0", "ip nat outside", "exit")


def test_through_nat_the_server_sees_the_translated_address():
    sim = aaa_lab(clients=[{"address": "192.168.1.1", "key": KEY}])
    conf(sim, "r1", *NAT)
    conf(sim, "r3", *TACACS, "aaa authentication login default group tacacs+", "line vty 0 4",
         "transport input telnet")
    # From R1 itself: NAT would translate R3's replies to PC1 (realistic).
    _s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass", dev_ip="10.0.13.3", session=cli(sim, "r1"))
    assert prompt == "R3>"
    assert aaa_log(sim)[-1][:2] == ("tacacs", "192.168.1.1")


def test_radius_through_nat():
    sim = aaa_lab(clients=[{"address": "192.168.1.1", "key": KEY}])
    conf(sim, "r1", *NAT)
    conf(sim, "r3", *RADIUS, "aaa authentication login default group radius", "line vty 0 4",
         "transport input telnet")
    # From R1 itself: NAT would translate R3's replies to PC1 (realistic).
    _s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass", dev_ip="10.0.13.3", session=cli(sim, "r1"))
    assert prompt == "R3>"
    assert aaa_log(sim)[-1][:2] == ("radius", "192.168.1.1")


def test_a_switch_as_the_nas_with_radius():
    sim = aaa_lab(clients=[{"address": "192.168.1.2", "key": KEY}])
    conf(sim, "sw1", "interface vlan 1", "ip address 192.168.1.2 255.255.255.0", "no shutdown", "exit",
         "ip default-gateway 192.168.1.1", *RADIUS, "aaa authentication login default group radius local",
         "aaa authorization exec default group radius local", "line vty 0 4", "transport input telnet")
    _s, _outs, prompt = telnet(sim, "netadmin", "Adm1nPass", dev_ip="192.168.1.2")
    assert prompt == "SW1#"
    assert aaa_log(sim)[-1][:2] == ("radius", "192.168.1.2")


def test_radius_accounting_uses_port_1813():
    sim = telnet_ready(aaa_lab(), "r1", *RADIUS, "aaa authentication login default group radius",
                       "aaa accounting exec default start-stop group radius")
    n = sim.trace_total
    s, _outs, _prompt = telnet(sim, "netadmin", "Adm1nPass")
    s.execute("exit")
    events, _ = sim.trace_since(n)
    ports = {e.frame.payload.payload.dst_port for e in events
             if type(e).__name__ == "FrameTransmit"
             and isinstance(getattr(e.frame.payload, "payload", None), AAAMessage)
             and e.frame.payload.payload.code.endswith("Request")}
    assert ports == {1812, 1813}
    assert [r.detail for r in server(sim).aaa.log if r.kind == "acct"] == ["start", "stop"]


def test_failed_exec_authorization_ends_the_session():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+ local",
                       "aaa authorization exec default local")
    s, outs, _prompt = telnet(sim, "netadmin", "Adm1nPass")     # not in the local database
    assert "% Authorization failed." in outs[-1]
    assert s.active() is s


def test_no_aaa_new_model_restores_line_login():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+",
                       "line vty 0 4", "login local", "exit", "no aaa new-model")
    _s, _outs, prompt = telnet(sim, "local1", "L0calPass")
    assert prompt == "R1#"          # login local: the user's privilege 15


def test_local_case_matches_the_name_exactly():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default local-case")
    _s, outs, _prompt = telnet(sim, "LOCAL1", "L0calPass")
    assert outs[-1].startswith("% Authentication failed")
    sim2 = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default local")
    _s, _outs, prompt = telnet(sim2, "LOCAL1", "L0calPass")
    assert prompt == "R1>"


def test_line_help_lists_the_aaa_commands():
    sim = aaa_lab()
    s = cli(sim, "r1")
    run(s, "configure terminal", "aaa new-model", "line vty 0 4")
    help_text = s.execute("login ?")
    assert "authentication" in help_text and "local" in help_text
    assert "exec" in s.execute("authorization ?")
    assert "on-success" in s.execute("do show running-config | include zzz") + s.execute("exit") + \
        s.execute("login ?")


def test_the_same_run_twice_gives_the_same_trace():
    def once():
        sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+")
        n = sim.trace_total
        telnet(sim, "netadmin", "Adm1nPass")
        events, _ = sim.trace_since(n)
        data = trace_to_json(events)
        for item in data:
            item.get("frame", {}).pop("frame_id", None)
        return json.dumps(data)
    assert once() == once()


def test_clear_log_and_server_side_disable():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+")
    telnet(sim, "netadmin", "Adm1nPass")
    assert server(sim).aaa.log
    server(sim).aaa.clear_log()
    assert server(sim).aaa.log == []

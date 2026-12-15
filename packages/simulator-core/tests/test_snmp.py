"""
tests.test_snmp
---------------
SNMP (l3/snmp.py, l3/snmp_manager.py, cli/snmp.py): the agent on routers and
switches (v1, v2c communities, SNMPv3 USM levels and VACM views, the system
group and ifTable, Set of sysName / sysContact / sysLocation), notifications
(traps and informs to the Server appliance) and the Server's manager.

v3 passwords and keys must never be observable: not in the trace JSON, the
running-config, show output, command history or the Server's settings.
"""

from __future__ import annotations

import json
from ipaddress import IPv4Address

from simulator_core.frames import SNMPMessage
from simulator_core.l3 import snmp as S
from simulator_core.l3 import snmp_manager as M
from simulator_core.serialisation import trace_from_json, trace_to_json
from simulator_core.startup import apply_lab_state, lab_state

from tests.test_aaa import aaa_lab, server
from tests.test_ospf import cli, conf

R1 = IPv4Address("192.168.1.1")
AUTH_PW, PRIV_PW = "AuthPass77", "PrivPass77"
SYS_NAME, SYS_LOCATION = "1.3.6.1.2.1.1.5.0", "1.3.6.1.2.1.1.6.0"

AGENT = ("snmp-server community LabRead RO", "snmp-server community LabWrite RW",
         "snmp-server location Rack 4", "snmp-server contact noc@lab.local")
V3 = ("snmp-server view SYS system included",
      "snmp-server group NMS v3 priv read SYS write SYS",
      "snmp-server group AUTHG v3 auth",
      f"snmp-server user nms NMS v3 auth sha {AUTH_PW} priv aes 128 {PRIV_PW}",
      f"snmp-server user mon AUTHG v3 auth md5 {AUTH_PW}",
      "snmp-server user anon AUTHG v3")


def lab(*extra):
    sim = aaa_lab()
    conf(sim, "r1", *AGENT, *extra)
    return sim


def srv(sim):
    return sim.get_host("srv")


def v2(community="LabRead"):
    return M.Credentials(version="2c", community=community)


def v3(user="nms", level="priv", auth="sha", auth_pw=AUTH_PW, priv="aes128", priv_pw=PRIV_PW):
    return M.Credentials(version="3", user=user, level=level, auth=auth if level != "noauth" else "",
                         auth_password=auth_pw if level != "noauth" else "",
                         priv=priv if level == "priv" else "", priv_password=priv_pw if level == "priv" else "")


def get(sim, cred, *names, target=R1):
    oids = [S.resolve(n) or n for n in (names or (SYS_NAME,))]
    return M.get(sim, srv(sim), target, cred, oids)


def walk(sim, cred, subtree, target=R1):
    return M.walk(sim, srv(sim), target, cred, S.resolve(subtree))


def values(answer):
    return [v for _o, _t, v in answer.varbinds]


def trace_text(sim):
    events = trace_to_json(sim.trace_since(0)[0])
    for e in events:                        # frame ids are random UUIDs
        e.get("frame", {}).pop("frame_id", None)
    return json.dumps(events)


# ---------------------------------------------------------------------------
# v1 / v2c
# ---------------------------------------------------------------------------

def test_v2c_get_of_the_system_group():
    sim = lab()
    a = get(sim, v2(), "sysName.0", "sysLocation.0", "sysContact.0", "sysUpTime.0", "sysObjectID.0")
    assert a.ok, a.error
    assert values(a)[:3] == ["R1", "Rack 4", "noc@lab.local"]
    assert int(values(a)[3]) >= 0
    assert values(a)[4].startswith("1.3.6.1.4.1.9.1.")


def test_names_and_numeric_oids_resolve():
    assert S.resolve("sysName.0") == SYS_NAME
    assert S.resolve("1.3.6.1.2.1.1.5.0") == SYS_NAME
    assert S.resolve("ifTable") == "1.3.6.1.2.1.2.2"
    assert S.resolve("nonsense") is None
    assert S.name_of("1.3.6.1.2.1.2.2.1.2.3") == "ifDescr.3"


def test_walk_of_the_interface_table():
    sim = lab("interface gi0/2", "shutdown")
    a = walk(sim, v2(), "ifDescr")
    assert a.ok
    assert values(a) == ["GigabitEthernet0/0", "GigabitEthernet0/1", "GigabitEthernet0/2", "GigabitEthernet0/3"]
    oper = walk(sim, v2(), "ifOperStatus")
    assert values(oper)[:2] == ["1", "1"] and values(oper)[2] == "2"     # up, up, down
    admin = walk(sim, v2(), "ifAdminStatus")
    assert values(admin)[2] == "2"                                      # shutdown
    assert values(get(sim, v2(), "ifNumber.0")) == ["4"]


def test_walk_of_the_system_group_stays_in_the_subtree():
    sim = lab()
    a = walk(sim, v2(), "system")
    assert [S.name_of(o) for o, _t, _v in a.varbinds] == [
        "sysDescr.0", "sysObjectID.0", "sysUpTime.0", "sysContact.0", "sysName.0", "sysLocation.0"]


def test_interface_counters_count_traffic():
    sim = lab()
    before = int(values(get(sim, v2(), "ifInUcastPkts.1"))[0])
    for _ in range(3):
        get(sim, v2())
    after = int(values(get(sim, v2(), "ifInUcastPkts.1"))[0])
    assert after > before


def test_v2c_unknown_objects():
    sim = lab()
    a = get(sim, v2(), "1.3.6.1.2.1.1.9.0", "1.3.6.1.2.1.2.2.1.2.99", "1.3.6.1.4.1.99.1.0")
    assert a.ok
    assert [t for _o, t, _v in a.varbinds] == ["noSuchObject", "noSuchInstance", "noSuchObject"]
    end = M.request(sim, srv(sim), R1, v2(), "getnext", (("1.3.6.1.4.1.99", "NULL", ""),))
    assert end.varbinds[0][1] == "endOfMibView"


def test_v1_errors_are_no_such_name():
    sim = lab()
    cred = M.Credentials(version="1", community="LabRead")
    a = get(sim, cred, "1.3.6.1.2.1.1.9.0")
    assert not a.ok and a.error_status == "noSuchName" and a.error_index == 1
    assert values(get(sim, cred)) == ["R1"]
    a = walk(sim, cred, "system")
    assert a.ok and len(a.varbinds) == 6


def test_wrong_community_gets_no_answer():
    sim = lab()
    a = get(sim, v2("public"))
    assert not a.ok and "timeout" in a.error
    assert "2 Unknown community name" in cli(sim, "r1").execute("show snmp")    # and the retry


def test_no_agent_answers_port_unreachable():
    sim = aaa_lab()
    a = get(sim, v2())
    assert not a.ok
    assert "%SNMP agent not enabled" in cli(sim, "r1").execute("show snmp")


def test_set_needs_a_read_write_community():
    sim = lab()
    a = M.set_value(sim, srv(sim), R1, v2(), SYS_LOCATION, "X")
    assert not a.ok and a.error_status == "noAccess"
    a = M.set_value(sim, srv(sim), R1, M.Credentials(version="1", community="LabRead"), SYS_LOCATION, "X")
    assert a.error_status == "noSuchName"
    a = M.set_value(sim, srv(sim), R1, v2("LabWrite"), SYS_LOCATION, "Rack 9")
    assert a.ok
    assert "snmp-server location Rack 9" in cli(sim, "r1").execute("show running-config")
    assert any("Configured from 192.168.1.100 by snmp" in e.message for e in sim.syslog)


def test_set_of_sysname_changes_the_hostname():
    sim = lab()
    assert M.set_value(sim, srv(sim), R1, v2("LabWrite"), SYS_NAME, "EDGE1").ok
    assert cli(sim, "r1").prompt().startswith("EDGE1")


def test_set_errors():
    sim = lab()
    a = M.set_value(sim, srv(sim), R1, v2("LabWrite"), "1.3.6.1.2.1.1.1.0", "x")
    assert a.error_status == "notWritable"
    a = M.set_value(sim, srv(sim), R1, v2("LabWrite"), "1.3.6.1.2.1.1.9.0", "x")
    assert a.error_status in ("noCreation", "notWritable")
    a = M.request(sim, srv(sim), R1, v2("LabWrite"), "set", ((SYS_NAME, "INTEGER", "5"),))
    assert a.error_status == "wrongType"
    a = M.set_value(sim, srv(sim), R1, v2("LabWrite"), SYS_NAME, "bad name!")
    assert a.error_status == "wrongValue"
    assert cli(sim, "r1").prompt().startswith("R1")


def test_set_is_all_or_nothing():
    sim = lab()
    a = M.request(sim, srv(sim), R1, v2("LabWrite"), "set",
                  ((SYS_LOCATION, "STRING", "Rack 7"), ("1.3.6.1.2.1.1.1.0", "STRING", "x")))
    assert not a.ok and a.error_index == 2
    assert "snmp-server location Rack 4" in cli(sim, "r1").execute("show running-config")


def test_community_view_limits_objects():
    sim = lab("snmp-server view SYS system included", "snmp-server community Viewer view SYS RO")
    assert values(get(sim, v2("Viewer"))) == ["R1"]
    a = get(sim, v2("Viewer"), "ifDescr.1")
    assert a.varbinds[0][1] == "noSuchObject"


def test_excluded_subtree():
    sim = lab("snmp-server view NOLOC system included", "snmp-server view NOLOC sysLocation excluded",
              "snmp-server community Partial view NOLOC RO")
    a = get(sim, v2("Partial"), "sysName.0", "sysLocation.0")
    assert [t for _o, t, _v in a.varbinds] == ["STRING", "noSuchObject"]


def test_community_acl():
    sim = lab("access-list 10 permit 192.168.1.10", "snmp-server community Locked RO 10")
    a = get(sim, v2("Locked"))
    assert not a.ok and "timeout" in a.error
    assert "Illegal operation for community name supplied" in cli(sim, "r1").execute("show snmp")


def test_switch_agent_on_the_svi():
    sim = aaa_lab()
    conf(sim, "sw1", "interface vlan 1", "ip address 192.168.1.2 255.255.255.0", "no shutdown", "exit",
         "snmp-server community LabRead RO")
    a = get(sim, v2(), target=IPv4Address("192.168.1.2"))
    assert values(a) == ["SW1"]
    descr = values(walk(sim, v2(), "ifDescr", target=IPv4Address("192.168.1.2")))
    assert "FastEthernet0/1" in descr and "Vlan1" in descr


def test_acl_on_udp_161_blocks_the_poll():
    sim = lab("access-list 101 deny udp any any eq snmp", "access-list 101 permit ip any any",
              "interface gi0/0", "ip access-group 101 in")
    assert not get(sim, v2()).ok


# ---------------------------------------------------------------------------
# SNMPv3
# ---------------------------------------------------------------------------

def _snmp_of(event):
    frame = getattr(event, "frame", None)
    pkt = getattr(frame, "payload", None)
    return getattr(pkt, "snmp", None)


def test_v3_auth_priv_get():
    sim = lab(*V3)
    a = get(sim, v3())
    assert a.ok, a.error
    assert values(a) == ["R1"]


def test_v3_auth_priv_hides_the_varbinds_and_keys():
    sim = lab(*V3)
    n = len(sim.trace_since(0)[0])
    get(sim, v3(), "sysLocation.0")
    packets = sim.trace_since(0)[0][n:]
    text = json.dumps(trace_to_json(packets))
    assert "encrypted PDU" in text
    for secret in ("Rack 4", AUTH_PW, PRIV_PW, S.key_hash("sha", AUTH_PW), S.key_hash("aes128", PRIV_PW)):
        assert secret not in text
    back = trace_from_json(trace_to_json(packets))
    msgs = [m for m in (_snmp_of(e) for e in back) if m is not None]
    assert msgs and all(m.varbinds == () for m in msgs)


def test_v3_auth_no_priv_shows_varbinds_with_a_digest():
    sim = lab(*V3)
    n = len(sim.trace_since(0)[0])
    a = get(sim, v3("mon", "auth", auth="md5"))
    assert values(a) == ["R1"]
    text = json.dumps(trace_to_json(sim.trace_since(0)[0][n:]))
    assert '"R1"' in text and AUTH_PW not in text


def test_v3_unknown_user():
    sim = lab(*V3)
    a = get(sim, v3("ghost"))
    assert a.error == "Report: usmStatsUnknownUserNames.0"


def test_v3_level_higher_than_the_user_supports():
    sim = lab(*V3)
    a = get(sim, v3("mon", "priv", auth="md5"))
    assert a.error == "Report: usmStatsUnsupportedSecLevels.0"
    a = get(sim, v3("anon", "auth"))
    assert a.error == "Report: usmStatsUnsupportedSecLevels.0"


def test_v3_level_lower_than_the_group_requires_is_rejected():
    sim = lab(*V3)
    for level in ("auth", "noauth"):
        a = get(sim, v3("nms", level))
        assert not a.ok and a.error_status == "authorizationError", a.error


def test_v3_wrong_auth_password():
    sim = lab(*V3, "snmp-server host 192.168.1.100 version 2c LabRead", "snmp-server enable traps snmp authentication")
    server(sim).configure({"snmp": {"enabled": True}})
    a = get(sim, v3(auth_pw="WrongPass1"))
    assert a.error == "Report: usmStatsWrongDigests.0"
    a = get(sim, v3(auth="md5"))                     # right password, wrong protocol
    assert a.error == "Report: usmStatsWrongDigests.0"
    sim.advance_time(5)
    assert any(r.trap == "authenticationFailure" for r in server(sim).snmp.log)


def test_v3_wrong_priv_password():
    sim = lab(*V3)
    a = get(sim, v3(priv_pw="WrongPass1"))
    assert a.error == "Report: usmStatsDecryptionErrors.0"
    out = cli(sim, "r1").execute("show snmp")
    assert "1 Decryption errors" in out


def test_v3_views():
    sim = lab(*V3)
    a = get(sim, v3(), "ifDescr.1")
    assert a.varbinds[0][1] == "noSuchObject"
    assert M.set_value(sim, srv(sim), R1, v3(), SYS_LOCATION, "Rack 5").ok
    a = M.set_value(sim, srv(sim), R1, v3("mon", "auth", auth="md5"), SYS_LOCATION, "X")
    assert a.error_status == "noAccess"


def test_v3_group_without_a_read_view_sees_the_default():
    sim = lab(*V3)
    a = get(sim, v3("mon", "auth", auth="md5"), "ifDescr.1")
    assert values(a) == ["GigabitEthernet0/0"]


def test_v3_user_whose_group_is_missing():
    sim = lab(f"snmp-server user lone NOGROUP v3 auth sha {AUTH_PW}")
    a = get(sim, v3("lone", "auth"))
    assert a.error_status == "authorizationError"


def test_v3_group_access_list():
    sim = lab("access-list 20 permit 192.168.1.10", "snmp-server group LIM v3 auth access 20",
              f"snmp-server user lim LIM v3 auth sha {AUTH_PW}")
    a = get(sim, v3("lim", "auth"))
    assert a.error_status == "authorizationError"


def test_v3_passwords_never_shown():
    sim = lab(*V3)
    s = cli(sim, "r1")
    out = s.execute("show running-config") + s.execute("show snmp user") + s.execute("show snmp group")
    assert AUTH_PW not in out and PRIV_PW not in out
    assert "snmp-server user" not in s.execute("show running-config")
    assert "Authentication Protocol: SHA" in out and "Privacy Protocol: AES128" in out
    s.execute("configure terminal")
    s.execute(f"snmp-server user tmp NMS v3 auth sha {AUTH_PW} priv aes 128 {PRIV_PW}")
    assert not any(AUTH_PW in h or PRIV_PW in h for h in s.history)
    assert any("snmp-server user tmp NMS v3 auth sha **** priv aes 128 ****" in h for h in s.history)


def test_v3_password_rules():
    sim = lab()
    out = conf(sim, "r1", "snmp-server user short NMS v3 auth sha abc", ok=False)
    assert any("at least 8" in o for o in out)
    out = conf(sim, "r1", "snmp-server group G v2c", ok=False)
    assert any("Only SNMPv3" in o for o in out)


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------

TRAPS = ("snmp-server host 192.168.1.100 version 2c LabRead", "snmp-server enable traps")


def test_link_down_and_up_traps():
    sim = lab(*TRAPS)
    server(sim).configure({"snmp": {"enabled": True}})
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(5)
    conf(sim, "r1", "interface gi0/1", "no shutdown")
    sim.advance_time(5)
    traps = [r.trap for r in server(sim).snmp.log]
    assert "linkDown" in traps and "linkUp" in traps
    down = next(r for r in server(sim).snmp.log if r.trap == "linkDown")
    assert down.source == "192.168.1.1" and down.version == "2c" and down.result == "ok"
    assert any(v[0] == "ifIndex.2" and v[2] == "2" for v in down.varbinds)


def test_config_trap_and_v1_trap_format():
    sim = lab("snmp-server host 192.168.1.100 LabRead", "snmp-server enable traps config")
    server(sim).configure({"snmp": {"enabled": True}})
    conf(sim, "r1", "snmp-server contact ops")
    sim.advance_time(5)
    rec = [r for r in server(sim).snmp.log if r.trap == "ciscoConfigManEvent"]
    assert rec and rec[-1].version == "1"


def test_cold_start_on_reload():
    sim = lab(*TRAPS)
    server(sim).configure({"snmp": {"enabled": True}})
    s = cli(sim, "r1")
    s.execute("write memory")
    for answer in ("reload", "", ""):
        s.execute(answer)
    sim.advance_time(120)
    assert any(r.trap == "coldStart" for r in server(sim).snmp.log)


def test_trap_to_a_closed_receiver_is_lost():
    sim = lab(*TRAPS)
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(5)
    assert server(sim).snmp.log == []
    assert "sent" in cli(sim, "r1").execute("show snmp")


def test_inform_is_acknowledged():
    sim = lab("snmp-server host 192.168.1.100 informs version 2c LabRead", "snmp-server enable traps")
    server(sim).configure({"snmp": {"enabled": True}})
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(5)
    assert any(r.kind == "inform" for r in server(sim).snmp.log)
    out = cli(sim, "r1").execute("show snmp")
    assert "0 dropped" in out


def test_inform_without_receiver_is_dropped_after_one_retry():
    sim = lab("snmp-server host 192.168.1.100 informs version 2c LabRead", "snmp-server enable traps")
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(5)
    out = cli(sim, "r1").execute("show snmp")
    assert "0 sent" in out and "0 dropped" not in out


def test_v3_trap_to_the_receiver():
    sim = lab(*V3, "snmp-server host 192.168.1.100 version 3 auth mon", "snmp-server enable traps")
    server(sim).configure({"snmp": {"enabled": True, "users": [
        {"name": "mon", "auth": "md5", "auth_password": AUTH_PW}]}})
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(5)
    rec = [r for r in server(sim).snmp.log if r.trap == "linkDown"]
    assert rec and rec[-1].version == "3" and rec[-1].result == "ok"
    assert AUTH_PW not in json.dumps(server(sim).to_dict(0))


def test_v3_trap_with_the_wrong_receiver_key_is_rejected():
    sim = lab(*V3, "snmp-server host 192.168.1.100 version 3 auth mon", "snmp-server enable traps")
    server(sim).configure({"snmp": {"enabled": True, "users": [
        {"name": "mon", "auth": "md5", "auth_password": "OtherPass1"}]}})
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(5)
    assert server(sim).snmp.log and all(r.result != "ok" for r in server(sim).snmp.log)


def test_trap_source():
    sim = lab(*TRAPS, "interface loopback0", "ip address 1.1.1.1 255.255.255.255", "exit",
              "snmp-server trap-source Loopback0")
    server(sim).configure({"snmp": {"enabled": True}})
    s = cli(sim, "r3")
    s.execute("enable")
    s.execute("configure terminal")
    s.execute("ip route 1.1.1.1 255.255.255.255 10.0.13.1")
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(5)
    assert any(r.source == "1.1.1.1" for r in server(sim).snmp.log)


# ---------------------------------------------------------------------------
# CLI, running-config, lab state
# ---------------------------------------------------------------------------

def test_running_config_lines_and_replay():
    sim = lab(*V3, *TRAPS, "snmp-server trap-source gi0/0")
    run = cli(sim, "r1").execute("show running-config")
    lines = [l for l in run.splitlines() if l.startswith("snmp-server")]
    assert lines == [
        "snmp-server group NMS v3 priv read SYS write SYS",
        "snmp-server group AUTHG v3 auth",
        "snmp-server view SYS system included",
        "snmp-server community LabRead RO",
        "snmp-server community LabWrite RW",
        "snmp-server trap-source GigabitEthernet0/0",
        "snmp-server location Rack 4",
        "snmp-server contact noc@lab.local",
        "snmp-server enable traps snmp authentication linkdown linkup coldstart warmstart",
        "snmp-server enable traps config",
        "snmp-server host 192.168.1.100 version 2c LabRead",
    ]


def test_no_forms():
    sim = lab(*V3, *TRAPS)
    conf(sim, "r1", "no snmp-server community LabWrite", "no snmp-server location", "no snmp-server view SYS",
         "no snmp-server user mon AUTHG v3", "no snmp-server host 192.168.1.100 LabRead",
         "no snmp-server enable traps config")
    run = cli(sim, "r1").execute("show running-config")
    assert "LabWrite" not in run and "location" not in run and "view SYS" not in run
    assert "snmp-server host" not in run and "traps config" not in run
    assert "mon" not in cli(sim, "r1").execute("show snmp user")


def test_show_commands():
    sim = lab(*V3, *TRAPS)
    s = cli(sim, "r1")
    assert "Local SNMP engineID: 800000090300" in s.execute("show snmp engineID")
    assert "Community name: LabRead" in s.execute("show snmp community")
    assert "Notification host: 192.168.1.100" in s.execute("show snmp host")
    assert "SYS system - included" in s.execute("show snmp view")
    assert "groupname: NMS" in s.execute("show snmp group")
    get(sim, v2())
    out = s.execute("show snmp")
    assert "Location: Rack 4" in out and "Get-request PDUs" in out


def test_lab_state_keeps_users_as_hashes():
    sim = lab(*V3)
    cli(sim, "r1").execute("write memory")
    state = lab_state(sim, "r1")
    text = json.dumps(state)
    assert AUTH_PW not in text and PRIV_PW not in text
    assert "snmp-server user" not in state["startup_config"]
    fresh = aaa_lab()
    apply_lab_state(fresh, "r1", state)
    assert values(get(fresh, v3())) == ["R1"]


def test_server_manager_state_round_trip():
    sim = aaa_lab()
    server(sim).configure({"snmp": {"enabled": True, "users": [
        {"name": "mon", "auth": "sha", "auth_password": AUTH_PW, "priv": "aes128", "priv_password": PRIV_PW}]}})
    shown = server(sim).to_dict(0)["snmp"]
    assert shown["users"] == [{"name": "mon", "auth": "sha", "priv": "aes128", "auth_set": True, "priv_set": True}]
    server(sim).configure({"snmp": {"enabled": True, "users": [{"name": "mon", "auth": "sha", "priv": "aes128"}]}})
    assert server(sim).snmp.users["mon"].auth_hash == S.key_hash("sha", AUTH_PW)


def test_manager_rejects_bad_settings():
    m = M.SnmpManager()
    for bad in ({"users": [{"name": "x", "auth": "sha", "auth_password": "short"}]},
                {"users": [{"name": "x", "auth": "sha2", "auth_password": AUTH_PW}]},
                {"users": [{"name": "bad name", "auth": ""}]}):
        try:
            m.configure({"enabled": True, **bad})
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_credentials_validation():
    for bad in ({"version": "4"}, {"version": "2c"}, {"version": "2c", "community": "a b"},
                {"version": "3"}, {"version": "3", "user": "u", "level": "auth"},
                {"version": "3", "user": "u", "level": "priv", "auth_password": "x", "priv": "rc4",
                 "priv_password": "y"}):
        try:
            M.Credentials.from_dict(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")
    assert "AuthPass" not in repr(M.Credentials.from_dict(
        {"version": "3", "user": "u", "level": "auth", "auth_password": AUTH_PW}))


def test_snmp_message_serialisation_round_trip():
    sim = lab()
    get(sim, v2())
    back = trace_from_json(trace_to_json(sim.trace_since(0)[0]))
    msgs = [m for m in (_snmp_of(e) for e in back) if m is not None]
    assert list(dict.fromkeys(m.pdu for m in msgs)) == ["get", "response"]     # each hop is traced
    assert msgs[0].community == "LabRead"           # v2c communities travel in clear text
    assert next(m for m in msgs if m.pdu == "response").varbinds == ((SYS_NAME, "STRING", "R1"),)
    assert isinstance(msgs[0], SNMPMessage) and "GetRequest (community LabRead)" in msgs[0].summary


def test_deterministic():
    def run_once():
        sim = lab(*V3)
        get(sim, v3())
        walk(sim, v2(), "ifTable")
        return trace_text(sim)
    assert run_once() == run_once()

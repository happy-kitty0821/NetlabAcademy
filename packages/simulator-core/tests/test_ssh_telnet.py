"""
Telnet and SSH (cli/remote.py, l3/remote.py, l3/tcp.py): RSA keys, the vty
login rules, the connections through the network (ACLs, NAT, broken paths),
nested sessions and the device access commands.

The lab: PC1 and PC2 on SW1 with R1 (192.168.1.1) and R2 (192.168.1.2); R1
and R2 both reach R3 (10.0.13.3 / 10.0.23.3, Loopback0 3.3.3.3).
"""

from __future__ import annotations

from simulator_core.cli import CLISession
from simulator_core.frames import TCPSegment
from simulator_core.serialisation import trace_from_json, trace_to_json

from tests.test_fhrp_hsrp import lab
from tests.test_ospf import build, cli, conf, logs, show

SSH_READY = ("ip domain-name lab.local", "crypto key generate rsa modulus 1024",
             "username admin privilege 15 secret cisco", "username op secret op1",
             "line vty 0 15", "login local", "exit")


def ready(sim, dev="r1", *extra):
    """SSH ready on *dev* (the key generation prints "% Generating ...")."""
    lines = (*SSH_READY, *extra)
    outs = conf(sim, dev, *lines, ok=False)
    for line, out in zip(("configure terminal", *lines), outs):
        assert "%" not in out or out.startswith("The name for the keys"), f"{dev}: {line}: {out}"
    return sim


def pc(sim, dev="pc1") -> CLISession:
    return CLISession(device_id=dev, simulation=sim)


def run(session: CLISession, *lines) -> list[str]:
    return [session.execute(line) for line in lines]


def server_conns(sim, dev="r1"):
    owner = sim._routers.get(dev) or sim._switches.get(dev)
    st = owner.__dict__.get("tcp")
    return st.servers() if st is not None else []


def segments(events):
    return [(e.device_id, e.frame.payload.payload) for e in events
            if type(e).__name__ == "FrameTransmit"
            and isinstance(getattr(e.frame.payload, "payload", None), TCPSegment)]


# ---------------------------------------------------------------------------
# RSA keys and ip ssh
# ---------------------------------------------------------------------------

def test_crypto_key_needs_a_domain_name_and_a_hostname():
    sim = lab()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    assert s.execute("crypto key generate rsa") == "% Please define a domain-name first."
    s.execute("ip domain-name lab.local")
    s.execute("hostname Router")
    assert s.execute("crypto key generate rsa") == "% Please define a hostname other than Router."
    assert sim.topology.devices["r1"].config.rsa_modulus is None


def test_crypto_key_asks_for_the_modulus_and_logs_ssh_enabled():
    sim = lab()
    s = cli(sim, "r1")
    run(s, "configure terminal", "ip domain-name lab.local")
    out = s.execute("crypto key generate rsa")
    assert out.startswith("The name for the keys will be: R1.lab.local\n"
                          "Choose the size of the key modulus in the range of 360 to 4096 for your")
    assert s.prompt() == "How many bits in the modulus [512]: "
    out = s.execute("2048")
    assert out == ("% Generating 2048 bit RSA keys, keys will be non-exportable...\n"
                   "[OK] (elapsed time was 2 seconds)")
    assert s.prompt() == "R1(config)#"
    assert logs(sim, "ENABLED") == ["R1 SSH 1.99 has been enabled"]
    assert sim.topology.devices["r1"].config.rsa_modulus == 2048


def test_the_default_modulus_and_an_invalid_one():
    sim = lab()
    s = cli(sim, "r1")
    run(s, "configure terminal", "ip domain-name lab.local", "crypto key generate rsa")
    assert s.execute("") .startswith("% Generating 512 bit RSA keys")
    run(s, "crypto key zeroize rsa", "yes", "crypto key generate rsa")
    assert s.execute("100").startswith("% Invalid modulus size")
    assert sim.topology.devices["r1"].config.rsa_modulus is None


def test_existing_keys_are_replaced_after_confirmation():
    sim = ready(lab())
    s = cli(sim, "r1")
    s.execute("configure terminal")
    out = s.execute("crypto key generate rsa general-keys modulus 2048")
    assert out == ("% You already have RSA keys defined named R1.lab.local.\n"
                   "% They will be replaced.")
    assert s.prompt() == "% Do you really want to replace them? [yes/no]: "
    assert s.execute("no") == ""
    assert sim.topology.devices["r1"].config.rsa_modulus == 1024
    s.execute("crypto key generate rsa modulus 2048")
    assert s.execute("yes").startswith("% Generating 2048 bit RSA keys")
    assert sim.topology.devices["r1"].config.rsa_modulus == 2048


def test_zeroize_disables_ssh():
    sim = ready(lab())
    s = cli(sim, "r1")
    s.execute("configure terminal")
    assert s.execute("crypto key zeroize rsa").startswith("% All keys will be removed.")
    assert s.prompt() == "% Do you really want to remove these keys? [yes/no]: "
    s.execute("yes")
    assert logs(sim, "DISABLED") == ["R1 SSH 1.99 has been disabled"]
    assert show(sim, "r1", "show ip ssh").startswith("SSH Disabled - version 1.99\n"
                                                      "%Please create RSA keys to enable SSH")
    assert "% Connection refused" in pc(sim).execute("ssh -l admin 192.168.1.1")


def test_show_ip_ssh_and_version_2():
    sim = ready(lab())
    out = show(sim, "r1", "show ip ssh").splitlines()
    assert out[0] == "SSH Enabled - version 1.99"
    assert "Authentication timeout: 120 secs; Authentication retries: 3" in out
    assert out[-2] == "IOS Keys in SECSH format(ssh-rsa, base64 encoded): R1.lab.local"
    assert out[-1].startswith("ssh-rsa AAAAB3NzaC1yc2E")
    conf(sim, "r1", "ip ssh version 2", "ip ssh time-out 60", "ip ssh authentication-retries 2")
    out = show(sim, "r1", "show ip ssh").splitlines()
    assert out[0] == "SSH Enabled - version 2.0"
    assert "Authentication timeout: 60 secs; Authentication retries: 2" in out
    key = show(sim, "r1", "show crypto key mypubkey rsa").splitlines()
    assert key[1:5] == ["Key name: R1.lab.local", "Key type: RSA KEYS",
                        " Storage Device: not specified", " Usage: General Purpose Key"]


def test_ssh_version_2_needs_a_768_bit_key():
    sim = lab()
    s = cli(sim, "r1")
    run(s, "configure terminal", "ip domain-name lab.local", "crypto key generate rsa modulus 512")
    assert s.execute("ip ssh version 2") == ("Please create RSA keys (of atleast 768 bits size) "
                                             "to enable SSH v2.")
    assert show(sim, "r1", "show ip ssh").startswith("SSH Disabled - version 2.0")


# ---------------------------------------------------------------------------
# Logging in
# ---------------------------------------------------------------------------

def test_ssh_from_a_pc_lands_at_the_users_privilege_level():
    sim = ready(lab())
    p = pc(sim)
    assert p.execute("ssh -l admin 192.168.1.1") == "Trying 192.168.1.1 ... Open"
    assert p.prompt() == "Password: " and p.input_hidden
    assert p.execute("cisco") == ""
    assert p.prompt() == "R1#" and p.active().mode.name == "PRIV_EXEC"
    assert p.execute("exit") == "\n[Connection to 192.168.1.1 closed by foreign host]"
    assert p.prompt() == "PC1>"
    p.execute("ssh -l op 192.168.1.1")
    p.execute("op1")
    assert p.prompt() == "R1>"
    assert p.execute("enable") == "% No password set"


def test_the_ssh_handshake_and_key_exchange_are_in_the_trace():
    sim = ready(lab())
    n = sim.trace_total
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    events, _ = sim.trace_since(n)
    seen = [(d, m.flags, m.data) for d, m in segments(events) if d in ("pc1", "r1")]
    assert seen == [("pc1", "SYN", ""), ("r1", "SYN-ACK", ""), ("pc1", "ACK", ""),
                    ("pc1", "PSH", "SSH-2.0 key exchange"), ("r1", "PSH", "SSH-2.0 key exchange")]
    syn = next(m for d, m in segments(events) if m.flags == "SYN")
    assert syn.dst_port == 22 and syn.src_port >= 49152 and syn.summary.startswith("TCP ")
    assert [m for _d, m in segments(trace_from_json(trace_to_json(events)))] == \
           [m for _d, m in segments(events)]
    # One data segment and its ACK per command line.
    p.execute("cisco")
    n = sim.trace_total
    p.execute("show clock")
    flags = [(d, m.flags) for d, m in segments(sim.trace_since(n)[0]) if d in ("pc1", "r1")]
    assert flags == [("pc1", "PSH"), ("r1", "ACK")]


def test_ssh_without_keys_is_refused():
    sim = lab()
    conf(sim, "r1", "username admin secret cisco", "line vty 0 4", "login local")
    assert pc(sim).execute("ssh -l admin 192.168.1.1") == \
        "Trying 192.168.1.1 ... \n% Connection refused by remote host"
    s = cli(sim, "r3")
    assert s.execute("ssh -l admin 10.0.13.1") == "% Connection refused by remote host"


def test_ssh_needs_login_local():
    sim = ready(lab(), "r1", "line vty 0 15", "no login", "password cisco", "login")
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    assert p.execute("cisco") == ""
    assert p.prompt() == "Password: "
    p.execute("cisco")
    out = p.execute("cisco")
    assert out == "% Authentication failed.\n\n[Connection to 192.168.1.1 closed by foreign host]"
    assert p.prompt() == "PC1>" and server_conns(sim) == []


def test_a_wrong_ssh_password_is_asked_again_up_to_the_retries():
    sim = ready(lab(), "r1", "ip ssh authentication-retries 2")
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    assert p.execute("wrong") == "" and p.prompt() == "Password: "
    assert p.execute("wrong").startswith("% Authentication failed.")
    p.execute("ssh -l admin 192.168.1.1")
    p.execute("wrong")
    p.execute("cisco")
    assert p.prompt() == "R1#"


def test_ssh_needs_a_user_name():
    sim = ready(lab())
    assert cli(sim, "r3").execute("ssh 10.0.13.1") == \
        "% No user specified nor available for SSH client"
    assert server_conns(sim) == []


def test_telnet_with_the_line_password_and_privilege_level():
    sim = lab()
    conf(sim, "r1", "line vty 0 4", "password vtypass", "login", "privilege level 15")
    p = pc(sim)
    assert p.execute("telnet 192.168.1.1") == ("Trying 192.168.1.1 ... Open\n\n"
                                                "User Access Verification")
    assert p.prompt() == "Password: " and p.input_hidden
    p.execute("vtypass")
    assert p.prompt() == "R1#"


def test_telnet_with_login_local():
    sim = ready(lab())
    p = pc(sim)
    p.execute("telnet 192.168.1.1")
    assert p.prompt() == "Username: " and not p.input_hidden
    p.execute("op")
    p.execute("bad")
    assert p.prompt() == "Username: "
    p.execute("op")
    p.execute("op1")
    assert p.prompt() == "R1>"


def test_ios_vty_lines_refuse_telnet_until_a_password_is_set():
    sim = lab()
    out = pc(sim).execute("telnet 192.168.1.1")
    assert out == ("Trying 192.168.1.1 ... Open\n\nPassword required, but none set\n\n"
                   "[Connection to 192.168.1.1 closed by foreign host]")
    assert server_conns(sim) == []


def test_no_login_lands_directly_at_the_line_level():
    sim = lab()
    conf(sim, "r1", "line vty 0 4", "no login")
    p = pc(sim)
    assert p.execute("telnet 192.168.1.1") == "Trying 192.168.1.1 ... Open"
    assert p.prompt() == "R1>"
    # On a vty, enable always needs an enable password.
    assert p.execute("enable") == "% No password set"
    conf(sim, "r1", "enable secret class")
    p.execute("enable")
    assert p.prompt() == "Password: "
    p.execute("class")
    assert p.prompt() == "R1#"


def test_transport_input_limits_the_protocols():
    sim = ready(lab(), "r1", "line vty 0 15", "transport input ss")
    run_cfg = show(sim, "r1", "show running-config")
    assert " transport input ssh" in run_cfg
    assert "% Connection refused" in pc(sim).execute("telnet 192.168.1.1")
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    assert p.prompt() == "Password: "
    conf(sim, "r1", "line vty 0 15", "transport input none")
    assert "% Connection refused" in pc(sim, "pc2").execute("ssh -l admin 192.168.1.1")
    s = cli(sim, "r1")
    run(s, "configure terminal", "line vty 0 4")
    assert "% Invalid input" in s.execute("transport input bogus")


def test_vty_lines_run_out():
    sim = ready(lab(), "r1", "line vty 1 15", "transport input none")
    first = pc(sim)
    first.execute("ssh -l admin 192.168.1.1")
    first.execute("cisco")
    assert "% Connection refused" in pc(sim, "pc2").execute("ssh -l admin 192.168.1.1")
    first.execute("exit")
    second = pc(sim, "pc2")
    second.execute("ssh -l admin 192.168.1.1")
    assert second.prompt() == "Password: "


# ---------------------------------------------------------------------------
# The network decides
# ---------------------------------------------------------------------------

def test_access_class_refuses_other_sources():
    sim = ready(lab(), "r1", "access-list 10 permit host 192.168.1.10",
                "line vty 0 15", "access-class 10 in")
    assert " access-class 10 in" in show(sim, "r1", "show running-config")
    p1 = pc(sim)
    p1.execute("ssh -l admin 192.168.1.1")
    assert p1.prompt() == "Password: "
    assert "% Connection refused" in pc(sim, "pc2").execute("ssh -l admin 192.168.1.1")
    conf(sim, "r1", "line vty 0 15", "no access-class 10 in")
    assert pc(sim, "pc2").execute("ssh -l admin 192.168.1.1") == "Trying 192.168.1.1 ... Open"


def test_an_interface_acl_denying_ssh_answers_unreachable():
    sim = ready(lab(), "r1", "access-list 101 deny tcp any any eq 22",
                "access-list 101 permit ip any any", "interface gi0/0", "ip access-group 101 in")
    out = pc(sim).execute("ssh -l admin 192.168.1.1")
    assert out == "Trying 192.168.1.1 ... \n% Destination unreachable; gateway or host down"
    assert "Trying 192.168.1.1 ... Open" in pc(sim).execute("telnet 192.168.1.1")


def test_no_route_and_no_answer():
    sim = ready(lab())
    s = cli(sim, "r1")
    assert s.execute("telnet 172.16.0.1") == \
        "Trying 172.16.0.1 ... \n% Destination unreachable; gateway or host down"
    # On the LAN but nobody answers ARP: the SYN never leaves.
    assert s.execute("ssh -l admin 192.168.1.99") == \
        "% Connection timed out; remote host not responding"


def test_a_pc_or_a_closed_port_refuses():
    sim = ready(lab())
    s = cli(sim, "r1")
    assert s.execute("telnet 192.168.1.10") == \
        "Trying 192.168.1.10 ... \n% Connection refused by remote host"
    assert s.execute("telnet 192.168.1.2 80") == \
        "Trying 192.168.1.2 ... \n% Connection refused by remote host"


def test_an_address_at_the_exec_prompt_opens_telnet_and_names_resolve():
    sim = lab()
    conf(sim, "r2", "line vty 0 4", "no login")
    conf(sim, "r1", "ip host CORE 192.168.1.2")
    s = cli(sim, "r1")
    assert s.execute("192.168.1.2") == "Trying 192.168.1.2 ... Open"
    assert s.prompt() == "R2>"
    s.execute("exit")
    assert s.execute("telnet CORE") == "Trying 192.168.1.2 ... Open"
    s.execute("exit")
    assert s.execute("telnet NOWHERE").endswith(
        "% Unknown command or computer name, or unable to find computer address")


def test_the_session_ends_when_the_path_breaks():
    sim = ready(lab())
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    p.execute("cisco")
    conf(sim, "r1", "access-list 101 deny tcp any any eq 22",
         "access-list 101 permit ip any any", "interface gi0/0", "ip access-group 101 in")
    assert p.execute("show clock") == "\n[Connection to 192.168.1.1 lost]"
    assert p.prompt() == "PC1>"


def test_the_session_ends_when_the_server_reloads():
    sim = ready(lab())
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    p.execute("cisco")
    sim.load_device("r1", sim.capture_device("r1"))
    assert p.execute("show clock") == "\n[Connection to 192.168.1.1 closed by foreign host]"
    assert p.prompt() == "PC1>"


def test_pat_carries_ssh_to_the_outside():
    from tests.test_nat import INSIDE, LAN, lab as nat_lab
    sim = nat_lab(*LAN, *INSIDE, "ip nat inside source list 1 interface gi0/1 overload")
    ready(sim, "r2")
    p = pc(sim)
    p.execute("ssh -l admin 203.0.113.2")
    p.execute("cisco")
    assert p.prompt() == "R2#"
    users = p.execute("show users")
    assert "203.0.113.1" in users and "192.168.1.10" not in users
    assert "tcp  203.0.113.1:" in show(sim, "r1", "show ip nat translations")


def test_a_static_port_forward_reaches_an_inside_switch():
    from tests.test_nat import INSIDE, lab as nat_lab
    sim = nat_lab(*INSIDE, "ip nat inside source static tcp 192.168.1.5 23 203.0.113.1 2323")
    sim.topology.devices["sw1"].supports_svi = True     # a Catalyst 2960: management SVI
    conf(sim, "sw1", "interface vlan 1", "ip address 192.168.1.5 255.255.255.0", "no shutdown",
         "exit", "ip default-gateway 192.168.1.1", "line vty 0 15", "no login")
    s = cli(sim, "r2")
    assert s.execute("telnet 203.0.113.1 2323") == "Trying 203.0.113.1 ... Open"
    assert s.prompt() == "SW1>"


def test_a_multilayer_switch_serves_ssh_on_its_svis():
    sim = build([], [("pc1:eth0", "ms1:Te1/0/1"), ("pc2:eth0", "ms1:Te1/0/2")], l3_switches=["ms1"],
                hosts=[("pc1", "10.1.1.10/24", "10.1.1.1"), ("pc2", "10.2.2.10/24", "10.2.2.1")])
    conf(sim, "ms1", "ip routing", "vlan 20", "exit", "interface te1/0/2",
         "switchport access vlan 20", "exit",
         "interface vlan 1", "ip address 10.1.1.1 255.255.255.0", "no shutdown",
         "interface vlan 20", "ip address 10.2.2.1 255.255.255.0", "no shutdown", "exit")
    ready(sim, "ms1")
    p = pc(sim)
    p.execute("ssh -l admin 10.2.2.1")          # the other SVI: routed to it
    p.execute("cisco")
    assert p.prompt() == "MS1#"


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

def test_sessions_nest_and_exit_returns_to_the_previous_device():
    sim = ready(ready(lab()), "r3")
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    p.execute("cisco")
    p.execute("ssh -l admin 10.0.13.3")
    p.execute("cisco")
    assert p.prompt() == "R3#"
    assert "10.0.13.1" in p.execute("show users")
    run(p, "configure terminal", "interface loopback 9")
    assert p.prompt() == "R3(config-if)#"
    assert p.execute("exit") == "" and p.prompt() == "R3(config)#"
    p.execute("end")
    assert p.execute("exit") == "\n[Connection to 10.0.13.3 closed by foreign host]"
    assert p.prompt() == "R1#"
    p.execute("exit")
    assert p.prompt() == "PC1>"
    assert server_conns(sim, "r1") == [] and server_conns(sim, "r3") == []


def test_sessions_nest_at_most_eight_deep():
    sim = ready(ready(lab()), "r3")
    s = cli(sim, "r1")
    targets = ["10.0.13.3", "10.0.13.1"]
    for i in range(8):
        s.execute(f"ssh -l admin {targets[i % 2]}")
        s.execute("cisco")
    assert s.active()._depth == 8
    assert s.execute("ssh -l admin 10.0.13.3") == "% Too many nested sessions"


def test_question_mark_help_and_completion_go_to_the_remote_device():
    sim = ready(lab())
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    p.execute("cisco")
    assert "  configure" in p.execute("?")
    assert p.complete_line("conf")[0] == "configure"


def test_show_users_and_show_ssh():
    sim = ready(lab())
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    p.execute("cisco")
    users = p.execute("show users").splitlines()
    assert users[0] == "    Line       User       Host(s)              Idle       Location"
    assert users[1].startswith("   0 con 0")
    assert users[2].startswith("*  2 vty 0     admin      idle                 00:00:")
    assert users[2].endswith("192.168.1.10")
    assert users[1:3] != []
    console = show(sim, "r1", "show users").splitlines()
    assert console[1].startswith("*  0 con 0") and console[2].startswith("   2 vty 0")
    ssh = show(sim, "r1", "show ssh").splitlines()
    assert ssh[1].split()[:3] == ["0", "2.0", "IN"] and ssh[1].endswith("admin")
    assert ssh[-1] == "%No SSHv1 server connections running."
    p.execute("exit")
    assert show(sim, "r1", "show ssh") == ("%No SSHv2 server connections running.\n"
                                           "%No SSHv1 server connections running.")


def test_clear_line_ends_a_session():
    sim = ready(lab())
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    p.execute("cisco")
    assert show(sim, "r1", "clear line vty 0") == "[confirm]\n [OK]"
    assert server_conns(sim) == []
    assert p.execute("show clock") == "\n[Connection to 192.168.1.1 closed by foreign host]"


def test_closing_the_console_frees_the_vty():
    sim = ready(lab())
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    p.execute("cisco")
    assert len(server_conns(sim)) == 1
    p.close()
    assert server_conns(sim) == [] and p.remote is None


def test_idle_sessions_time_out():
    sim = ready(lab(), "r1", "line vty 0 15", "exec-timeout 1 0")
    p = pc(sim)
    p.execute("ssh -l admin 192.168.1.1")
    p.execute("cisco")
    sim.advance_time(30)
    assert len(server_conns(sim)) == 1
    sim.advance_time(40)
    assert server_conns(sim) == []
    assert p.execute("show clock") == "\n[Connection to 192.168.1.1 closed by foreign host]"


# ---------------------------------------------------------------------------
# Login protection and passwords
# ---------------------------------------------------------------------------

def test_login_block_for_goes_quiet_after_failures():
    sim = ready(lab(), "r1", "login block-for 120 attempts 2 within 60")
    assert show(sim, "r1", "show login").splitlines()[3] == \
        "     Router enabled to watch for login Attacks."
    p = pc(sim)
    p.execute("telnet 192.168.1.1")
    run(p, "op", "bad", "op", "bad")
    assert [m.split(",")[0] for m in logs(sim, "QUIET_MODE_ON")] == \
        ["R1 Still timeleft for watching failures is 120 secs"]
    p.close()
    assert "% Connection refused" in pc(sim, "pc2").execute("ssh -l admin 192.168.1.1")
    out = show(sim, "r1", "show login")
    assert "     Router presently in Quiet-Mode." in out
    assert "     Total login failures: 2." in out
    sim.advance_time(121)
    p2 = pc(sim, "pc2")
    p2.execute("ssh -l admin 192.168.1.1")
    assert p2.prompt() == "Password: "
    conf(sim, "r1", "no login block-for")
    assert "NOT enabled to watch for login Attacks" in show(sim, "r1", "show login")


def test_security_passwords_min_length():
    sim = lab()
    s = cli(sim, "r1")
    run(s, "configure terminal", "security passwords min-length 8")
    short = "% Password too short - must be at least 8 characters. Password configuration failed"
    assert s.execute("enable secret abc") == short
    assert s.execute("username bob secret abc") == short
    run(s, "line vty 0 4")
    assert s.execute("password abc") == short
    s.execute("exit")
    assert s.execute("enable secret longenough") == ""
    assert "security passwords min-length 8" in s.execute("do show running-config")


def test_running_config_and_saved_keys():
    sim = ready(lab(), "r1", "ip ssh version 2", "login block-for 60 attempts 3 within 30",
                "access-list 10 permit any", "line vty 0 4", "access-class 10 in",
                "transport input ssh")
    run_cfg = show(sim, "r1", "show running-config")
    for line in ("ip ssh version 2", "login block-for 60 attempts 3 within 30",
                 "line vty 0 4\n access-class 10 in", " transport input ssh"):
        assert line in run_cfg
    assert "crypto key" not in run_cfg       # the keys are not in the configuration
    from simulator_core.startup import apply_lab_state, lab_state
    assert "rsa" not in lab_state(sim, "r1")    # not saved yet
    show(sim, "r1", "write memory")
    state = lab_state(sim, "r1")
    assert state["rsa"] == {"modulus": 1024}
    again = lab()
    assert apply_lab_state(again, "r1", state) == []
    assert again.topology.devices["r1"].config.rsa_modulus == 1024
    p = pc(again)
    p.execute("ssh -l admin 192.168.1.1")
    p.execute("cisco")
    assert p.prompt() == "R1#"


def test_question_mark_help():
    sim = ready(lab())
    s = cli(sim, "r1")
    assert "  -l    Log in using this user name" in s.execute("ssh ?")
    assert s.execute("telnet 10.0.13.3 ?").splitlines() == ["  <0-65535>  Port number", "  <cr>"]
    s.execute("configure terminal")
    assert "  generate  Generate new keys" in s.execute("crypto key ?")
    assert "  modulus       Provide number of modulus bits on the command line" in \
        s.execute("crypto key generate rsa ?")
    assert "  version                 Specify protocol version supported" in s.execute("ip ssh ?")
    s.execute("line vty 0 4")
    assert "  <1-199>      IP access list" in s.execute("access-class ?")


def test_the_same_lab_gives_the_same_ports():
    def ports():
        sim = ready(lab())
        n = sim.trace_total
        p = pc(sim)
        p.execute("ssh -l admin 192.168.1.1")
        return [(d, m.src_port, m.dst_port, m.flags) for d, m in segments(sim.trace_since(n)[0])]
    assert ports() == ports()

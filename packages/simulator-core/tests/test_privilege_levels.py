"""
User and line privilege levels (cli/system.py, cli/session.py):
abbreviated keywords, ? help, and the level a new console session starts at.
"""

from __future__ import annotations

from tests.test_ospf import build, cli


def session():
    return cli(build(["r1"], []), "r1")


def users(s) -> dict:
    return {n: u.privilege for n, u in s.simulation.topology.devices["r1"].config.users.items()}


def relogin(s, *answers) -> str:
    s.execute("exit")
    for answer in ("", *answers):
        s.execute(answer)
    return s.prompt()


def test_abbreviated_username_keywords_keep_the_privilege_level():
    s = session()
    s.execute("configure terminal")
    for line in ("username a1 privilege 15 secret cisco", "username a2 priv 15 secret cisco",
                 "username a3 pri 15 sec cisco", "username a4 priv 7 algorithm-type scrypt secret cisco",
                 "username a5 secret cisco"):
        assert s.execute(line) == "", line
    assert users(s) == {"a1": 15, "a2": 15, "a3": 15, "a4": 7, "a5": 1}
    run = s.execute("do show running-config | include username")
    assert "username a2 privilege 15 secret 5 " in run


def test_username_errors():
    s = session()
    s.execute("configure terminal")
    assert s.execute("username x p 15 secret y").startswith('% Ambiguous command: "p"')
    assert "% Invalid input" in s.execute("username x privilege 15 bogus y")
    assert s.execute("username x privilege 15").startswith("% Incomplete command.")
    assert s.execute("username x privilege 16 secret y").startswith("%")
    assert users(s) == {}


def test_username_question_mark_help():
    s = session()
    s.execute("configure terminal")
    assert s.execute("username ?") == "  WORD  User name"
    assert s.execute("username bob priv ?") == "  <0-15>  User privilege level"
    assert "  privilege       Set user privilege level" in s.execute("username bob ?").splitlines()
    assert s.execute("username bob priv 15 sec cisco ?") == "  <cr>"


def test_line_privilege_level():
    s = session()
    s.execute("configure terminal")
    s.execute("line vty 0 4")
    assert s.execute("privilege ?") == "  level  Assign default privilege level for line"
    assert s.execute("privilege level ?") == "  <0-15>  Default privilege level for line"
    assert s.execute("priv lev 7") == ""
    assert "% Invalid input" in s.execute("privilege level 16")
    assert "% Invalid input" in s.execute("privilege 15")
    assert " privilege level 7" in s.execute("do show running-config").splitlines()
    assert s.execute("no privilege level") == ""
    assert " privilege level 7" not in s.execute("do show running-config").splitlines()


def test_a_console_at_privilege_15_starts_in_privileged_exec():
    s = session()
    for line in ("configure terminal", "line con 0", "privilege level 15", "end"):
        s.execute(line)
    assert relogin(s) == "R1#"


def test_login_local_starts_each_user_at_their_level():
    s = session()
    for line in ("configure terminal", "username admin priv 15 sec cisco", "username op secret op1",
                 "line con 0", "login local", "end"):
        s.execute(line)
    assert relogin(s, "admin", "cisco") == "R1#"
    assert relogin(s, "op", "op1") == "R1>"

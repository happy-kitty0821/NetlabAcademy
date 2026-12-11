"""
IOS ? help for access-list entries and NAT commands, word by word: each
position lists what may come next, and <cr> only where the command may end
(cli/arghelp.py, the arg_help functions in cli/acl.py and cli/nat.py).
"""

from __future__ import annotations

from tests.test_nat import INSIDE, cli, lab


def session(*lines):
    s = cli(lab(*INSIDE), "r1")
    for line in ("enable", "configure terminal", *lines):
        s.execute(line)
    return s


def words(out: str) -> list[str]:
    """The first column of ? output."""
    return [line.split()[0] for line in out.splitlines() if line.startswith("  ")]


def invalid_at(out: str, column: int) -> bool:
    caret, header = out.splitlines()
    return header == "% Invalid input detected at '^' marker." and caret.index("^") == column


# ---------------------------------------------------------------------------
# Extended entries (the access list from the PAT example)
# ---------------------------------------------------------------------------

def test_extended_entry_help_at_every_word():
    s = session("ip access-list extended PAT-ACL")
    first = words(s.execute("permit ?"))
    assert first[0] == "<0-255>" and {"ip", "tcp", "udp", "icmp"} <= set(first)
    assert "<cr>" not in first
    assert words(s.execute("permit ip ?")) == ["A.B.C.D", "any", "host"]
    assert words(s.execute("permit ip any ?")) == ["A.B.C.D", "any", "host"]
    assert "Destination address" in s.execute("permit ip any ?")
    assert words(s.execute("permit ip any any ?")) == ["log", "log-input", "<cr>"]
    assert words(s.execute("permit ip any any log ?")) == ["<cr>"]
    assert words(s.execute("permit ip host 10.0.0.1 ?")) == ["A.B.C.D", "any", "host"]
    assert words(s.execute("permit ip 10.0.0.0 ?")) == ["A.B.C.D"]
    assert "Source wildcard bits" in s.execute("permit ip 10.0.0.0 ?")


def test_tcp_and_udp_ports_and_established():
    s = session("ip access-list extended WEB")
    assert words(s.execute("permit tcp any ?")) == \
        ["A.B.C.D", "any", "eq", "gt", "host", "lt", "neq", "range"]
    eq = s.execute("permit tcp any any eq ?")
    assert words(eq)[0] == "<0-65535>" and "www" in words(eq)
    assert "World Wide Web (HTTP, 80)" in eq and "Telnet (23)" in eq
    assert "snmp" in words(s.execute("permit udp any any eq ?"))
    assert words(s.execute("permit tcp any any eq www ?")) == \
        ["<0-65535>", "established", "log", "log-input", "<cr>"]
    assert words(s.execute("permit tcp any any established ?")) == ["log", "log-input", "<cr>"]
    assert "established" not in words(s.execute("permit udp any any ?"))
    assert words(s.execute("permit tcp any any range 1000 ?"))[0] == "<0-65535>"


def test_icmp_types_and_codes():
    s = session("ip access-list extended PING")
    out = words(s.execute("permit icmp any any ?"))
    assert out[0] == "<0-255>" and "echo" in out and "log" in out and out[-1] == "<cr>"
    assert words(s.execute("permit icmp any any 3 ?")) == ["<0-255>", "log", "log-input", "<cr>"]
    assert words(s.execute("permit icmp any any echo ?")) == ["log", "log-input", "<cr>"]


def test_mode_level_sequence_no_and_remark():
    s = session("ip access-list extended PAT-ACL")
    assert words(s.execute("10 ?")) == ["deny", "permit", "remark"]
    assert words(s.execute("10 permit udp host 1.1.1.1 ?"))[:3] == ["A.B.C.D", "any", "eq"]
    assert words(s.execute("no ?")) == ["<1-2147483647>", "deny", "permit", "remark"]
    assert words(s.execute("no 10 ?")) == ["<cr>"]
    assert words(s.execute("no permit ip any ?")) == ["A.B.C.D", "any", "host"]
    assert words(s.execute("remark ?")) == ["LINE"]
    assert words(s.execute("remark Block pings ?")) == ["LINE", "<cr>"]


def test_word_help_and_errors():
    s = session("ip access-list extended PAT-ACL")
    assert s.execute("permit ip an?").strip() == "any"
    assert s.execute("permit tcp any any e?").split() == ["eq", "established"]
    # The caret sits under the word that fits nowhere (prompt R1(config-ext-nacl)#).
    assert invalid_at(s.execute("permit ip foo ?"), len("R1(config-ext-nacl)#") + len("permit ip "))
    assert "not supported" in s.execute("permit ip any any dscp ?")


# ---------------------------------------------------------------------------
# Standard and numbered lists, access-group
# ---------------------------------------------------------------------------

def test_standard_entries():
    s = session("ip access-list standard MGMT")
    assert words(s.execute("permit ?")) == ["A.B.C.D", "any", "host"]
    assert words(s.execute("permit 10.0.0.0 ?")) == ["A.B.C.D", "log", "<cr>"]
    assert words(s.execute("permit 10.0.0.0 0.0.0.255 ?")) == ["log", "<cr>"]
    assert words(s.execute("permit host 10.0.0.1 ?")) == ["log", "<cr>"]


def test_numbered_and_named_lists():
    s = session()
    assert words(s.execute("access-list ?")) == ["<1-99>", "<100-199>", "<1300-1999>", "<2000-2699>"]
    assert words(s.execute("access-list 10 ?")) == ["deny", "permit", "remark"]
    assert words(s.execute("access-list 10 permit ?")) == ["A.B.C.D", "any", "host"]
    assert words(s.execute("access-list 110 permit ?"))[0] == "<0-255>"
    assert words(s.execute("no access-list 10 ?")) == ["deny", "permit", "remark", "<cr>"]
    assert words(s.execute("ip access-list extended ?")) == ["<100-199>", "<2000-2699>", "WORD"]
    assert words(s.execute("ip access-list standard ?")) == ["<1-99>", "<1300-1999>", "WORD"]
    assert words(s.execute("ip access-list extended PAT-ACL ?")) == ["<cr>"]
    assert words(s.execute("ip access-list resequence WEB 10 ?")) == ["<1-2147483647>"]
    assert invalid_at(s.execute("access-list 1x0 ?"), len("R1(config)#") + len("access-list "))


def test_access_group():
    s = session("interface gi0/0")
    assert words(s.execute("ip access-group ?")) == ["<1-199>", "<1300-2699>", "WORD"]
    assert words(s.execute("ip access-group WEB ?")) == ["in", "out"]
    assert words(s.execute("ip access-group WEB in ?")) == ["<cr>"]


# ---------------------------------------------------------------------------
# NAT
# ---------------------------------------------------------------------------

def test_pat_on_an_interface_word_by_word():
    s = session()
    assert words(s.execute("ip nat inside source ?")) == ["list", "static"]
    assert words(s.execute("ip nat inside source list ?")) == ["<1-2699>", "WORD"]
    # The report: this used to answer <cr>.
    assert words(s.execute("ip nat inside source list PAT-ACL ?")) == ["interface", "pool"]
    assert words(s.execute("ip nat inside source list PAT-ACL interface ?")) == ["GigabitEthernet"]
    assert words(s.execute("ip nat inside source list PAT-ACL interface GigabitEthernet ?")) == ["<0-0>"]
    assert words(s.execute("ip nat inside source list PAT-ACL interface gi0/1 ?")) == ["overload"]
    assert words(s.execute("ip nat inside source list PAT-ACL interface GigabitEthernet 0/1 ?")) == ["overload"]
    assert words(s.execute("ip nat inside source list PAT-ACL interface gi0/1 overload ?")) == ["<cr>"]
    # Without the interface keyword the caret is under the interface name.
    out = s.execute("ip nat inside source list PAT-ACL gi0/1 ?")
    assert invalid_at(out, len("R1(config)#") + len("ip nat inside source list PAT-ACL "))
    # The command itself is unchanged.
    assert s.execute("ip nat inside source list PAT-ACL interface gi0/1 overload") == ""


def test_pool_and_static_and_negation():
    s = session()
    assert words(s.execute("ip nat inside source list 1 pool ?")) == ["WORD"]
    assert words(s.execute("ip nat inside source list 1 pool PUB ?")) == ["overload", "<cr>"]
    assert s.execute("ip nat inside source list 1 pool PUB o?").strip() == "overload"
    assert words(s.execute("ip nat pool ?")) == ["WORD"]
    assert words(s.execute("ip nat pool PUB 203.0.113.16 203.0.113.30 ?")) == ["netmask", "prefix-length"]
    assert words(s.execute("ip nat pool PUB 203.0.113.16 203.0.113.30 prefix-length ?")) == ["<1-32>"]
    assert words(s.execute("ip nat pool PUB 203.0.113.16 203.0.113.30 prefix-length 27 ?")) == ["<cr>"]
    assert words(s.execute("ip nat inside source static ?")) == ["A.B.C.D", "tcp", "udp"]
    assert words(s.execute("ip nat inside source static 192.168.1.10 ?")) == ["A.B.C.D"]
    assert words(s.execute("ip nat inside source static 192.168.1.10 203.0.113.10 ?")) == ["<cr>"]
    assert words(s.execute("ip nat inside source static tcp 192.168.1.10 ?")) == ["<1-65535>"]
    assert words(s.execute("no ip nat inside source list 1 ?")) == ["interface", "pool", "<cr>"]
    assert words(s.execute("no ip nat pool PUB ?")) == ["<cr>"]
    # The ip nat level lists its keywords without a column of hints.
    assert all(len(line.split()) >= 2 and "WORD <start-ip>" not in line
               for line in s.execute("ip nat ?").splitlines())

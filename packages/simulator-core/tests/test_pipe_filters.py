"""
Output modifiers after "|" (cli/session.py): include, exclude, begin,
section and count, abbreviated as on IOS, with ? help and IOS errors.
"""

from __future__ import annotations

from tests.test_ospf import build, cli, conf


def session():
    sim = build(["r1"], [("r1:Gi0/0", "sw1:Fa0/1")], switches=["sw1"])
    conf(sim, "sw1", "interface fa0/2", "description PC2")
    return cli(sim, "sw1")


def test_abbreviated_include_and_exclude():
    s = session()
    assert s.execute("sh int status | inc connected").splitlines() == [
        "Fa0/1                        connected    1          a-full a-100 10/100BaseTX"]
    assert s.execute("sh int status | i Fa0/1") == s.execute("show interfaces status | include Fa0/1")
    out = s.execute("sh int status | exc notconnect").splitlines()
    assert out[0].startswith("Port") and len(out) == 2
    assert s.execute("sh ip int br | e unassigned").splitlines() == [
        "Interface              IP-Address      OK? Method Status                Protocol"]


def test_section_begin_and_count():
    s = session()
    assert s.execute("show run | sec interface FastEthernet0/2").splitlines() == [
        "interface FastEthernet0/2", " description PC2"]
    assert s.execute("show run | beg line").splitlines()[0] == "line con 0"
    assert s.execute("show run | b line").splitlines()[-1] == "end"
    assert s.execute("show run | count ^interface") == "Number of lines which match regexp = 8"


def test_the_expression_is_the_rest_of_the_line():
    s = session()
    lines = s.execute("sh ip int br | include up|down").splitlines()
    assert len(lines) == 8 and not lines[0].startswith("Interface")


def test_pipe_filters_work_with_do_in_configuration_mode():
    s = session()
    s.execute("configure terminal")
    assert s.execute("do sh int status | i Fa0/2").startswith("Fa0/2     PC2")


def test_question_mark_help_after_the_pipe():
    s = session()
    assert s.execute("show run | ?") == "\n".join([
        "  begin    Begin with the line that matches",
        "  count    Count number of lines which match regular expression",
        "  exclude  Exclude lines that match",
        "  include  Include lines that match",
        "  section  Filter a section of output",
    ])
    assert s.execute("show run | i?") == "include"
    assert s.execute("show run | inc ?") == "  LINE  Regular Expression"


def test_errors_as_ios_prints_them():
    s = session()
    assert s.execute("show run | section") == "% Incomplete command."
    assert s.execute("show run |") == "% Incomplete command."
    assert s.execute("show run | xyz foo") == " " * len("SW1#show run | ") + "^\n% Invalid input detected at '^' marker."

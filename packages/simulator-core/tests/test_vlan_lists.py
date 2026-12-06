"""
``vlan 10,20,30`` / ``vlan 10-15,20`` and ``no vlan <list>``: create or
delete every VLAN in the list; in VLAN mode, ``name``, ``shutdown`` and
``state`` apply to each of them (as on IOS).
"""

from __future__ import annotations

import pytest

from tests.test_multilayer_switch import build, cli


@pytest.fixture(params=["C2960", "C9500"])
def s(request):
    session = cli(build(request.param), "core")
    session.execute("configure terminal")
    return session


def vlans(s):
    return s.simulation.get_switch("core").vlans


def test_creates_every_vlan_in_a_list(s):
    assert s.execute("vlan 10,20,30,50") == ""
    assert s.prompt().endswith("(config-vlan)#")
    assert {10, 20, 30, 50} <= set(vlans(s))


def test_ranges_and_spaces(s):
    assert s.execute("vlan 60-62, 70") == ""
    assert {60, 61, 62, 70} <= set(vlans(s))


def test_name_and_shutdown_apply_to_each(s):
    s.execute("vlan 40,41")
    s.execute("name STAFF")
    s.execute("shutdown")
    s.execute("end")
    brief = s.execute("show vlan brief")
    for vid in ("40", "41"):
        row = next(l for l in brief.splitlines() if l.startswith(vid + " "))
        assert "STAFF" in row and "act/lshut" in row
    s.execute("configure terminal")
    s.execute("vlan 40,41")
    s.execute("no name")
    s.execute("no shutdown")
    s.execute("end")
    brief = s.execute("show vlan brief")
    assert "VLAN0040" in brief and "VLAN0041" in brief and "lshut" not in brief


def test_a_single_vlan_after_a_list(s):
    s.execute("vlan 80,81")
    s.execute("exit")
    s.execute("vlan 82")
    s.execute("name ONLY")
    switch_vlans = vlans(s)
    assert switch_vlans[82] == "ONLY" and switch_vlans[80] != "ONLY"


def test_no_vlan_list_deletes_each(s):
    s.execute("vlan 90-93")
    s.execute("exit")
    assert s.execute("no vlan 1,90-92,98") == ("% Default VLAN 1 cannot be deleted\n"
                                               "% VLAN 98 does not exist")
    assert 93 in vlans(s) and not {90, 91, 92} & set(vlans(s))


@pytest.mark.parametrize("arg, error", [
    ("10,abc", "% Invalid VLAN ID: '10,abc'"),
    ("20-10", "% Invalid VLAN range 20-10: the first VLAN must be the lower"),
    ("10,5000", "% VLAN ID must be 1-4094, got 5000"),
])
def test_bad_lists_create_nothing(s, arg, error):
    before = set(vlans(s))
    assert s.execute(f"vlan {arg}") == error
    assert set(vlans(s)) == before
    assert s.prompt().endswith("(config)#")

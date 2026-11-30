"""
Terminal lines in the running-config, and CDP running on lab time.

    R1 Gi0/0 ── Fa0/1 SW1 Fa0/2 ── Fa0/1 SW2
                      SW1 Fa0/3 ── PC1

Lines: IOS prints "line con 0", "line aux 0" (routers only: a Catalyst 2960
has no AUX port) and the vty blocks last, just before "end".

CDP: the app lets lab time pass on every request (advance_time); switch and
router ports advertise when they come up and then every "cdp timer" seconds.
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.cli.engine import CLIMode
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def _switch(i: int) -> Device:
    sw = Device(id=f"sw{i}", model=DeviceModel.SWITCH, hostname=f"SW{i}")
    for n in range(1, 5):
        sw.add_interface(Interface(name=f"FastEthernet0/{n}",
                                   mac=MACAddress(f"aa:00:00:00:0{i}:{n:02x}")))
    return sw


@pytest.fixture()
def lab():
    topo = Topology()
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    r1.supports_svi = r1.supports_l3_routing = True
    for n in range(2):
        r1.add_interface(Interface(name=f"GigabitEthernet0/{n}",
                                   mac=MACAddress(f"aa:bb:cc:00:01:{n:02x}")))
    pc = Device(id="pc1", model=DeviceModel.HOST, hostname="PC1")
    pc.add_interface(Interface(name="FastEthernet0", mac=MACAddress("00:50:79:66:68:01")))
    devices = [r1, _switch(1), _switch(2), pc]
    for d in devices:
        topo.add_device(d)
    links = [("r1", "GigabitEthernet0/0", "sw1", "FastEthernet0/1"),
             ("sw1", "FastEthernet0/2", "sw2", "FastEthernet0/1"),
             ("pc1", "FastEthernet0", "sw1", "FastEthernet0/3")]
    for n, (a, ia, b, ib) in enumerate(links):
        topo.add_link(Link(id=f"l{n}", endpoint_a=(a, ia), endpoint_b=(b, ib)))
    sim = Simulation(topo, seed=1)
    s = {d.id: CLISession(device_id=d.id, simulation=sim) for d in devices if d.id != "pc1"}
    for sess in s.values():
        sess.execute("enable")
    return sim, s


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _tail(running: str) -> list[str]:
    """The running-config from the first line block to the end."""
    lines = running.splitlines()
    return lines[lines.index("line con 0"):]


# ---------------------------------------------------------------------------
# Lines
# ---------------------------------------------------------------------------

def test_switch_lines_close_the_config_without_aux(lab):
    sim, s = lab
    run = s["sw1"].execute("show running-config")
    assert _tail(run) == ["line con 0", "line vty 0 4", " login",
                          "line vty 5 15", " login", "!", "end"]
    assert "line aux 0" not in run


def test_router_has_an_aux_line(lab):
    sim, s = lab
    assert _tail(s["r1"].execute("show running-config")) == [
        "line con 0", "line aux 0", "line vty 0 4", " login",
        "line vty 5 15", " login", "!", "end"]


def test_line_aux_is_rejected_on_a_switch(lab):
    sim, s = lab
    out = _cfg(s["sw1"], "line aux 0")[0]
    assert out.endswith("% Invalid input detected at '^' marker.")
    assert _cfg(s["r1"], "line aux 0")[0] == ""


def test_line_settings_in_ios_order(lab):
    sim, s = lab
    _cfg(s["sw1"], "line con 0", "logging synchronous", "exec-timeout 0 0",
         "password cisco", "login",
         "line vty 0 15", "login local", "transport input ssh")
    tail = _tail(s["sw1"].execute("show running-config"))
    con = tail[:tail.index("line vty 0 4")]
    assert con[0] == "line con 0" and con[1] == " exec-timeout 0 0"
    assert con[2].startswith(" password 7 ")
    assert con[3:] == [" logging synchronous", " login"]
    # vty 0 4 and 5 15 stay separate blocks, as on IOS
    assert tail[tail.index("line vty 0 4"):] == [
        "line vty 0 4", " login local", " transport input ssh",
        "line vty 5 15", " login local", " transport input ssh", "!", "end"]


def test_no_doubled_bang_between_interfaces(lab):
    sim, s = lab
    assert "!\n!" not in s["sw1"].execute("show running-config")
    assert "!\n!" not in s["r1"].execute("show running-config")


def test_login_local_without_users_locks_the_console(lab):
    """Real IOS behaviour: there is no user to log in as."""
    sim, s = lab
    _cfg(s["sw1"], "line con 0", "login local")
    sess = s["sw1"]
    assert "Press RETURN" in sess.execute("exit")
    assert "User Access Verification" in sess.execute("")
    sess.execute("admin")
    assert sess.execute("12345").startswith("% Login invalid")
    assert sess.pending_input == "login_user"


def test_login_local_with_a_user_logs_in(lab):
    sim, s = lab
    _cfg(s["sw1"], "username admin privilege 15 secret cisco", "line con 0", "login local")
    sess = s["sw1"]
    sess.execute("exit")
    sess.execute("")
    sess.execute("admin")
    assert sess.execute("cisco") == ""
    assert sess.mode == CLIMode.PRIV_EXEC


# ---------------------------------------------------------------------------
# CDP
# ---------------------------------------------------------------------------

def _neighbors(sess: CLISession) -> list[list[str]]:
    out = sess.execute("show cdp neighbors").splitlines()
    rows = out[out.index(next(l for l in out if l.startswith("Device ID"))) + 1:]
    return [r.split() for r in rows if r and not r.startswith("Total")]


def test_cdp_neighbours_appear_once_lab_time_passes(lab):
    sim, s = lab
    assert _neighbors(s["sw1"]) == []
    sim.advance_time(1)
    assert _neighbors(s["sw1"]) == [
        ["R1", "Fas", "0/1", "180", "R", "CISCO2911/K9", "Gig", "0/0"],
        ["SW2", "Fas", "0/2", "180", "S", "I", "WS-C2960-24TT-L", "Fas", "0/1"],
    ]
    assert _neighbors(s["r1"])[0][:4] == ["SW1", "Gig", "0/0", "180"]
    assert "Total cdp entries displayed : 2" in s["sw1"].execute("show cdp neighbors")


def test_pcs_do_not_run_cdp(lab):
    sim, s = lab
    sim.advance_time(1)
    assert all(row[0] != "PC1" for row in _neighbors(s["sw1"]))


def test_holdtime_counts_down_and_refreshes(lab):
    sim, s = lab
    sim.advance_time(1)
    sim.advance_time(45)
    assert _neighbors(s["r1"])[0][3] == "135"
    sim.advance_time(15)                     # 60 s since the last advertisement
    assert _neighbors(s["r1"])[0][3] == "180"


def test_neighbour_expires_after_holdtime(lab):
    sim, s = lab
    sim.advance_time(1)
    _cfg(s["sw1"], "interface fa0/1", "no cdp enable")
    # SW1 stops advertising to R1 at once and drops its own entry for R1
    sim.advance_time(1)
    assert [r[0] for r in _neighbors(s["sw1"])] == ["SW2"]
    sim.advance_time(170)
    assert _neighbors(s["r1"])[0][0] == "SW1"
    sim.advance_time(20)                      # 190 s > holdtime 180
    assert _neighbors(s["r1"]) == []


def test_shutdown_drops_the_neighbour_on_both_ends(lab):
    sim, s = lab
    sim.advance_time(1)
    _cfg(s["sw1"], "interface fa0/2", "shutdown")
    sim.advance_time(1)
    assert [r[0] for r in _neighbors(s["sw1"])] == ["R1"]
    assert _neighbors(s["sw2"]) == []
    _cfg(s["sw1"], "interface fa0/2", "no shutdown")
    sim.advance_time(1)
    assert [r[0] for r in _neighbors(s["sw2"])] == ["SW1"]


def test_no_cdp_run_clears_and_stops(lab):
    sim, s = lab
    sim.advance_time(1)
    _cfg(s["sw2"], "no cdp run")
    assert s["sw2"].execute("show cdp neighbors") == "% CDP is disabled."
    sim.advance_time(1)
    assert [r[0] for r in _neighbors(s["sw1"])] == ["R1", "SW2"]   # until holdtime
    _cfg(s["sw2"], "cdp run")
    sim.advance_time(1)                       # SW2 advertises at once...
    assert _neighbors(s["sw1"])[1][:4] == ["SW2", "Fas", "0/2", "180"]
    assert _neighbors(s["sw2"]) == []         # ...but hears SW1 at its next hello
    sim.advance_time(60)
    assert [r[0] for r in _neighbors(s["sw2"])] == ["SW1"]


def test_cdp_uses_the_current_hostname(lab):
    sim, s = lab
    _cfg(s["sw2"], "hostname CORE")
    sim.advance_time(1)
    assert [r[0] for r in _neighbors(s["sw1"])] == ["R1", "CORE"]


def test_cdp_timer_sets_the_advertisement_interval(lab):
    sim, s = lab
    _cfg(s["r1"], "cdp timer 5")
    sim.advance_time(1)
    sim.advance_time(4)
    assert _neighbors(s["sw1"])[0][3] == "176"
    sim.advance_time(1)                       # 5 s: R1 advertises again
    assert _neighbors(s["sw1"])[0][3] == "180"


def test_show_cdp_neighbors_detail_holdtime(lab):
    sim, s = lab
    sim.advance_time(1)
    sim.advance_time(30)
    out = s["sw2"].execute("show cdp neighbors detail")
    assert "Device ID: SW1" in out and "Holdtime : 150 sec" in out

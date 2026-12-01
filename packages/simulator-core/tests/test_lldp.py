"""
LLDP on switches and routers, on lab time.

    R1 Gi0/0 ── Fa0/1 SW1 Fa0/2 ── Fa0/1 SW2
                      SW1 Fa0/3 ── PC1

LLDP is off until "lldp run"; then ports advertise when they come up and
every "lldp timer" seconds, and entries age out after their holdtime.
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


@pytest.fixture()
def lab():
    topo = Topology()
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    r1.supports_svi = r1.supports_l3_routing = True
    r1.add_interface(Interface(name="GigabitEthernet0/0", mac=MACAddress("aa:bb:cc:00:01:00")))
    topo.add_device(r1)
    for i in (1, 2):
        sw = Device(id=f"sw{i}", model=DeviceModel.SWITCH, hostname=f"SW{i}")
        sw.supports_svi = True
        for n in range(1, 4):
            sw.add_interface(Interface(name=f"FastEthernet0/{n}", mac=MACAddress(f"00:19:e8:6a:0{i}:{n:02x}")))
        sw.add_interface(Interface(name="Vlan1", mac=MACAddress(f"00:19:e8:6a:0{i}:ff")))
        topo.add_device(sw)
    pc = Device(id="pc1", model=DeviceModel.HOST, hostname="PC1")
    pc.add_interface(Interface(name="eth0", mac=MACAddress("00:50:79:66:68:01")))
    topo.add_device(pc)
    for n, (a, ia, b, ib) in enumerate([
        ("r1", "GigabitEthernet0/0", "sw1", "FastEthernet0/1"),
        ("sw1", "FastEthernet0/2", "sw2", "FastEthernet0/1"),
        ("pc1", "eth0", "sw1", "FastEthernet0/3"),
    ]):
        topo.add_link(Link(id=f"l{n}", endpoint_a=(a, ia), endpoint_b=(b, ib)))
    sim = Simulation(topo, seed=1)
    s = {d: CLISession(device_id=d, simulation=sim) for d in ("r1", "sw1", "sw2")}
    for sess in s.values():
        sess.execute("enable")
    _cfg(s["r1"], "interface g0/0", "ip address 192.168.1.1 255.255.255.0", "no shutdown")
    _cfg(s["sw1"], "interface vlan 1", "ip address 192.168.1.2 255.255.255.0", "no shutdown")
    return sim, s


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _run_everywhere(s) -> None:
    for sess in s.values():
        _cfg(sess, "lldp run")


def _neighbors(sess: CLISession) -> list[list[str]]:
    out = sess.execute("show lldp neighbors").splitlines()
    start = next(i for i, l in enumerate(out) if l.startswith("Device ID")) + 1
    return [l.split() for l in out[start:] if l and not l.startswith("Total")]


def test_lldp_is_off_until_lldp_run(lab):
    sim, s = lab
    sim.advance_time(60)
    assert s["sw1"].execute("show lldp neighbors") == "% LLDP is not enabled"
    assert s["sw1"].execute("show lldp") == "% LLDP is not enabled"
    _cfg(s["sw1"], "lldp run")
    sim.advance_time(1)
    assert _neighbors(s["sw1"]) == []          # the others do not send yet
    assert "Status: ACTIVE" in s["sw1"].execute("show lldp")


def test_neighbours_on_switches_and_routers(lab):
    sim, s = lab
    _run_everywhere(s)
    sim.advance_time(1)
    assert _neighbors(s["sw1"]) == [["R1", "Fa0/1", "120", "R", "Gi0/0"],
                                    ["SW2", "Fa0/2", "120", "B", "Fa0/1"]]
    assert _neighbors(s["r1"]) == [["SW1", "Gi0/0", "120", "B", "Fa0/1"]]
    assert "Total entries displayed: 2" in s["sw1"].execute("show lldp neighbors")
    assert all(row[0] != "PC1" for row in _neighbors(s["sw1"]))


def test_neighbors_detail(lab):
    sim, s = lab
    _run_everywhere(s)
    sim.advance_time(1)
    out = s["r1"].execute("show lldp neighbors detail")
    assert "Local Intf: Gi0/0" in out
    assert "Chassis id: 0019.e86a.0101" in out
    assert "Port id: Fa0/1" in out and "Port Description: FastEthernet0/1" in out
    assert "System Name: SW1" in out and "C2960 Software" in out
    assert "System Capabilities: B" in out and "    IP: 192.168.1.2" in out


def test_holdtime_counts_down_refreshes_and_ages_out(lab):
    sim, s = lab
    _run_everywhere(s)
    sim.advance_time(1)
    sim.advance_time(20)
    assert _neighbors(s["r1"])[0][2] == "100"
    sim.advance_time(10)                        # 30 s: SW1 advertises again
    assert _neighbors(s["r1"])[0][2] == "120"
    _cfg(s["sw1"], "interface fa0/1", "no lldp transmit")
    sim.advance_time(100)
    assert _neighbors(s["r1"])[0][0] == "SW1"   # still within its holdtime
    sim.advance_time(30)
    assert _neighbors(s["r1"]) == []
    assert "Total entries aged: 1" in s["r1"].execute("show lldp traffic")


def test_no_lldp_receive_forgets_at_once(lab):
    sim, s = lab
    _run_everywhere(s)
    sim.advance_time(1)
    _cfg(s["sw1"], "interface fa0/2", "no lldp receive")
    sim.advance_time(1)
    assert [r[0] for r in _neighbors(s["sw1"])] == ["R1"]
    out = s["sw1"].execute("show lldp interface fa0/2")
    assert "Tx: enabled" in out and "Rx: disabled" in out


def test_no_lldp_run_clears_the_table(lab):
    sim, s = lab
    _run_everywhere(s)
    sim.advance_time(1)
    _cfg(s["sw2"], "no lldp run")
    assert s["sw2"].execute("show lldp neighbors") == "% LLDP is not enabled"
    _cfg(s["sw2"], "lldp run")
    sim.advance_time(1)
    assert _neighbors(s["sw2"]) == []           # SW1 sends again at its next timer
    sim.advance_time(30)
    assert [r[0] for r in _neighbors(s["sw2"])] == ["SW1"]


def test_timer_and_holdtime(lab):
    sim, s = lab
    _run_everywhere(s)
    out = _cfg(s["sw1"], "lldp timer 10", "lldp holdtime 40", "lldp timer 2")
    assert out[2].endswith("% Invalid input detected at '^' marker.")
    sim.advance_time(1)
    assert _neighbors(s["r1"])[0][2] == "40"
    sim.advance_time(9)
    assert _neighbors(s["r1"])[0][2] == "31"
    sim.advance_time(1)                          # 10 s: advertised again
    assert _neighbors(s["r1"])[0][2] == "40"
    assert "LLDP advertisements are sent every 10 seconds" in s["sw1"].execute("show lldp")


def test_running_config(lab):
    sim, s = lab
    _cfg(s["sw1"], "lldp run", "lldp timer 10", "lldp holdtime 40",
         "interface fa0/3", "no lldp transmit", "no lldp receive")
    run = s["sw1"].execute("show running-config")
    assert "lldp holdtime 40\nlldp timer 10\nlldp run" in run
    assert "interface FastEthernet0/3\n no lldp transmit\n no lldp receive\n!" in run
    _cfg(s["sw1"], "no lldp timer", "no lldp holdtime", "interface fa0/3", "lldp transmit", "lldp receive")
    run = s["sw1"].execute("show running-config")
    assert "lldp timer" not in run and "no lldp" not in run and "lldp run" in run
    assert "lldp" not in s["sw2"].execute("show running-config")


def test_clear_table_and_counters(lab):
    sim, s = lab
    _run_everywhere(s)
    sim.advance_time(1)
    # Fa0/1, Fa0/2 and Fa0/3 (towards PC1, which does not run LLDP)
    assert "Total frames out: 3" in s["sw1"].execute("show lldp traffic")
    s["sw1"].execute("clear lldp table")
    assert _neighbors(s["sw1"]) == []
    s["sw1"].execute("clear lldp counters")
    assert "Total frames out: 0" in s["sw1"].execute("show lldp traffic")


def test_hostname_change_is_advertised(lab):
    sim, s = lab
    _run_everywhere(s)
    _cfg(s["sw2"], "hostname CORE")
    sim.advance_time(1)
    assert [r[0] for r in _neighbors(s["sw1"])] == ["R1", "CORE"]


def test_lldp_settings_load_back_from_a_saved_config(lab):
    from simulator_core.startup import load_config_text
    sim, s = lab
    _cfg(s["sw1"], "lldp run", "lldp timer 10", "interface fa0/3", "no lldp transmit")
    saved = s["sw1"].execute("show running-config")
    assert load_config_text(sim, "sw2", saved) == []
    lldp = sim.get_switch("sw2").lldp
    assert lldp.enabled and lldp.timer == 10
    assert not sim.topology.devices["sw2"].interfaces["FastEthernet0/3"].lldp_transmit

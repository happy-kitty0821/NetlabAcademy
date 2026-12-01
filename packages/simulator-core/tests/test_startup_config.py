"""
Devices keep their saved configuration between runs of a lab.

    R1 Gi0/0 ── Fa0/1 SW1 Fa0/2 ── PC1
       Gi0/1 ── SRV1               Fa0/3 ── PC2

A run is configured and saved with "write memory"; lab_state reads what
each device keeps, and a fresh simulation of the same topology boots from
it (apply_lab_state).  The running-config after the boot must be the one
that was saved, line for line.
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.startup import apply_lab_state, lab_state, load_config_text, renew_dhcp_clients
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def _topology() -> Topology:
    topo = Topology()
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    r1.supports_svi = r1.supports_l3_routing = True
    for n in range(2):
        r1.add_interface(Interface(name=f"GigabitEthernet0/{n}", mac=MACAddress(f"aa:bb:cc:00:01:{n:02x}")))
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    sw.supports_svi = True
    for n in range(1, 5):
        sw.add_interface(Interface(name=f"FastEthernet0/{n}", mac=MACAddress(f"aa:00:00:00:01:{n:02x}")))
    sw.add_interface(Interface(name="Vlan1", mac=MACAddress("aa:00:00:00:01:ff")))
    srv = Device(id="srv1", model=DeviceModel.HOST, hostname="SRV1")
    srv.is_server = True
    srv_if = Interface(name="eth0", mac=MACAddress("00:50:79:66:68:a1"))
    srv_if.set_ip("10.0.0.100/24")
    srv_if.set_gateway("10.0.0.1")
    srv.add_interface(srv_if)
    devices = [r1, sw, srv]
    for n in (1, 2):
        pc = Device(id=f"pc{n}", model=DeviceModel.HOST, hostname=f"PC{n}")
        pc.add_interface(Interface(name="eth0", mac=MACAddress(f"00:50:79:66:68:0{n}")))
        devices.append(pc)
    for d in devices:
        topo.add_device(d)
    links = [("r1", "GigabitEthernet0/0", "sw1", "FastEthernet0/1"),
             ("r1", "GigabitEthernet0/1", "srv1", "eth0"),
             ("pc1", "eth0", "sw1", "FastEthernet0/2"),
             ("pc2", "eth0", "sw1", "FastEthernet0/3")]
    for n, (a, ia, b, ib) in enumerate(links):
        topo.add_link(Link(id=f"l{n}", endpoint_a=(a, ia), endpoint_b=(b, ib)))
    return topo


def _sessions(sim: Simulation, booted: bool = False) -> dict[str, CLISession]:
    """Consoles in privileged EXEC; a booted run has the saved passwords."""
    s = {d: CLISession(device_id=d, simulation=sim) for d in ("r1", "sw1", "pc1", "pc2")}
    if booted and sim.topology.devices["r1"].config.console_line.login_local:
        for line in ("", "admin", "cisco"):         # line con 0 / login local
            s["r1"].execute(line)
    else:
        s["r1"].execute("enable")
    s["sw1"].execute("enable")
    if booted:
        s["sw1"].execute("sw-secret")
    return s


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


ROUTER_CONFIG = (
    "hostname EDGE", "enable secret class", "username admin privilege 15 secret cisco",
    "service password-encryption", "enable password backup", "no ip domain-lookup",
    "banner motd #Authorized access only#", "logging host 10.0.0.100", "logging trap warnings",
    "ip dhcp excluded-address 192.168.10.1 192.168.10.10",
    "ip dhcp pool LAN", "network 192.168.10.0 255.255.255.0", "default-router 192.168.10.1",
    "dns-server 10.0.0.100", "exit",
    "interface g0/0", "ip address 192.168.10.1 255.255.255.0", "exit",
    "interface g0/1", "ip address 10.0.0.1 255.255.255.0", "exit",
    "ip route 172.16.0.0 255.255.0.0 10.0.0.100",
    "line con 0", "logging synchronous", "exec-timeout 0 0", "login local",
    "line vty 0 4", "password remote", "login", "transport input ssh",
)

SWITCH_CONFIG = (
    "hostname ACCESS", "enable secret sw-secret",
    "vlan 10", "name USERS", "vlan 20", "name SERVERS", "shutdown", "exit",
    "interface fa0/2", "switchport mode access", "switchport access vlan 10",
    "switchport port-security", "switchport port-security maximum 2",
    "switchport port-security violation restrict", "spanning-tree portfast", "exit",
    "interface fa0/3", "switchport mode access", "switchport access vlan 10", "exit",
    "interface fa0/1", "switchport mode access", "switchport access vlan 10", "exit",
    "interface fa0/4", "shutdown", "exit",
    "interface vlan 1", "ip address 192.168.10.2 255.255.255.0", "no shutdown", "exit",
    "ip default-gateway 192.168.10.1",
    "ip dhcp snooping", "ip dhcp snooping vlan 10", "no ip dhcp snooping information option",
    "interface fa0/1", "ip dhcp snooping trust", "exit",
    "spanning-tree vlan 10 priority 4096",
)


@pytest.fixture()
def saved():
    """A run with configured, saved devices; returns (sim, sessions, lab states)."""
    sim = Simulation(_topology(), seed=7)
    s = _sessions(sim)
    assert all(not o.startswith("%") for o in _cfg(s["r1"], *ROUTER_CONFIG))
    assert all(not o.startswith("%") for o in _cfg(s["sw1"], *SWITCH_CONFIG))
    assert s["r1"].execute("write memory").endswith("[OK]")
    assert s["sw1"].execute("write memory").endswith("[OK]")
    sim.get_host("srv1").services.configure({
        "dhcp": {"enabled": True, "pools": [{"name": "SRV", "network": "10.0.0.0",
                                             "mask": "255.255.255.0", "default_router": "10.0.0.1",
                                             "dns_server": "", "domain_name": "", "start": "10.0.0.50",
                                             "max_users": 5}]},
        "dns": {"enabled": True, "records": [{"name": "www.lab.local", "address": "10.0.0.100"}]},
        "syslog": {"enabled": True},
    })
    s["pc1"].execute("ipconfig /renew")
    s["pc2"].execute("ipconfig 192.168.10.30 255.255.255.0 192.168.10.1")
    s["pc2"].execute("ipconfig /dns 10.0.0.100")
    states = {d: lab_state(sim, d) for d in sim.topology.devices}
    return sim, s, states


def _boot(states: dict, topology: Topology | None = None) -> tuple[Simulation, dict, dict]:
    """A new run of the lab, every device booted from what it kept."""
    topo = topology or _topology()
    # PCs keep their addresses in the lab document (the topology itself).
    for dev_id in ("pc1", "pc2"):
        st = states[dev_id]
        iface = topo.devices[dev_id].interfaces["eth0"]
        if st["ip"] and not st["dhcp"]:
            iface.set_ip(st["ip"])
            iface.set_gateway(st["gateway"])
        iface.dns_server = st["dns"]
    sim = Simulation(topo, seed=7)
    errors = {d: apply_lab_state(sim, d, states[d]) for d in states}
    renew_dhcp_clients(sim, [d for d in ("pc1", "pc2") if states[d]["dhcp"]])
    return sim, _sessions(sim, booted=True), errors


def _running(session: CLISession) -> str:
    return session.execute("show running-config")


def test_saved_configs_boot_back_line_for_line(saved):
    sim, s, states = saved
    before = {d: _running(s[d]) for d in ("r1", "sw1")}
    sim2, s2, errors = _boot(states)
    assert errors == {d: [] for d in states}, errors
    for d in ("r1", "sw1"):
        assert _running(s2[d]) == before[d]


def test_passwords_and_logins_still_work(saved):
    sim, s, states = saved
    sim2, s2, _ = _boot(states)
    # _sessions logged in: console "login local" as admin (privilege 15)
    # and SW1's enable secret
    assert s2["r1"].mode.name == "PRIV_EXEC"
    assert s2["sw1"].mode.name == "PRIV_EXEC"
    r1 = s2["r1"]
    r1.execute("exit")
    r1.execute("")
    r1.execute("admin")
    assert r1.execute("wrong").startswith("% Login invalid")


def test_show_startup_config_and_unsaved_changes(saved):
    sim, s, states = saved
    _cfg(s["r1"], "hostname NOT-SAVED")
    states = {**states, "r1": lab_state(sim, "r1")}
    sim2, s2, _ = _boot(states)
    run = _running(s2["r1"])
    assert "hostname EDGE" in run and "NOT-SAVED" not in run
    assert "hostname EDGE" in s2["r1"].execute("show startup-config")


def test_switch_vlans_and_shutdown_ports(saved):
    sim, s, states = saved
    sim2, s2, _ = _boot(states)
    vlans = s2["sw1"].execute("show vlan brief")
    assert "USERS" in vlans and "SERVERS" in vlans and "act/lshut" in vlans
    ports = sim2.topology.devices["sw1"].interfaces
    assert ports["FastEthernet0/4"].admin_state.name == "DOWN"
    assert ports["FastEthernet0/2"].vlan == 10


def test_router_interfaces_come_up_and_route(saved):
    sim, s, states = saved
    sim2, s2, _ = _boot(states)
    g0 = sim2.topology.devices["r1"].interfaces["GigabitEthernet0/0"]
    assert g0.admin_state.name == "UP" and str(g0.ip_config) == "192.168.10.1/24"
    assert "Success rate is 100 percent" in s2["pc2"].execute("ping 10.0.0.100")


def test_server_services_and_pcs(saved):
    sim, s, states = saved
    assert states["pc1"]["dhcp"] is True and states["pc2"]["ip"] == "192.168.10.30/24"
    sim2, s2, _ = _boot(states)
    svc = sim2.get_host("srv1").services
    assert svc.dhcp.enabled and list(svc.dhcp.pools) == ["SRV"]
    assert svc.resolve("www.lab.local") is not None and svc.syslog_enabled
    # PC1 used DHCP (from R1's pool): it asks again at boot
    pc1 = sim2.topology.devices["pc1"].interfaces["eth0"]
    assert pc1.ip_config is not None and str(pc1.ip_config.address).startswith("192.168.10.")
    assert "Address:  10.0.0.100" in s2["pc2"].execute("nslookup www.lab.local")


def test_a_device_with_nothing_saved_boots_unconfigured(saved):
    sim, s, states = saved
    states = {**states, "r1": {"startup_config": None, "config_register": 0x2102}}
    sim2, s2, _ = _boot(states)
    assert "hostname R1" in _running(s2["r1"])
    assert s2["r1"].execute("show startup-config") == "startup-config is not present"


def test_config_register_0x2142_ignores_the_startup_config(saved):
    sim, s, states = saved
    states = {**states, "r1": {**states["r1"], "config_register": 0x2142}}
    sim2, s2, _ = _boot(states)
    assert "hostname R1" in _running(s2["r1"])                     # not loaded
    assert "hostname EDGE" in s2["r1"].execute("show startup-config")   # but kept


def test_bad_lines_are_reported(saved):
    sim, s, states = saved
    errors = load_config_text(sim, "r1", "hostname OK\nfrobnicate now\ninterface g0/0\n bogus line\n")
    assert len(errors) == 2 and errors[0].startswith("frobnicate now: %")
    assert sim.topology.devices["r1"].hostname == "OK"


def test_encrypted_secrets_are_checked(saved):
    sim, s, states = saved
    out = _cfg(s["r1"], "enable secret 5 not-a-hash", "enable secret 5 $1$nlab$" + "a" * 64)
    assert out[0].startswith("ERROR: The secret you entered is not a valid encrypted secret")
    assert out[1] == ""
    run = _running(s["r1"])
    assert "enable secret 5 $1$nlab$" + "a" * 64 in run

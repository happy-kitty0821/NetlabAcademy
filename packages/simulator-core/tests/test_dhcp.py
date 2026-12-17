"""
DHCP: the router's server (ip dhcp pool / excluded-address), the relay
agent (ip helper-address) and the PC client (ipconfig /renew, /release).

    R2 (server) Gi0/1 ── Gi0/1 R1 Gi0/0 ── Fa0/1 SW1 Fa0/2 ── PC1
                                                    Fa0/3 ── PC2
                                                    Fa0/4 ── PC3

R1 Gi0/0 is 192.168.10.1/24.  Most tests give R1 the pool itself; the relay
tests put it on R2 and point R1 at it with "ip helper-address 10.0.0.2".
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.frames import DHCPMessage
from simulator_core.l3.dhcp import DHCPServer
from simulator_core.serialisation import trace_from_json, trace_to_json
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def _router(i: int) -> Device:
    r = Device(id=f"r{i}", model=DeviceModel.ROUTER, hostname=f"R{i}")
    r.supports_svi = r.supports_l3_routing = True
    for n in range(2):
        r.add_interface(Interface(name=f"GigabitEthernet0/{n}",
                                  mac=MACAddress(f"aa:bb:cc:00:0{i}:{n:02x}")))
    return r


@pytest.fixture()
def lab():
    topo = Topology()
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    for i in range(1, 9):
        sw.add_interface(Interface(name=f"FastEthernet0/{i}", mac=MACAddress(f"aa:00:00:00:01:{i:02x}")))
    devices = [_router(1), _router(2), sw]
    for n in (1, 2, 3):
        pc = Device(id=f"pc{n}", model=DeviceModel.HOST, hostname=f"PC{n}")
        pc.add_interface(Interface(name="FastEthernet0", mac=MACAddress(f"00:50:79:66:68:0{n}")))
        devices.append(pc)
    for d in devices:
        topo.add_device(d)
    links = [("r1", "GigabitEthernet0/0", "sw1", "FastEthernet0/1"),
             ("r1", "GigabitEthernet0/1", "r2", "GigabitEthernet0/1"),
             ("pc1", "FastEthernet0", "sw1", "FastEthernet0/2"),
             ("pc2", "FastEthernet0", "sw1", "FastEthernet0/3"),
             ("pc3", "FastEthernet0", "sw1", "FastEthernet0/4")]
    for n, (a, ia, b, ib) in enumerate(links):
        topo.add_link(Link(id=f"l{n}", endpoint_a=(a, ia), endpoint_b=(b, ib)))
    sim = Simulation(topo, seed=3)
    s = {d.id: CLISession(device_id=d.id, simulation=sim) for d in devices}
    for dev in ("r1", "r2", "sw1"):
        s[dev].execute("enable")
    _cfg(s["r1"], "interface g0/0", "ip address 192.168.10.1 255.255.255.0",
         "interface g0/1", "ip address 10.0.0.1 255.255.255.252")
    _cfg(s["r2"], "interface g0/1", "ip address 10.0.0.2 255.255.255.252", "exit",
         "ip route 192.168.10.0 255.255.255.0 10.0.0.1")
    return sim, s


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _pool(session: CLISession, name="LAN", network="192.168.10.0 255.255.255.0",
          gateway="192.168.10.1", exclude="192.168.10.1 192.168.10.10", extra=()):
    lines = [f"ip dhcp excluded-address {exclude}"] if exclude else []
    lines += [f"ip dhcp pool {name}", f"network {network}"]
    if gateway:
        lines.append(f"default-router {gateway}")
    lines += list(extra)
    return _cfg(session, *lines)


def _addr(sim, pc: str):
    iface = sim.topology.devices[pc].interfaces["FastEthernet0"]
    return (str(iface.ip_config) if iface.ip_config else None), iface.default_gateway


# ---------------------------------------------------------------------------
# Local server
# ---------------------------------------------------------------------------

def test_pc_gets_the_first_free_address_and_a_gateway(lab):
    sim, s = lab
    assert _pool(s["r1"]) == [""] * 4
    out = s["pc1"].execute("ipconfig /renew")
    assert "IP Address......................: 192.168.10.11" in out
    assert "Default Gateway.................: 192.168.10.1" in out
    assert _addr(sim, "pc1") == ("192.168.10.11/24", "192.168.10.1")
    assert "Success rate is 100 percent" in s["pc1"].execute("ping 192.168.10.1")


def test_each_client_gets_its_own_address_and_keeps_it(lab):
    sim, s = lab
    _pool(s["r1"])
    for pc in ("pc1", "pc2", "pc3"):
        s[pc].execute("ipconfig /renew")
    assert [_addr(sim, pc)[0] for pc in ("pc1", "pc2", "pc3")] == [
        "192.168.10.11/24", "192.168.10.12/24", "192.168.10.13/24"]
    # Renewing keeps the binding.
    s["pc2"].execute("ipconfig /renew")
    assert _addr(sim, "pc2")[0] == "192.168.10.12/24"
    binding = s["r1"].execute("show ip dhcp binding")
    assert "192.168.10.12       0100.5079.6668.02" in binding
    assert binding.count("Automatic") == 3
    assert "Success rate is 100 percent" in s["pc1"].execute("ping 192.168.10.13")


def test_address_in_use_is_skipped_and_logged_as_a_conflict(lab):
    sim, s = lab
    # No excluded addresses: .1 is the router itself, .2 a static PC.
    s["pc3"].execute("ipconfig 192.168.10.2 255.255.255.0 192.168.10.1")
    _pool(s["r1"], exclude=None)
    s["pc1"].execute("ipconfig /renew")
    assert _addr(sim, "pc1")[0] == "192.168.10.3/24"
    conflicts = s["r1"].execute("show ip dhcp conflict")
    assert "192.168.10.1      Ping" in conflicts
    assert "192.168.10.2      Ping" in conflicts
    s["r1"].execute("clear ip dhcp conflict *")
    assert "192.168.10." not in s["r1"].execute("show ip dhcp conflict")


def test_pool_exhausted(lab):
    sim, s = lab
    _pool(s["r1"], network="192.168.10.0 255.255.255.252", exclude=None)   # .1 is R1, .2 free
    assert "192.168.10.2" in s["pc1"].execute("ipconfig /renew")
    assert s["pc2"].execute("ipconfig /renew") == "DHCP request failed. "
    assert _addr(sim, "pc2")[0].startswith("169.254.")      # it helps itself (test_autoconfig.py)


def test_no_pool_for_the_subnet_fails(lab):
    sim, s = lab
    _pool(s["r1"], network="172.16.0.0 255.255.0.0", gateway=None, exclude=None)
    assert s["pc1"].execute("ipconfig /renew") == "DHCP request failed. "


def test_no_service_dhcp_stops_the_server(lab):
    sim, s = lab
    _pool(s["r1"])
    _cfg(s["r1"], "no service dhcp")
    assert s["pc1"].execute("ipconfig /renew") == "DHCP request failed. "
    assert "no service dhcp" in s["r1"].execute("show running-config")
    _cfg(s["r1"], "service dhcp")
    assert "192.168.10.11" in s["pc1"].execute("ipconfig /renew")


def test_release_returns_the_address(lab):
    sim, s = lab
    _pool(s["r1"])
    s["pc1"].execute("ipconfig /renew")
    out = s["pc1"].execute("ipconfig /release")
    assert "IP Address......................: 0.0.0.0" in out
    assert _addr(sim, "pc1") == (None, None)
    assert "192.168.10.11" not in s["r1"].execute("show ip dhcp binding")
    assert "no adapter" in s["pc1"].execute("ipconfig /release")


def test_ipconfig_all_and_static_turns_dhcp_off(lab):
    sim, s = lab
    _pool(s["r1"], extra=("dns-server 8.8.8.8 1.1.1.1", "domain-name lab.local", "lease infinite"))
    s["pc1"].execute("ipconfig /renew")
    out = s["pc1"].execute("ipconfig /all")
    assert "DHCP Enabled....................: Yes" in out
    assert "DHCP Server.....................: 192.168.10.1" in out
    assert "DNS Servers.....................: 8.8.8.8, 1.1.1.1" in out
    assert "Connection-specific DNS Suffix..: lab.local" in out
    assert "Lease Expires...................: Infinite" in out
    assert "Physical Address................: 0050.7966.6801" in out
    s["pc1"].execute("ipconfig 192.168.10.50 255.255.255.0")
    assert "DHCP Enabled....................: No" in s["pc1"].execute("ipconfig /all")


def test_lease_expires_on_lab_time(lab):
    sim, s = lab
    _pool(s["r1"], extra=("lease 0 1",))         # one hour
    s["pc1"].execute("ipconfig /renew")
    assert "Mar 01 1993 01:00 AM" in s["r1"].execute("show ip dhcp binding")
    sim.advance_time(3601)
    assert "192.168.10.11" not in s["r1"].execute("show ip dhcp binding")


def test_clear_ip_dhcp_binding(lab):
    sim, s = lab
    _pool(s["r1"])
    s["pc1"].execute("ipconfig /renew")
    s["pc2"].execute("ipconfig /renew")
    s["r1"].execute("clear ip dhcp binding 192.168.10.11")
    out = s["r1"].execute("show ip dhcp binding")
    assert "192.168.10.11" not in out and "192.168.10.12" in out
    s["r1"].execute("clear ip dhcp binding *")
    assert "Automatic" not in s["r1"].execute("show ip dhcp binding")


# ---------------------------------------------------------------------------
# Relay agent
# ---------------------------------------------------------------------------

def test_helper_address_relays_to_a_remote_server(lab):
    sim, s = lab
    _pool(s["r2"])
    # Without a relay the broadcast never reaches R2.
    assert s["pc1"].execute("ipconfig /renew") == "DHCP request failed. "
    _cfg(s["r1"], "interface g0/0", "ip helper-address 10.0.0.2")
    out = s["pc1"].execute("ipconfig /renew")
    assert "192.168.10.11" in out
    assert "DHCP Server.....................: 10.0.0.2" in s["pc1"].execute("ipconfig /all")
    assert "192.168.10.11" in s["r2"].execute("show ip dhcp binding")
    assert "Success rate is 100 percent" in s["pc1"].execute("ping 10.0.0.2")
    assert " ip helper-address 10.0.0.2" in s["r1"].execute("show running-config interface g0/0")
    # Release travels to the server through the relay router.
    s["pc1"].execute("ipconfig /release")
    assert "192.168.10.11" not in s["r2"].execute("show ip dhcp binding")
    _cfg(s["r1"], "interface g0/0", "no ip helper-address 10.0.0.2")
    assert "helper" not in s["r1"].execute("show running-config interface g0/0")


def test_relay_without_a_route_back_fails(lab):
    sim, s = lab
    _pool(s["r2"])
    _cfg(s["r2"], "no ip route 192.168.10.0 255.255.255.0 10.0.0.1")
    _cfg(s["r1"], "interface g0/0", "ip helper-address 10.0.0.2")
    assert s["pc1"].execute("ipconfig /renew") == "DHCP request failed. "


def test_router_on_a_stick_serves_each_vlan_from_its_pool(lab):
    sim, s = lab
    _cfg(s["sw1"], "vlan 10", "vlan 20", "exit",
         "interface FastEthernet0/1", "switchport mode trunk",
         "interface FastEthernet0/2", "switchport access vlan 10",
         "interface FastEthernet0/3", "switchport access vlan 20")
    _cfg(s["r1"], "interface g0/0", "no ip address",
         "interface g0/0.10", "encapsulation dot1Q 10", "ip address 192.168.10.1 255.255.255.0",
         "interface g0/0.20", "encapsulation dot1Q 20", "ip address 192.168.20.1 255.255.255.0")
    _pool(s["r1"], name="V10")
    _pool(s["r1"], name="V20", network="192.168.20.0 255.255.255.0", gateway="192.168.20.1",
          exclude="192.168.20.1 192.168.20.10")
    s["pc1"].execute("ipconfig /renew")
    s["pc2"].execute("ipconfig /renew")
    assert _addr(sim, "pc1") == ("192.168.10.11/24", "192.168.10.1")
    assert _addr(sim, "pc2") == ("192.168.20.11/24", "192.168.20.1")
    assert "Success rate is 100 percent" in s["pc1"].execute("ping 192.168.20.11")


# ---------------------------------------------------------------------------
# CLI and configuration
# ---------------------------------------------------------------------------

def test_running_config_and_removal(lab):
    sim, s = lab
    _pool(s["r1"], extra=("dns-server 8.8.8.8", "domain-name lab.local", "lease 7"))
    _cfg(s["r1"], "ip dhcp excluded-address 192.168.10.200")
    run = s["r1"].execute("show running-config")
    block = ("ip dhcp excluded-address 192.168.10.1 192.168.10.10\n"
             "ip dhcp excluded-address 192.168.10.200\n"
             "!\n"
             "ip dhcp pool LAN\n"
             " network 192.168.10.0 255.255.255.0\n"
             " default-router 192.168.10.1\n"
             " dns-server 8.8.8.8\n"
             " domain-name lab.local\n"
             " lease 7\n"
             "!")
    assert block in run
    _cfg(s["r1"], "no ip dhcp excluded-address 192.168.10.200", "ip dhcp pool LAN",
         "no lease", "no dns-server")
    run = s["r1"].execute("show running-config")
    assert "192.168.10.200" not in run and " lease" not in run and "dns-server" not in run
    _cfg(s["r1"], "no ip dhcp pool LAN")
    assert "ip dhcp pool" not in s["r1"].execute("show running-config")
    assert _cfg(s["r1"], "no ip dhcp pool LAN") == ["%DHCP pool LAN not found"]


def test_dhcp_config_mode_prompt_and_exit(lab):
    sim, s = lab
    r1 = s["r1"]
    r1.execute("configure terminal")
    r1.execute("ip dhcp pool LAN")
    assert r1.prompt() == "R1(dhcp-config)#"
    r1.execute("exit")
    assert r1.prompt() == "R1(config)#"
    r1.execute("ip dhcp pool LAN")
    # A global command typed in the pool leaves pool mode, as on IOS.
    assert r1.execute("interface g0/0") == ""
    assert r1.prompt() == "R1(config-if)#"
    r1.execute("end")
    assert r1.prompt() == "R1#"


def test_bad_arguments(lab):
    sim, s = lab
    out = _cfg(s["r1"], "ip dhcp excluded-address 192.168.10.20 192.168.10.5",
               "ip dhcp pool LAN", "network 192.168.10.0 255.0.255.0", "lease 400")
    assert out[0].startswith("% Invalid IP address range")
    assert out[2].startswith("% Invalid mask")
    assert "Invalid input" in out[3]


def test_dhcp_server_commands_need_a_router(lab):
    sim, s = lab
    assert _cfg(s["sw1"], "ip dhcp pool LAN") == ["% DHCP server and relay are supported on routers only."]


def test_show_ip_dhcp_pool_and_statistics(lab):
    sim, s = lab
    _pool(s["r1"])
    s["pc1"].execute("ipconfig /renew")
    pool = s["r1"].execute("show ip dhcp pool LAN")
    assert "Pool LAN :" in pool
    assert " Leased addresses               : 1" in pool
    assert " Excluded addresses             : 10" in pool
    assert " 192.168.10.12 " in pool                 # next index
    stats = s["r1"].execute("show ip dhcp server statistics")
    assert "DHCPDISCOVER         1" in stats and "DHCPACK              1" in stats


def test_trace_round_trips_with_dhcp_messages(lab):
    sim, s = lab
    _pool(s["r1"])
    s["pc1"].execute("ipconfig /renew")
    data = trace_to_json(sim.trace)
    assert any(e.get("frame", {}).get("payload", {}).get("payload_type") == "dhcp" for e in data)
    back = trace_from_json(data)
    assert trace_to_json(back) == data


# ---------------------------------------------------------------------------
# Server engine
# ---------------------------------------------------------------------------

def test_request_for_an_address_taken_by_another_client_is_naked():
    server = DHCPServer()
    pool = server.pool("LAN")
    pool.network = IPv4Network("10.1.1.0/24")
    me = IPv4Address("10.1.1.1")
    a, b = MACAddress("00:00:00:00:00:0a"), MACAddress("00:00:00:00:00:0b")
    offer = server.handle(DHCPMessage(DHCPMessage.DISCOVER, 1, a), me, me, {me}, frozenset({me}), 0)
    assert offer.msg_type == DHCPMessage.OFFER and offer.yiaddr == IPv4Address("10.1.1.2")
    server.handle(DHCPMessage(DHCPMessage.REQUEST, 1, a, server_id=me, requested_ip=offer.yiaddr),
                  me, me, {me}, frozenset(), 0)
    nak = server.handle(DHCPMessage(DHCPMessage.REQUEST, 2, b, requested_ip=offer.yiaddr),
                        me, me, {me}, frozenset(), 0)
    assert nak.msg_type == DHCPMessage.NAK
    # A request answered for another server's offer is ignored.
    assert server.handle(DHCPMessage(DHCPMessage.REQUEST, 3, b, server_id=IPv4Address("10.9.9.9"),
                                     requested_ip=IPv4Address("10.1.1.3")),
                         me, me, {me}, frozenset(), 0) is None

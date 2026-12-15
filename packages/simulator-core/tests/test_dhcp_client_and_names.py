"""
``ip address dhcp`` on routers (l3/dhcp_client.py), the Internet cloud's
DHCP server, /31 links (RFC 3021), ``copy`` completion and host names
(``show hosts``, ``ip host``, ``ip name-server``).
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import IPv4Interface
from simulator_core.l3.dhcp_client import DROP_OVERLAP, RENEW_RETRY
from simulator_core.startup import apply_lab_state, lab_state, renew_dhcp_clients

from tests.test_internet_cloud import PAT, drops, lab, ok, ping
from tests.test_ospf import cli, conf, show

WARNING = "% Warning: use /31 mask on non point-to-point interface cautiously"


def brief(sim, dev, port) -> str:
    return next(x for x in show(sim, dev, "show ip interface brief").splitlines()
                if x.startswith(port))


def dhcp_lab(**kw):
    """R1's outside port takes its address from the ISP; no static default route."""
    sim = lab(**kw)
    conf(sim, "r1", "no ip route 0.0.0.0 0.0.0.0 203.0.113.1", "interface gi0/1", "ip address dhcp")
    return sim


# ---------------------------------------------------------------------------
# ip address dhcp
# ---------------------------------------------------------------------------

def test_a_router_gets_its_address_and_default_route_from_the_isp():
    sim = dhcp_lab()
    assert brief(sim, "r1", "GigabitEthernet0/1").split()[1:4] == ["unassigned", "YES", "DHCP"]
    assert "will be negotiated using DHCP" in show(sim, "r1", "show ip interface gi0/1")
    sim.advance_time(1)
    assert brief(sim, "r1", "GigabitEthernet0/1").split()[1:4] == ["203.0.113.2", "YES", "DHCP"]
    assert "Address determined by DHCP" in show(sim, "r1", "show ip interface gi0/1")
    route = show(sim, "r1", "show ip route")
    assert "Gateway of last resort is 203.0.113.1 to network 0.0.0.0" in route
    assert "S*    0.0.0.0/0 [254/0] via 203.0.113.1" in route
    assert "distance 254" in show(sim, "r1", "show ip route 0.0.0.0")
    assert any(e.mnemonic == "ADDRESS_ASSIGN" and "203.0.113.2, mask 255.255.255.0, hostname R1" in e.message
               for e in sim.syslog)
    assert ok(ping(sim, "r1", "8.8.8.8"))
    running = show(sim, "r1", "show running-config")
    assert " ip address dhcp" in running and "203.0.113" not in running and "ip route" not in running


def test_pat_uses_the_leased_address():
    sim = dhcp_lab(r2_extra=())
    conf(sim, "r1", *PAT)
    sim.advance_time(1)
    assert ok(ping(sim, "pc1", "8.8.8.8"))
    assert "203.0.113.2" in show(sim, "r1", "show ip nat translations")


def test_a_static_default_route_wins_over_the_leased_one():
    sim = dhcp_lab()
    sim.advance_time(1)
    conf(sim, "r1", "ip route 0.0.0.0 0.0.0.0 203.0.113.77")
    route = show(sim, "r1", "show ip route")
    assert "[1/0] via 203.0.113.77" in route and "[254/0]" not in route
    conf(sim, "r1", "no ip route 0.0.0.0 0.0.0.0 203.0.113.77")
    assert "[254/0] via 203.0.113.1" in show(sim, "r1", "show ip route")


def test_shutdown_gives_the_address_up_and_no_shutdown_asks_again():
    sim = dhcp_lab()
    sim.advance_time(1)
    conf(sim, "r1", "interface gi0/1", "shutdown")
    assert "unassigned" in brief(sim, "r1", "GigabitEthernet0/1")
    assert "0.0.0.0/0" not in show(sim, "r1", "show ip route")
    conf(sim, "r1", "interface gi0/1", "no shutdown")
    sim.advance_time(1)
    assert "203.0.113.2" in brief(sim, "r1", "GigabitEthernet0/1")


@pytest.mark.parametrize("command, address", [
    ("ip address 203.0.113.9 255.255.255.0", "203.0.113.9"),
    ("no ip address", "unassigned"), ("no ip address dhcp", "unassigned")])
def test_leaving_dhcp_releases_the_lease(command, address):
    sim = dhcp_lab()
    sim.advance_time(1)
    cloud = sim._hosts["inet"]
    assert len(cloud.isp_dhcp.bindings) == 1
    conf(sim, "r1", "interface gi0/1", command)
    assert not cloud.isp_dhcp.bindings
    sim.advance_time(60)
    line = brief(sim, "r1", "GigabitEthernet0/1")
    assert address in line and "DHCP" not in line
    assert "0.0.0.0/0" not in show(sim, "r1", "show ip route")


def test_a_bad_static_address_keeps_the_lease():
    sim = dhcp_lab()
    sim.advance_time(1)
    conf(sim, "r1", "interface gi0/1", "ip address 203.0.113.0 255.255.255.0", ok=False)
    assert "203.0.113.2" in brief(sim, "r1", "GigabitEthernet0/1")


def test_a_new_isp_address_moves_the_client_to_the_new_subnet():
    sim = dhcp_lab()
    sim.advance_time(1)
    sim._hosts["inet"].configure({"ports": [{"port": "eth0", "address": "20.0.0.1/30"}]}, bounce=True)
    sim.advance_time(1)
    assert "20.0.0.2" in brief(sim, "r1", "GigabitEthernet0/1")
    assert "via 20.0.0.1" in show(sim, "r1", "show ip route")
    assert ok(ping(sim, "r1", "8.8.8.8"))


def test_it_keeps_asking_until_a_server_answers():
    sim = dhcp_lab()
    cloud = sim._hosts["inet"]
    cloud.isp_dhcp.enabled = False
    cloud.isp_dhcp.remove_pool("eth0")
    for _ in range(10):
        sim.advance_time(5)
    assert "unassigned" in brief(sim, "r1", "GigabitEthernet0/1")
    cloud._serve_ports({n: i.ip_config for n, i in sim.topology.devices["inet"].interfaces.items()})
    for _ in range(7):
        sim.advance_time(5)
    assert "203.0.113.2" in brief(sim, "r1", "GigabitEthernet0/1")


def test_an_overlapping_offer_is_refused_with_the_reason_in_the_trace():
    sim = dhcp_lab()
    conf(sim, "r1", "interface loopback 0", "ip address 203.0.113.200 255.255.255.255")
    sim.advance_time(1)
    assert "unassigned" in brief(sim, "r1", "GigabitEthernet0/1")
    assert any(d == DROP_OVERLAP.format(net="203.0.113.0/24", iface="Loopback0") for d in drops(sim))


def router_to_router(*pool):
    """R1 Gi0/0 serves DHCP on 10.0.0.0/24 to R2 Gi0/0 (through no switch)."""
    from simulator_core.topology import Link
    sim = lab()
    for link in ("l0", "l3"):
        sim.remove_link(link)
    sim.add_link(Link(id="rr", endpoint_a=("r1", "Gi0/0"), endpoint_b=("r2", "Gi0/0")))
    conf(sim, "r1", "interface gi0/0", "ip address 10.0.0.1 255.255.255.0", "exit",
         "ip dhcp pool LAN", "network 10.0.0.0 255.255.255.0", "default-router 10.0.0.1", *pool)
    conf(sim, "r2", "interface gi0/1", "shutdown", "no ip address", "exit",
         "no ip route 0.0.0.0 0.0.0.0 198.51.100.1",
         "interface gi0/0", "ip address dhcp")
    return sim


def test_a_router_is_the_client_of_another_router_and_renews():
    sim = router_to_router("dns-server 8.8.8.8", "domain-name lab.local", "lease 0 1")
    sim.advance_time(1)
    assert "10.0.0.2" in brief(sim, "r2", "GigabitEthernet0/0")
    assert "10.0.0.2" in show(sim, "r1", "show ip dhcp binding")
    hosts = show(sim, "r2", "show hosts")
    assert "Default domain is lab.local" in hosts and "Name servers are 8.8.8.8" in hosts
    logged = len(sim.syslog)
    first = sim._routers["r2"].dhcp_clients.leases()[0][1].obtained
    sim.advance_time(2000)                  # past half of the hour
    assert sim._routers["r2"].dhcp_clients.leases()[0][1].obtained > first
    sim.advance_time(2000)                  # past the first lease's end
    assert "10.0.0.2" in brief(sim, "r2", "GigabitEthernet0/0")
    assert not any(e.mnemonic == "ADDRESS_ASSIGN" for e in sim.syslog[logged:])


def test_a_lease_nobody_extends_runs_out():
    sim = router_to_router("lease 0 1")
    sim.advance_time(1)
    conf(sim, "r1", "no service dhcp")
    sim.advance_time(1900)
    sim.advance_time(RENEW_RETRY)
    assert "10.0.0.2" in brief(sim, "r2", "GigabitEthernet0/0")
    sim.advance_time(1800)
    assert "unassigned" in brief(sim, "r2", "GigabitEthernet0/0")
    assert "0.0.0.0/0" not in show(sim, "r2", "show ip route")


def test_ospf_default_route_wins_and_the_leased_one_can_be_originated():
    sim = dhcp_lab()
    conf(sim, "r1", "router ospf 1", "network 192.168.1.0 0.0.0.255 area 0",
         "default-information originate")
    sim.advance_time(1)
    from simulator_core.l3.routing import RouteEntry, RouteSource
    rt = sim._routers["r1"].routing_table
    assert any(r.source == RouteSource.DHCP for r in rt.routes)
    from ipaddress import IPv4Address, IPv4Network
    rt._routes.append(RouteEntry(network=IPv4Network("0.0.0.0/0"), next_hop=IPv4Address("192.168.1.9"),
                                 outgoing_interface="Gi0/0", source=RouteSource.OSPF, metric=110))
    assert rt.lookup(IPv4Address("8.8.8.8")).source == RouteSource.OSPF
    assert not any(r.source == RouteSource.DHCP for r in rt.routes)


def test_the_lab_keeps_dhcp_and_asks_again_when_it_starts():
    sim = dhcp_lab()
    sim.advance_time(1)
    cli(sim, "r1").execute("enable")
    show(sim, "r1", "write memory")
    state = lab_state(sim, "r1")
    assert "ip address dhcp" in state["startup_config"]
    fresh = lab()
    conf(fresh, "r1", "no ip route 0.0.0.0 0.0.0.0 203.0.113.1", "interface gi0/1", "no ip address")
    assert apply_lab_state(fresh, "r1", state) == []
    renew_dhcp_clients(fresh, [])
    assert "203.0.113.2" in brief(fresh, "r1", "GigabitEthernet0/1")


def test_a_saved_router_reloads_without_its_old_lease():
    sim = dhcp_lab()
    sim.advance_time(1)
    sim.load_device("r1", sim.capture_device("r1"))
    assert "unassigned" in brief(sim, "r1", "GigabitEthernet0/1")
    sim.advance_time(1)
    assert "203.0.113.2" in brief(sim, "r1", "GigabitEthernet0/1")


def test_subinterfaces_and_loopbacks():
    sim = lab()
    s = cli(sim, "r1")
    for c in ("enable", "configure terminal", "interface gi0/0.10"):
        s.execute(c)
    assert "only allowed if that" in s.execute("ip address dhcp")
    s.execute("interface loopback 1")
    assert "Invalid input" in s.execute("ip address dhcp")


def test_ip_address_help_and_completion():
    s = cli(lab(), "r1")
    for c in ("enable", "configure terminal", "interface gi0/1"):
        s.execute(c)
    out = s.execute("ip address ?")
    assert "A.B.C.D" in out and "dhcp" in out and "<cr>" not in out
    assert s.complete("ip add dh") == "ip address dhcp"
    assert s.execute("ip address") == "% Incomplete command."
    assert "Invalid input" in s.execute("ip address nonsense")


def test_a_pc_on_the_cloud_gets_a_public_address():
    from simulator_core.topology import Link
    sim = lab()
    sim.remove_link("l0")
    sim.add_link(Link(id="x", endpoint_a=("pc1", "eth0"), endpoint_b=("inet", "eth2")))
    sim.refresh_interface_states()
    assert "192.0.2.2" in cli(sim, "pc1").execute("ipconfig /renew")
    assert ok(ping(sim, "pc1", "www.cisco.com"))


# ---------------------------------------------------------------------------
# /31
# ---------------------------------------------------------------------------

def test_both_addresses_of_a_31_are_hosts():
    for text in ("10.0.0.0/31", "10.0.0.1/31"):
        assert str(IPv4Interface.parse(text)) == text
        assert str(IPv4Interface.parse(text).broadcast) == "255.255.255.255"


def test_routers_ping_and_route_over_a_31():
    sim = router_to_router()
    conf(sim, "r1", "interface gi0/0", "ip address 10.9.9.0 255.255.255.254", ok=False)
    s = cli(sim, "r2")
    for c in ("enable", "configure terminal", "interface gi0/0"):
        s.execute(c)
    assert s.execute("ip address 10.9.9.1 255.255.255.254") == WARNING
    conf(sim, "r1", "interface loopback 0", "ip address 1.1.1.1 255.255.255.255")
    conf(sim, "r2", "ip route 1.1.1.1 255.255.255.255 10.9.9.0")
    assert ok(ping(sim, "r2", "10.9.9.0")) and ok(ping(sim, "r1", "10.9.9.1"))
    assert ok(ping(sim, "r2", "1.1.1.1"))
    assert "10.9.9.0/31 is directly connected" in show(sim, "r2", "show ip route")


def test_ospf_over_a_31():
    sim = router_to_router()
    for dev, ip, rid in (("r1", "10.9.9.0", "1.1.1.1"), ("r2", "10.9.9.1", "2.2.2.2")):
        conf(sim, dev, "interface gi0/0", f"ip address {ip} 255.255.255.254", "exit",
             "router ospf 1", f"router-id {rid}", "network 10.9.9.0 0.0.0.1 area 0", ok=False)
    for _ in range(12):
        sim.advance_time(10)
    assert "FULL" in show(sim, "r1", "show ip ospf neighbor")


def test_a_31_is_saved_without_a_configuration_error():
    sim = lab()
    conf(sim, "r1", "interface gi0/0", "ip address 10.9.9.0 255.255.255.254", ok=False)
    show(sim, "r1", "write memory")
    fresh = lab()
    assert apply_lab_state(fresh, "r1", lab_state(sim, "r1")) == []
    assert "10.9.9.0" in brief(fresh, "r1", "GigabitEthernet0/0")


@pytest.mark.parametrize("isp, router", [("20.0.0.0/31", "20.0.0.1"), ("20.0.0.1/31", "20.0.0.0")])
@pytest.mark.parametrize("dhcp", [False, True])
def test_the_cloud_takes_a_31_port(isp, router, dhcp):
    sim = dhcp_lab()
    sim._hosts["inet"].configure({"ports": [{"port": "eth0", "address": isp}]}, bounce=True)
    if not dhcp:
        conf(sim, "r1", "interface gi0/1", f"ip address {router} 255.255.255.254", "exit",
             f"ip route 0.0.0.0 0.0.0.0 {isp[:-3]}", ok=False)
    sim.advance_time(1)
    assert router in brief(sim, "r1", "GigabitEthernet0/1")
    assert ok(ping(sim, "r1", isp[:-3])) and ok(ping(sim, "r1", "8.8.8.8"))
    # Another site reaches it too.
    assert ok(ping(sim, "r2", router))


# ---------------------------------------------------------------------------
# copy
# ---------------------------------------------------------------------------

def test_copy_completes_and_saves():
    s = cli(lab(), "r1")
    s.execute("enable")
    assert s.complete("copy r") == "copy running-config"
    assert s.complete("copy run st") == "copy running-config startup-config"
    assert s.complete("copy st run") == "copy startup-config running-config"
    assert s.complete("copy flash:config.old run") == "copy flash:config.old running-config"
    assert "startup-config" in s.execute("copy run ?")
    s.execute("copy run st")
    assert "[OK]" in s.execute("")
    assert s.execute("copy run") == "% Incomplete command."
    assert s.execute("copy") == "% Incomplete command."
    assert "Invalid input" in s.execute("copy run bogus:")
    s.execute("copy run tftp:")                     # cli/file_transfer.py
    assert s.prompt() == "Address or name of remote host []? "
    s.execute("")
    assert "Error opening flash:nothing" in s.execute("copy flash:nothing run")


# ---------------------------------------------------------------------------
# show hosts, ip host, ip name-server
# ---------------------------------------------------------------------------

def test_show_hosts_on_a_fresh_router():
    s = cli(lab(), "r1")
    out = s.execute("show hosts")               # user EXEC, as on IOS
    assert out.splitlines()[:3] == ["Default domain is not set",
                                    "Name/address lookup uses domain service",
                                    "Name servers are 255.255.255.255"]
    assert out.splitlines()[-1].startswith("Host ")


def test_ip_host_names_work_in_ping_and_traceroute():
    sim = lab()
    conf(sim, "r1", "ip host ISP 203.0.113.1 203.0.113.50", "no ip domain-lookup")
    out = show(sim, "r1", "show hosts")
    assert "lookup uses static mappings" in out
    row = out.splitlines()[-2]
    assert row.startswith("ISP ") and "(perm, OK)" in row and row.endswith("203.0.113.1")
    assert out.splitlines()[-1].strip() == "203.0.113.50"
    reply = ping(sim, "r1", "isp")
    assert ok(reply) and "Echos to 203.0.113.1," in reply and "Translating" not in reply
    assert "203.0.113.1" in show(sim, "r1", "traceroute isp")
    assert "ip host ISP 203.0.113.1 203.0.113.50" in show(sim, "r1", "show running-config")
    conf(sim, "r1", "no ip host isp 203.0.113.1")
    assert "ip host ISP 203.0.113.50\n" in show(sim, "r1", "show running-config")
    conf(sim, "r1", "no ip host isp")
    assert ping(sim, "r1", "isp") == "% Unrecognized host or address, or protocol not running."


def test_a_router_asks_its_name_server():
    sim = lab()
    conf(sim, "r1", "ip name-server 8.8.8.8", "ip domain-name example.com")
    out = ping(sim, "r1", "www.cisco.com")
    assert out.startswith('Translating "www.cisco.com"...domain server (8.8.8.8) [OK]\n') and ok(out)
    assert ok(ping(sim, "r1", "www"))           # www.example.com, from the default domain
    hosts = show(sim, "r1", "show hosts")
    assert "Default domain is example.com" in hosts and "Name servers are 8.8.8.8" in hosts
    assert any(x.startswith("www.cisco.com") and "(temp, OK)" in x for x in hosts.splitlines())
    assert ping(sim, "r1", "no.such.name") == (
        'Translating "no.such.name"...domain server (8.8.8.8)\n'
        "% Unrecognized host or address, or protocol not running.")
    conf(sim, "r1", "no ip domain-lookup")
    assert "Translating" not in ping(sim, "r1", "www.cisco.com")


def test_a_silent_name_server_is_skipped():
    sim = lab()
    conf(sim, "r1", "ip name-server 203.0.113.99 1.1.1.1")
    out = ping(sim, "r1", "www.cisco.com")
    assert "domain server (203.0.113.99) (1.1.1.1) [OK]" in out and ok(out)


def test_names_behind_pat_and_the_router_at_once():
    sim = dhcp_lab()
    conf(sim, "r1", *PAT)
    sim.advance_time(1)
    assert ok(ping(sim, "pc1", "www.cisco.com"))
    assert ok(ping(sim, "r1", "www.cisco.com"))         # DNS servers from the lease
    assert "Name servers are 8.8.8.8, 8.8.4.4" in show(sim, "r1", "show hosts")


def test_name_settings_are_saved():
    sim = lab()
    conf(sim, "r1", "ip host R2 198.51.100.2", "ip name-server 8.8.8.8 1.1.1.1", "ip domain-name a.b")
    show(sim, "r1", "write memory")
    fresh = lab()
    assert apply_lab_state(fresh, "r1", lab_state(sim, "r1")) == []
    out = show(fresh, "r1", "show hosts")
    assert "R2" in out and "Name servers are 8.8.8.8, 1.1.1.1" in out and "Default domain is a.b" in out
    conf(fresh, "r1", "no ip name-server 8.8.8.8", "no ip domain-name")
    out = show(fresh, "r1", "show hosts")
    assert "Name servers are 1.1.1.1" in out and "Default domain is not set" in out


@pytest.mark.parametrize("command, why", [
    ("ip host", "Incomplete"), ("ip host R2", "Incomplete"), ("ip host R2 nonsense", "Invalid input"),
    ("ip host 10.1.1.1 10.1.1.1", "Invalid input"), ("ip name-server", "Incomplete"),
    ("ip name-server x", "Invalid input"),
    ("ip name-server 1.0.0.1 1.0.0.2 1.0.0.3 1.0.0.4 1.0.0.5 1.0.0.6 1.0.0.7", "At most 6")])
def test_bad_name_commands(command, why):
    s = cli(lab(), "r1")
    s.execute("enable")
    s.execute("configure terminal")
    assert why in s.execute(command)


def test_an_inbound_access_list_can_block_the_lease():
    sim = dhcp_lab()
    conf(sim, "r1", "access-list 100 permit icmp any any", "interface gi0/1", "ip access-group 100 in")
    sim.advance_time(1)
    assert "unassigned" in brief(sim, "r1", "GigabitEthernet0/1")
    conf(sim, "r1", "access-list 100 permit udp any eq bootps any eq bootpc")
    sim.advance_time(5)
    assert "203.0.113.2" in brief(sim, "r1", "GigabitEthernet0/1")

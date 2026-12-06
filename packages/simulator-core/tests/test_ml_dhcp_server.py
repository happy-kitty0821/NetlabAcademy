"""
The Catalyst 9500 as a DHCP server (``ip dhcp pool``): for clients on its
SVIs and routed ports, and for requests a router relays to it.  Same lab
as test_routed_ports.py:

    PC1 (DHCP) ── Te1/0/1 (VLAN 10, SVI 10.0.10.1)
    PC2 10.0.20.10 ── Te1/0/2 (VLAN 20)                 CORE (C9500)
    R1 Gi0/0 10.0.99.2 ── Te1/0/3 routed 10.0.99.1/30
    PC4 (DHCP) ── Te1/0/4 routed 10.0.40.1/24
    R1 Gi0/1 192.168.1.1 ── PC3 (DHCP through R1's helper → CORE)
"""

from __future__ import annotations

import pytest

from tests.test_routed_ports import CORE, build, cli, config, ping

POOLS = ["ip dhcp excluded-address 10.0.10.1 10.0.10.99",
         "ip dhcp pool PCS", "network 10.0.10.0 255.255.255.0", "default-router 10.0.10.1",
         "option 150 ip 10.0.20.1", "lease 0 2", "exit",
         "ip dhcp pool P40", "network 10.0.40.0 255.255.255.0", "default-router 10.0.40.1", "exit",
         "ip dhcp pool REMOTE", "network 192.168.1.0 255.255.255.0",
         "default-router 192.168.1.1", "exit",
         "ip dhcp excluded-address 192.168.1.1 192.168.1.49"]
# The routed-port lab without its helper addresses: the core serves itself.
CORE_SERVER = [l for l in CORE if l != "ip helper-address 10.0.99.2"] + POOLS


@pytest.fixture
def sim():
    return build(core_lines=CORE_SERVER)


def test_serves_clients_on_an_svi(sim):
    out = cli(sim, "pc1").execute("ipconfig /renew")
    assert "10.0.10.100" in out and "Default Gateway.................: 10.0.10.1" in out
    assert "DHCP Server.....................: 10.0.10.1" in cli(sim, "pc1").execute("ipconfig /all")
    binding = cli(sim, "core").execute("show ip dhcp binding")
    assert "10.0.10.100" in binding and "Mar 01 1993 02:01 AM" in binding   # 2 h after the 60 s boot
    assert "100 percent" in ping(sim, "pc1", "10.0.20.10")


def test_serves_clients_on_a_routed_port(sim):
    assert "10.0.40.2" in cli(sim, "pc4").execute("ipconfig /renew")
    assert "100 percent" in ping(sim, "pc4", "10.0.10.1")


def test_answers_requests_relayed_by_a_router(sim):
    config(sim, "r1", "interface gi0/1", "ip helper-address 10.0.99.1")
    assert "192.168.1.50" in cli(sim, "pc3").execute("ipconfig /renew")
    assert "192.168.1.50" in cli(sim, "core").execute("show ip dhcp binding")
    # The release goes straight to the switch.
    cli(sim, "pc3").execute("ipconfig /release")
    assert "192.168.1.50" not in cli(sim, "core").execute("show ip dhcp binding")


def test_serves_without_ip_routing(sim):
    config(sim, "core", "no ip routing")
    assert "10.0.10.100" in cli(sim, "pc1").execute("ipconfig /renew")


def test_pools_in_running_config_and_show(sim):
    core = cli(sim, "core")
    run = core.execute("show running-config")
    for line in ("ip dhcp excluded-address 10.0.10.1 10.0.10.99", "ip dhcp pool PCS",
                 " network 10.0.10.0 255.255.255.0", " option 150 ip 10.0.20.1", " lease 0 2"):
        assert line in run.splitlines()
    assert "Pool PCS :" in core.execute("show ip dhcp pool")


def test_no_service_dhcp_stops_the_server(sim):
    config(sim, "core", "no service dhcp")
    assert cli(sim, "pc1").execute("ipconfig /renew") == "DHCP request failed. "


def test_a_local_pool_wins_over_a_helper(sim):
    # R1's own pool for VLAN 10 is never asked: the switch answers first.
    config(sim, "core", "interface vlan 10", "ip helper-address 10.0.99.2")
    assert "10.0.10.100" in cli(sim, "pc1").execute("ipconfig /renew")
    assert "10.0.10." not in cli(sim, "r1").execute("show ip dhcp binding")

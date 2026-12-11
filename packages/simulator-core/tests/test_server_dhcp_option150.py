"""
The Server appliance's DHCP pools can hand out option 150 (a TFTP server):
an IP phone that leases from the Server then finds CUCM there, as it does
with an IOS pool's ``option 150 ip`` (l3/server.py, devices/phone.py).

    PHONE1 ─ Fa0/1 SW1 Fa0/2 ─ SRV   10.150.0.5/24  (DHCP, pool VOICE)
                       Fa0/3 ─ CUCM  10.150.0.10/24

Fa0/1 is access VLAN 10 with voice VLAN 150; Fa0/2 and Fa0/3 are in VLAN 150.
"""

from __future__ import annotations

from ipaddress import IPv4Address

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.startup import apply_lab_state, lab_state
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel

CUCM = {"auto_registration": {"enabled": True, "start": "1000", "end": "1099"},
        "directory_numbers": [], "phones": [], "sip_trunks": []}


def _pool(**overrides) -> dict:
    pool = {"name": "VOICE", "network": "10.150.0.0", "mask": "255.255.255.0",
            "default_router": "", "dns_server": "", "domain_name": "",
            "tftp_server": "10.150.0.10", "start": "10.150.0.20", "max_users": None}
    pool.update(overrides)
    return pool


def _services(*pools) -> dict:
    return {"dhcp": {"enabled": True, "pools": list(pools)},
            "dns": {"enabled": False, "records": []}, "syslog": {"enabled": False}}


def _build(pool: dict | None):
    topo = Topology()
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    for n in range(1, 4):
        sw.add_interface(Interface(name=f"FastEthernet0/{n}", mac=MACAddress(f"aa:00:00:00:01:0{n}"),
                                   speed_kbps=100_000))
    topo.add_device(sw)
    phone = Device(id="phone1", model=DeviceModel.HOST, hostname="PHONE1", is_phone=True)
    phone.add_interface(Interface(name="SW", mac=MACAddress("00:1e:4a:00:00:01"), speed_kbps=1_000_000))
    phone.add_interface(Interface(name="PC", mac=MACAddress("00:1e:4a:00:00:02"), speed_kbps=1_000_000))
    topo.add_device(phone)
    srv = Device(id="srv", model=DeviceModel.HOST, hostname="SRV", is_server=True)
    srv.add_interface(Interface(name="eth0", mac=MACAddress("00:50:79:66:68:0a"), speed_kbps=100_000))
    topo.add_device(srv)
    cucm = Device(id="cucm", model=DeviceModel.HOST, hostname="CUCM", is_cucm=True)
    cucm.add_interface(Interface(name="eth0", mac=MACAddress("00:50:56:00:00:10"), speed_kbps=1_000_000))
    topo.add_device(cucm)
    topo.add_link(Link(id="p", endpoint_a=("phone1", "SW"), endpoint_b=("sw1", "FastEthernet0/1")))
    topo.add_link(Link(id="s", endpoint_a=("srv", "eth0"), endpoint_b=("sw1", "FastEthernet0/2")))
    topo.add_link(Link(id="c", endpoint_a=("cucm", "eth0"), endpoint_b=("sw1", "FastEthernet0/3")))
    sim = Simulation(topo, seed=1)
    cli = CLISession(device_id="sw1", simulation=sim)
    for line in ("enable", "configure terminal", "vlan 10", "vlan 150",
                 "interface fa0/1", "switchport mode access", "switchport access vlan 10",
                 "switchport voice vlan 150",
                 "interface range fa0/2 - 3", "switchport mode access", "switchport access vlan 150",
                 "end"):
        cli.execute(line)
    sim.topology.devices["srv"].interfaces["eth0"].set_ip("10.150.0.5/24")
    CLISession(device_id="cucm", simulation=sim).execute("ipconfig 10.150.0.10 255.255.255.0")
    sim.get_host("cucm").call_manager.configure(CUCM)
    if pool is not None:
        sim.get_host("srv").services.configure(_services(pool))
    return sim


def _settle(sim, seconds: int = 15) -> None:
    for _ in range(seconds):
        sim.advance_time(1)


def test_a_phone_finds_cucm_through_the_servers_pool():
    sim = _build(_pool())
    _settle(sim)
    phone = sim.get_host("phone1")
    assert phone.dhcp_lease is not None
    assert list(phone.dhcp_lease.tftp_servers) == [IPv4Address("10.150.0.10")]
    assert phone.reg_state == "registered"
    assert phone.call_server == IPv4Address("10.150.0.10")
    assert phone.lines and phone.lines[0][0] == "1000"      # auto-registered


def test_without_option_150_the_phone_cannot_find_cucm():
    sim = _build(_pool(tftp_server=""))
    _settle(sim)
    phone = sim.get_host("phone1")
    assert phone.dhcp_lease is not None
    assert phone.reg_state == "no tftp"
    assert phone.call_server is None


def test_older_pools_without_the_field_still_load():
    pool = _pool()
    del pool["tftp_server"]
    sim = _build(pool)
    assert sim.get_host("srv").services.to_dict(0)["dhcp"]["pools"][0]["tftp_server"] == ""


def test_the_panel_sees_it_and_a_bad_address_is_refused():
    sim = _build(_pool())
    services = sim.get_host("srv").services
    assert services.to_dict(0)["dhcp"]["pools"][0]["tftp_server"] == "10.150.0.10"
    with pytest.raises(ValueError, match="TFTP server"):
        services.configure(_services(_pool(tftp_server="10.150.0")))
    assert services.to_dict(0)["dhcp"]["pools"][0]["tftp_server"] == "10.150.0.10"


def test_kept_when_the_lab_is_saved_and_started_again():
    sim = _build(_pool())
    state = lab_state(sim, "srv")
    fresh = _build(None)
    assert apply_lab_state(fresh, "srv", state) == []
    assert fresh.get_host("srv").services.to_dict(0)["dhcp"]["pools"][0]["tftp_server"] == "10.150.0.10"

"""
The IP phone (devices/phone.py): voice VLAN from CDP, DHCP there, the PC
behind it in the data VLAN, and how the switch and the console show it.

    PHONE1 SW ── Fa0/1 SW1 Fa0/3 ── SRV-V   (VLAN 150: DHCP 10.150.0.0/24)
    PHONE1 PC ── PC1                 Fa0/4 ── SRV-D   (VLAN 10: DHCP 10.10.0.0/24)

Fa0/1 is access VLAN 10 with voice VLAN 150.
"""

from __future__ import annotations

from ipaddress import IPv4Address

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.devices.phone import DHCP_RETRY_SECONDS, Phone
from simulator_core.events import FrameTransmit
from simulator_core.simulation import Simulation
from simulator_core.startup import lab_state
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def _pool(name: str, net: str) -> dict:
    return {"name": name, "network": f"{net}.0", "mask": "255.255.255.0",
            "default_router": f"{net}.1", "dns_server": None, "domain_name": "",
            "start": f"{net}.20", "max_users": None}


def _build(voice: bool = True, phone_link: bool = True):
    topo = Topology()
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    for n in range(1, 5):
        sw.add_interface(Interface(name=f"FastEthernet0/{n}", mac=MACAddress(f"aa:00:00:00:01:0{n}"),
                                   speed_kbps=100_000))
    topo.add_device(sw)
    phone = Device(id="phone1", model=DeviceModel.HOST, hostname="PHONE1", is_phone=True)
    phone.add_interface(Interface(name="SW", mac=MACAddress("00:1e:4a:00:00:01"), speed_kbps=1_000_000))
    phone.add_interface(Interface(name="PC", mac=MACAddress("00:1e:4a:00:00:02"), speed_kbps=1_000_000))
    topo.add_device(phone)
    for dev, mac in (("pc1", "00:50:79:66:68:01"), ("srv-v", "00:50:79:66:68:0a"),
                     ("srv-d", "00:50:79:66:68:0b")):
        host = Device(id=dev, model=DeviceModel.HOST, hostname=dev.upper(), is_server=dev.startswith("srv"))
        host.add_interface(Interface(name="eth0", mac=MACAddress(mac), speed_kbps=100_000))
        topo.add_device(host)
    if phone_link:
        topo.add_link(Link(id="up", endpoint_a=("phone1", "SW"), endpoint_b=("sw1", "FastEthernet0/1")))
    topo.add_link(Link(id="pc", endpoint_a=("pc1", "eth0"), endpoint_b=("phone1", "PC")))
    topo.add_link(Link(id="v", endpoint_a=("srv-v", "eth0"), endpoint_b=("sw1", "FastEthernet0/3")))
    topo.add_link(Link(id="d", endpoint_a=("srv-d", "eth0"), endpoint_b=("sw1", "FastEthernet0/4")))
    sim = Simulation(topo, seed=1)
    cli = CLISession(device_id="sw1", simulation=sim)
    cli.execute("enable")
    lines = ["configure terminal", "vlan 10", "vlan 150",
             "interface fa0/1", "switchport mode access", "switchport access vlan 10"]
    if voice:
        lines.append("switchport voice vlan 150")
    lines += ["interface fa0/3", "switchport mode access", "switchport access vlan 150",
              "interface fa0/4", "switchport mode access", "switchport access vlan 10", "end"]
    for line in lines:
        cli.execute(line)
    for dev, net in (("srv-v", "10.150.0"), ("srv-d", "10.10.0")):
        iface = sim.topology.devices[dev].interfaces["eth0"]
        iface.set_ip(f"{net}.1/24")
        sim.get_host(dev).services.configure({
            "dhcp": {"enabled": True, "pools": [_pool(dev, net)]},
            "dns": {"enabled": False, "records": []}, "syslog": {"enabled": False}})
    return sim, cli


@pytest.fixture()
def lab():
    return _build()


def _ip(sim, dev: str, port: str) -> str | None:
    cfg = sim.topology.devices[dev].interfaces[port].ip_config
    return str(cfg.address) if cfg else None


def _ping(sim, dev: str, ip: str) -> int:
    result = sim.get_host(dev).ping(ip, count=2)
    sim.run()
    return result.received


def test_a_phone_is_a_phone(lab):
    sim, _ = lab
    phone = sim.get_host("phone1")
    assert isinstance(phone, Phone)
    assert phone.sep_name == "SEP001E4A000001"
    assert not isinstance(sim.get_host("pc1"), Phone)


def test_voice_vlan_from_cdp_then_dhcp_there(lab):
    sim, _ = lab
    phone = sim.get_host("phone1")
    assert phone.dhcp_state() == "waiting"
    sim.advance_time(1)
    assert phone.voice_vlan == 150
    assert phone.voice_vlan_from == ("SW1", "FastEthernet0/1")
    assert phone.dhcp_state() == "bound"
    assert _ip(sim, "phone1", "SW") == "10.150.0.20"
    assert sim.topology.devices["phone1"].interfaces["SW"].default_gateway == "10.150.0.1"
    # The phone's DHCP left tagged with VLAN 150 ...
    sent = [e for e in sim.trace if isinstance(e, FrameTransmit) and e.device_id == "phone1"
            and e.interface_name == "SW"]
    assert sent and all(e.frame.vlan_tag == 150 for e in sent)
    # ... and the switch learned the phone's MAC in VLAN 150.
    assert sim.get_switch("sw1").mac_table.get(("00:1e:4a:00:00:01", 150)) == "FastEthernet0/1"


def test_the_pc_behind_the_phone_is_in_the_data_vlan(lab):
    sim, _ = lab
    sim.advance_time(1)
    pc = sim.get_host("pc1")
    pc.dhcp_renew()
    sim.run()
    assert _ip(sim, "pc1", "eth0") == "10.10.0.20"
    # The PC's frames went up untagged; the switch has its MAC in VLAN 10.
    assert sim.get_switch("sw1").mac_table.get(("00:50:79:66:68:01", 10)) == "FastEthernet0/1"
    # Each reaches its own server: the PC its DHCP server, the phone its own.
    assert _ping(sim, "pc1", "10.10.0.1") == 2
    assert _ping(sim, "phone1", "10.150.0.1") == 2
    # Across VLANs (no router) the PC can't reach the voice server.
    assert _ping(sim, "pc1", "10.150.0.1") == 0


def test_without_a_voice_vlan_the_phone_is_in_the_data_vlan():
    sim, _ = _build(voice=False)
    sim.advance_time(1)
    phone = sim.get_host("phone1")
    assert phone.voice_vlan is None
    assert _ip(sim, "phone1", "SW") == "10.10.0.20"


def test_voice_vlan_set_later_moves_the_phone():
    sim, cli = _build(voice=False)
    sim.advance_time(1)
    assert _ip(sim, "phone1", "SW") == "10.10.0.20"
    for line in ("configure terminal", "interface fa0/1", "switchport voice vlan 150", "end"):
        cli.execute(line)
    sim.advance_time(1)                  # a triggered CDP update, not the 60 s timer
    phone = sim.get_host("phone1")
    assert phone.voice_vlan == 150
    assert _ip(sim, "phone1", "SW") == "10.150.0.20"


def test_dot1p_priority_tags_in_the_data_vlan():
    sim, cli = _build(voice=False)
    for line in ("configure terminal", "interface fa0/1", "switchport voice vlan dot1p", "end"):
        cli.execute(line)
    sim.advance_time(1)
    phone = sim.get_host("phone1")
    assert phone.voice_vlan == "dot1p" and phone.vlan_tag == 0
    assert _ip(sim, "phone1", "SW") == "10.10.0.20"


def test_no_dhcp_server_keeps_asking(lab):
    sim, _ = lab
    off = {"dhcp": {"enabled": False, "pools": []},
           "dns": {"enabled": False, "records": []}, "syslog": {"enabled": False}}
    sim.get_host("srv-v").services.configure(off)
    sim.advance_time(1)
    phone = sim.get_host("phone1")
    assert phone.dhcp_state() == "no answer" and phone.dhcp_attempts == 1
    # It backs off: again after 4 s, then 8 s, 16 s, then every 32 s.
    for wait, attempts in ((3, 1), (1, 2), (8, 3), (16, 4), (32, 5), (32, 6)):
        sim.advance_time(wait)
        assert phone.dhcp_attempts == attempts, wait
    sim.get_host("srv-v").services.configure({
        "dhcp": {"enabled": True, "pools": [_pool("V", "10.150.0")]},
        "dns": {"enabled": False, "records": []}, "syslog": {"enabled": False}})
    sim.advance_time(DHCP_RETRY_SECONDS)
    assert phone.dhcp_attempts == 7
    assert phone.dhcp_state() == "bound"
    sim.advance_time(DHCP_RETRY_SECONDS)
    assert phone.dhcp_attempts == 7                     # bound: no more asking


def test_cabled_later_and_unplugged():
    sim, _ = _build(phone_link=False)
    sim.advance_time(1)
    phone = sim.get_host("phone1")
    assert phone.dhcp_attempts == 0
    sim.add_link(Link(id="up", endpoint_a=("phone1", "SW"), endpoint_b=("sw1", "FastEthernet0/1")))
    sim.advance_time(1)
    assert _ip(sim, "phone1", "SW") == "10.150.0.20"
    sim.remove_link("up")
    sim.advance_time(1)
    assert _ip(sim, "phone1", "SW") is None and phone.voice_vlan is None


def test_switch_shows_the_phone_in_cdp_and_lldp(lab):
    sim, cli = lab
    cli.execute("configure terminal")
    cli.execute("lldp run")
    cli.execute("end")
    sim.advance_time(1)
    brief = cli.execute("show cdp neighbors")
    row = next(line for line in brief.splitlines() if line.startswith("SEP001E4A000001"))
    assert "Fas 0/1" in row and "H P M" in row and "IP Phone 8841" in row and row.endswith("Port 1")
    detail = cli.execute("show cdp neighbors detail")
    assert "Platform: Cisco IP Phone 8841,  Capabilities: Host Phone Two-port Mac Relay" in detail
    assert "IP address: 10.150.0.20" in detail
    lldp = cli.execute("show lldp neighbors")
    assert "SEP001E4A000001" in lldp and "B,T" in lldp


def test_console_status_and_hint(lab):
    sim, _ = lab
    sim.advance_time(1)
    con = CLISession(device_id="phone1", simulation=sim)
    status = con.execute("status")
    assert "Cisco IP Phone 8841" in status
    assert "Bound (server 10.150.0.1)" in status
    assert "10.150.0.20/24" in status
    assert "150 (from CDP: SW1 FastEthernet0/1)" in status
    assert "to SW1 FastEthernet0/1" in status and "to PC1 eth0" in status
    assert "Not registered" in status
    assert "IP phone" in con.execute("enable")
    assert "IP phone" in con.execute("ipconfig")
    assert "!" in con.execute("ping 10.150.0.1") or "Reply" in con.execute("ping 10.150.0.1")
    assert "10.150.0.20" in con.execute("renew")


def test_lab_state_keeps_nothing(lab):
    sim, _ = lab
    sim.advance_time(1)
    assert lab_state(sim, "phone1") == {"ip": None, "gateway": None, "dns": None, "dhcp": True}

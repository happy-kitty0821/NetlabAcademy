"""
The Server appliance: DHCP, DNS and syslog services.

    PC1 ── Fa0/2                                    SRV1 (10.0.0.100/24)
    PC2 ── Fa0/3  SW1 Fa0/1 ── Gi0/0 R1 Gi0/1 ──────── eth0
    SRV2 ─ Fa0/4                                    gw 10.0.0.1
           (192.168.10.100/24)

R1 Gi0/0 is 192.168.10.1/24 and Gi0/1 10.0.0.1/24.  SRV2 serves its own
subnet by broadcast; SRV1 is reached through R1 ("ip helper-address").
"""

from __future__ import annotations

import json

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.serialisation import trace_from_json, trace_to_json
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def _server(dev_id: str, hostname: str, mac: str, ip: str, gw: str | None) -> Device:
    srv = Device(id=dev_id, model=DeviceModel.HOST, hostname=hostname)
    srv.is_server = True
    iface = Interface(name="eth0", mac=MACAddress(mac))
    iface.set_ip(ip)
    if gw:
        iface.set_gateway(gw)
    srv.add_interface(iface)
    return srv


@pytest.fixture()
def lab():
    topo = Topology()
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    r1.supports_svi = r1.supports_l3_routing = True
    for n in range(2):
        r1.add_interface(Interface(name=f"GigabitEthernet0/{n}",
                                   mac=MACAddress(f"aa:bb:cc:00:01:{n:02x}")))
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    sw.supports_svi = True
    for n in range(1, 5):
        sw.add_interface(Interface(name=f"FastEthernet0/{n}",
                                   mac=MACAddress(f"aa:00:00:00:01:{n:02x}")))
    sw.add_interface(Interface(name="Vlan1", mac=MACAddress("aa:00:00:00:01:ff")))
    devices = [r1, sw,
               _server("srv1", "SRV1", "00:50:79:66:68:a1", "10.0.0.100/24", "10.0.0.1"),
               _server("srv2", "SRV2", "00:50:79:66:68:a2", "192.168.10.100/24", None)]
    for n in (1, 2):
        pc = Device(id=f"pc{n}", model=DeviceModel.HOST, hostname=f"PC{n}")
        pc.add_interface(Interface(name="FastEthernet0", mac=MACAddress(f"00:50:79:66:68:0{n}")))
        devices.append(pc)
    for d in devices:
        topo.add_device(d)
    links = [("r1", "GigabitEthernet0/0", "sw1", "FastEthernet0/1"),
             ("r1", "GigabitEthernet0/1", "srv1", "eth0"),
             ("pc1", "FastEthernet0", "sw1", "FastEthernet0/2"),
             ("pc2", "FastEthernet0", "sw1", "FastEthernet0/3"),
             ("srv2", "eth0", "sw1", "FastEthernet0/4")]
    for n, (a, ia, b, ib) in enumerate(links):
        topo.add_link(Link(id=f"l{n}", endpoint_a=(a, ia), endpoint_b=(b, ib)))
    sim = Simulation(topo, seed=5)
    s = {d.id: CLISession(device_id=d.id, simulation=sim) for d in devices}
    for dev in ("r1", "sw1"):
        s[dev].execute("enable")
    _cfg(s["r1"], "interface g0/0", "ip address 192.168.10.1 255.255.255.0",
         "interface g0/1", "ip address 10.0.0.1 255.255.255.0")
    return sim, s


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _services(sim, dev: str):
    return sim.get_host(dev).services


def _pool(**overrides) -> dict:
    pool = {"name": "LAN", "network": "192.168.10.0", "mask": "255.255.255.0",
            "default_router": "192.168.10.1", "dns_server": "10.0.0.100",
            "domain_name": "lab.local", "start": "192.168.10.11", "max_users": None}
    pool.update(overrides)
    return pool


def _configure(sim, dev: str, *, dhcp=None, dns=None, syslog=False) -> None:
    _services(sim, dev).configure({
        "dhcp": {"enabled": dhcp is not None, "pools": dhcp or []},
        "dns": {"enabled": dns is not None, "records": dns or []},
        "syslog": {"enabled": syslog},
    })


def _address(sim, pc: str) -> str | None:
    cfg = sim.topology.devices[pc].interfaces["FastEthernet0"].ip_config
    return str(cfg.address) if cfg else None


# ---------------------------------------------------------------------------
# DHCP
# ---------------------------------------------------------------------------

def test_pcs_are_not_servers(lab):
    sim, s = lab
    assert sim.get_host("pc1").services is None
    assert _services(sim, "srv1") is not None


def test_dhcp_on_the_servers_own_subnet(lab):
    sim, s = lab
    _configure(sim, "srv2", dhcp=[_pool()])
    assert "192.168.10.11" in s["pc1"].execute("ipconfig /renew")
    iface = sim.topology.devices["pc1"].interfaces["FastEthernet0"]
    assert iface.default_gateway == "192.168.10.1"
    state = _services(sim, "srv2").to_dict(sim.lab_time)["dhcp"]
    assert [b["ip"] for b in state["bindings"]] == ["192.168.10.11"]
    assert state["pools"][0]["leased"] == 1
    assert "DHCP Server.....................: 192.168.10.100" in s["pc1"].execute("ipconfig /all")


def test_dhcp_relayed_by_the_router(lab):
    sim, s = lab
    _configure(sim, "srv1", dhcp=[_pool()])
    _cfg(s["r1"], "interface g0/0", "ip helper-address 10.0.0.100")
    s["pc1"].execute("ipconfig /renew")
    assert _address(sim, "pc1") == "192.168.10.11"
    assert "DHCP Server.....................: 10.0.0.100" in s["pc1"].execute("ipconfig /all")
    s["pc2"].execute("ipconfig /renew")
    assert _address(sim, "pc2") == "192.168.10.12"


def test_release_frees_the_lease(lab):
    sim, s = lab
    _configure(sim, "srv2", dhcp=[_pool()])
    s["pc1"].execute("ipconfig /renew")
    s["pc1"].execute("ipconfig /release")
    assert _services(sim, "srv2").to_dict(sim.lab_time)["dhcp"]["bindings"] == []


def test_start_address_and_maximum_users(lab):
    sim, s = lab
    _configure(sim, "srv2", dhcp=[_pool(start="192.168.10.50", max_users=1)])
    s["pc1"].execute("ipconfig /renew")
    assert _address(sim, "pc1") == "192.168.10.50"
    assert s["pc2"].execute("ipconfig /renew").startswith("DHCP request failed")


def test_dhcp_off_gives_no_address(lab):
    sim, s = lab
    _configure(sim, "srv2", dhcp=None)
    assert s["pc1"].execute("ipconfig /renew").startswith("DHCP request failed")


def test_server_skips_addresses_in_use(lab):
    sim, s = lab
    _configure(sim, "srv2", dhcp=[_pool(start="192.168.10.100")])
    s["pc1"].execute("ipconfig /renew")
    assert _address(sim, "pc1") == "192.168.10.101"     # .100 is SRV2 itself


# ---------------------------------------------------------------------------
# DNS
# ---------------------------------------------------------------------------

RECORDS = [{"name": "www.lab.local", "address": "192.168.10.100"},
           {"name": "srv1.lab.local", "address": "10.0.0.100"}]


def _static_pc1(s, dns: str | None = "10.0.0.100") -> None:
    s["pc1"].execute("ipconfig 192.168.10.21 255.255.255.0 192.168.10.1")
    if dns:
        s["pc1"].execute(f"ipconfig /dns {dns}")


def test_nslookup_through_the_router(lab):
    sim, s = lab
    _configure(sim, "srv1", dns=RECORDS)
    _static_pc1(s)
    out = s["pc1"].execute("nslookup www.lab.local")
    assert "Server:  [10.0.0.100]" in out
    assert "Name:    www.lab.local\nAddress:  192.168.10.100" in out
    # names are not case-sensitive
    assert "Address:  10.0.0.100" in s["pc1"].execute("nslookup SRV1.Lab.Local")
    assert _services(sim, "srv1").dns_queries == 2


def test_unknown_name_is_nxdomain(lab):
    sim, s = lab
    _configure(sim, "srv1", dns=RECORDS)
    _static_pc1(s)
    assert "can't find ftp.lab.local: Non-existent domain" in s["pc1"].execute("nslookup ftp.lab.local")


def test_dns_off_times_out(lab):
    sim, s = lab
    _configure(sim, "srv1", dns=None)
    _static_pc1(s)
    assert "DNS request timed out." in s["pc1"].execute("nslookup www.lab.local")


def test_no_dns_server_configured(lab):
    sim, s = lab
    _static_pc1(s, dns=None)
    assert "Default servers are not available" in s["pc1"].execute("nslookup www.lab.local")


def test_ping_by_name(lab):
    sim, s = lab
    _configure(sim, "srv1", dns=RECORDS)
    _static_pc1(s)
    out = s["pc1"].execute("ping www.lab.local")
    assert 'Translating "www.lab.local"...domain server (10.0.0.100) [OK]' in out
    assert "Sending 5, 100-byte ICMP Echos to 192.168.10.100" in out
    assert "Success rate is 100 percent" in out
    assert "Unrecognized host" in s["pc1"].execute("ping nowhere.lab.local")


def test_dns_server_from_dhcp(lab):
    sim, s = lab
    _configure(sim, "srv1", dhcp=[_pool()], dns=RECORDS)
    _cfg(s["r1"], "interface g0/0", "ip helper-address 10.0.0.100")
    s["pc1"].execute("ipconfig /renew")
    assert "DNS Servers.....................: 10.0.0.100" in s["pc1"].execute("ipconfig /all")
    assert "Address:  192.168.10.100" in s["pc1"].execute("nslookup www.lab.local")
    # a static setting wins; "none" clears it
    s["pc1"].execute("ipconfig /dns 192.168.10.100")
    assert "Server:  [192.168.10.100]" in s["pc1"].execute("nslookup www.lab.local")
    s["pc1"].execute("ipconfig /dns none")
    assert "Server:  [10.0.0.100]" in s["pc1"].execute("nslookup www.lab.local")


# ---------------------------------------------------------------------------
# Syslog
# ---------------------------------------------------------------------------

def _entries(sim, dev: str = "srv1") -> list[dict]:
    return _services(sim, dev).to_dict(sim.lab_time)["syslog"]["entries"]


def test_router_logs_to_the_server(lab):
    sim, s = lab
    _configure(sim, "srv1", syslog=True)
    _cfg(s["r1"], "logging host 10.0.0.100")
    _cfg(s["r1"], "interface g0/0", "shutdown")
    sim.advance_time(1)
    entries = _entries(sim)
    assert entries, "no syslog message arrived"
    assert all(e["source"] == "10.0.0.1" and e["hostname"] == "R1" for e in entries)
    texts = [e["text"] for e in entries]
    assert any(t.startswith("%LINK-5-CHANGED: Interface GigabitEthernet0/0") for t in texts)
    assert any(t.startswith("%SYS-5-CONFIG_I") for t in texts)


def test_switch_logs_from_its_management_interface(lab):
    sim, s = lab
    _configure(sim, "srv1", syslog=True)
    _cfg(s["sw1"], "interface vlan 1", "ip address 192.168.10.2 255.255.255.0", "no shutdown",
         "exit", "ip default-gateway 192.168.10.1", "logging host 10.0.0.100")
    sim.advance_time(1)
    _cfg(s["sw1"], "interface fa0/3", "shutdown")
    sim.advance_time(1)
    texts = [(e["source"], e["text"]) for e in _entries(sim)]
    assert ("192.168.10.2", "%LINK-5-CHANGED: Interface FastEthernet0/3, changed state to "
                            "administratively down") in texts


def test_syslog_off_stores_nothing(lab):
    sim, s = lab
    _configure(sim, "srv1", syslog=False)
    _cfg(s["r1"], "logging host 10.0.0.100", "interface g0/0", "shutdown")
    sim.advance_time(1)
    assert _entries(sim) == []


def test_logging_trap_filters_by_severity(lab):
    sim, s = lab
    _configure(sim, "srv1", syslog=True)
    _cfg(s["r1"], "logging host 10.0.0.100", "logging trap warnings")
    _cfg(s["r1"], "interface g0/0", "shutdown")
    sim.advance_time(1)
    assert _entries(sim) == []           # LINK-5 and SYS-5 are notifications
    _cfg(s["r1"], "interface g0/0", "no shutdown")
    _cfg(s["r1"], "logging trap 3")
    _cfg(s["r1"], "interface g0/1", "shutdown", "no shutdown")
    sim.advance_time(1)
    assert all(e["severity"] <= 3 for e in _entries(sim))


def test_logging_host_commands_and_running_config(lab):
    sim, s = lab
    out = _cfg(s["r1"], "logging host 10.0.0.100", "logging 10.0.0.101",
               "logging host nowhere", "logging trap warnings")
    assert out[2].endswith("% Invalid input detected at '^' marker.")
    cfg = sim.topology.devices["r1"].config
    assert cfg.logging_hosts == ["10.0.0.100", "10.0.0.101"]
    run = s["r1"].execute("show running-config")
    assert "logging trap warnings\nlogging host 10.0.0.100\nlogging host 10.0.0.101" in run
    _cfg(s["r1"], "no logging host 10.0.0.101", "no logging trap")
    assert cfg.logging_hosts == ["10.0.0.100"]
    assert "logging trap" not in s["r1"].execute("show running-config")


def test_clear_syslog(lab):
    sim, s = lab
    _configure(sim, "srv1", syslog=True)
    _cfg(s["r1"], "logging host 10.0.0.100", "interface g0/0", "shutdown")
    sim.advance_time(1)
    _services(sim, "srv1").clear_syslog()
    assert _entries(sim) == []


# ---------------------------------------------------------------------------
# Configuration checks and the trace
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("pools, message", [
    ([_pool(mask="255.255.255.1")], "not a valid subnet mask"),
    ([_pool(default_router="10.0.0.1")], "not in 192.168.10.0/24"),
    ([_pool(start="10.0.0.5")], "not a host address"),
    ([_pool(max_users=0)], "at least 1"),
    ([_pool(), _pool(name="LAN2", network="192.168.10.128", mask="255.255.255.128")], "overlaps"),
    ([_pool(), _pool()], "used twice"),
    ([_pool(name="bad name")], "Pool name"),
    ([_pool(domain_name="-bad-")], "not a valid domain name"),
])
def test_bad_pool_is_rejected(lab, pools, message):
    sim, s = lab
    svc = _services(sim, "srv2")
    _configure(sim, "srv2", dhcp=[_pool()])
    with pytest.raises(ValueError, match=message):
        svc.configure({"dhcp": {"enabled": True, "pools": pools}})
    assert list(svc.dhcp.pools) == ["LAN"]      # unchanged


def test_pool_network_may_be_any_address_in_the_subnet(lab):
    sim, s = lab
    svc = _services(sim, "srv2")
    _configure(sim, "srv2", dhcp=[_pool(network="192.168.10.5")])
    assert str(svc.dhcp.pools["LAN"].network) == "192.168.10.0/24"
    # The case from the panel: a /21 given by its gateway's address.
    _configure(sim, "srv2", dhcp=[_pool(name="VLAN-10", network="172.16.10.1",
                                        mask="255.255.248.0", default_router="172.16.10.1", start="")])
    assert str(svc.dhcp.pools["VLAN-10"].network) == "172.16.8.0/21"
    # Written that way, a pool that falls in the same subnet still collides.
    with pytest.raises(ValueError, match=r"overlaps pool VLAN-10 \(172.16.8.0/21\)"):
        svc.configure({"dhcp": {"enabled": True, "pools": [
            _pool(name="VLAN-10", network="172.16.10.1", mask="255.255.248.0",
                  default_router="172.16.10.1", start=""),
            _pool(name="VLAN-11", network="172.16.11.1", mask="255.255.255.0",
                  default_router="172.16.11.1", start="")]}})


@pytest.mark.parametrize("records, message", [
    ([{"name": "bad_name", "address": "1.2.3.4"}], "not a valid host name"),
    ([{"name": "a.lab", "address": "1.2.3"}], "not an IPv4 address"),
    ([{"name": "a.lab", "address": "1.2.3.4"}, {"name": "A.lab", "address": "1.2.3.4"}], "listed twice"),
])
def test_bad_dns_record_is_rejected(lab, records, message):
    sim, s = lab
    with pytest.raises(ValueError, match=message):
        _services(sim, "srv1").configure({"dns": {"enabled": True, "records": records}})


def test_dns_and_syslog_packets_survive_the_trace(lab):
    sim, s = lab
    _configure(sim, "srv1", dns=RECORDS, syslog=True)
    _static_pc1(s)
    s["pc1"].execute("nslookup www.lab.local")
    _cfg(s["r1"], "logging host 10.0.0.100", "interface g0/0", "shutdown")
    sim.advance_time(1)
    data = trace_to_json(sim.trace)
    text = json.dumps(data)
    assert '"payload_type": "dns"' in text and '"payload_type": "syslog"' in text
    assert trace_to_json(trace_from_json(data)) == data


# ---------------------------------------------------------------------------
# Routers and switches as clients
# ---------------------------------------------------------------------------

def test_a_switch_and_a_router_look_names_up_with_the_server(lab):
    sim, s = lab
    _configure(sim, "srv1", dns=[{"name": "files.lab.local", "address": "192.168.10.100"}])
    _cfg(s["sw1"], "interface vlan 1", "ip address 192.168.10.2 255.255.255.0", "no shutdown", "exit",
         "ip default-gateway 192.168.10.1")
    for dev in ("sw1", "r1"):
        _cfg(s[dev], "ip name-server 10.0.0.100", "ip domain-name lab.local")
        out = s[dev].execute("ping files")
        assert 'Translating "files"...domain server (10.0.0.100) [OK]' in out
        assert "Echos to 192.168.10.100" in out and "!" in out
        assert "files.lab.local" in s[dev].execute("show hosts")
    assert "router interfaces only" in _cfg(s["sw1"], "interface vlan 1", "ip address dhcp")[1]


def test_a_router_port_leases_from_the_server_through_a_switch(lab):
    sim, s = lab
    _cfg(s["r1"], "interface g0/0", "ip address dhcp")
    _configure(sim, "srv2", dhcp=[_pool()])
    sim.advance_time(1)
    out = s["r1"].execute("show ip interface brief")
    assert "192.168.10.11" in out and "DHCP" in out

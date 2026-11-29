"""
DHCP snooping and dynamic ARP inspection (DAI).

    R1 (server, 192.168.1.1) Gi0/0 ── Fa0/1 SW1 Fa0/2 ── PC1
    R2 (rogue,  192.168.1.254) Gi0/0 ── Fa0/5     Fa0/3 ── PC2
                                                  Fa0/4 ── PC3

R1 hands out 192.168.1.11+ with gateway .1; the rogue R2 hands out
192.168.1.0/24 with itself (.254) as the gateway.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.events import FrameDropped
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def _router(i: int) -> Device:
    r = Device(id=f"r{i}", model=DeviceModel.ROUTER, hostname=f"R{i}")
    r.supports_svi = r.supports_l3_routing = True
    r.add_interface(Interface(name="GigabitEthernet0/0", mac=MACAddress(f"aa:bb:cc:00:0{i}:00")))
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
    for n, (a, ia, b, ib) in enumerate([
            ("r1", "GigabitEthernet0/0", "sw1", "FastEthernet0/1"),
            ("r2", "GigabitEthernet0/0", "sw1", "FastEthernet0/5"),
            ("pc1", "FastEthernet0", "sw1", "FastEthernet0/2"),
            ("pc2", "FastEthernet0", "sw1", "FastEthernet0/3"),
            ("pc3", "FastEthernet0", "sw1", "FastEthernet0/4")]):
        topo.add_link(Link(id=f"l{n}", endpoint_a=(a, ia), endpoint_b=(b, ib)))
    sim = Simulation(topo, seed=5)
    s = {d.id: CLISession(device_id=d.id, simulation=sim) for d in devices}
    for dev in ("r1", "r2", "sw1"):
        s[dev].execute("enable")
    _cfg(s["r1"], "interface g0/0", "ip address 192.168.1.1 255.255.255.0", "exit",
         "ip dhcp excluded-address 192.168.1.1 192.168.1.10",
         "ip dhcp pool LAN", "network 192.168.1.0 255.255.255.0", "default-router 192.168.1.1")
    return sim, s


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _rogue(s) -> None:
    _cfg(s["r2"], "interface g0/0", "ip address 192.168.1.254 255.255.255.0", "exit",
         "ip dhcp pool EVIL", "network 192.168.1.0 255.255.255.0",
         "default-router 192.168.1.254")


def _snoop(s, *extra: str) -> None:
    """Snooping on VLAN 1 with R1's port trusted and option 82 off (the usual lab)."""
    _cfg(s["sw1"], "ip dhcp snooping", "ip dhcp snooping vlan 1",
         "no ip dhcp snooping information option",
         "interface fa0/1", "ip dhcp snooping trust", *extra)


def _gateway(sim, pc: str):
    return sim.topology.devices[pc].interfaces["FastEthernet0"].default_gateway


def _logs(sim, mnemonic: str) -> list[str]:
    return [e.text for e in sim.syslog if e.mnemonic == mnemonic]


def _drops(sim, text: str) -> list[FrameDropped]:
    return [e for e in sim.trace if isinstance(e, FrameDropped) and text in e.reason]


# ---------------------------------------------------------------------------
# DHCP snooping
# ---------------------------------------------------------------------------

def test_rogue_server_wins_without_snooping(lab):
    sim, s = lab
    _rogue(s)
    _cfg(s["r1"], "no service dhcp")
    s["pc1"].execute("ipconfig /renew")
    assert _gateway(sim, "pc1") == "192.168.1.254"


def test_snooping_drops_the_rogue_servers_offers(lab):
    sim, s = lab
    _rogue(s)
    _snoop(s)
    assert "192.168.1.11" in s["pc1"].execute("ipconfig /renew")
    assert _gateway(sim, "pc1") == "192.168.1.1"
    logs = _logs(sim, "DHCP_SNOOPING_UNTRUSTED_PORT")
    assert logs and "message type: DHCPOFFER, MAC sa: aabb.cc00.0200" in logs[0]
    # With the real server gone, the rogue cannot step in.
    _cfg(s["r1"], "no service dhcp")
    assert s["pc2"].execute("ipconfig /renew") == "DHCP request failed. "


def test_no_trusted_port_means_no_addresses(lab):
    sim, s = lab
    _cfg(s["sw1"], "ip dhcp snooping", "ip dhcp snooping vlan 1",
         "no ip dhcp snooping information option")
    assert s["pc1"].execute("ipconfig /renew") == "DHCP request failed. "
    assert _drops(sim, "server message on an untrusted port")


def test_option_82_from_the_switch_is_refused_by_the_ios_server(lab):
    sim, s = lab
    _cfg(s["sw1"], "ip dhcp snooping", "ip dhcp snooping vlan 1",
         "interface fa0/1", "ip dhcp snooping trust")
    assert s["pc1"].execute("ipconfig /renew") == "DHCP request failed. "
    assert _drops(sim, "option 82 with giaddr 0.0.0.0")
    # Fix 1: trust relay information on the router interface.
    _cfg(s["r1"], "interface g0/0", "ip dhcp relay information trusted")
    assert "192.168.1.11" in s["pc1"].execute("ipconfig /renew")
    assert " ip dhcp relay information trusted" in s["r1"].execute("show running-config")
    # Fix 2: trust it everywhere.
    _cfg(s["r1"], "interface g0/0", "no ip dhcp relay information trusted", "exit",
         "ip dhcp relay information trust-all")
    assert "192.168.1.12" in s["pc2"].execute("ipconfig /renew")
    assert "ip dhcp relay information trust-all" in s["r1"].execute("show running-config")
    # Fix 3: stop the switch inserting it.
    _cfg(s["r1"], "no ip dhcp relay information trust-all")
    _cfg(s["sw1"], "no ip dhcp snooping information option")
    assert "192.168.1.13" in s["pc3"].execute("ipconfig /renew")


def test_binding_table(lab):
    sim, s = lab
    _snoop(s)
    s["pc1"].execute("ipconfig /renew")
    s["pc2"].execute("ipconfig /renew")
    out = s["sw1"].execute("show ip dhcp snooping binding")
    assert ("00:50:79:66:68:01   192.168.1.11     86400       dhcp-snooping  1     FastEthernet0/2"
            in out)
    assert "192.168.1.12" in out and "Total number of bindings: 2" in out
    s["pc1"].execute("ipconfig /release")
    out = s["sw1"].execute("show ip dhcp snooping binding")
    assert "192.168.1.11" not in out and "Total number of bindings: 1" in out
    s["sw1"].execute("clear ip dhcp snooping binding *")
    assert "Total number of bindings: 0" in s["sw1"].execute("show ip dhcp snooping binding")


def test_bindings_expire_with_the_lease(lab):
    sim, s = lab
    _cfg(s["r1"], "ip dhcp pool LAN", "lease 0 0 10")
    _snoop(s)
    s["pc1"].execute("ipconfig /renew")
    assert "600" in s["sw1"].execute("show ip dhcp snooping binding")
    sim.advance_time(601)
    assert "Total number of bindings: 0" in s["sw1"].execute("show ip dhcp snooping binding")


def test_snooping_only_on_its_vlans(lab):
    sim, s = lab
    _rogue(s)
    _cfg(s["r1"], "no service dhcp")
    _cfg(s["sw1"], "ip dhcp snooping", "ip dhcp snooping vlan 10")
    s["pc1"].execute("ipconfig /renew")
    assert _gateway(sim, "pc1") == "192.168.1.254"      # VLAN 1 is not snooped
    # Configured VLANs do nothing until snooping is on globally.
    _cfg(s["sw1"], "no ip dhcp snooping", "ip dhcp snooping vlan 1")
    s["pc2"].execute("ipconfig /renew")
    assert _gateway(sim, "pc2") == "192.168.1.254"
    assert "Switch DHCP snooping is disabled" in s["sw1"].execute("show ip dhcp snooping")


def test_rate_limit_err_disables_the_port(lab):
    sim, s = lab
    _snoop(s, "interface fa0/2", "ip dhcp snooping limit rate 1")
    assert s["pc1"].execute("ipconfig /renew") == "DHCP request failed. "
    iface = sim.topology.devices["sw1"].interfaces["FastEthernet0/2"]
    assert iface.err_disabled == "dhcp-rate-limit"
    assert _logs(sim, "DHCP_SNOOPING_ERRDISABLE_WARNING")
    assert any("dhcp-rate-limit error detected on FastEthernet0/2" in t
               for t in _logs(sim, "ERR_DISABLE"))


def test_client_mac_must_match_the_source(lab):
    sim, s = lab
    _snoop(s)
    assert "192.168.1.11" in s["pc1"].execute("ipconfig /renew")     # the genuine one is fine
    # A spoofed DISCOVER: chaddr says PC2, the frame comes from PC1.
    switch = sim.get_switch("sw1")
    from simulator_core.frames import DHCPMessage, EthernetFrame, IPv4Packet
    from simulator_core.addresses import BROADCAST_MAC
    from ipaddress import IPv4Address
    msg = DHCPMessage(DHCPMessage.DISCOVER, 99, MACAddress("00:50:79:66:68:02"))
    frame = EthernetFrame(src_mac=MACAddress("00:50:79:66:68:01"), dst_mac=BROADCAST_MAC,
                          ethertype=EthernetFrame.ETHERTYPE_IPV4, frame_id="spoof",
                          payload=IPv4Packet(src=IPv4Address("0.0.0.0"),
                                             dst=IPv4Address("255.255.255.255"),
                                             protocol=17, ttl=64, payload=msg))
    assert switch._snoop_dhcp(0, frame, "FastEthernet0/2", 1) is None
    assert _logs(sim, "DHCP_SNOOPING_MATCH_MAC_FAIL")
    _cfg(s["sw1"], "no ip dhcp snooping verify mac-address")
    assert switch._snoop_dhcp(0, frame, "FastEthernet0/2", 1) is not None


def test_option_82_on_an_untrusted_port_is_dropped_unless_allowed(lab):
    sim, s = lab
    _snoop(s)
    switch = sim.get_switch("sw1")
    from simulator_core.frames import DHCPMessage, EthernetFrame, IPv4Packet
    from simulator_core.addresses import BROADCAST_MAC
    from ipaddress import IPv4Address
    mac = MACAddress("00:50:79:66:68:01")
    msg = DHCPMessage(DHCPMessage.DISCOVER, 7, mac, relay_info="circuit-id from-downstream")
    frame = EthernetFrame(src_mac=mac, dst_mac=BROADCAST_MAC,
                          ethertype=EthernetFrame.ETHERTYPE_IPV4, frame_id="o82",
                          payload=IPv4Packet(src=IPv4Address("0.0.0.0"),
                                             dst=IPv4Address("255.255.255.255"),
                                             protocol=17, ttl=64, payload=msg))
    assert switch._snoop_dhcp(0, frame, "FastEthernet0/2", 1) is None
    _cfg(s["sw1"], "ip dhcp snooping information option allow-untrusted")
    kept = switch._snoop_dhcp(0, frame, "FastEthernet0/2", 1)
    assert kept is not None and kept.payload.dhcp.relay_info == "circuit-id from-downstream"
    assert "Option 82 on untrusted port is allowed" in s["sw1"].execute("show ip dhcp snooping")


def test_switch_inserts_and_removes_option_82(lab):
    sim, s = lab
    _cfg(s["sw1"], "ip dhcp snooping", "ip dhcp snooping vlan 1",
         "interface fa0/1", "ip dhcp snooping trust")
    _cfg(s["r1"], "interface g0/0", "ip dhcp relay information trusted")
    s["pc1"].execute("ipconfig /renew")
    from simulator_core.events import FrameArrival
    seen = [(e.device_id, e.frame.payload.dhcp) for e in sim.trace
            if isinstance(e, FrameArrival) and e.frame.payload is not None
            and getattr(e.frame.payload, "dhcp", None) is not None]
    at_router = [m for d, m in seen if d == "r1"]
    at_pc = [m for d, m in seen if d == "pc1"]
    assert at_router and all("circuit-id vlan1-Fa0/2" in m.relay_info for m in at_router)
    assert at_pc and all(m.relay_info is None for m in at_pc)


def test_show_ip_dhcp_snooping(lab):
    sim, s = lab
    _snoop(s, "interface fa0/2", "ip dhcp snooping limit rate 10")
    out = s["sw1"].execute("show ip dhcp snooping")
    assert "Switch DHCP snooping is enabled" in out
    assert "DHCP snooping is operational on following VLANs:\n1" in out
    assert "Insertion of option 82 is disabled" in out
    assert "FastEthernet0/1            yes        yes             unlimited" in out
    assert "FastEthernet0/2            no         no              10" in out


# ---------------------------------------------------------------------------
# Dynamic ARP inspection
# ---------------------------------------------------------------------------

def _dai(s, *extra: str) -> None:
    _snoop(s)
    _cfg(s["sw1"], "ip arp inspection vlan 1", "interface fa0/1", "ip arp inspection trust", *extra)


def test_dai_permits_dhcp_clients_and_drops_static_hosts(lab):
    sim, s = lab
    _dai(s)
    s["pc1"].execute("ipconfig /renew")
    s["pc3"].execute("ipconfig 192.168.1.50 255.255.255.0 192.168.1.1")
    assert "Success rate is 100 percent" in s["pc1"].execute("ping 192.168.1.1")
    assert "Success rate is 0 percent" in s["pc3"].execute("ping 192.168.1.1")
    deny = _logs(sim, "DHCP_SNOOPING_DENY")
    assert deny == ["%SW_DAI-4-DHCP_SNOOPING_DENY: 1 Invalid ARPs (Req) on Fa0/4, vlan 1."
                    "([0050.7966.6803/192.168.1.50/0000.0000.0000/192.168.1.1/"
                    "00:00:00 UTC Mon Mar 1 1993])"]
    stats = s["sw1"].execute("show ip arp inspection statistics")
    assert "    1              2              1              1              0" in stats


def test_ip_source_binding_lets_a_static_host_through(lab):
    sim, s = lab
    _dai(s)
    s["pc3"].execute("ipconfig 192.168.1.50 255.255.255.0 192.168.1.1")
    _cfg(s["sw1"], "ip source binding 0050.7966.6803 vlan 1 192.168.1.50 interface Fa0/4")
    assert "Success rate is 100 percent" in s["pc3"].execute("ping 192.168.1.1")
    out = s["sw1"].execute("show ip source binding")
    assert "00:50:79:66:68:03   192.168.1.50     infinite    static         1     FastEthernet0/4" in out
    assert ("ip source binding 0050.7966.6803 vlan 1 192.168.1.50 interface Fa0/4"
            in s["sw1"].execute("show running-config"))
    _cfg(s["sw1"], "no ip source binding 0050.7966.6803 vlan 1 192.168.1.50 interface Fa0/4")
    assert "static" not in s["sw1"].execute("show ip source binding")


def test_a_spoofed_address_is_dropped(lab):
    sim, s = lab
    _dai(s)
    s["pc1"].execute("ipconfig /renew")                     # PC1 = .11
    # PC2 claims PC1's address.
    s["pc2"].execute("ipconfig 192.168.1.11 255.255.255.0 192.168.1.1")
    assert "Success rate is 0 percent" in s["pc2"].execute("ping 192.168.1.1")
    assert "on Fa0/3, vlan 1.([0050.7966.6802/192.168.1.11/" in _logs(sim, "DHCP_SNOOPING_DENY")[0]


def test_trusted_ports_are_not_inspected(lab):
    sim, s = lab
    _cfg(s["sw1"], "ip arp inspection vlan 1", "interface fa0/1", "ip arp inspection trust",
         "interface fa0/4", "ip arp inspection trust")
    s["pc3"].execute("ipconfig 192.168.1.50 255.255.255.0 192.168.1.1")
    assert "Success rate is 100 percent" in s["pc3"].execute("ping 192.168.1.1")


def test_dai_rate_limit_err_disables_the_port(lab):
    sim, s = lab
    _dai(s, "interface fa0/2", "ip arp inspection limit rate 1")
    s["pc1"].execute("ipconfig /renew")
    s["pc2"].execute("ipconfig /renew")
    s["pc1"].execute("ping 192.168.1.1")            # ARP 1
    s["pc1"].execute("ping 192.168.1.12")           # ARP 2 in the same second
    iface = sim.topology.devices["sw1"].interfaces["FastEthernet0/2"]
    assert iface.err_disabled == "arp-inspection"
    assert _logs(sim, "PACKET_RATE_EXCEEDED") == [
        "%SW_DAI-4-PACKET_RATE_EXCEEDED: 2 packets received in 1000 milliseconds on Fa0/2."]


def test_rate_limit_counts_per_second(lab):
    sim, s = lab
    _dai(s, "interface fa0/2", "ip arp inspection limit rate 1")
    s["pc1"].execute("ipconfig /renew")
    s["pc2"].execute("ipconfig /renew")
    s["pc1"].execute("ping 192.168.1.1")
    sim.advance_time(1)
    s["pc1"].execute("ping 192.168.1.12")
    assert sim.topology.devices["sw1"].interfaces["FastEthernet0/2"].err_disabled is None


def test_dai_validate_checks(lab):
    sim, s = lab
    _dai(s)
    _cfg(s["sw1"], "ip arp inspection validate src-mac dst-mac ip")
    switch = sim.get_switch("sw1")
    from ipaddress import IPv4Address
    from simulator_core.addresses import BROADCAST_MAC, ZERO_MAC
    from simulator_core.frames import ARPMessage, EthernetFrame
    pc1 = MACAddress("00:50:79:66:68:01")
    arp = ARPMessage(ARPMessage.ARP_REQUEST, MACAddress("00:50:79:66:68:09"),
                     IPv4Address("192.168.1.11"), ZERO_MAC, IPv4Address("192.168.1.1"))
    frame = EthernetFrame(src_mac=pc1, dst_mac=BROADCAST_MAC,
                          ethertype=EthernetFrame.ETHERTYPE_ARP, frame_id="v", payload=arp)
    assert not switch._inspect_arp(0, frame, "FastEthernet0/2", 1)
    assert switch.dai.stats_for(1).src_mac_failures == 1
    bad_ip = replace(frame, payload=replace(arp, sender_mac=pc1, sender_ip=IPv4Address("0.0.0.0")))
    assert not switch._inspect_arp(0, bad_ip, "FastEthernet0/2", 1)
    assert switch.dai.stats_for(1).ip_failures == 1
    assert len(_logs(sim, "INVALID_ARP")) == 2
    out = s["sw1"].execute("show ip arp inspection vlan 1")
    assert "Source Mac Validation      : Enabled" in out
    assert "    1     Enabled          Active" in out
    assert ("ip arp inspection validate src-mac dst-mac ip"
            in s["sw1"].execute("show running-config"))
    _cfg(s["sw1"], "no ip arp inspection validate dst-mac")
    assert switch.dai.validate == {"src-mac", "ip"}
    _cfg(s["sw1"], "no ip arp inspection validate")
    assert switch.dai.validate == set()


def test_show_ip_arp_inspection_interfaces(lab):
    sim, s = lab
    _dai(s, "interface fa0/3", "ip arp inspection limit rate none", "interface fa0/4",
         "ip arp inspection limit rate 100")
    out = s["sw1"].execute("show ip arp inspection interfaces")
    assert " Fa0/1            Trusted               None               N/A" in out
    assert " Fa0/2            Untrusted               15                 1" in out
    assert " Fa0/3            Untrusted             None               N/A" in out
    assert " Fa0/4            Untrusted              100                 1" in out


def test_clear_ip_arp_inspection_statistics(lab):
    sim, s = lab
    _dai(s)
    s["pc3"].execute("ipconfig 192.168.1.50 255.255.255.0 192.168.1.1")
    s["pc3"].execute("ping 192.168.1.1")
    assert sim.get_switch("sw1").dai.stats_for(1).dropped == 1
    s["sw1"].execute("clear ip arp inspection statistics")
    assert sim.get_switch("sw1").dai.stats_for(1).dropped == 0


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def test_running_config(lab):
    sim, s = lab
    _dai(s, "interface fa0/2", "ip arp inspection limit rate 20", "ip dhcp snooping limit rate 5")
    _cfg(s["sw1"], "ip dhcp snooping information option allow-untrusted",
         "no ip dhcp snooping verify mac-address", "interface fa0/2", "spanning-tree portfast")
    run = s["sw1"].execute("show running-config")
    assert ("ip arp inspection vlan 1\n!\n"
            "ip dhcp snooping vlan 1\n"
            "no ip dhcp snooping information option\n"
            "ip dhcp snooping information option allow-untrusted\n"
            "no ip dhcp snooping verify mac-address\n"
            "ip dhcp snooping\n") in run
    assert ("interface FastEthernet0/1\n ip arp inspection trust\n ip dhcp snooping trust\n!"
            in run)
    assert ("interface FastEthernet0/2\n ip arp inspection limit rate 20\n"
            " spanning-tree portfast\n ip dhcp snooping limit rate 5\n!") in run
    _cfg(s["sw1"], "no ip dhcp snooping", "no ip dhcp snooping vlan 1", "ip dhcp snooping information option",
         "no ip dhcp snooping information option allow-untrusted", "ip dhcp snooping verify mac-address",
         "no ip arp inspection vlan 1",
         "interface fa0/1", "no ip dhcp snooping trust", "no ip arp inspection trust",
         "interface fa0/2", "no ip arp inspection limit rate", "no ip dhcp snooping limit rate")
    run = s["sw1"].execute("show running-config")
    assert "ip dhcp snooping" not in run and "ip arp inspection" not in run


def test_commands_belong_to_the_right_device(lab):
    sim, s = lab
    assert _cfg(s["r1"], "ip dhcp snooping") == [
        "% DHCP snooping and ARP inspection are supported on switches only."]
    assert _cfg(s["sw1"], "ip dhcp relay information trust-all") == [
        "% DHCP relay information is supported on routers only."]


def test_help(lab):
    sim, s = lab
    s["sw1"].execute("configure terminal")
    out = s["sw1"].execute("ip dhcp snooping ?")
    assert "vlan" in out and "information" in out and "verify" in out
    out = s["sw1"].execute("ip arp inspection ?")
    assert "vlan" in out and "validate" in out
    s["sw1"].execute("interface fa0/2")
    out = s["sw1"].execute("ip dhcp snooping ?")
    assert "trust" in out and "limit" in out

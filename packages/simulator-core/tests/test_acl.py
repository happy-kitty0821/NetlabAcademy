"""
IPv4 access lists (l3/acl.py, cli/acl.py): numbered and named standard and
extended lists, ip access-group in / out on routers and multilayer
switches, the implicit deny, counters, logging, show commands, the
running configuration and reloading it.
"""

from __future__ import annotations

from ipaddress import IPv4Address

import pytest

from simulator_core import startup
from simulator_core.frames import DHCPMessage, DNSMessage, ICMPMessage, IPv4Packet, UDPProbe
from simulator_core.addresses import MACAddress
from simulator_core.l3 import acl as A

from tests.test_ospf import build, cli, conf, show


# ---------------------------------------------------------------------------
# Topology: PC1, PC3 - SW1 - R1 - R2 - PC2
#   10.1.1.0/24   10.0.12.0/30   10.2.2.0/24
# ---------------------------------------------------------------------------

def lab(r2_extra=(), r1_extra=()):
    sim = build(["r1", "r2"],
                [("pc1:eth0", "sw1:Fa0/1"), ("pc3:eth0", "sw1:Fa0/2"), ("sw1:Fa0/8", "r1:Gi0/0"),
                 ("r1:Gi0/1", "r2:Gi0/1"), ("r2:Gi0/0", "pc2:eth0")],
                switches=["sw1"],
                hosts=[("pc1", "10.1.1.10/24", "10.1.1.1"), ("pc2", "10.2.2.10/24", "10.2.2.1"),
                       ("pc3", "10.1.1.11/24", "10.1.1.1")])
    conf(sim, "r1", "interface gi0/0", "ip address 10.1.1.1 255.255.255.0", "no shutdown",
         "interface gi0/1", "ip address 10.0.12.1 255.255.255.252", "no shutdown",
         "exit", "ip route 10.2.2.0 255.255.255.0 10.0.12.2", *r1_extra)
    conf(sim, "r2", "interface gi0/0", "ip address 10.2.2.1 255.255.255.0", "no shutdown",
         "interface gi0/1", "ip address 10.0.12.2 255.255.255.252", "no shutdown",
         "exit", "ip route 10.1.1.0 255.255.255.0 10.0.12.1", *r2_extra)
    return sim


def ping(sim, dev, target) -> str:
    return cli(sim, dev).execute(f"ping {target}")


def drops(sim) -> list[str]:
    return [e.reason for e in sim.trace if type(e).__name__ == "FrameDropped"]


def test_without_an_access_list_the_lab_pings():
    sim = lab()
    out = ping(sim, "pc1", "10.2.2.10")
    assert "Success rate is" in out and "(0/" not in out


def test_standard_list_out_denies_a_host_and_counts():
    sim = lab(r2_extra=("access-list 10 deny host 10.1.1.10", "access-list 10 permit any",
                        "interface gi0/0", "ip access-group 10 out"))
    out = ping(sim, "pc1", "10.2.2.10")
    assert "UUUUU" in out
    assert "administratively prohibited" in out
    assert any("denied by access list 10 out on Gi0/0 (entry 10)" in r for r in drops(sim))
    shown = show(sim, "r2", "show access-lists")
    assert "Standard IP access list 10" in shown
    assert "    10 deny   10.1.1.10 (5 matches)" in shown
    assert "    20 permit any" in shown
    # Another host on the same LAN is let through by entry 20.
    out = ping(sim, "pc3", "10.2.2.10")
    assert "!!!!" in out
    assert "    20 permit any (" in show(sim, "r2", "show access-lists 10")


def test_implicit_deny_at_the_end():
    sim = lab(r2_extra=("access-list 5 permit 10.9.9.0 0.0.0.255",
                        "interface gi0/1", "ip access-group 5 in"))
    assert "UUUUU" in ping(sim, "pc1", "10.2.2.10")
    assert any("(implicit deny)" in r for r in drops(sim))
    # The implicit deny has no counter.
    assert "matches" not in show(sim, "r2", "show ip access-lists 5")


def test_applied_but_undefined_or_empty_list_permits_everything():
    sim = lab(r2_extra=("interface gi0/1", "ip access-group 99 in",
                        "exit", "ip access-list extended EMPTY",
                        "interface gi0/0", "ip access-group EMPTY out"))
    assert "!!!!" in ping(sim, "pc1", "10.2.2.10")


def test_named_extended_list_blocks_echo_but_not_traceroute_probes():
    sim = lab(r2_extra=("ip access-list extended NOPING",
                        "remark no pings to the servers",
                        "deny icmp any 10.2.2.0 0.0.0.255 echo",
                        "permit ip any any",
                        "interface gi0/1", "ip access-group NOPING in"))
    assert "UUUUU" in ping(sim, "pc1", "10.2.2.10")
    # R1's traceroute uses UDP probes: entry 20 lets them through.
    trace = cli(sim, "r1").execute("traceroute 10.2.2.10")
    assert "10.2.2.10" in trace and "!A" not in trace
    shown = show(sim, "r2", "show access-lists NOPING")
    assert "Extended IP access list NOPING" in shown
    assert "    10 deny icmp any 10.2.2.0 0.0.0.255 echo (5 matches)" in shown
    running = show(sim, "r2", "show running-config")
    assert ("ip access-list extended NOPING\n remark no pings to the servers\n"
            " deny icmp any 10.2.2.0 0.0.0.255 echo\n permit ip any any") in running
    assert " ip access-group NOPING in" in show(sim, "r2", "show running-config interface gi0/1")


def test_udp_port_range_denies_traceroute_with_bang_a():
    sim = lab(r2_extra=("access-list 120 deny udp any any range 33434 33534",
                        "access-list 120 permit ip any any",
                        "interface gi0/1", "ip access-group 120 in"))
    trace = cli(sim, "r1").execute("traceroute 10.2.2.10")
    assert "!A" in trace
    assert "!!!!" in ping(sim, "pc1", "10.2.2.10")
    assert "deny udp any any range 33434 33534" in show(sim, "r2", "show access-lists 120")


def test_outbound_list_never_filters_the_routers_own_packets():
    sim = lab(r2_extra=("access-list 1 deny any", "interface gi0/1", "ip access-group 1 out"))
    # R2's own echo leaves Gi0/1 and the replies come back in: not filtered.
    assert "!!!!" in ping(sim, "r2", "10.1.1.10")
    # Forwarded traffic leaving Gi0/1 is: PC2's echoes to PC1.
    assert "UUUUU" in ping(sim, "pc2", "10.1.1.10")


def test_inbound_list_checks_packets_to_the_router_itself():
    sim = lab(r2_extra=("access-list 2 deny host 10.1.1.10", "access-list 2 permit any",
                        "interface gi0/1", "ip access-group 2 in"))
    assert "UUUUU" in ping(sim, "pc1", "10.0.12.2")
    assert "!!!!" in ping(sim, "pc3", "10.0.12.2")


def test_inbound_implicit_deny_drops_ospf_hellos():
    sim = build(["r1", "r2"], [("r1:Gi0/0", "r2:Gi0/0")])
    for dev, ip in (("r1", "10.0.12.1"), ("r2", "10.0.12.2")):
        conf(sim, dev, "interface gi0/0", f"ip address {ip} 255.255.255.252",
             "ip ospf network point-to-point", "no shutdown",
             "router ospf 1", "network 10.0.12.0 0.0.0.3 area 0")
    sim.advance_time(1)
    assert "FULL" in show(sim, "r1", "show ip ospf neighbor")
    conf(sim, "r2", "access-list 150 permit icmp any any", "interface gi0/0",
         "ip access-group 150 in")
    sim.advance_time(45)
    assert "FULL" not in show(sim, "r2", "show ip ospf neighbor")
    assert any("access list 150 in" in r for r in drops(sim))
    # Permitting OSPF brings the adjacency back.
    conf(sim, "r2", "access-list 150 permit ospf any any")
    sim.advance_time(15)
    assert "FULL" in show(sim, "r2", "show ip ospf neighbor")


def test_log_keyword_writes_sec_messages():
    sim = lab(r2_extra=("access-list 101 deny icmp host 10.1.1.10 any log",
                        "access-list 101 permit ip any any",
                        "interface gi0/1", "ip access-group 101 in"))
    ping(sim, "pc1", "10.2.2.10")
    msgs = [e.message for e in sim.syslog if e.mnemonic == "IPACCESSLOGDP"]
    # The first packet of the flow is logged, the rest only counted.
    assert msgs == ["list 101 denied icmp 10.1.1.10 -> 10.2.2.10 (8/0), 1 packet"]
    assert "(5 matches)" in show(sim, "r2", "show access-lists 101")


def test_show_ip_interface_and_clear_counters():
    sim = lab(r2_extra=("access-list 10 permit any", "interface gi0/0", "ip access-group 10 out",
                        "interface gi0/1", "ip access-group 10 in"))
    out = show(sim, "r2", "show ip interface gi0/0")
    assert "Outgoing access list is 10" in out and "Inbound  access list is not set" in out
    ping(sim, "pc1", "10.2.2.10")
    assert "matches)" in show(sim, "r2", "show access-lists")
    assert cli(sim, "r2").execute("clear access-list counters 10") == ""
    assert "matches" not in show(sim, "r2", "show access-lists")
    assert cli(sim, "r2").execute("clear ip access-list counters NOPE") \
        == "% Access list NOPE does not exist"


# ---------------------------------------------------------------------------
# Editing lists
# ---------------------------------------------------------------------------

def test_wildcard_is_normalised_and_standard_address_alone_is_a_host():
    sim = lab(r1_extra=("access-list 3 permit 192.168.1.77 0.0.0.255",
                        "access-list 3 permit 172.16.0.9"))
    out = show(sim, "r1", "show access-lists 3")
    assert "    10 permit 192.168.1.0, wildcard bits 0.0.0.255" in out
    assert "    20 permit 172.16.0.9" in out
    running = show(sim, "r1", "show running-config")
    assert "access-list 3 permit 192.168.1.0 0.0.0.255\naccess-list 3 permit 172.16.0.9" in running


def test_no_access_list_with_an_entry_deletes_the_whole_numbered_list():
    sim = lab(r1_extra=("access-list 4 permit host 1.1.1.1", "access-list 4 permit host 2.2.2.2",
                        "no access-list 4 permit host 1.1.1.1"))
    assert show(sim, "r1", "show access-lists") == ""


def test_sequence_numbers_insert_remove_and_resequence():
    sim = lab()
    s = cli(sim, "r1")
    for line in ("configure terminal", "ip access-list extended EDGE"):
        s.execute(line)
    assert s.prompt() == "R1(config-ext-nacl)#"
    assert s.execute("permit tcp any host 10.2.2.10 eq www") == ""
    assert s.execute("permit udp any any eq domain") == ""
    assert s.execute("15 deny tcp any any eq 23") == ""
    assert s.execute("15 deny ip any any") == "% Duplicate sequence number"
    out = s.execute("do show access-lists EDGE")
    lines = out.splitlines()
    assert lines[1] == "    10 permit tcp any host 10.2.2.10 eq www"
    assert lines[2] == "    15 deny tcp any any eq telnet"
    assert lines[3] == "    20 permit udp any any eq domain"
    assert s.execute("no 15") == ""
    assert s.execute("no permit udp any any eq domain") == ""
    s.execute("exit")
    assert s.execute("ip access-list resequence EDGE 100 5") == ""
    assert s.execute("do show access-lists EDGE").splitlines()[1].startswith("    100 permit tcp")


def test_named_standard_mode_and_kind_mismatch():
    sim = lab()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    assert s.execute("ip access-list standard MGMT") == ""
    assert s.prompt() == "R1(config-std-nacl)#"
    assert s.execute("permit 10.1.1.0 0.0.0.255") == ""
    s.execute("exit")
    assert "already exists" in s.execute("ip access-list extended MGMT")
    assert s.execute("ip access-list extended 10") == "% Invalid access list name."
    assert s.execute("ip access-list standard 10") == ""
    assert s.prompt() == "R1(config-std-nacl)#"
    # A global command typed in the sub-mode runs in global configuration.
    assert s.execute("hostname EDGE1") == ""
    assert s.prompt() == "EDGE1(config)#"


def test_parse_errors_and_unsupported_keywords():
    sim = lab()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    assert "Invalid input" in s.execute("access-list 100 permit 10.1.1.0 any")
    assert "Invalid input" in s.execute("access-list 500 permit any")
    assert s.execute("access-list 100 permit tcp any") == "% Incomplete command."
    assert "not supported" in s.execute("access-list 100 permit ip any any dscp ef")
    assert "Invalid input" in s.execute("access-list 100 permit tcp any any eq nosuchport")


def test_icmp_types_ports_and_established_render_like_ios():
    sim = lab(r1_extra=(
        "access-list 110 permit tcp 10.1.1.0 0.0.0.255 any established",
        "access-list 110 permit tcp any host 10.2.2.10 eq www 443",
        "access-list 110 permit udp any eq bootpc any eq bootps",
        "access-list 110 permit icmp any any unreachable",
        "access-list 110 permit icmp any any 3 13",
        "access-list 110 deny ip any any log-input",
    ))
    out = show(sim, "r1", "show access-lists 110").splitlines()
    assert out[1:] == [
        "    10 permit tcp 10.1.1.0 0.0.0.255 any established",
        "    20 permit tcp any host 10.2.2.10 eq www 443",
        "    30 permit udp any eq bootpc any eq bootps",
        "    40 permit icmp any any unreachable",
        "    50 permit icmp any any 3 13",
        "    60 deny ip any any log-input",
    ]


def test_access_group_only_on_routed_interfaces():
    sim = build([], [], switches=["sw1"])
    s = cli(sim, "sw1")
    s.execute("configure terminal")
    # A 2960 can define lists (for line access-class) but has no ip access-group.
    assert s.execute("access-list 10 permit any") == ""
    s.execute("interface fa0/1")
    assert "Invalid input" in s.execute("ip access-group 10 in")


def test_multilayer_switch_svi_lists():
    sim = build([], [("pc1:eth0", "ml:Te1/0/1"), ("pc2:eth0", "ml:Te1/0/2")],
                l3_switches=["ml"],
                hosts=[("pc1", "10.10.10.10/24", "10.10.10.1"), ("pc2", "10.20.20.10/24", "10.20.20.1")])
    conf(sim, "ml", "ip routing", "vlan 10", "vlan 20",
         "interface te1/0/1", "switchport mode access", "switchport access vlan 10",
         "interface te1/0/2", "switchport mode access", "switchport access vlan 20",
         "interface vlan 10", "ip address 10.10.10.1 255.255.255.0", "no shutdown",
         "interface vlan 20", "ip address 10.20.20.1 255.255.255.0", "no shutdown")
    assert "!!!" in ping(sim, "pc1", "10.20.20.10")
    conf(sim, "ml", "ip access-list extended V20", "deny icmp host 10.10.10.10 any",
         "permit ip any any", "interface vlan 20", "ip access-group V20 out")
    assert "UUUUU" in ping(sim, "pc1", "10.20.20.10")
    conf(sim, "ml", "interface vlan 20", "no ip access-group out",
         "interface vlan 10", "ip access-group V20 in")
    assert "UUUUU" in ping(sim, "pc1", "10.20.20.10")
    s = cli(sim, "ml")
    s.execute("configure terminal")
    s.execute("interface te1/0/1")
    assert "not supported" in s.execute("ip access-group V20 in")


def test_lists_survive_write_memory_and_reload():
    sim = lab(r2_extra=("ip access-list extended NOPING", "deny icmp any any echo",
                        "permit ip any any", "interface gi0/1", "ip access-group NOPING in",
                        "exit", "access-list 7 remark trusted", "access-list 7 permit any"))
    running = show(sim, "r2", "show running-config")
    sim2 = lab()
    errors = startup.load_config_text(sim2, "r2", running)
    assert not errors, errors
    assert "UUUUU" in ping(sim2, "pc1", "10.2.2.10")
    again = show(sim2, "r2", "show running-config")
    assert "access-list 7 remark trusted\naccess-list 7 permit any" in again
    assert "ip access-list extended NOPING" in again


# ---------------------------------------------------------------------------
# What a list sees in a packet
# ---------------------------------------------------------------------------

def _pkt(payload, protocol=17, src="10.1.1.10", dst="10.2.2.10"):
    return IPv4Packet(src=IPv4Address(src), dst=IPv4Address(dst), protocol=protocol,
                      ttl=64, payload=payload)


def test_flows_of_the_simulators_packets():
    dns = A.flow_of(_pkt(DNSMessage(ident=1, name="www")))
    assert (dns.protocol, dns.dst_port) == (17, 53)
    discover = A.flow_of(_pkt(DHCPMessage(msg_type=1, xid=1, client_mac=MACAddress.generate(
        __import__("random").Random(1))), src="0.0.0.0", dst="255.255.255.255"))
    assert (discover.src_port, discover.dst_port) == (68, 67)
    probe = A.flow_of(_pkt(UDPProbe(src_port=49200, dst_port=33435)))
    assert probe.dst_port == 33435
    echo = A.flow_of(_pkt(ICMPMessage(type=8, code=0, sequence=0, identifier=1), protocol=1))
    assert (echo.icmp_type, echo.icmp_code) == (8, 0)


@pytest.mark.parametrize("text,flow,expected", [
    ("permit tcp any host 10.2.2.10 eq www", A.Flow(IPv4Address("1.1.1.1"), IPv4Address("10.2.2.10"), 6, 50000, 80), True),
    ("permit tcp any host 10.2.2.10 eq www", A.Flow(IPv4Address("1.1.1.1"), IPv4Address("10.2.2.10"), 6, 50000, 443), False),
    ("permit tcp any any gt 1023", A.Flow(IPv4Address("1.1.1.1"), IPv4Address("2.2.2.2"), 6, 1, 1024), True),
    ("permit tcp any any lt 1024", A.Flow(IPv4Address("1.1.1.1"), IPv4Address("2.2.2.2"), 6, 1, 1024), False),
    ("permit tcp any any neq 23", A.Flow(IPv4Address("1.1.1.1"), IPv4Address("2.2.2.2"), 6, 1, 22), True),
    ("permit ip 10.0.0.0 0.255.255.255 any", A.Flow(IPv4Address("10.9.8.7"), IPv4Address("2.2.2.2"), 17), True),
    ("permit ip 0.0.0.1 255.255.255.254 any", A.Flow(IPv4Address("10.9.8.7"), IPv4Address("2.2.2.2"), 17), True),
    ("permit ip 0.0.0.1 255.255.255.254 any", A.Flow(IPv4Address("10.9.8.6"), IPv4Address("2.2.2.2"), 17), False),
    ("permit tcp any any established", A.Flow(IPv4Address("1.1.1.1"), IPv4Address("2.2.2.2"), 6, 1, 2), False),
])
def test_entry_matching(text, flow, expected):
    from simulator_core.cli.acl import parse_entry
    tokens = text.split()
    ace = parse_entry(tokens, 1, "extended", 10, tokens[0])
    assert ace.matches_flow(flow, standard=False) is expected


def test_a_denied_ping_from_a_router_blames_the_list_not_arp():
    # A router's first echo can be lost waiting for ARP; once the rest come
    # back 'U', the reason printed is the access list's.
    sim = lab(r2_extra=("ip access-list extended NO-PING", "deny icmp any any echo",
                        "permit ip any any", "interface gi0/1", "ip access-group NO-PING in"))
    out = ping(sim, "r1", "10.2.2.10")
    assert "UUUU" in out
    assert "administratively prohibited" in out
    assert "no ARP reply" not in out

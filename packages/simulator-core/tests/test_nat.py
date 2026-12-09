"""
NAT and PAT on a router (l3/nat.py, cli/nat.py): static one-to-one and
port mappings, dynamic pools, overload on an interface or a pool, the
translation table, statistics, clearing, the running configuration and
reloading it, ARP for NAT addresses, and access lists around NAT.
"""

from __future__ import annotations

from simulator_core import startup

from tests.test_ospf import build, cli, conf, show


# ---------------------------------------------------------------------------
# Topology: PC1, PC3 - SW1 - R1 (NAT) - R2 (ISP) - PC2
#   192.168.1.0/24 inside   203.0.113.0/24 outside   8.8.8.0/24
# R2 has no route to 192.168.1.0/24: only translated traffic gets back.
# ---------------------------------------------------------------------------

INSIDE = ("interface gi0/0", "ip nat inside", "interface gi0/1", "ip nat outside", "exit")
LAN = ("access-list 1 permit 192.168.1.0 0.0.0.255",)


def lab(*r1_extra):
    sim = build(["r1", "r2"],
                [("pc1:eth0", "sw1:Fa0/1"), ("pc3:eth0", "sw1:Fa0/2"), ("sw1:Fa0/8", "r1:Gi0/0"),
                 ("r1:Gi0/1", "r2:Gi0/1"), ("r2:Gi0/0", "pc2:eth0")],
                switches=["sw1"],
                hosts=[("pc1", "192.168.1.10/24", "192.168.1.1"), ("pc2", "8.8.8.8/24", "8.8.8.1"),
                       ("pc3", "192.168.1.11/24", "192.168.1.1")])
    conf(sim, "r1", "interface gi0/0", "ip address 192.168.1.1 255.255.255.0", "no shutdown",
         "interface gi0/1", "ip address 203.0.113.1 255.255.255.0", "no shutdown",
         "exit", "ip route 0.0.0.0 0.0.0.0 203.0.113.2", *r1_extra)
    conf(sim, "r2", "interface gi0/0", "ip address 8.8.8.1 255.255.255.0", "no shutdown",
         "interface gi0/1", "ip address 203.0.113.2 255.255.255.0", "no shutdown")
    return sim


def ping(sim, dev, target) -> str:
    return cli(sim, dev).execute(f"ping {target}")


def ok(out: str) -> bool:
    return "Success rate is" in out and "(0/" not in out


def rows(sim) -> list[str]:
    return show(sim, "r1", "show ip nat translations").splitlines()[1:-1]


def test_without_nat_the_isp_cannot_answer():
    sim = lab()
    assert not ok(ping(sim, "pc1", "8.8.8.8"))


def test_pat_on_the_outside_interface():
    sim = lab(*LAN, *INSIDE, "ip nat inside source list 1 interface gi0/1 overload")
    assert ok(ping(sim, "pc1", "8.8.8.8"))
    assert ok(ping(sim, "pc3", "8.8.8.8"))
    table = rows(sim)
    assert len(table) == 2
    assert all(r.startswith("icmp 203.0.113.1:") for r in table)
    assert any("192.168.1.10:" in r for r in table) and any("192.168.1.11:" in r for r in table)
    # PCs use the same echo identifier: PAT gave the second one another.
    ports = {r.split()[1] for r in table}
    assert len(ports) == 2
    stats = show(sim, "r1", "show ip nat statistics")
    assert "Total active translations: 2 (0 static, 2 dynamic; 2 extended)" in stats
    assert "[Id: 1] access-list 1 interface GigabitEthernet0/1 refcount 2" in stats
    assert "Misses: 2" in stats
    # The access list counts the packets NAT matched.
    assert "(2 matches)" in show(sim, "r1", "show access-lists 1")


def test_traceroute_works_through_pat():
    sim = lab(*LAN, *INSIDE, "ip nat inside source list 1 interface gi0/1 overload")
    out = cli(sim, "pc1").execute("traceroute 8.8.8.8")
    assert "203.0.113.2" in out and "8.8.8.8" in out.split("203.0.113.2", 1)[1]
    out = cli(sim, "pc1").execute("tracert 8.8.8.8")
    assert "Trace complete" in out and "*" not in out


def test_packets_the_list_does_not_match_go_untranslated():
    sim = lab("access-list 1 permit host 192.168.1.10", *INSIDE,
              "ip nat inside source list 1 interface gi0/1 overload")
    assert ok(ping(sim, "pc1", "8.8.8.8"))
    assert not ok(ping(sim, "pc3", "8.8.8.8"))
    assert all("192.168.1.11" not in r for r in rows(sim))


def test_static_nat_both_ways_and_arp_for_the_global_address():
    sim = lab(*INSIDE, "ip nat inside source static 192.168.1.10 203.0.113.10")
    # From outside, to the global address: R2 ARPs for 203.0.113.10 and R1 answers.
    assert ok(ping(sim, "pc2", "203.0.113.10"))
    assert ok(ping(sim, "pc1", "8.8.8.8"))
    table = rows(sim)
    assert "---  203.0.113.10          192.168.1.10          ---                   ---" in table
    assert any(r.startswith("icmp 203.0.113.10:") and "192.168.1.10:" in r for r in table)
    stats = show(sim, "r1", "show ip nat statistics")
    assert "(1 static," in stats
    # A host without a mapping is not reachable from outside.
    assert not ok(ping(sim, "pc2", "203.0.113.11"))


def test_static_mapping_conflict_and_removal():
    sim = lab(*INSIDE, "ip nat inside source static 192.168.1.10 203.0.113.10")
    out = cli(sim, "r1")
    out.execute("enable"); out.execute("configure terminal")
    assert "already mapped" in out.execute("ip nat inside source static 192.168.1.11 203.0.113.10")
    assert out.execute("no ip nat inside source static 192.168.1.10 203.0.113.10") == ""
    assert out.execute("no ip nat inside source static 192.168.1.10 203.0.113.10") == "%Translation not found"
    assert rows(sim) == []


def test_static_port_forward():
    sim = lab(*INSIDE, "ip nat inside source static tcp 192.168.1.10 80 203.0.113.1 8080")
    table = rows(sim)
    assert table == ["tcp  203.0.113.1:8080      192.168.1.10:80       ---                   ---"]
    run = show(sim, "r1", "show running-config")
    assert "ip nat inside source static tcp 192.168.1.10 80 203.0.113.1 8080" in run


def test_dynamic_pool_one_address_per_host_and_exhaustion():
    sim = lab(*LAN, *INSIDE, "ip nat pool PUB 203.0.113.20 203.0.113.20 netmask 255.255.255.0",
              "ip nat inside source list 1 pool PUB")
    assert ok(ping(sim, "pc1", "8.8.8.8"))
    assert "---  203.0.113.20          192.168.1.10          ---                   ---" in rows(sim)
    # One address, already taken: PC3 gets nothing.
    assert not ok(ping(sim, "pc3", "8.8.8.8"))
    stats = show(sim, "r1", "show ip nat statistics")
    assert " pool PUB: netmask 255.255.255.0" in stats
    assert "\tstart 203.0.113.20 end 203.0.113.20" in stats
    assert "type generic, total addresses 1, allocated 1 (100%), misses" in stats
    assert "misses 0" not in stats
    # Clearing frees the address for PC3.
    assert show(sim, "r1", "clear ip nat translation *") == ""
    assert ok(ping(sim, "pc3", "8.8.8.8"))
    assert any("192.168.1.11" in r and "203.0.113.20" in r for r in rows(sim))


def test_pool_overload():
    sim = lab(*LAN, *INSIDE, "ip nat pool PUB 203.0.113.20 203.0.113.21 prefix-length 24",
              "ip nat inside source list 1 pool PUB overload")
    assert ok(ping(sim, "pc1", "8.8.8.8"))
    assert ok(ping(sim, "pc3", "8.8.8.8"))
    assert all(r.startswith("icmp 203.0.113.20:") for r in rows(sim))


def test_pool_errors():
    sim = lab()
    s = cli(sim, "r1")
    s.execute("enable"); s.execute("configure terminal")
    assert s.execute("ip nat pool P 10.0.0.9 10.0.0.1 netmask 255.255.255.0") == \
        "%End address less than starting address"
    assert s.execute("ip nat pool P 10.0.0.1 10.0.1.1 netmask 255.255.255.0") == \
        "%Start and end addresses on different subnets"
    assert s.execute("ip nat pool P 10.0.0.1 10.0.0.5") == "% Incomplete command."
    assert s.execute("ip nat pool P 10.0.0.1 10.0.0.5 prefix-length 29") == ""
    s.execute("ip nat inside source list 1 pool P")
    assert s.execute("no ip nat pool P") == "%Pool P in use, cannot destroy"
    assert s.execute("no ip nat inside source list 1") == ""
    assert s.execute("no ip nat pool P") == ""
    assert "not supported" in s.execute("ip nat outside source static 1.1.1.1 2.2.2.2")


def test_outbound_acl_sees_the_translated_address():
    # IOS order: NAT inside-to-outside, then the outbound list.
    sim = lab(*LAN, *INSIDE, "ip nat inside source list 1 interface gi0/1 overload",
              "access-list 100 deny icmp host 192.168.1.10 any",
              "access-list 100 permit ip any any",
              "interface gi0/1", "ip access-group 100 out")
    assert ok(ping(sim, "pc1", "8.8.8.8"))
    sim = lab(*LAN, *INSIDE, "ip nat inside source list 1 interface gi0/1 overload",
              "access-list 100 deny icmp host 203.0.113.1 any",
              "access-list 100 permit ip any any",
              "interface gi0/1", "ip access-group 100 out")
    out = ping(sim, "pc1", "8.8.8.8")
    assert "UUUU" in out


def test_running_config_and_reload_keep_nat():
    sim = lab(*LAN, *INSIDE, "ip nat pool PUB 203.0.113.20 203.0.113.30 netmask 255.255.255.0",
              "ip nat inside source list 1 pool PUB overload",
              "ip nat inside source static 192.168.1.11 203.0.113.11")
    run = show(sim, "r1", "show running-config")
    assert "interface GigabitEthernet0/0\n ip address 192.168.1.1 255.255.255.0\n ip nat inside" in run
    assert " ip nat outside" in run
    assert "ip nat pool PUB 203.0.113.20 203.0.113.30 netmask 255.255.255.0" in run
    assert "ip nat inside source list 1 pool PUB overload" in run
    assert "ip nat inside source static 192.168.1.11 203.0.113.11" in run
    iface = show(sim, "r1", "show running-config interface gi0/1")
    assert " ip nat outside" in iface

    # Replaying the config elsewhere gives the same NAT setup.
    sim2 = lab()
    startup.load_config_text(sim2, "r1", run)
    assert show(sim2, "r1", "show running-config") == run
    assert ok(ping(sim2, "pc1", "8.8.8.8"))


def test_interface_is_inside_or_outside_and_no_removes_it():
    sim = lab(*INSIDE)
    conf(sim, "r1", "interface gi0/0", "ip nat outside")
    run = show(sim, "r1", "show running-config interface gi0/0")
    assert " ip nat outside" in run and " ip nat inside" not in run
    conf(sim, "r1", "interface gi0/0", "no ip nat outside")
    assert "ip nat" not in show(sim, "r1", "show running-config interface gi0/0")


def test_translations_time_out():
    sim = lab(*LAN, *INSIDE, "ip nat inside source list 1 interface gi0/1 overload")
    assert ok(ping(sim, "pc1", "8.8.8.8"))
    assert rows(sim)
    sim.advance_time(61)
    assert rows(sim) == []
    assert "Expired translations: 1" in show(sim, "r1", "show ip nat statistics")


def test_switches_have_no_nat_commands():
    sim = lab()
    s = cli(sim, "sw1")
    s.execute("enable"); s.execute("configure terminal")
    assert "Invalid input" in s.execute("ip nat inside source list 1 interface vlan1 overload")


def test_a_ping_to_the_pat_address_from_elsewhere_reaches_the_router():
    sim = lab(*LAN, *INSIDE, "ip nat inside source list 1 interface gi0/1 overload")
    assert ok(ping(sim, "pc1", "8.8.8.8"))
    # R2 pings R1's outside address: R1 answers it, nothing is translated.
    assert ok(ping(sim, "r2", "203.0.113.1"))
    assert len(rows(sim)) == 1


def test_pat_keeps_one_global_port_per_inside_port():
    from ipaddress import IPv4Address
    from simulator_core.l3 import nat as N, traceroute
    sim = lab(*LAN, *INSIDE, "ip nat inside source list 1 interface gi0/1 overload")
    r1 = sim.get_router("r1")
    st = N.state_of(r1)
    ports = set()
    for n in range(3):
        probe = traceroute.udp_probe(IPv4Address("192.168.1.10"), IPv4Address("8.8.8.8"), 3,
                                     traceroute.BASE_PORT + n)
        out = N.translate_outbound(sim, r1, st, probe, "Gi0/1")
        assert out.src == IPv4Address("203.0.113.1")
        ports.add(out.udp_probe.src_port)
    assert len(ports) == 1
    # Another inside host with the same port gets a different one.
    probe = traceroute.udp_probe(IPv4Address("192.168.1.11"), IPv4Address("8.8.8.8"), 3,
                                 traceroute.BASE_PORT)
    assert N.translate_outbound(sim, r1, st, probe, "Gi0/1").udp_probe.src_port not in ports

"""
OSPFv2 beyond the basics (l3/ospf.py, cli/ospf.py, l3/prefix_list.py):
NSSA and totally NSSA, area ranges and summary-address with their Null0
discard routes, virtual links, distribute-lists, area filter-lists, prefix
lists and MTU mismatches.
"""

from __future__ import annotations

from tests.test_ospf import build, cli, conf, logs, nbr_states, ospf_routes, pair, show


def p2p(iface, ip, *extra):
    return [f"interface {iface}", f"ip address {ip} 255.255.255.0",
            "ip ospf network point-to-point", "no shutdown", *extra]


def three(r1=(), r2=(), r3=(), wait=60):
    """
    R1 -area 0- R2 (ABR) -area 1- R3

    R1: Lo0 1.1.1.1 (area 0), Lo1 192.168.1.0/24 and Lo2 192.168.2.0/24 (not in OSPF).
    R3: Lo0 3.3.3.3, Lo2 10.1.1.0/24 (cost 1) and Lo3 10.1.2.0/24 (cost 10) in area 1;
        Lo1 172.16.3.0/24 and Lo4 172.16.4.0/24 not in OSPF.
    """
    sim = build(["r1", "r2", "r3"], [("r1:Gi0/0", "r2:Gi0/0"), ("r2:Gi0/1", "r3:Gi0/0")])
    conf(sim, "r1", *p2p("gi0/0", "10.0.12.1"),
         "interface loopback0", "ip address 1.1.1.1 255.255.255.255",
         "interface loopback1", "ip address 192.168.1.1 255.255.255.0",
         "interface loopback2", "ip address 192.168.2.1 255.255.255.0",
         "router ospf 1", "router-id 1.1.1.1", "network 10.0.12.0 0.0.0.255 area 0",
         "network 1.1.1.1 0.0.0.0 area 0", *r1)
    conf(sim, "r2", *p2p("gi0/0", "10.0.12.2"), *p2p("gi0/1", "10.0.23.2"),
         "interface loopback0", "ip address 2.2.2.2 255.255.255.255",
         "router ospf 1", "router-id 2.2.2.2", "network 10.0.12.0 0.0.0.255 area 0",
         "network 2.2.2.2 0.0.0.0 area 0", "network 10.0.23.0 0.0.0.255 area 1", *r2)
    conf(sim, "r3", *p2p("gi0/0", "10.0.23.3"),
         "interface loopback0", "ip address 3.3.3.3 255.255.255.255",
         "interface loopback1", "ip address 172.16.3.1 255.255.255.0",
         "interface loopback4", "ip address 172.16.4.1 255.255.255.0",
         "interface loopback2", "ip address 10.1.1.1 255.255.255.0", "ip ospf network point-to-point",
         "interface loopback3", "ip address 10.1.2.1 255.255.255.0", "ip ospf network point-to-point",
         "ip ospf cost 10",
         "router ospf 1", "router-id 3.3.3.3", "network 10.0.23.0 0.0.0.255 area 1",
         "network 3.3.3.3 0.0.0.0 area 1", "network 10.1.0.0 0.0.255.255 area 1", *r3)
    sim.advance_time(wait)
    return sim


def drops(sim):
    return [e.reason for e in sim.trace if getattr(e, "reason", None)]


# ---------------------------------------------------------------------------
# NSSA
# ---------------------------------------------------------------------------

def nssa(r2_area="area 1 nssa", r3_area="area 1 nssa"):
    return three(r1=("redistribute connected subnets",),
                 r2=(r2_area,) if r2_area else (),
                 r3=(*((r3_area,) if r3_area else ()), "redistribute connected subnets"))


def test_nssa_type7_inside_translated_to_type5_outside():
    sim = nssa()
    assert ospf_routes(sim, "r2")["172.16.3.0/24"] == ("O N2", 20, "10.0.23.3")
    assert ospf_routes(sim, "r1")["172.16.3.0/24"] == ("O E2", 20, "10.0.12.2")
    r3 = ospf_routes(sim, "r3")
    assert "192.168.1.0/24" not in r3, "type-5 LSAs never enter an NSSA"
    assert "0.0.0.0/0" not in r3, "an NSSA gets no default unless asked for"
    assert r3["1.1.1.1/32"][0] == "O IA"
    assert "O N2     172.16.3.0/24 [110/20] via 10.0.23.3" in show(sim, "r2", "show ip route")
    ext = show(sim, "r1", "show ip ospf database external")
    assert "Advertising Router: 2.2.2.2" in ext and "172.16.3.0" in ext
    assert "Type-7 AS External Link States (Area 1)" in show(sim, "r3", "show ip ospf database")
    assert "172.16.3.0" in show(sim, "r3", "show ip ospf database nssa-external")
    out = show(sim, "r2", "show ip ospf")
    assert "It is a NSSA area" in out and "Perform type-7/type-5 LSA translation" in out
    assert "1 normal 0 stub 1 nssa" in out
    assert "Options is 0x18 in Hello (N-bit, L-bit)" in show(sim, "r3", "show ip ospf neighbor detail")
    assert "!!!!" in cli(sim, "r1").execute("ping 172.16.3.1")


def test_nssa_default_route_and_totally_nssa():
    sim = nssa(r2_area="area 1 nssa default-information-originate")
    assert ospf_routes(sim, "r3")["0.0.0.0/0"] == ("O N2", 1, "10.0.23.2")
    assert "O*N2  0.0.0.0/0 [110/1] via 10.0.23.2" in show(sim, "r3", "show ip route")
    conf(sim, "r2", "router ospf 1", "area 1 nssa no-summary")
    sim.advance_time(5)
    r3 = ospf_routes(sim, "r3")
    assert r3["0.0.0.0/0"] == ("O IA", 2, "10.0.23.2")
    assert not [p for p, r in r3.items() if r[0] == "O IA" and p != "0.0.0.0/0"]
    assert " area 1 nssa default-information-originate no-summary" in show(sim, "r2", "show running-config")
    assert "!!!!" in cli(sim, "r3").execute("ping 1.1.1.1")


def test_nssa_flag_mismatch_blocks_the_adjacency_and_errors():
    sim = nssa(r2_area="")
    assert nbr_states(sim, "r2") == {"1.1.1.1": "FULL"}
    s = cli(sim, "r2")
    s.execute("configure terminal")
    s.execute("router ospf 1")
    assert s.execute("area 0 nssa") == "% OSPF: Backbone can not be configured as NSSA area"
    s.execute("area 1 stub")
    assert "already configured as stub" in s.execute("area 1 nssa")


def test_nssa_no_redistribution_on_an_abr_asbr():
    sim = three(r2=("area 1 nssa no-redistribution", "redistribute static subnets"),
                r3=("area 1 nssa",))
    conf(sim, "r2", "ip route 172.31.0.0 255.255.0.0 Null0")
    sim.advance_time(5)
    assert ospf_routes(sim, "r1")["172.31.0.0/16"][0] == "O E2"
    assert "172.31.0.0/16" not in ospf_routes(sim, "r3")


# ---------------------------------------------------------------------------
# Area ranges, summary-address, discard routes
# ---------------------------------------------------------------------------

def test_area_range_summarises_into_the_backbone_with_a_discard_route():
    sim = three(r2=("area 1 range 10.1.0.0 255.255.0.0",))
    r1 = ospf_routes(sim, "r1")
    assert r1["10.1.0.0/16"] == ("O IA", 3, "10.0.12.2"), "cheapest component (RFC 1583)"
    assert "10.1.1.0/24" not in r1 and "10.1.2.0/24" not in r1
    assert ospf_routes(sim, "r2")["10.1.1.0/24"][0] == "O"
    route = show(sim, "r2", "show ip route")
    assert "O        10.1.0.0/16 is a summary" in route and "Null0" in route
    assert "10.1.0.0/16 Active(2) Advertise" in show(sim, "r2", "show ip ospf")
    cli(sim, "r1").execute("ping 10.1.9.9")
    assert "discard route (Null0)" in drops(sim)
    assert "!!!!!" in cli(sim, "r1").execute("ping 10.1.2.1")
    conf(sim, "r2", "router ospf 1", "no compatible rfc1583")
    sim.advance_time(2)
    assert ospf_routes(sim, "r1")["10.1.0.0/16"][1] == 12, "dearest component (RFC 2328)"
    conf(sim, "r2", "router ospf 1", "area 1 range 10.1.0.0 255.255.0.0 cost 50")
    sim.advance_time(2)
    assert ospf_routes(sim, "r1")["10.1.0.0/16"][1] == 51


def test_area_range_not_advertise_and_no_discard_route():
    sim = three(r2=("area 1 range 10.1.0.0 255.255.0.0 not-advertise",))
    assert not [p for p in ospf_routes(sim, "r1") if p.startswith("10.1.")]
    conf(sim, "r2", "router ospf 1", "area 1 range 10.1.0.0 255.255.0.0", "no discard-route internal")
    sim.advance_time(2)
    assert "10.1.0.0/16" in ospf_routes(sim, "r1")
    assert "10.1.0.0/16" not in ospf_routes(sim, "r2")
    assert " no discard-route internal" in show(sim, "r2", "show running-config")


def test_summary_address_on_the_asbr():
    sim = three(r3=("redistribute connected subnets", "summary-address 172.16.0.0 255.255.0.0"))
    for dev in ("r1", "r2"):
        routes = ospf_routes(sim, dev)
        assert routes["172.16.0.0/16"][0] == "O E2"
        assert "172.16.3.0/24" not in routes and "172.16.4.0/24" not in routes
    assert "172.16.0.0/16 is a summary" in show(sim, "r3", "show ip route ospf")
    conf(sim, "r3", "router ospf 1", "summary-address 172.16.0.0 255.255.0.0 not-advertise")
    sim.advance_time(2)
    assert not [p for p in ospf_routes(sim, "r1") if p.startswith("172.16.")]


def test_static_route_to_null0():
    sim = pair()
    conf(sim, "r2", "ip route 10.9.0.0 255.255.0.0 Null0", "router ospf 1", "redistribute static subnets")
    sim.advance_time(1)
    assert "S        10.9.0.0/16 is directly connected, Null0" in show(sim, "r2", "show ip route")
    assert "ip route 10.9.0.0 255.255.0.0 Null0" in show(sim, "r2", "show running-config")
    cli(sim, "r1").execute("ping 10.9.1.1")
    assert "discard route (Null0)" in drops(sim)


# ---------------------------------------------------------------------------
# Virtual links
# ---------------------------------------------------------------------------

def far_area(r2=(), r3=()):
    """R1 -area 0- R2 -area 1- R3 -area 2- R4: area 2 does not touch the backbone."""
    sim = build(["r1", "r2", "r3", "r4"],
                [("r1:Gi0/0", "r2:Gi0/0"), ("r2:Gi0/1", "r3:Gi0/0"), ("r3:Gi0/1", "r4:Gi0/0")])
    conf(sim, "r1", *p2p("gi0/0", "10.0.12.1"),
         "interface loopback0", "ip address 1.1.1.1 255.255.255.255",
         "router ospf 1", "network 10.0.12.0 0.0.0.255 area 0", "network 1.1.1.1 0.0.0.0 area 0")
    conf(sim, "r2", *p2p("gi0/0", "10.0.12.2"), *p2p("gi0/1", "10.0.23.2"),
         "interface loopback0", "ip address 2.2.2.2 255.255.255.255",
         "router ospf 1", "network 10.0.12.0 0.0.0.255 area 0", "network 2.2.2.2 0.0.0.0 area 0",
         "network 10.0.23.0 0.0.0.255 area 1", *r2)
    conf(sim, "r3", *p2p("gi0/0", "10.0.23.3"), *p2p("gi0/1", "10.0.34.3"),
         "interface loopback0", "ip address 3.3.3.3 255.255.255.255",
         "router ospf 1", "network 10.0.23.0 0.0.0.255 area 1", "network 3.3.3.3 0.0.0.0 area 1",
         "network 10.0.34.0 0.0.0.255 area 2", *r3)
    conf(sim, "r4", *p2p("gi0/0", "10.0.34.4"),
         "interface loopback0", "ip address 4.4.4.4 255.255.255.255",
         "router ospf 1", "network 10.0.34.0 0.0.0.255 area 2", "network 4.4.4.4 0.0.0.0 area 2")
    sim.advance_time(60)
    return sim


def test_an_area_away_from_the_backbone_is_cut_off():
    sim = far_area()
    assert "4.4.4.4/32" not in ospf_routes(sim, "r1")
    assert "1.1.1.1/32" not in ospf_routes(sim, "r4")


def test_virtual_link_joins_the_far_area_to_the_backbone():
    sim = far_area(r2=("area 1 virtual-link 3.3.3.3",), r3=("area 1 virtual-link 2.2.2.2",))
    assert ospf_routes(sim, "r1")["4.4.4.4/32"] == ("O IA", 4, "10.0.12.2")
    assert ospf_routes(sim, "r4")["1.1.1.1/32"][0] == "O IA"
    nbr = show(sim, "r2", "show ip ospf neighbor")
    assert "OSPF_VL0" in nbr and "3.3.3.3" in nbr
    vl = show(sim, "r2", "show ip ospf virtual-links")
    assert "Virtual Link OSPF_VL0 to router 3.3.3.3 is up" in vl
    assert "Transit area 1, via interface GigabitEthernet0/1" in vl
    assert "Adjacency State FULL" in vl
    assert "It is an area border router" in show(sim, "r3", "show ip ospf")
    assert "OSPF_VL0 is up, line protocol is up" in show(sim, "r3", "show ip ospf interface")
    hellos = [e.frame.payload for e in sim.trace if getattr(getattr(e, "frame", None), "payload", None)
              is not None and getattr(e.frame.payload, "ospf", None) is not None
              and not e.frame.payload.dst.is_multicast]
    assert hellos and {str(h.dst) for h in hellos} <= {"10.0.23.2", "10.0.23.3"}
    assert all(h.ospf.area == 0 for h in hellos)
    assert "!!!!" in cli(sim, "r4").execute("ping 1.1.1.1")
    db = show(sim, "r2", "show ip ospf database router")
    assert "Link connected to: a Virtual Link" in db and "Virtual Link Endpoint" in db


def test_an_access_list_on_the_transit_path_breaks_the_virtual_link():
    sim = far_area(r2=("area 1 virtual-link 3.3.3.3",), r3=("area 1 virtual-link 2.2.2.2",))
    assert "4.4.4.4/32" in ospf_routes(sim, "r1")
    conf(sim, "r3", "access-list 101 deny ospf host 10.0.23.2 host 10.0.23.3",
         "access-list 101 permit ip any any", "interface gi0/0", "ip access-group 101 in")
    sim.advance_time(60)
    assert "4.4.4.4/32" not in ospf_routes(sim, "r1")
    assert any("on OSPF_VL0 from FULL to DOWN, Neighbor Down: Dead timer expired" in l
               for l in logs(sim, "ADJCHG"))
    assert nbr_states(sim, "r3").get("2.2.2.2") == "FULL", "the area 1 adjacency stays"


def test_virtual_link_errors():
    sim = far_area(r2=("area 1 virtual-link 3.3.3.3",))
    s = cli(sim, "r2")
    s.execute("configure terminal")
    s.execute("router ospf 1")
    assert "transit area" in s.execute("area 1 stub")
    assert s.execute("area 0 virtual-link 3.3.3.3") == "% OSPF: Backbone area cannot be configured as transit area"
    s.execute("no area 1 virtual-link 3.3.3.3")
    s.execute("area 1 stub")
    assert "stub or nssa" in s.execute("area 1 virtual-link 3.3.3.3")
    assert show(sim, "r2", "show ip ospf virtual-links") == ""


def test_one_sided_virtual_link_stays_down():
    sim = far_area(r2=("area 1 virtual-link 3.3.3.3",))
    vl = show(sim, "r2", "show ip ospf virtual-links")
    assert "Virtual Link OSPF_VL0 to router 3.3.3.3 is up" in vl
    assert "Adjacency State" not in vl
    assert "4.4.4.4/32" not in ospf_routes(sim, "r1")


# ---------------------------------------------------------------------------
# Filtering: distribute-list, area filter-list, prefix lists
# ---------------------------------------------------------------------------

def test_distribute_list_in_hides_the_route_only_locally():
    sim = three()
    conf(sim, "r2", "access-list 10 deny host 3.3.3.3", "access-list 10 permit any",
         "router ospf 1", "distribute-list 10 in")
    sim.advance_time(2)
    assert "3.3.3.3/32" not in ospf_routes(sim, "r2")
    assert ospf_routes(sim, "r1")["3.3.3.3/32"][0] == "O IA", "the database is unchanged"
    assert "!!" not in cli(sim, "r1").execute("ping 3.3.3.3")
    assert "Incoming update filter list for all interfaces is 10" in show(sim, "r2", "show ip protocols")
    conf(sim, "r2", "router ospf 1", "no distribute-list 10 in")
    sim.advance_time(2)
    assert "3.3.3.3/32" in ospf_routes(sim, "r2")


def test_distribute_list_prefix_per_interface():
    sim = three()
    conf(sim, "r2", "ip prefix-list NO3 deny 3.3.3.3/32", "ip prefix-list NO3 permit 0.0.0.0/0 le 32",
         "router ospf 1", "distribute-list prefix NO3 in GigabitEthernet0/0")
    sim.advance_time(2)
    assert "3.3.3.3/32" in ospf_routes(sim, "r2"), "the route does not come in on Gi0/0"
    conf(sim, "r2", "router ospf 1", "no distribute-list prefix NO3 in GigabitEthernet0/0",
         "distribute-list prefix NO3 in GigabitEthernet0/1")
    sim.advance_time(2)
    r2 = ospf_routes(sim, "r2")
    assert "3.3.3.3/32" not in r2 and "10.1.1.0/24" in r2
    assert " distribute-list prefix NO3 in GigabitEthernet0/1" in show(sim, "r2", "show running-config")
    assert "GigabitEthernet0/1 filtered by (prefix-list) NO3" in show(sim, "r2", "show ip protocols")
    detail = show(sim, "r2", "show ip prefix-list detail NO3")
    assert "seq 5 deny 3.3.3.3/32 (hit count: 1)" in detail


def test_distribute_list_out_filters_redistribution():
    sim = three(r1=("redistribute connected subnets",))
    assert {"192.168.1.0/24", "192.168.2.0/24"} <= set(ospf_routes(sim, "r2"))
    conf(sim, "r1", "ip prefix-list ONLY1 permit 192.168.1.0/24",
         "router ospf 1", "distribute-list prefix ONLY1 out connected")
    sim.advance_time(2)
    r2 = ospf_routes(sim, "r2")
    assert "192.168.1.0/24" in r2 and "192.168.2.0/24" not in r2


def test_area_filter_list_out_and_in():
    sim = three()
    conf(sim, "r2", "ip prefix-list NO12 deny 10.1.2.0/24", "ip prefix-list NO12 permit 0.0.0.0/0 le 32",
         "router ospf 1", "area 1 filter-list prefix NO12 out")
    sim.advance_time(2)
    r1 = ospf_routes(sim, "r1")
    assert "10.1.1.0/24" in r1 and "10.1.2.0/24" not in r1
    assert "10.1.2.0/24" in ospf_routes(sim, "r2"), "the ABR keeps its intra-area route"
    conf(sim, "r2", "ip prefix-list NO1 deny 1.1.1.1/32", "ip prefix-list NO1 permit 0.0.0.0/0 le 32",
         "router ospf 1", "area 1 filter-list prefix NO1 in")
    sim.advance_time(2)
    r3 = ospf_routes(sim, "r3")
    assert "1.1.1.1/32" not in r3 and "2.2.2.2/32" in r3


def test_prefix_list_commands():
    sim = three(wait=1)
    s = cli(sim, "r2")
    s.execute("configure terminal")
    assert s.execute("ip prefix-list L permit 10.0.0.0/8 le 8").startswith("% Invalid prefix range")
    assert s.execute("ip prefix-list L permit 10.1.1.0/24 ge 16").startswith("% Invalid prefix range")
    for line in ("ip prefix-list L seq 5 permit 10.0.0.0/8 ge 16 le 24", "ip prefix-list L deny 0.0.0.0/0 le 32",
                 "ip prefix-list L description Lab", "ip prefix-list M permit 172.16.5.9/16"):
        assert s.execute(line) == ""
    s.execute("end")
    out = show(sim, "r2", "show ip prefix-list")
    assert "ip prefix-list L: 2 entries" in out and "seq 10 deny 0.0.0.0/0 le 32" in out
    assert "seq 5 permit 172.16.0.0/16" in out, "host bits are cleared"
    from ipaddress import IPv4Network as N
    from simulator_core.l3 import prefix_list as P
    owner = sim._routers["r2"]
    assert [P.permits(owner, "L", N(p)) for p in ("10.1.0.0/16", "10.1.1.0/24", "10.1.1.0/25", "10.0.0.0/8")] \
        == [True, True, False, False]
    assert P.permits(owner, "UNDEFINED", N("1.0.0.0/8")), "a missing list permits everything"
    conf(sim, "r2", "no ip prefix-list L seq 10")
    assert "seq 10" not in show(sim, "r2", "show ip prefix-list L")
    conf(sim, "r2", "no ip prefix-list L")
    assert "ip prefix-list L" not in show(sim, "r2", "show running-config")


# ---------------------------------------------------------------------------
# MTU mismatch
# ---------------------------------------------------------------------------

def test_mtu_mismatch_stuck_in_exstart_exchange_then_mtu_ignore():
    sim = pair()
    conf(sim, "r2", "interface gi0/0", "ip mtu 1400")
    sim.advance_time(5)
    assert nbr_states(sim, "r1") == {"2.2.2.2": "EXCHANGE"}, "r1 is the slave, waiting"
    assert nbr_states(sim, "r2") == {"1.1.1.1": "EXSTART"}, "r2 drops r1's larger DBDs"
    assert ospf_routes(sim, "r1") == {}
    assert "EXCHANGE/  -" in show(sim, "r1", "show ip ospf neighbor")
    sim.advance_time(60)
    assert any("R1 Process 1, Nbr 2.2.2.2 on GigabitEthernet0/0 from EXCHANGE to DOWN, "
               "Neighbor Down: Too many retransmissions" in l for l in logs(sim, "ADJCHG"))
    assert "MTU is 1400 bytes" in show(sim, "r2", "show ip interface gigabitEthernet0/0")
    assert "MTU 1500 bytes" in show(sim, "r2", "show interfaces gigabitEthernet0/0")
    conf(sim, "r2", "interface gi0/0", "ip ospf mtu-ignore")
    sim.advance_time(15)
    assert nbr_states(sim, "r1") == {"2.2.2.2": "FULL"}
    assert nbr_states(sim, "r2") == {"1.1.1.1": "FULL"}
    run = show(sim, "r2", "show running-config")
    assert " ip mtu 1400" in run and " ip ospf mtu-ignore" in run


def test_interface_mtu_and_its_limits():
    sim = pair()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    s.execute("interface gi0/0")
    assert s.execute("mtu 1400") == ""
    assert "can not be larger" in s.execute("ip mtu 1450")
    s.execute("end")
    assert " mtu 1400" in show(sim, "r1", "show running-config")
    sim.advance_time(5)
    assert nbr_states(sim, "r2") == {"1.1.1.1": "EXSTART"} or nbr_states(sim, "r1")["2.2.2.2"] != "FULL"


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------

def replay(dev, build_fn, run):
    lines = [l.strip() for l in run.splitlines()
             if l and not l.startswith(("!", "Building", "Current", "version", "end"))]
    fresh = build_fn()
    s = cli(fresh, dev)
    s.execute("configure terminal")
    for l in lines:
        s.execute(l)
    s.execute("end")
    return show(fresh, dev, "show running-config")


def test_running_config_replays_the_new_commands():
    extra = ("no compatible rfc1583", "no discard-route external",
             "area 1 range 10.1.0.0 255.255.0.0 cost 5", "area 1 range 10.9.0.0 255.255.0.0 not-advertise",
             "area 1 filter-list prefix F in", "area 1 virtual-link 3.3.3.3 hello-interval 5 authentication message-digest",
             "area 1 virtual-link 3.3.3.3 message-digest-key 1 md5 VLKEY",
             "summary-address 172.16.0.0 255.255.0.0 tag 7", "distribute-list 10 out static",
             "distribute-list prefix F in GigabitEthernet0/1")
    sim = three(r2=extra, wait=1)
    conf(sim, "r2", "ip prefix-list F permit 0.0.0.0/0 le 32", "interface gi0/1", "mtu 1600",
         "ip mtu 1550", "ip ospf mtu-ignore")
    run = show(sim, "r2", "show running-config")
    for line in extra:
        if "message-digest-key" in line:
            continue
        assert f" {line}" in run, line
    assert " area 1 virtual-link 3.3.3.3 message-digest-key 1 md5 VLKEY" in run
    assert replay("r2", lambda: three(wait=1), run) == run

    nssa_cfg = ("area 1 nssa no-redistribution default-information-originate metric 5 metric-type 1 no-summary",)
    sim = three(r2=nssa_cfg, wait=1)
    run = show(sim, "r2", "show running-config")
    assert " area 1 nssa no-redistribution default-information-originate metric 5 metric-type 1 no-summary" in run
    assert replay("r2", lambda: three(wait=1), run) == run


def test_ospfv3_takes_the_area_options_but_not_virtual_link_authentication():
    sim = pair()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    s.execute("ipv6 unicast-routing")
    s.execute("ipv6 router ospf 1")
    s.execute("router-id 1.1.1.1")
    assert s.execute("area 1 nssa") == ""
    assert s.execute("area 2 range 2001:db8::/32") == ""
    assert "% Invalid input" in s.execute("area 2 range 10.0.0.0 255.0.0.0")
    assert "% Invalid input" in s.execute("area 3 virtual-link 2.2.2.2 authentication message-digest")
    assert s.execute("area 3 virtual-link 2.2.2.2") == ""
    assert s.execute("area 4 stub") == ""


# ---------------------------------------------------------------------------
# More NSSA, virtual-link and filtering cases
# ---------------------------------------------------------------------------

def two_abrs():
    """
    R1 (area 0) to R2 and R4, both ABRs into NSSA area 1, where R3 is an ASBR.
    R4 has the higher router ID, so R4 translates.
    """
    sim = build(["r1", "r2", "r3", "r4"],
                [("r1:Gi0/0", "r2:Gi0/0"), ("r1:Gi0/1", "r4:Gi0/0"),
                 ("r2:Gi0/1", "r3:Gi0/0"), ("r4:Gi0/1", "r3:Gi0/1")])
    conf(sim, "r1", *p2p("gi0/0", "10.0.12.1"), *p2p("gi0/1", "10.0.14.1"),
         "router ospf 1", "router-id 1.1.1.1", "network 10.0.0.0 0.255.255.255 area 0")
    for r, rid, up, down in (("r2", "2.2.2.2", "10.0.12.2", "10.0.23.2"),
                             ("r4", "4.4.4.4", "10.0.14.4", "10.0.34.4")):
        conf(sim, r, *p2p("gi0/0", up), *p2p("gi0/1", down),
             "router ospf 1", f"router-id {rid}", f"network {up} 0.0.0.0 area 0",
             f"network {down} 0.0.0.0 area 1", "area 1 nssa")
    conf(sim, "r3", *p2p("gi0/0", "10.0.23.3"), *p2p("gi0/1", "10.0.34.3"),
         "interface loopback1", "ip address 172.16.3.1 255.255.255.0",
         "router ospf 1", "router-id 3.3.3.3", "network 10.0.0.0 0.255.255.255 area 1",
         "area 1 nssa", "redistribute connected subnets metric-type 1")
    sim.advance_time(60)
    return sim


def test_highest_router_id_abr_translates():
    sim = two_abrs()
    # The forwarding address is 0.0.0.0 here, so the E1 cost is measured to the translator.
    assert ospf_routes(sim, "r1")["172.16.3.0/24"] == ("O E1", 21, "10.0.14.4")
    assert "Perform type-7/type-5 LSA translation" in show(sim, "r4", "show ip ospf")
    assert "Perform type-7/type-5 LSA translation" not in show(sim, "r2", "show ip ospf")
    ext = show(sim, "r1", "show ip ospf database external")
    assert "Advertising Router: 4.4.4.4" in ext and "Advertising Router: 2.2.2.2" not in ext
    assert "Metric Type: 1 (Comparable directly to link state metric)" in ext


def test_n1_routes_inside_the_nssa():
    sim = two_abrs()
    assert ospf_routes(sim, "r2")["172.16.3.0/24"] == ("O N1", 21, "10.0.23.3")
    assert "O N1     172.16.3.0/24 [110/21] via 10.0.23.3" in show(sim, "r2", "show ip route")
    nssa_db = show(sim, "r2", "show ip ospf database nssa-external")
    assert "LS Type: AS External Link" in nssa_db and "Type 7/5 translation" in nssa_db


def test_translator_fails_over_when_the_translator_goes():
    sim = two_abrs()
    conf(sim, "r4", "interface gi0/1", "shutdown")
    sim.advance_time(45)
    assert ospf_routes(sim, "r1")["172.16.3.0/24"] == ("O E1", 21, "10.0.12.2")
    assert "Perform type-7/type-5 LSA translation" in show(sim, "r2", "show ip ospf")


def test_nssa_on_one_side_only_means_no_adjacency():
    sim = nssa(r3_area="")
    assert "3.3.3.3" not in nbr_states(sim, "r2")
    assert "172.16.3.0/24" not in ospf_routes(sim, "r1")
    conf(sim, "r3", "router ospf 1", "area 1 nssa")
    sim.advance_time(15)
    assert nbr_states(sim, "r2")["3.3.3.3"] == "FULL"


def test_no_area_nssa_turns_it_back_into_a_normal_area():
    sim = nssa()
    conf(sim, "r2", "router ospf 1", "no area 1 nssa")
    conf(sim, "r3", "router ospf 1", "no area 1 nssa")
    sim.advance_time(45)
    assert ospf_routes(sim, "r3")["192.168.1.0/24"][0] == "O E2"
    assert ospf_routes(sim, "r1")["172.16.3.0/24"] == ("O E2", 20, "10.0.12.2")
    assert "nssa" not in show(sim, "r2", "show running-config")


def split_backbone(vl=True):
    """R1 -area 0- R2 -area 1- R3 -area 0- R4: area 0 is in two pieces."""
    sim = build(["r1", "r2", "r3", "r4"],
                [("r1:Gi0/0", "r2:Gi0/0"), ("r2:Gi0/1", "r3:Gi0/0"), ("r3:Gi0/1", "r4:Gi0/0")])
    conf(sim, "r1", *p2p("gi0/0", "10.0.12.1"), "interface loopback0", "ip address 1.1.1.1 255.255.255.255",
         "router ospf 1", "network 10.0.12.0 0.0.0.255 area 0", "network 1.1.1.1 0.0.0.0 area 0")
    conf(sim, "r2", *p2p("gi0/0", "10.0.12.2"), *p2p("gi0/1", "10.0.23.2"),
         "router ospf 1", "router-id 2.2.2.2", "network 10.0.12.0 0.0.0.255 area 0",
         "network 10.0.23.0 0.0.0.255 area 1", *(["area 1 virtual-link 3.3.3.3"] if vl else []))
    conf(sim, "r3", *p2p("gi0/0", "10.0.23.3"), *p2p("gi0/1", "10.0.34.3"),
         "router ospf 1", "router-id 3.3.3.3", "network 10.0.23.0 0.0.0.255 area 1",
         "network 10.0.34.0 0.0.0.255 area 0", *(["area 1 virtual-link 2.2.2.2"] if vl else []))
    conf(sim, "r4", *p2p("gi0/0", "10.0.34.4"), "interface loopback0", "ip address 4.4.4.4 255.255.255.255",
         "router ospf 1", "network 10.0.34.0 0.0.0.255 area 0", "network 4.4.4.4 0.0.0.0 area 0")
    sim.advance_time(60)
    return sim


def test_virtual_link_mends_a_split_backbone():
    sim = split_backbone()
    assert ospf_routes(sim, "r1")["4.4.4.4/32"] == ("O", 4, "10.0.12.2")
    assert ospf_routes(sim, "r4")["1.1.1.1/32"] == ("O", 4, "10.0.34.3")
    assert "!!!!" in cli(sim, "r1").execute("ping 4.4.4.4 source 1.1.1.1")


def test_virtual_link_md5_must_match():
    sim = far_area(r2=("area 1 virtual-link 3.3.3.3 authentication message-digest",
                       "area 1 virtual-link 3.3.3.3 message-digest-key 1 md5 ONE"),
                   r3=("area 1 virtual-link 2.2.2.2 authentication message-digest",
                       "area 1 virtual-link 2.2.2.2 message-digest-key 1 md5 TWO"))
    assert "4.4.4.4/32" not in ospf_routes(sim, "r1")
    conf(sim, "r3", "router ospf 1", "area 1 virtual-link 2.2.2.2 message-digest-key 1 md5 ONE")
    sim.advance_time(15)
    assert "4.4.4.4/32" in ospf_routes(sim, "r1")
    vl = show(sim, "r2", "show ip ospf interface OSPF_VL0")
    assert vl.startswith("OSPF_VL0 is up, line protocol is up")
    assert "Cryptographic authentication enabled" in vl and "Youngest key id is 1" in vl
    shown = " ".join(e.frame.payload.payload.summary for e in sim.trace
                     if getattr(getattr(getattr(e, "frame", None), "payload", None), "protocol", None) == 89)
    assert "Hello from 3.3.3.3, area 0" in shown
    assert "ONE" not in shown and "TWO" not in shown, "keys never appear in the packet summaries"


def test_virtual_link_timers_must_match():
    sim = far_area(r2=("area 1 virtual-link 3.3.3.3 hello-interval 5",), r3=("area 1 virtual-link 2.2.2.2",))
    assert "4.4.4.4/32" not in ospf_routes(sim, "r1")
    assert "Timer intervals configured, Hello 5, Dead 20" in show(sim, "r2", "show ip ospf virtual-links")


def test_distribute_list_with_an_undefined_acl_permits_everything():
    sim = three()
    before = set(ospf_routes(sim, "r2"))
    conf(sim, "r2", "router ospf 1", "distribute-list 99 in")
    sim.advance_time(2)
    assert set(ospf_routes(sim, "r2")) == before


def test_distribute_list_refuses_route_maps():
    sim = three(wait=1)
    s = cli(sim, "r2")
    s.execute("configure terminal")
    s.execute("router ospf 1")
    assert "Route maps are not supported" in s.execute("distribute-list route-map RM in")


def test_area_range_on_a_non_abr_does_nothing():
    sim = three(r3=("area 1 range 10.1.0.0 255.255.0.0",))
    assert "10.1.1.0/24" in ospf_routes(sim, "r1")
    assert "10.1.0.0/16" not in ospf_routes(sim, "r3")


def test_area_range_with_no_components_is_not_advertised():
    sim = three(r2=("area 1 range 10.200.0.0 255.255.0.0",))
    assert "10.200.0.0/16" not in ospf_routes(sim, "r1")
    assert "10.200.0.0/16" not in ospf_routes(sim, "r2")
    assert "10.200.0.0/16 Passive(0) Advertise" in show(sim, "r2", "show ip ospf")


def test_summary_address_is_also_applied_by_the_nssa_translator():
    sim = nssa(r2_area="area 1 nssa")
    conf(sim, "r2", "router ospf 1", "summary-address 172.16.0.0 255.255.0.0")
    sim.advance_time(2)
    r1 = ospf_routes(sim, "r1")
    assert r1["172.16.0.0/16"][0] == "O E2" and "172.16.3.0/24" not in r1
    assert ospf_routes(sim, "r2")["172.16.3.0/24"][0] == "O N2", "inside the NSSA it is not summarised"


def test_mtu_mismatch_on_a_broadcast_segment():
    sim = pair(network_type="broadcast")
    conf(sim, "r1", "interface gi0/0", "mtu 9000")
    sim.advance_time(45)          # past the 40 s wait timer: the DR and BDR try to exchange
    states = set(nbr_states(sim, "r1").values()) | set(nbr_states(sim, "r2").values())
    assert states <= {"EXSTART", "EXCHANGE"} and states
    conf(sim, "r2", "interface gi0/0", "mtu 9000")
    sim.advance_time(45)
    assert nbr_states(sim, "r1") == {"2.2.2.2": "FULL"}


def test_mtu_shown_and_reset():
    sim = pair()
    conf(sim, "r1", "interface gi0/0", "mtu 1600", "ip mtu 1550")
    assert "MTU 1600 bytes" in show(sim, "r1", "show interfaces gigabitEthernet0/0")
    assert "MTU is 1550 bytes" in show(sim, "r1", "show ip interface gigabitEthernet0/0")
    conf(sim, "r1", "interface gi0/0", "no mtu")
    assert "MTU 1500 bytes" in show(sim, "r1", "show interfaces gigabitEthernet0/0")
    assert "MTU is 1500 bytes" in show(sim, "r1", "show ip interface gigabitEthernet0/0")
    assert " mtu" not in show(sim, "r1", "show running-config")


def test_reload_keeps_the_new_config_and_relearns():
    sim = three(r2=("area 1 range 10.1.0.0 255.255.0.0", "area 1 nssa"), r3=("area 1 nssa",))
    assert "10.1.0.0/16" in ospf_routes(sim, "r1")
    cli(sim, "r2").execute("reload")
    sim.advance_time(90)
    assert "10.1.0.0/16" in ospf_routes(sim, "r1")
    assert " area 1 range 10.1.0.0 255.255.0.0" in show(sim, "r2", "show running-config")


def test_multilayer_switch_as_abr_with_range_and_virtual_link():
    """
    R1 -area 0- CORE (C9500, ABR) -area 1- R3 -area 2- R4

    The switch summarises area 1 (a Null0 discard route) and is one end of
    the virtual link that brings area 2 to the backbone.
    """
    sim = build(["r1", "r3", "r4"],
                [("r1:Gi0/0", "core:Te1/0/1"), ("core:Te1/0/2", "r3:Gi0/0"), ("r3:Gi0/1", "r4:Gi0/0")],
                l3_switches=["core"])
    conf(sim, "r1", *p2p("gi0/0", "10.0.12.1"),
         "router ospf 1", "router-id 1.1.1.1", "network 10.0.12.0 0.0.0.255 area 0")
    conf(sim, "core", "ip routing",
         "interface te1/0/1", "no switchport", "ip address 10.0.12.2 255.255.255.0",
         "ip ospf network point-to-point",
         "interface te1/0/2", "no switchport", "ip address 10.0.23.2 255.255.255.0",
         "ip ospf network point-to-point",
         "router ospf 1", "router-id 2.2.2.2", "network 10.0.12.0 0.0.0.255 area 0",
         "network 10.0.23.0 0.0.0.255 area 1", "area 1 range 10.0.0.0 255.255.0.0",
         "area 1 virtual-link 3.3.3.3")
    conf(sim, "r3", *p2p("gi0/0", "10.0.23.3"), *p2p("gi0/1", "10.0.34.3"),
         "router ospf 1", "router-id 3.3.3.3", "network 10.0.23.0 0.0.0.255 area 1",
         "network 10.0.34.0 0.0.0.255 area 2", "area 1 virtual-link 2.2.2.2")
    conf(sim, "r4", *p2p("gi0/0", "10.0.34.4"), "interface loopback0", "ip address 4.4.4.4 255.255.255.255",
         "router ospf 1", "router-id 4.4.4.4", "network 10.0.34.0 0.0.0.255 area 2",
         "network 4.4.4.4 0.0.0.0 area 2")
    sim.advance_time(60)
    assert nbr_states(sim, "core").get("3.3.3.3") == "FULL"
    assert "OSPF_VL0" in show(sim, "core", "show ip ospf neighbor")
    r1 = ospf_routes(sim, "r1")
    assert r1["10.0.0.0/16"][0] == "O IA" and "4.4.4.4/32" in r1
    assert "10.0.0.0/16 is a summary" in show(sim, "core", "show ip route")
    cli(sim, "r1").execute("ping 10.0.99.1")
    assert "discard route (Null0)" in drops(sim)

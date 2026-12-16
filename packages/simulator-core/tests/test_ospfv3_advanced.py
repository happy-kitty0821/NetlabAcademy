"""
OSPFv3 advanced features (l3/ospfv3.py, cli/ospfv3.py), the IPv6 side of
tests/test_ospf_advanced.py: redistribution, NSSA and totally NSSA, area
ranges and summary-prefix with Null0 discard routes, virtual links, IPv6
prefix lists with distribute-list and area filter-list, IPv6 MTU mismatch,
static Null0 routes, the running-config, reloads and the packet trace.
"""

from __future__ import annotations

from simulator_core import startup
from simulator_core.frames import IPv6Packet, OSPFv3Hello
from simulator_core.serialisation import trace_from_json, trace_to_json

from tests.test_ospf import build, cli, conf, logs, show
from tests.test_ospfv3 import conf6, lab, nbrs, r1_lines, r2_lines, r3_lines, routes

CODES = ("O", "OI", "OE1", "OE2", "ON1", "ON2")

# Two connected prefixes R3 can redistribute (not in OSPFv3).
EXT = ("interface loopback1", "ipv6 address 2001:db8:300::1/64",
       "interface loopback2", "ipv6 address 2001:db8:301::1/64")


def errs(sim, dev, *lines) -> list[str]:
    """Outputs of configure terminal and *lines*, errors allowed."""
    return conf(sim, dev, *lines, ok=False)


def rt(sim, dev) -> dict:
    """{prefix: (code, metric)} of the device's OSPFv3 routes."""
    return {p: v[:2] for p, v in routes(sim, dev, CODES).items()}


def hops(sim, dev, prefix) -> list:
    return routes(sim, dev, CODES)[prefix][2]


def nssa_lab(r2=(), r3=(), r1=(), settle=60):
    """The OSPFv3 lab (R1 -a0- R2 -a1- R3) with area 1 an NSSA and R3 redistributing connected."""
    return lab(r1=r1_lines(*r1), r2=r2_lines("area 1 nssa", *r2),
               r3=r3_lines("area 1 nssa", "redistribute connected", *r3) + EXT, settle=settle)


def p2p6(iface, addr, area):
    return (f"interface {iface}", f"ipv6 address {addr}/64", f"ipv6 ospf 1 area {area}",
            "ipv6 ospf network point-to-point", "no shutdown")


def far(r2=(), r3=(), settle=60):
    """R1 -area 0- R2 -area 1- R3 -area 2- R4: area 2 does not touch the backbone."""
    sim = build(["r1", "r2", "r3", "r4"],
                [("r1:Gi0/0", "r2:Gi0/0"), ("r2:Gi0/1", "r3:Gi0/0"), ("r3:Gi0/1", "r4:Gi0/0")])
    conf6(sim, "r1", "ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 1.1.1.1",
          *p2p6("gi0/0", "2001:db8:12::1", 0),
          "interface loopback0", "ipv6 address 2001:db8:1::1/64", "ipv6 ospf 1 area 0")
    conf6(sim, "r2", "ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 2.2.2.2", *r2,
          *p2p6("gi0/0", "2001:db8:12::2", 0), *p2p6("gi0/1", "2001:db8:23::2", 1))
    conf6(sim, "r3", "ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 3.3.3.3", *r3,
          *p2p6("gi0/0", "2001:db8:23::3", 1), *p2p6("gi0/1", "2001:db8:34::3", 2))
    conf6(sim, "r4", "ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 4.4.4.4",
          *p2p6("gi0/0", "2001:db8:34::4", 2),
          "interface loopback0", "ipv6 address 2001:db8:4::1/64", "ipv6 ospf 1 area 2")
    sim.advance_time(settle)
    return sim


VLINKS = dict(r2=("area 1 virtual-link 3.3.3.3",), r3=("area 1 virtual-link 2.2.2.2",))


# ---------------------------------------------------------------------------
# Redistribution
# ---------------------------------------------------------------------------

def test_redistribute_connected_and_static_give_external_routes():
    sim = lab(r3=r3_lines("redistribute connected", "redistribute static metric 30 metric-type 1")
              + EXT + ("exit", "ipv6 route 2001:db8:400::/48 Null0"))
    r1 = rt(sim, "r1")
    assert r1["2001:DB8:300::/64"] == ("OE2", 20)
    assert r1["2001:DB8:301::/64"] == ("OE2", 20)
    assert r1["2001:DB8:400::/48"] == ("OE1", 32), "metric 30 plus the cost to the ASBR"
    assert r1["2001:DB8:3::/64"][0] == "OI", "an OSPFv3 interface's prefix is not redistributed"
    out = show(sim, "r3", "show ipv6 protocols")
    assert "  Redistribution:\n    Redistributing protocol connected\n    Redistributing protocol static" in out
    assert " It is an autonomous system boundary router" in show(sim, "r3", "show ipv6 ospf")
    conf6(sim, "r3", "ipv6 router ospf 1", "no redistribute connected")
    sim.advance_time(5)
    assert "2001:DB8:300::/64" not in rt(sim, "r1")


def test_redistribution_does_not_enter_a_stub_area():
    sim = lab(r2=r2_lines("area 1 stub"), r3=r3_lines("area 1 stub"),
              r1=r1_lines("redistribute connected") + ("interface loopback5", "ipv6 address 2001:db8:500::1/64"))
    assert rt(sim, "r2")["2001:DB8:500::/64"] == ("OE2", 20)
    assert "2001:DB8:500::/64" not in rt(sim, "r3")
    assert rt(sim, "r3")["::/0"][0] == "OI"


# ---------------------------------------------------------------------------
# NSSA
# ---------------------------------------------------------------------------

def test_nssa_externals_are_type7_inside_and_translated_outside():
    sim = nssa_lab(r1=("default-information originate always",))
    assert rt(sim, "r2")["2001:DB8:300::/64"] == ("ON2", 20)
    assert rt(sim, "r1")["2001:DB8:300::/64"] == ("OE2", 20)
    assert routes(sim, "r1", CODES)["2001:DB8:300::/64"][2][0][1] == "Gi0/1"
    r3 = rt(sim, "r3")
    assert "::/0" not in r3, "no type 5 (R1's default) and no automatic default in an NSSA"
    assert r3["2001:DB8:1::/64"][0] == "OI"
    db = show(sim, "r1", "show ipv6 ospf database")
    assert "Type-5 AS External Link States" in db
    assert "2.2.2.2         " in db.split("Type-5 AS External Link States")[1], "R2 translated them"
    db2 = show(sim, "r2", "show ipv6 ospf database")
    assert "Type-7 AS External Link States (Area 1)" in db2
    area1 = show(sim, "r2", "show ipv6 ospf").split("    Area 1")[1]
    assert "It is a NSSA area" in area1 and "Perform type-7/type-5 LSA translation" in area1
    assert " 1 normal 0 stub 1 nssa" in show(sim, "r2", "show ipv6 ospf")
    assert "Number of areas: 1 normal, 0 stub, 1 nssa" in show(sim, "r2", "show ipv6 protocols")
    nbr = show(sim, "r3", "show ipv6 ospf neighbor detail")
    assert "Options is 0x000019 in Hello (V6-Bit, N-Bit, R-Bit)" in nbr
    assert "ON2 2001:DB8:300::/64 [110/20]" in show(sim, "r2", "show ipv6 route ospf")


def test_an_nssa_flag_mismatch_keeps_neighbors_down():
    sim = lab(r2=r2_lines("area 1 nssa"))
    assert "3.3.3.3" not in nbrs(sim, "r2")
    conf6(sim, "r3", "ipv6 router ospf 1", "area 1 nssa")
    sim.advance_time(15)
    assert nbrs(sim, "r2")["3.3.3.3"] == "FULL"


def test_nssa_default_and_totally_nssa():
    sim = nssa_lab(r2=("area 1 nssa default-information-originate metric 7 metric-type 1",))
    assert rt(sim, "r3")["::/0"] == ("ON1", 8)
    assert rt(sim, "r3")["2001:DB8:1::/64"][0] == "OI"
    conf6(sim, "r2", "ipv6 router ospf 1", "area 1 nssa no-summary")
    sim.advance_time(5)
    r3 = rt(sim, "r3")
    assert r3["::/0"] == ("OI", 2), "totally NSSA: a type-3 default wins"
    assert not [p for p, v in r3.items() if v[0] == "OI" and p != "::/0"]
    assert rt(sim, "r1")["2001:DB8:300::/64"] == ("OE2", 20), "translation still runs"


def test_nssa_no_redistribution_and_errors():
    sim = nssa_lab()
    out = errs(sim, "r2", "ipv6 router ospf 1", "area 0 nssa", "area 1 stub")
    assert out[2] == "% OSPFv3: Backbone can not be configured as NSSA area"
    assert out[3] == "% OSPFv3: Area 1 is already configured as NSSA"
    # An ABR that is also an ASBR keeps its own externals out of the NSSA.
    conf6(sim, "r2", "ipv6 router ospf 1", "redistribute connected", "area 1 nssa no-redistribution",
          "interface loopback7", "ipv6 address 2001:db8:700::1/64")
    sim.advance_time(5)
    assert "2001:DB8:700::/64" not in rt(sim, "r3")
    assert rt(sim, "r1")["2001:DB8:700::/64"] == ("OE2", 20)


# ---------------------------------------------------------------------------
# Area ranges, summary-prefix, discard routes
# ---------------------------------------------------------------------------

def test_area_range_summarises_into_the_backbone_with_a_discard_route():
    sim = lab(r2=r2_lines("area 1 range 2001:db8::/42"))
    r1 = rt(sim, "r1")
    assert r1["2001:DB8::/42"] == ("OI", 2), "the cheapest component (1) plus the link"
    assert not [p for p in r1 if p in ("2001:DB8:3::/64", "2001:DB8:23::/64", "2001:DB8:33::1/128")]
    out = show(sim, "r2", "show ipv6 route")
    assert "O   2001:DB8::/42 [110/1]\n     via Null0, directly connected" in out
    area1 = show(sim, "r2", "show ipv6 ospf").split("    Area 1")[1]
    assert "Area ranges are\n           2001:DB8::/42 Active(1) Advertise" in area1
    # A packet for a covered address nobody has is dropped at R2.
    assert "!" not in cli(sim, "r1").execute("ping 2001:db8:30::1")
    conf6(sim, "r2", "ipv6 router ospf 1", "no discard-route internal")
    sim.advance_time(1)
    assert "2001:DB8::/42 [110/1]\n     via Null0" not in show(sim, "r2", "show ipv6 route")
    assert " no discard-route internal" in show(sim, "r2", "show running-config")


def test_area_range_cost_and_not_advertise():
    sim = lab(r2=r2_lines("area 1 range 2001:db8::/42 cost 50"))
    assert rt(sim, "r1")["2001:DB8::/42"] == ("OI", 51)
    conf6(sim, "r2", "ipv6 router ospf 1", "area 1 range 2001:db8::/42 not-advertise")
    sim.advance_time(1)
    r1 = rt(sim, "r1")
    assert "2001:DB8::/42" not in r1 and "2001:DB8:3::/64" not in r1
    conf6(sim, "r2", "ipv6 router ospf 1", "no area 1 range 2001:db8::/42")
    sim.advance_time(1)
    assert rt(sim, "r1")["2001:DB8:3::/64"][0] == "OI"


def test_summary_prefix_on_the_asbr_and_in_the_nssa():
    sim = lab(r3=r3_lines("redistribute connected", "summary-prefix 2001:db8:300::/47") + EXT)
    r1 = rt(sim, "r1")
    assert r1["2001:DB8:300::/47"] == ("OE2", 20)
    assert "2001:DB8:300::/64" not in r1 and "2001:DB8:301::/64" not in r1
    assert "O   2001:DB8:300::/47 [110/20]\n     via Null0, directly connected" in show(
        sim, "r3", "show ipv6 route")
    conf6(sim, "r3", "ipv6 router ospf 1", "summary-prefix 2001:db8:300::/47 not-advertise")
    sim.advance_time(1)
    assert not [p for p in rt(sim, "r1") if p.startswith("2001:DB8:30")]
    # On the NSSA translator: type 7 summarised into type 5.
    sim = nssa_lab(r2=("summary-prefix 2001:db8:300::/47",))
    assert rt(sim, "r2")["2001:DB8:300::/64"][0] == "ON2", "inside the NSSA it is not summarised"
    assert rt(sim, "r1")["2001:DB8:300::/47"] == ("OE2", 20)
    assert "2001:DB8:300::/64" not in rt(sim, "r1")


def test_static_null0_route():
    sim = lab(r1=r1_lines() + ("exit", "ipv6 route 2001:db8:500::/48 Null0"))
    out = show(sim, "r1", "show ipv6 route static")
    assert "S   2001:DB8:500::/48 [1/0]\n     via Null0, directly connected" in out
    assert "ipv6 route 2001:DB8:500::/48 Null0" in show(sim, "r1", "show running-config")
    assert "!" not in cli(sim, "r1").execute("ping 2001:db8:500::1")
    conf6(sim, "r1", "no ipv6 route 2001:db8:500::/48 Null0")
    assert "2001:DB8:500::/48" not in show(sim, "r1", "show ipv6 route")


# ---------------------------------------------------------------------------
# Virtual links
# ---------------------------------------------------------------------------

def test_virtual_link_joins_an_area_that_does_not_touch_the_backbone():
    sim = far()
    assert "2001:DB8:4::1/128" not in rt(sim, "r1")
    sim = far(**VLINKS)
    # R1-R2 1, the virtual link 1, R3-R4 1 and R4's loopback 1.
    assert rt(sim, "r1")["2001:DB8:4::1/128"] == ("OI", 4)
    assert rt(sim, "r4")["2001:DB8:1::1/128"] == ("OI", 4)
    assert "!!!!" in cli(sim, "r1").execute("ping 2001:db8:4::1")
    vl = show(sim, "r2", "show ipv6 ospf virtual-links")
    assert vl.startswith("Virtual Link OSPFv3_VL0 to router 3.3.3.3 is up")
    assert "IPv6 address 2001:DB8:23::3" in vl
    assert "  Transit area 1, via interface GigabitEthernet0/1, Cost of using 1" in vl
    assert "    Adjacency State FULL (Hello suppressed)" in vl
    nbr = show(sim, "r2", "show ipv6 ospf neighbor")
    assert "3.3.3.3           0   FULL/  -" in nbr and "OSPFv3_VL0" in nbr
    iface = show(sim, "r2", "show ipv6 ospf interface OSPFv3_VL0")
    assert iface.startswith("OSPFv3_VL0 is up, line protocol is up\n  Interface ID")
    assert "Network Type VIRTUAL_LINK, Cost: 1" in iface
    assert "B V" in show(sim, "r2", "show ipv6 ospf database").split("(Area 1)")[1].split("(Area")[0]
    # The hellos are unicast between global addresses, through the transit area.
    hellos = [e.frame.payload for e in sim.trace if type(e).__name__ == "FrameTransmit"
              and isinstance(getattr(e.frame, "payload", None), IPv6Packet)
              and isinstance(e.frame.payload.payload, OSPFv3Hello) and e.frame.payload.payload.area == 0
              and not e.frame.payload.dst.is_multicast]
    assert {(str(h.src), str(h.dst)) for h in hellos} >= {("2001:db8:23::2", "2001:db8:23::3"),
                                                         ("2001:db8:23::3", "2001:db8:23::2")}
    assert all(h.hop_limit == 64 for h in hellos)


def test_virtual_link_down_when_the_transit_path_goes():
    sim = far(**VLINKS)
    assert "2001:DB8:4::1/128" in rt(sim, "r1")
    conf6(sim, "r3", "no ipv6 router ospf 1", "ipv6 router ospf 1", "router-id 3.3.3.3",
          "interface gi0/0", "ipv6 ospf 1 area 1", "interface gi0/1", "ipv6 ospf 1 area 2")
    sim.advance_time(60)
    assert "2001:DB8:4::1/128" not in rt(sim, "r1"), "no virtual link on R3 any more"
    vl = show(sim, "r2", "show ipv6 ospf virtual-links")
    assert " is up" in vl and "Adjacency State" not in vl, "the path is there, the neighbour is not"
    conf6(sim, "r2", "interface gi0/1", "shutdown")
    sim.advance_time(1)
    vl = show(sim, "r2", "show ipv6 ospf virtual-links")
    assert vl.startswith("Virtual Link OSPFv3_VL0 to router 3.3.3.3 is down")
    assert "Timer intervals configured, Hello 10, Dead 40" in vl


def test_virtual_link_errors_and_one_sided():
    sim = far(r2=("area 1 virtual-link 3.3.3.3",))
    assert "2001:DB8:4::1/128" not in rt(sim, "r1"), "one end only"
    out = errs(sim, "r2", "ipv6 router ospf 1", "area 0 virtual-link 3.3.3.3", "area 1 stub",
                "area 1 virtual-link 3.3.3.3 authentication")
    assert out[2] == "% OSPFv3: Backbone area cannot be configured as transit area"
    assert out[3] == "% OSPFv3: Area 1 is a transit area for a virtual link, it can not be a stub area"
    assert "% Invalid input" in out[4]
    sim = far(r2=("area 1 nssa",))
    assert "% OSPFv3: Area 1 is a stub or nssa so virtual links are not allowed" in errs(
        sim, "r2", "ipv6 router ospf 1", "area 1 virtual-link 3.3.3.3")[2]


def test_virtual_link_timers_must_match():
    sim = far(r2=("area 1 virtual-link 3.3.3.3 hello-interval 5",), r3=("area 1 virtual-link 2.2.2.2",))
    assert "2001:DB8:4::1/128" not in rt(sim, "r1")
    conf6(sim, "r3", "ipv6 router ospf 1", "area 1 virtual-link 2.2.2.2 hello-interval 5")
    sim.advance_time(30)
    assert "2001:DB8:4::1/128" in rt(sim, "r1")


# ---------------------------------------------------------------------------
# Prefix lists and filtering
# ---------------------------------------------------------------------------

def test_ipv6_prefix_list_commands_and_show():
    sim = lab(settle=1)
    out = errs(sim, "r1", "ipv6 prefix-list V6 seq 5 permit 2001:db8::/32 le 64",
                "ipv6 prefix-list V6 deny ::/0 le 128",
                "ipv6 prefix-list V6 description Lab prefixes",
                "ipv6 prefix-list BAD permit 2001:db8::/32 ge 16",
                "ipv6 prefix-list BAD permit 2001:db8::/32 le 129",
                "ip prefix-list V6 permit 10.0.0.0/8")
    assert out[4] == "% Invalid prefix range for 2001:DB8::/32, make sure: len < ge-value <= le-value"
    assert "% Invalid input" in out[5]
    shown = show(sim, "r1", "show ipv6 prefix-list")
    assert shown == ("ipv6 prefix-list V6: 2 entries\n   Description: Lab prefixes\n"
                     "   seq 5 permit 2001:DB8::/32 le 64\n   seq 10 deny ::/0 le 128")
    assert show(sim, "r1", "show ip prefix-list") == "ip prefix-list V6: 1 entries\n   seq 5 permit 10.0.0.0/8"
    run = show(sim, "r1", "show running-config")
    assert ("ipv6 prefix-list V6 description Lab prefixes\nipv6 prefix-list V6 seq 5 permit 2001:DB8::/32 le 64\n"
            "ipv6 prefix-list V6 seq 10 deny ::/0 le 128") in run
    conf6(sim, "r1", "no ipv6 prefix-list V6 seq 10")
    assert "seq 10" not in show(sim, "r1", "show ipv6 prefix-list V6")
    conf6(sim, "r1", "no ipv6 prefix-list V6")
    assert show(sim, "r1", "show ipv6 prefix-list") == ""
    assert "ip prefix-list V6" in show(sim, "r1", "show ip prefix-list"), "the IPv4 list stays"


def test_distribute_list_in_hides_the_route_locally_only():
    sim = lab(r1=r1_lines("distribute-list prefix-list NO33 in")
              + ("exit", "ipv6 prefix-list NO33 deny 2001:db8:33::/48 le 128",
                 "ipv6 prefix-list NO33 permit ::/0 le 128"))
    assert "2001:DB8:33::1/128" not in rt(sim, "r1")
    assert "2001:DB8:3::/64" in rt(sim, "r1")
    assert rt(sim, "r2")["2001:DB8:33::1/128"][0] == "O", "the database is unchanged elsewhere"
    detail = show(sim, "r1", "show ipv6 prefix-list detail NO33")
    assert "seq 5 deny 2001:DB8:33::/48 le 128 (hit count: 1)" in detail
    assert ("Incoming update filter list for all interfaces is (prefix-list) NO33"
            in show(sim, "r1", "show ipv6 protocols"))
    conf6(sim, "r1", "ipv6 router ospf 1", "no distribute-list prefix-list NO33 in",
          "distribute-list prefix-list NO33 in GigabitEthernet0/0")
    sim.advance_time(1)
    assert "2001:DB8:33::1/128" in rt(sim, "r1"), "the filter is on another interface"
    out = errs(sim, "r1", "ipv6 router ospf 1", "distribute-list 10 in", "distribute-list route-map X in")
    assert "% Invalid input" in out[2]
    assert out[3] == "% Route maps are not supported in this simulator; use a prefix list."


def test_distribute_list_out_filters_redistribution():
    sim = lab(r3=r3_lines("redistribute connected", "distribute-list prefix-list ONLY300 out connected")
              + EXT + ("exit", "ipv6 prefix-list ONLY300 permit 2001:db8:300::/64"))
    r1 = rt(sim, "r1")
    assert "2001:DB8:300::/64" in r1 and "2001:DB8:301::/64" not in r1


def test_area_filter_list_in_and_out():
    sim = lab(r2=r2_lines("area 1 filter-list prefix NO1 in")
              + ("exit", "ipv6 prefix-list NO1 deny 2001:db8:1::/64", "ipv6 prefix-list NO1 permit ::/0 le 128"))
    assert "2001:DB8:1::/64" not in rt(sim, "r3")
    assert "2001:DB8:12::/64" in rt(sim, "r3")
    conf6(sim, "r2", "ipv6 router ospf 1", "no area 1 filter-list prefix NO1 in",
          "area 1 filter-list prefix NO3 out", "exit", "ipv6 prefix-list NO3 deny 2001:db8:3::/64",
          "ipv6 prefix-list NO3 permit ::/0 le 128")
    sim.advance_time(1)
    assert "2001:DB8:1::/64" in rt(sim, "r3")
    assert "2001:DB8:3::/64" not in rt(sim, "r1") and "2001:DB8:23::/64" in rt(sim, "r1")


# ---------------------------------------------------------------------------
# MTU
# ---------------------------------------------------------------------------

def test_an_ipv6_mtu_mismatch_leaves_neighbors_stuck_until_mtu_ignore():
    sim = lab(r1=r1_lines() + ("interface gi0/1", "ipv6 mtu 1400"))
    assert nbrs(sim, "r1")["2.2.2.2"] in ("EXSTART", "EXCHANGE")
    assert nbrs(sim, "r2")["1.1.1.1"] in ("EXSTART", "EXCHANGE")
    assert "2001:DB8:3::/64" not in rt(sim, "r1")
    assert "  MTU is 1400 bytes" in show(sim, "r1", "show ipv6 interface gi0/1")
    conf6(sim, "r1", "interface gi0/1", "ipv6 ospf mtu-ignore")
    sim.advance_time(15)
    assert nbrs(sim, "r1")["2.2.2.2"] == "FULL"
    assert rt(sim, "r1")["2001:DB8:3::/64"][0] == "OI"
    run = show(sim, "r1", "show running-config")
    assert " ipv6 mtu 1400\n" in run and " ipv6 ospf mtu-ignore\n" in run


def test_the_exchange_side_gives_up_with_too_many_retransmissions():
    sim = lab(r2=r2_lines() + ("interface gi0/1", "ipv6 mtu 1400"), settle=45)
    assert nbrs(sim, "r1")["2.2.2.2"] == "EXCHANGE", "the higher-MTU slave waits for acknowledgements"
    assert nbrs(sim, "r2")["1.1.1.1"] == "EXSTART", "the lower-MTU side rejects the DBDs"
    sim.advance_time(60)
    assert nbrs(sim, "r2")["1.1.1.1"] == "EXSTART", "never FULL while the MTUs differ"
    assert any("Nbr 2.2.2.2 on GigabitEthernet0/1 from EXCHANGE to DOWN, Neighbor Down: "
               "Too many retransmissions" in line for line in logs(sim, "ADJCHG"))


def test_ipv6_mtu_limits():
    sim = lab(settle=1)
    out = errs(sim, "r1", "interface gi0/1", "ipv6 mtu 1000", "ipv6 mtu 1600", "mtu 9000",
                "ipv6 mtu 9000")
    assert "% Invalid input" in out[2]
    assert out[3] == "% Interface GigabitEthernet0/1 IPv6 MTU can not be larger than its MTU (1500)"
    assert out[5] == ""
    conf6(sim, "r1", "interface gi0/1", "mtu 1500")
    assert sim.topology.devices["r1"].interfaces["Gi0/1"].ipv6_mtu is None, "cut back with the MTU"


# ---------------------------------------------------------------------------
# Running-config, reload, trace
# ---------------------------------------------------------------------------

def test_running_config_replays_the_new_commands():
    extra = ("no discard-route external", "area 1 nssa default-information-originate metric 5 no-summary",
             "area 1 range 2001:db8::/42 cost 5", "area 1 range 2001:db8:900::/40 not-advertise",
             "area 1 filter-list prefix F in", "redistribute static metric 9 metric-type 1",
             "summary-prefix 2001:db8:300::/47 tag 7", "distribute-list prefix-list F in GigabitEthernet0/1",
             "distribute-list prefix-list F out static")
    sim = lab(r2=r2_lines(*extra) + ("interface gi0/1", "ipv6 mtu 1450", "ipv6 ospf mtu-ignore", "exit",
                                     "ipv6 prefix-list F permit ::/0 le 128"),
              r3=r3_lines("area 1 nssa"), settle=1)
    run = show(sim, "r2", "show running-config")
    for line in (" no discard-route external",
                 " area 1 nssa default-information-originate metric 5 no-summary",
                 " area 1 range 2001:DB8::/42 cost 5", " area 1 range 2001:DB8:900::/40 not-advertise",
                 " area 1 filter-list prefix F in", " redistribute static metric 9 metric-type 1",
                 " summary-prefix 2001:DB8:300::/47 tag 7",
                 " distribute-list prefix-list F in GigabitEthernet0/1",
                 " distribute-list prefix-list F out static", " ipv6 mtu 1450", " ipv6 ospf mtu-ignore",
                 "ipv6 prefix-list F seq 5 permit ::/0 le 128"):
        assert line in run.splitlines(), line
    text = run.split("Current configuration")[1]
    text = text[text.index("\n") + 1:]
    fresh = lab(r2=(), r3=r3_lines("area 1 nssa"), settle=1)
    assert not startup.load_config_text(fresh, "r2", text)
    assert show(fresh, "r2", "show running-config").split("Current configuration")[1] \
        == run.split("Current configuration")[1]
    vl = far(r2=("area 1 virtual-link 3.3.3.3 hello-interval 5 dead-interval 30",), settle=1)
    assert " area 1 virtual-link 3.3.3.3 hello-interval 5 dead-interval 30" in show(
        vl, "r2", "show running-config").splitlines()


def test_settings_survive_a_reload():
    sim = far(**VLINKS)
    conf6(sim, "r2", "ipv6 prefix-list P permit ::/0 le 128", "ipv6 router ospf 1",
          "distribute-list prefix-list P in")
    sim.advance_time(5)
    hits = show(sim, "r2", "show ipv6 prefix-list detail P")
    assert "hit count: 0" not in hits
    sim.load_device("r2", sim.capture_device("r2"))
    sim.refresh_interface_states()
    assert "(hit count: 0)" in show(sim, "r2", "show ipv6 prefix-list detail P")
    sim.advance_time(90)
    assert rt(sim, "r1")["2001:DB8:4::1/128"] == ("OI", 4)


def test_hellos_carry_the_nssa_flag_through_the_trace():
    sim = nssa_lab(settle=15)
    events = trace_from_json(trace_to_json(sim.trace))
    sent = [e.frame.payload.payload for e in events if type(e).__name__ == "FrameTransmit"
            and isinstance(getattr(e.frame, "payload", None), IPv6Packet)
            and isinstance(e.frame.payload.payload, OSPFv3Hello)]
    assert any(h.nssa and h.area == 1 for h in sent)
    assert not any(h.nssa for h in sent if h.area == 0)


def test_a_multilayer_switch_is_an_nssa_abr_with_a_range():
    """C9500 core: SVI in area 0 to R1, routed port in NSSA area 1 to R3."""
    sim = build(["r1", "r3"], [("r1:Gi0/0", "core:Te1/0/1"), ("core:Te1/0/2", "r3:Gi0/0")],
                l3_switches=["core"])
    conf6(sim, "r1", "ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 1.1.1.1",
          "interface gi0/0", "ipv6 address 2001:db8:10::1/64", "ipv6 ospf 1 area 0", "no shutdown")
    conf6(sim, "core", "ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 2.2.2.2",
          "area 1 nssa", "area 1 range 2001:db8:30::/44",
          "vlan 10", "exit", "interface vlan 10", "ipv6 address 2001:db8:10::2/64", "ipv6 ospf 1 area 0",
          "no shutdown", "interface te1/0/1", "switchport mode access", "switchport access vlan 10",
          "interface te1/0/2", "no switchport", "ipv6 address 2001:db8:31::2/64", "ipv6 ospf 1 area 1",
          "no shutdown")
    conf6(sim, "r3", "ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 3.3.3.3", "area 1 nssa",
          "redistribute connected",
          "interface gi0/0", "ipv6 address 2001:db8:31::3/64", "ipv6 ospf 1 area 1", "no shutdown",
          "interface loopback0", "ipv6 address 2001:db8:32::1/64", "ipv6 ospf 1 area 1",
          "interface loopback1", "ipv6 address 2001:db8:300::1/64")
    sim.advance_time(60)
    r1 = rt(sim, "r1")
    assert r1["2001:DB8:30::/44"][0] == "OI"
    assert r1["2001:DB8:300::/64"] == ("OE2", 20)
    assert "Null0" in show(sim, "core", "show ipv6 route")
    assert "!!!!" in cli(sim, "r1").execute("ping 2001:db8:32::1")

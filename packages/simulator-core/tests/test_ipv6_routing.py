"""
IPv6 routing: static routes (recursive, exit interface, link-local next
hop, floating), forwarding errors, traceroute / tracert, multilayer switches
and router-on-a-stick (l3/ipv6.py, l3/traceroute6.py, cli/ipv6.py).
"""

from __future__ import annotations

from ipaddress import IPv6Address, IPv6Network

from simulator_core import startup
from simulator_core.frames import EthernetFrame, ICMPv6Message
from simulator_core.l3 import ipv6 as V6
from simulator_core.serialisation import trace_from_json, trace_to_json

from tests.test_ospf import build, cli, conf, show


# ---------------------------------------------------------------------------
# PC1 - SW1 - R1 Gi0/0 (2001:DB8:1::/64, SLAAC)
#             R1 Gi0/1 - R2 Gi0/1 (2001:DB8:12::/64; R1 also FE80::1)
#             R1 Gi0/2 - R2 Gi0/2 (2001:DB8:21::/64, the backup path)
#                        R2 Gi0/3 - PC2 (2001:DB8:3::/64, static)
#                        R2 Loopback0 2001:DB8:99::1/64
# ---------------------------------------------------------------------------

def lab(r1_routes=("ipv6 route 2001:db8:3::/64 2001:db8:12::2",),
        r2_routes=("ipv6 route ::/0 gi0/1 fe80::1",)):
    sim = build(["r1", "r2"],
                [("pc1:eth0", "sw1:Fa0/1"), ("sw1:Fa0/8", "r1:Gi0/0"), ("r1:Gi0/1", "r2:Gi0/1"),
                 ("r1:Gi0/2", "r2:Gi0/2"), ("r2:Gi0/3", "pc2:eth0")],
                switches=["sw1"],
                hosts=[("pc1", "192.168.1.10/24", "192.168.1.1"),
                       ("pc2", "192.168.3.10/24", "192.168.3.1")])
    conf(sim, "r1", "ipv6 unicast-routing",
         "interface gi0/0", "ipv6 address 2001:db8:1::1/64", "no shutdown",
         "interface gi0/1", "ipv6 address fe80::1 link-local", "ipv6 address 2001:db8:12::1/64",
         "no shutdown",
         "interface gi0/2", "ipv6 address 2001:db8:21::1/64", "no shutdown", *r1_routes)
    conf(sim, "r2", "ipv6 unicast-routing",
         "interface gi0/1", "ipv6 address 2001:db8:12::2/64", "no shutdown",
         "interface gi0/2", "ipv6 address 2001:db8:21::2/64", "no shutdown",
         "interface gi0/3", "ipv6 address fe80::1 link-local", "ipv6 address 2001:db8:3::1/64",
         "no shutdown",
         "interface loopback0", "ipv6 address 2001:db8:99::1/64", *r2_routes)
    sim.advance_time(40)                               # spanning tree on SW1
    pc(sim, "pc1", "ipv6config autoconfig")
    pc(sim, "pc2", "ipv6config 2001:db8:3::10/64 fe80::1")
    return sim


def pc(sim, dev, *lines) -> list[str]:
    s = cli(sim, dev)
    return [s.execute(l) for l in lines]


def ok(out: str) -> bool:
    return "Success rate is 100 percent" in out


def pc1_address(sim) -> str:
    return sim.topology.devices["pc1"].interfaces["eth0"].ipv6_slaac[0][0]


def statics(sim, dev):
    return [r for r in sim._routers[dev].ipv6.routes.routes if r.code == "S"]


# ── static routes ───────────────────────────────────────────────────────────

def test_recursive_and_link_local_static_routes_carry_a_ping_end_to_end():
    sim = lab()
    assert pc1_address(sim).startswith("2001:db8:1:")
    out = pc(sim, "pc1", "ping 2001:db8:3::10")[0]
    assert "!!!!!" in out and ok(out)
    r1 = show(sim, "r1", "show ipv6 route")
    assert "S   2001:DB8:3::/64 [1/0]\n     via 2001:DB8:12::2\n" in r1
    r2 = show(sim, "r2", "show ipv6 route")
    assert "S   ::/0 [1/0]\n     via FE80::1, GigabitEthernet0/1\n" in r2
    assert r2.startswith("IPv6 Routing Table - default - 10 entries")


def test_exit_interface_only_route_resolves_the_destination_on_the_link():
    sim = lab(r1_routes=("ipv6 route 2001:db8:3::/64 gi0/1",),
              r2_routes=("ipv6 route 2001:db8:1::/64 gigabitethernet 0/1",))
    # The destination is not on R1's Gi0/1 link, so neighbour discovery for
    # it gets no answer: no reply, as on IOS without proxy ND.
    assert "S   2001:DB8:3::/64 [1/0]\n     via GigabitEthernet0/1, directly connected" in \
        show(sim, "r1", "show ipv6 route")
    assert not ok(show(sim, "r1", "ping 2001:db8:3::10"))
    # A destination on that link answers.
    conf(sim, "r1", "ipv6 route 2001:db8:12::2/128 gi0/1")
    assert ok(show(sim, "r1", "ping 2001:db8:12::2"))


def test_a_static_route_waits_until_its_next_hop_is_reachable():
    sim = lab(r1_routes=("ipv6 route 2001:db8:3::/64 2001:db8:77::2",))
    assert statics(sim, "r1") == []
    assert "    2001:DB8:3::/64 via 2001:DB8:77::2, distance 1" in show(sim, "r1", "show ipv6 static")
    # Recursive through another static route.
    conf(sim, "r1", "ipv6 route 2001:db8:77::/64 2001:db8:12::2")
    assert {str(r.network) for r in statics(sim, "r1")} == {"2001:db8:3::/64", "2001:db8:77::/64"}
    assert ok(pc(sim, "pc1", "ping 2001:db8:3::10")[0])
    assert "*   2001:DB8:3::/64 via 2001:DB8:77::2, distance 1" in show(sim, "r1", "show ipv6 static")


def test_floating_static_takes_over_when_the_primary_path_goes_down():
    sim = lab(r1_routes=("ipv6 route 2001:db8:99::/64 2001:db8:12::2",
                         "ipv6 route 2001:db8:99::/64 2001:db8:21::2 5"),
              r2_routes=("ipv6 route ::/0 2001:db8:21::1",))
    assert [(r.next_hop, r.distance) for r in statics(sim, "r1")] == [
        (IPv6Address("2001:db8:12::2"), 1)]
    static = show(sim, "r1", "show ipv6 static")
    assert "*   2001:DB8:99::/64 via 2001:DB8:12::2, distance 1" in static
    assert "    2001:DB8:99::/64 via 2001:DB8:21::2, distance 5" in static
    conf(sim, "r1", "interface gi0/1", "shutdown")
    assert [(r.next_hop, r.distance) for r in statics(sim, "r1")] == [
        (IPv6Address("2001:db8:21::2"), 5)]
    assert "S   2001:DB8:99::/64 [5/0]" in show(sim, "r1", "show ipv6 route static")
    assert ok(pc(sim, "pc1", "ping 2001:db8:99::1")[0])
    conf(sim, "r1", "interface gi0/1", "no shutdown")
    assert [r.distance for r in statics(sim, "r1")] == [1]


def test_a_connected_network_is_never_overridden_by_a_static_route():
    sim = lab(r1_routes=("ipv6 route 2001:db8:12::/64 2001:db8:21::2",))
    assert statics(sim, "r1") == []
    assert "    2001:DB8:12::/64 via 2001:DB8:21::2, distance 1" in show(sim, "r1", "show ipv6 static")


def test_ipv6_route_errors_as_ios_prints_them():
    sim = lab(r1_routes=())
    s = cli(sim, "r1")
    s.execute("configure terminal")
    assert s.execute("ipv6 route 2001:db8:5::/64 fe80::2") == \
        "% Interface has to be specified for a link-local nexthop"
    assert s.execute("ipv6 route 2001:db8:5::/64 2001:db8:12::1") == \
        "% Invalid next hop address (it's this router)"
    assert s.execute("ipv6 route 2001:db8:5::/64 ff02::1") == "% Invalid next hop address"
    assert s.execute("ipv6 route 2001:db8:5::/64") == "% Incomplete command."
    assert "Invalid input" in s.execute("ipv6 route 2001:db8:5::/64 2001:db8:12::2 255")
    assert "Invalid input" in s.execute("ipv6 route 2001:db8:5::/64 gi0/9")
    assert "Invalid input" in s.execute("ipv6 route 2001:db8:5:: 2001:db8:12::2")
    assert sim._routers["r1"].ipv6.static_routes == []


def test_no_ipv6_route_removes_one_path_or_the_whole_prefix():
    sim = lab(r1_routes=("ipv6 route 2001:db8:99::/64 2001:db8:12::2",
                         "ipv6 route 2001:db8:99::/64 2001:db8:21::2 5",
                         "ipv6 route 2001:db8:3::/64 2001:db8:12::2"))
    conf(sim, "r1", "no ipv6 route 2001:db8:99::/64 2001:db8:12::2")
    assert [str(r.next_hop) for r in sim._routers["r1"].ipv6.static_routes
            if str(r.prefix) == "2001:db8:99::/64"] == ["2001:db8:21::2"]
    conf(sim, "r1", "no ipv6 route 2001:db8:99::/64")
    assert [str(r.prefix) for r in sim._routers["r1"].ipv6.static_routes] == ["2001:db8:3::/64"]
    # The same path again changes its distance, it is not added twice.
    conf(sim, "r1", "ipv6 route 2001:db8:3::/64 2001:db8:12::2 7")
    assert [r.distance for r in sim._routers["r1"].ipv6.static_routes] == [7]


def test_running_config_lines_and_loading_them_back():
    sim = lab(r1_routes=("ipv6 route 2001:db8:3::/64 2001:db8:12::2",
                         "ipv6 route ::/0 gi0/2 2001:db8:21::2 20",
                         "ipv6 route 2001:db8:44::/64 gi0/1"))
    run = show(sim, "r1", "show running-config")
    assert ("ipv6 route 2001:DB8:3::/64 2001:DB8:12::2\n"
            "ipv6 route ::/0 GigabitEthernet0/2 2001:DB8:21::2 20\n"
            "ipv6 route 2001:DB8:44::/64 GigabitEthernet0/1\n") in run
    text = run.split("Current configuration")[1]
    text = text[text.index("\n") + 1:]
    fresh = lab(r1_routes=())
    assert not startup.load_config_text(fresh, "r1", text)
    assert fresh._routers["r1"].ipv6.static_routes == sim._routers["r1"].ipv6.static_routes


def test_static_routes_survive_a_reload():
    sim = lab()
    sim.load_device("r1", sim.capture_device("r1"))
    assert [str(r.prefix) for r in sim._routers["r1"].ipv6.static_routes] == ["2001:db8:3::/64"]
    sim.refresh_interface_states()
    assert statics(sim, "r1") and ok(pc(sim, "pc1", "ping 2001:db8:3::10")[0])


def test_show_ipv6_route_for_an_address_or_a_prefix():
    sim = lab()
    out = show(sim, "r1", "show ipv6 route 2001:db8:3::10")
    assert out == ("Routing entry for 2001:DB8:3::/64\n"
                   '  Known via "static", distance 1, metric 0\n'
                   "  Route count is 1/1, share count 0\n"
                   "  Routing paths:\n"
                   "    2001:DB8:12::2")
    assert "directly connected via GigabitEthernet0/0" in show(sim, "r1", "show ipv6 route 2001:db8:1::/64")
    assert show(sim, "r1", "show ipv6 route 2001:db8:5::/64") == "% Route not found"
    assert "Invalid input" in show(sim, "r1", "show ipv6 route nonsense")


# ── forwarding errors ───────────────────────────────────────────────────────

def test_no_route_answers_destination_unreachable():
    sim = lab()
    out = pc(sim, "pc1", "ping 2001:db8:55::1")[0]
    assert "UUUUU" in out and "2001:DB8:1::1 has no route to 2001:DB8:55::1" in out
    errors = [e for e in sim.trace if type(e).__name__ == "FrameTransmit" and e.device_id == "r1"
              and e.frame.ethertype == EthernetFrame.ETHERTYPE_IPV6
              and e.frame.payload.icmp is not None
              and e.frame.payload.icmp.type == ICMPv6Message.DEST_UNREACHABLE]
    assert errors and errors[0].frame.payload.src == IPv6Address("2001:db8:1::1")
    assert V6.describe(errors[0].frame.payload)[1].startswith(
        "destination unreachable (no route) (about 2001:DB8:55::1)")


def test_a_routing_loop_ends_in_time_exceeded():
    sim = lab(r1_routes=("ipv6 route ::/0 2001:db8:12::2",),
              r2_routes=("ipv6 route ::/0 2001:db8:12::1",))
    out = pc(sim, "pc1", "ping 2001:db8:77::1")[0]
    assert "....." in out and "the hop limit ran out at" in out


def test_errors_are_never_sent_about_errors():
    sim = lab()
    stack = sim._routers["r1"].ipv6
    before = len(sim.trace)
    error = ICMPv6Message(type=ICMPv6Message.DEST_UNREACHABLE, code=0)
    pkt = stack._icmp(IPv6Address("2001:db8:1::50"), IPv6Address("2001:db8:55::1"), error)
    stack._send_error(pkt, ICMPv6Message.DEST_UNREACHABLE, 0, "Gi0/0")
    sim.run()
    assert len(sim.trace) == before


# ── traceroute ──────────────────────────────────────────────────────────────

def test_ios_traceroute_over_ipv6():
    sim = lab()
    out = show(sim, "r1", "traceroute 2001:db8:3::10")
    assert out.split("\n")[:3] == ["Type escape sequence to abort.",
                                   "Tracing the route to 2001:DB8:3::10", ""]
    hops = out.split("\n")[3:]
    assert hops[0].startswith("  1 2001:DB8:12::2 ") and hops[0].count("msec") == 3
    assert hops[1].startswith("  2 2001:DB8:3::10 ") and len(hops) == 2
    # "traceroute ipv6" and the probe option.
    out = show(sim, "r2", f"traceroute ipv6 {pc1_address(sim)} probe 1")
    assert out.split("\n")[3].startswith("  1 2001:DB8:12::1 ") and out.count("msec") == 2
    assert show(sim, "r1", "traceroute ipv6 nonsense") == \
        "% Unrecognized host or address, or protocol not running."


def test_traceroute_marks_an_unreachable_answer():
    sim = lab()
    out = show(sim, "r2", "traceroute 2001:db8:55::1 ttl 1 3")
    # R2's default route sends it to R1: hop 1 is R1, which then has no
    # route for hop 2 (!N), and the trace stops there.
    lines = out.split("\n")
    assert lines[3].startswith("  1 2001:DB8:12::1 ") and lines[3].count("msec") == 3
    assert lines[4] == "  2 2001:DB8:12::1 !N  !N  !N" and len(lines) == 5


def test_windows_tracert_over_ipv6():
    sim = lab()
    out = pc(sim, "pc1", "tracert 2001:db8:3::10")[0]
    lines = out.split("\n")
    assert lines[1:4] == ["Tracing route to 2001:DB8:3::10", "over a maximum of 30 hops:", ""]
    assert lines[4].endswith("  2001:DB8:1::1") and lines[5].endswith("  2001:DB8:12::2")
    assert lines[6].endswith("  2001:DB8:3::10") and out.endswith("Trace complete.")
    out = pc(sim, "pc1", "tracert 2001:db8:55::1")[0]
    assert "2  2001:DB8:1::1  reports: Destination net unreachable." in out


# ── multilayer switch, router-on-a-stick ───────────────────────────────────

def ml_lab():
    sim = build(["r1"], [("pc1:eth0", "ml:Te1/0/1"), ("pc2:eth0", "ml:Te1/0/2"),
                         ("ml:Te1/0/8", "r1:Gi0/0"), ("r1:Gi0/1", "pc3:eth0")],
                l3_switches=["ml"],
                hosts=[("pc1", "192.168.1.10/24", "192.168.1.1"),
                       ("pc2", "192.168.2.10/24", "192.168.2.1"),
                       ("pc3", "192.168.3.10/24", "192.168.3.1")])
    conf(sim, "ml", "ipv6 unicast-routing", "vlan 10", "vlan 20",
         "interface te1/0/1", "switchport mode access", "switchport access vlan 10",
         "interface te1/0/2", "switchport mode access", "switchport access vlan 20",
         "interface vlan 10", "ipv6 address 2001:db8:10::1/64", "no shutdown",
         "interface vlan 20", "ipv6 address 2001:db8:20::1/64", "no shutdown",
         "interface te1/0/8", "no switchport", "ipv6 address 2001:db8:12::1/64", "no shutdown",
         "ipv6 route 2001:db8:3::/64 2001:db8:12::2")
    conf(sim, "r1", "ipv6 unicast-routing",
         "interface gi0/0", "ipv6 address 2001:db8:12::2/64", "no shutdown",
         "interface gi0/1", "ipv6 address 2001:db8:3::1/64", "no shutdown",
         "ipv6 route ::/0 2001:db8:12::1")
    sim.advance_time(60)
    for host in ("pc1", "pc2", "pc3"):
        pc(sim, host, "ipv6config autoconfig")
    sim.advance_time(40)
    return sim


def slaac(sim, dev) -> str:
    return sim.topology.devices[dev].interfaces["eth0"].ipv6_slaac[0][0]


def test_multilayer_switch_routes_ipv6_between_svis_and_a_routed_port():
    sim = ml_lab()
    assert slaac(sim, "pc1").startswith("2001:db8:10:") and slaac(sim, "pc2").startswith("2001:db8:20:")
    assert ok(pc(sim, "pc1", f"ping {slaac(sim, 'pc2')}")[0])
    out = pc(sim, "pc1", f"tracert {slaac(sim, 'pc3')}")[0]
    assert "2001:DB8:10::1" in out and "2001:DB8:12::2" in out and out.endswith("Trace complete.")
    route = show(sim, "ml", "show ipv6 route")
    assert "C   2001:DB8:10::/64 [0/0]\n     via Vlan10, directly connected" in route
    assert "S   2001:DB8:3::/64 [1/0]\n     via 2001:DB8:12::2" in route
    brief = show(sim, "ml", "show ipv6 interface brief")
    assert "TenGigabitEthernet1/0/8 [up/up]\n" in brief and "Vlan20                 [up/up]" in brief
    assert ok(show(sim, "ml", f"ping {slaac(sim, 'pc3')}"))


def test_multilayer_switch_running_config_and_l2_ports():
    sim = ml_lab()
    run = show(sim, "ml", "show running-config")
    assert "ipv6 unicast-routing\n" in run
    assert "interface Vlan10\n" in run and " ipv6 address 2001:DB8:10::1/64\n" in run
    assert "ipv6 route 2001:DB8:3::/64 2001:DB8:12::2\n" in run
    s = cli(sim, "ml")
    s.execute("configure terminal")
    s.execute("interface te1/0/3")
    assert s.execute("ipv6 address 2001:db8:9::1/64") == \
        "% IPv6 addresses may not be configured on L2 links."


def test_a_2960_has_no_ipv6_routing():
    sim = lab()
    assert "ipv6" not in sim._switches["sw1"].__dict__
    s = cli(sim, "sw1")
    s.execute("configure terminal")
    assert "Invalid input" in s.execute("ipv6 unicast-routing")


def test_router_on_a_stick_routes_ipv6_between_vlans():
    sim = build(["r1"], [("pc1:eth0", "sw1:Fa0/1"), ("pc2:eth0", "sw1:Fa0/2"),
                         ("sw1:Fa0/8", "r1:Gi0/0")], switches=["sw1"],
                hosts=[("pc1", "192.168.1.10/24", "192.168.1.1"),
                       ("pc2", "192.168.2.10/24", "192.168.2.1")])
    conf(sim, "sw1", "vlan 10", "vlan 20",
         "interface fa0/1", "switchport mode access", "switchport access vlan 10",
         "interface fa0/2", "switchport mode access", "switchport access vlan 20",
         "interface fa0/8", "switchport mode trunk")
    conf(sim, "r1", "ipv6 unicast-routing", "interface gi0/0", "no shutdown",
         "interface gi0/0.10", "encapsulation dot1q 10", "ipv6 address 2001:db8:10::1/64",
         "interface gi0/0.20", "encapsulation dot1q 20", "ipv6 address 2001:db8:20::1/64")
    sim.advance_time(60)
    for host in ("pc1", "pc2"):
        pc(sim, host, "ipv6config autoconfig")
    sim.advance_time(40)
    assert slaac(sim, "pc1").startswith("2001:db8:10:") and slaac(sim, "pc2").startswith("2001:db8:20:")
    assert ok(pc(sim, "pc1", f"ping {slaac(sim, 'pc2')}")[0])
    tagged = [e for e in sim.trace if type(e).__name__ == "FrameTransmit" and e.device_id == "r1"
              and e.frame.ethertype == EthernetFrame.ETHERTYPE_IPV6]
    assert {e.frame.vlan_tag for e in tagged} >= {10, 20}
    assert "interface GigabitEthernet0/0.10\n encapsulation dot1Q 10\n no ip address\n" \
           " ipv6 address 2001:DB8:10::1/64" in show(sim, "r1", "show running-config")


# ── trace ───────────────────────────────────────────────────────────────────

def test_probes_and_errors_round_trip_through_the_trace():
    sim = lab()
    show(sim, "r1", "traceroute 2001:db8:3::10")
    pc(sim, "pc1", "ping 2001:db8:55::1")
    v6 = lambda events: [e.frame.payload for e in events if getattr(e, "frame", None) is not None
                         and e.frame.ethertype == EthernetFrame.ETHERTYPE_IPV6]
    back = v6(trace_from_json(trace_to_json(sim.trace)))
    assert back == v6(sim.trace)
    kinds = {V6.describe(p)[0] for p in back}
    assert "UDP" in kinds
    texts = [V6.describe(p)[1] for p in back]
    assert any(t.startswith("traceroute probe ") and "port 33434" in t for t in texts)
    assert any(t.startswith("time exceeded (hop limit)") for t in texts)
    assert any(t.startswith("destination unreachable (port)") for t in texts)
    assert IPv6Network("2001:db8:3::/64") in {r.network for r in statics(sim, "r1")}


def test_show_ip_route_prints_the_whole_codes_legend_without_ospf():
    from tests.test_ospf import build, conf as conf4
    sim = build(["r1"], [], l3_switches=["ml"])
    conf4(sim, "r1", "interface gi0/0", "ip address 10.0.12.1 255.255.255.0", "no shutdown", ok=False)
    conf4(sim, "ml", "ip routing", ok=False)
    for dev in ("r1", "ml"):
        out = show(sim, dev, "show ip route")
        assert out.startswith("Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP\n"
                              "       D - EIGRP, EX - EIGRP external, O - OSPF, IA - OSPF inter area \n"), dev
        assert "       + - replicated route, % - next hop override\n\nGateway of last resort is not set" in out, dev

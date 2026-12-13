"""
OSPFv3 for IPv6 (l3/ospfv3.py, cli/ospfv3.py): adjacencies from real
hellos, DR / BDR, intra- and inter-area routes, stub and totally stubby
areas, the default route, mismatches, IOS errors and show output, the
running-config, reloads, multilayer switches and the packet trace.
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv6Address

from simulator_core import startup
from simulator_core.frames import EthernetFrame
from simulator_core.l3 import ipv6 as V6
from simulator_core.serialisation import trace_from_json, trace_to_json

from tests.test_ipv6_routing import ok, pc
from tests.test_ospf import build, cli, conf, show


# ---------------------------------------------------------------------------
# PC1 - SW1 - R1 Gi0/0 (2001:DB8:1::/64)                       area 0
#             R1 Gi0/1 - R2 Gi0/1 (2001:DB8:12::/64)            area 0
#                        R2 Gi0/2 - R3 Gi0/2 (2001:DB8:23::/64) area 1, point-to-point
#                                   R3 Gi0/0 - PC3 (2001:DB8:3::/64), R3 Lo0 2001:DB8:33::1/64
# (double: a second R1 Gi0/2 - R2 Gi0/3 link, 2001:DB8:121::/64, area 0)
# ---------------------------------------------------------------------------

def conf6(sim, dev, *lines):
    """conf(), allowing NORTRID: a router without IPv4 asks for a router ID until it gets one."""
    outs = conf(sim, dev, *lines, ok=False)
    for line, out in zip(("configure terminal", *lines), outs):
        assert "%" not in out or "NORTRID" in out or "Reference bandwidth" in out, f"{dev}: {line}: {out}"
    return outs


def r1_lines(*router):
    return ("ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 1.1.1.1", *router,
            "interface gi0/0", "ipv6 address 2001:db8:1::1/64", "ipv6 ospf 1 area 0", "no shutdown",
            "interface gi0/1", "ipv6 address 2001:db8:12::1/64", "ipv6 ospf 1 area 0", "no shutdown")


def r2_lines(*router, area1=()):
    return ("ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 2.2.2.2", *router,
            "interface gi0/1", "ipv6 address 2001:db8:12::2/64", "ipv6 ospf 1 area 0", "no shutdown",
            "interface gi0/2", "ipv6 address 2001:db8:23::2/64", "ipv6 ospf 1 area 1",
            "ipv6 ospf network point-to-point", *area1, "no shutdown")


def r3_lines(*router, area1=()):
    return ("ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 3.3.3.3", *router,
            "interface gi0/2", "ipv6 address 2001:db8:23::3/64", "ipv6 ospf 1 area 1",
            "ipv6 ospf network point-to-point", *area1, "no shutdown",
            "interface gi0/0", "ipv6 address 2001:db8:3::1/64", "ipv6 ospf 1 area 1", "no shutdown",
            "interface loopback0", "ipv6 address 2001:db8:33::1/64", "ipv6 ospf 1 area 1")


def lab(r1=r1_lines(), r2=r2_lines(), r3=r3_lines(), double=False, settle=60):
    links = [("pc1:eth0", "sw1:Fa0/1"), ("sw1:Fa0/8", "r1:Gi0/0"), ("r1:Gi0/1", "r2:Gi0/1"),
             ("r2:Gi0/2", "r3:Gi0/2"), ("r3:Gi0/0", "pc3:eth0")]
    if double:
        links.append(("r1:Gi0/2", "r2:Gi0/3"))
    sim = build(["r1", "r2", "r3"], links, switches=["sw1"],
                hosts=[("pc1", "192.168.1.10/24", "192.168.1.1"),
                       ("pc3", "192.168.3.10/24", "192.168.3.1")])
    for dev, lines in (("r1", r1), ("r2", r2), ("r3", r3)):
        if lines:
            conf6(sim, dev, *lines)
    if double:
        conf6(sim, "r1", "interface gi0/2", "ipv6 address 2001:db8:121::1/64", "ipv6 ospf 1 area 0",
             "no shutdown")
        conf6(sim, "r2", "interface gi0/3", "ipv6 address 2001:db8:121::2/64", "ipv6 ospf 1 area 0",
             "no shutdown")
    sim.advance_time(settle)
    return sim


def routes(sim, dev, codes=("O", "OI", "OE1", "OE2")) -> dict:
    """{prefix text: (code, metric, [(next hop, interface)])} of the device's OSPF routes."""
    owner = sim._routers.get(dev) or sim._switches.get(dev)
    out: dict = {}
    for r in owner.ipv6.routes.routes:
        if r.code in codes:
            key = f"{V6.fmt(r.network.network_address)}/{r.network.prefixlen}"
            out.setdefault(key, (r.code, r.metric, []))[2].append((r.next_hop, r.interface))
    return out


def ll(sim, dev, iface) -> IPv6Address:
    return V6.link_local(sim.topology.devices[dev].interfaces[iface])


def nbrs(sim, dev) -> dict:
    owner = sim._routers.get(dev) or sim._switches.get(dev)
    st = owner.__dict__.get("ospfv3")
    return {str(n.rid): n.state for p in st.processes.values() for oi in p.ifaces.values()
            for n in oi.neighbors.values()} if st else {}


def slaac(sim, dev) -> str:
    return sim.topology.devices[dev].interfaces["eth0"].ipv6_slaac[0][0]


# ── adjacencies and routes ──────────────────────────────────────────────────

def test_neighbors_form_and_inter_area_routes_carry_a_ping_end_to_end():
    sim = lab()
    assert nbrs(sim, "r2") == {"1.1.1.1": "FULL", "3.3.3.3": "FULL"}
    r2_ll = ll(sim, "r2", "Gi0/1")
    assert routes(sim, "r1") == {
        "2001:DB8:3::/64": ("OI", 3, [(r2_ll, "Gi0/1")]),
        "2001:DB8:23::/64": ("OI", 2, [(r2_ll, "Gi0/1")]),
        "2001:DB8:33::1/128": ("OI", 3, [(r2_ll, "Gi0/1")]),
    }
    assert routes(sim, "r2")["2001:DB8:3::/64"] == ("O", 2, [(ll(sim, "r3", "Gi0/2"), "Gi0/2")])
    assert routes(sim, "r3")["2001:DB8:1::/64"][:2] == ("OI", 3)
    out = show(sim, "r1", "show ipv6 route ospf")
    assert (f"OI  2001:DB8:3::/64 [110/3]\n     via {V6.fmt(r2_ll)}, GigabitEthernet0/1\n") in out
    pc(sim, "pc1", "ipv6config autoconfig")
    pc(sim, "pc3", "ipv6config autoconfig")
    sim.advance_time(5)
    assert ok(pc(sim, "pc1", f"ping {slaac(sim, 'pc3')}")[0])
    trace = pc(sim, "pc1", f"tracert {slaac(sim, 'pc3')}")[0]
    assert "  2 " in trace and "2001:DB8:12::2" in trace and "2001:DB8:23::3" in trace


def test_adjacency_changes_are_logged_as_ospfv3():
    sim = lab()
    log = show(sim, "r2", "show logging")
    assert "%OSPFv3-5-ADJCHG: Process 1, Nbr 1.1.1.1 on GigabitEthernet0/1 from LOADING to FULL, Loading Done" in log
    assert "%OSPFv3-5-ADJCHG: Process 1, Nbr 3.3.3.3 on GigabitEthernet0/2 from LOADING to FULL, Loading Done" in log
    conf6(sim, "r3", "interface gi0/2", "shutdown")
    log = show(sim, "r2", "show logging")
    assert ("%OSPFv3-5-ADJCHG: Process 1, Nbr 3.3.3.3 on GigabitEthernet0/2 from FULL to DOWN, "
            "Neighbor Down: Interface down or detached") in log
    assert "2001:DB8:3::/64" not in routes(sim, "r1")


def test_equal_cost_paths_share_one_entry():
    sim = lab(double=True)
    paths = routes(sim, "r1")["2001:DB8:3::/64"][2]
    assert sorted(i for _, i in paths) == ["Gi0/1", "Gi0/2"]
    out = show(sim, "r1", "show ipv6 route ospf")
    assert out.count("OI  2001:DB8:3::/64 [110/3]") == 1
    conf6(sim, "r1", "ipv6 router ospf 1", "maximum-paths 1")
    assert len(routes(sim, "r1")["2001:DB8:3::/64"][2]) == 1


def test_a_static_route_wins_and_a_floating_one_waits_behind_ospf():
    sim = lab()
    conf6(sim, "r1", "ipv6 route 2001:db8:3::/64 2001:db8:12::2")
    assert "2001:DB8:3::/64" not in routes(sim, "r1")
    assert any(r.code == "S" for r in sim._routers["r1"].ipv6.routes.routes)
    conf6(sim, "r1", "no ipv6 route 2001:db8:3::/64 2001:db8:12::2",
         "ipv6 route 2001:db8:3::/64 2001:db8:12::2 200")
    assert routes(sim, "r1")["2001:DB8:3::/64"][0] == "OI"
    static = show(sim, "r1", "show ipv6 static")
    assert "    2001:DB8:3::/64 via 2001:DB8:12::2, distance 200" in static


# ── areas and the default route ─────────────────────────────────────────────

def test_default_information_originate_gives_an_external_default():
    sim = lab(r1=r1_lines("default-information originate always"))
    assert routes(sim, "r3")["::/0"] == ("OE2", 1, [(ll(sim, "r2", "Gi0/2"), "Gi0/2")])
    db = show(sim, "r3", "show ipv6 ospf database")
    assert "Type-5 AS External Link States" in db and db.rstrip().endswith("::/0")
    assert "Autonomous system boundary router" in show(sim, "r1", "show ipv6 protocols")


def test_without_always_the_default_needs_a_default_route():
    sim = lab(r1=r1_lines("default-information originate"))
    assert "::/0" not in routes(sim, "r3")
    conf6(sim, "r1", "ipv6 route ::/0 2001:db8:1::99")
    sim.advance_time(1)
    assert routes(sim, "r3")["::/0"][0] == "OE2"


def test_stub_area_gets_a_default_instead_of_externals():
    sim = lab(r1=r1_lines("default-information originate always"),
              r2=r2_lines("area 1 stub"), r3=r3_lines("area 1 stub"))
    r3 = routes(sim, "r3")
    assert r3["::/0"] == ("OI", 2, [(ll(sim, "r2", "Gi0/2"), "Gi0/2")])
    assert r3["2001:DB8:1::/64"][0] == "OI"
    assert "It is a stub area" in show(sim, "r3", "show ipv6 ospf")


def test_totally_stubby_area_only_gets_the_default():
    sim = lab(r2=r2_lines("area 1 stub no-summary"), r3=r3_lines("area 1 stub"))
    assert list(routes(sim, "r3")) == ["::/0"]
    assert ok(show(sim, "r3", "ping 2001:db8:1::1"))


def test_a_stub_flag_mismatch_keeps_neighbors_down():
    sim = lab(r3=r3_lines("area 1 stub"))
    assert "3.3.3.3" not in nbrs(sim, "r2")


# ── mismatches ──────────────────────────────────────────────────────────────

def test_area_mismatch_is_logged_and_no_adjacency_forms():
    r3 = tuple(l.replace("ipv6 ospf 1 area 1", "ipv6 ospf 1 area 2") if i < 9 else l
               for i, l in enumerate(r3_lines()))
    sim = lab(r3=r3)
    assert "3.3.3.3" not in nbrs(sim, "r2")
    log = show(sim, "r2", "show logging")
    assert (f"%OSPFv3-4-ERRRCV: Received invalid packet: mismatched area ID from "
            f"{V6.fmt(ll(sim, 'r3', 'Gi0/2'))}, GigabitEthernet0/2") in log


def test_hello_timer_mismatch_keeps_neighbors_down():
    sim = lab(r3=r3_lines(area1=("ipv6 ospf hello-interval 5",)))
    assert "3.3.3.3" not in nbrs(sim, "r2")
    conf6(sim, "r2", "interface gi0/2", "ipv6 ospf hello-interval 5")
    sim.advance_time(30)
    assert nbrs(sim, "r2")["3.3.3.3"] == "FULL"


def test_duplicate_router_id_is_logged():
    r3 = tuple("router-id 2.2.2.2" if l == "router-id 3.3.3.3" else l for l in r3_lines())
    sim = lab(r3=r3)
    assert "%OSPFv3-4-DUP_RTRID_NBR: OSPFv3 detected duplicate router-id 2.2.2.2 from" in show(
        sim, "r2", "show logging")


# ── DR / BDR ────────────────────────────────────────────────────────────────

def lan():
    """R1, R2 and R3 on one switch (2001:DB8:100::/64); R3 has priority 0."""
    sim = build(["r1", "r2", "r3"], [("r1:Gi0/0", "sw1:Fa0/1"), ("r2:Gi0/0", "sw1:Fa0/2"),
                                     ("r3:Gi0/0", "sw1:Fa0/3")], switches=["sw1"])
    for n in (1, 2, 3):
        conf6(sim, f"r{n}", "ipv6 unicast-routing", "ipv6 router ospf 1", f"router-id {n}.{n}.{n}.{n}",
             "interface gi0/0", f"ipv6 address 2001:db8:100::{n}/64", "ipv6 ospf 1 area 0",
             *(("ipv6 ospf priority 0",) if n == 3 else ()), "no shutdown")
    sim.advance_time(90)
    return sim


def test_dr_and_bdr_are_elected_by_router_id_and_priority_zero_never_wins():
    sim = lan()
    out = show(sim, "r3", "show ipv6 ospf neighbor")
    assert out.startswith("\n            OSPFv3 Router with ID (3.3.3.3) (Process ID 1)\n\n"
                          "Neighbor ID     Pri   State           Dead Time   Interface ID    Interface\n")
    assert "2.2.2.2           1   FULL/DR         00:00:" in out
    assert "1.1.1.1           1   FULL/BDR        00:00:" in out
    assert out.rstrip().endswith("1               GigabitEthernet0/0")
    assert "3.3.3.3           0   FULL/DROTHER" in show(sim, "r1", "show ipv6 ospf neighbor")
    brief = show(sim, "r3", "show ipv6 ospf interface brief")
    assert brief == ("Interface    PID   Area            Intf ID    Cost  State Nbrs F/C\n"
                     "Gi0/0        1     0               1          1     DROTH 2/2")
    iface = show(sim, "r1", "show ipv6 ospf interface gi0/0")
    assert f"  Link Local Address {V6.fmt(ll(sim, 'r1', 'Gi0/0'))}, Interface ID 1" in iface
    assert f"  Designated Router (ID) 2.2.2.2, local address {V6.fmt(ll(sim, 'r2', 'Gi0/0'))}" in iface
    assert "  Area 0, Process ID 1, Instance ID 0, Router ID 1.1.1.1" in iface
    db = show(sim, "r1", "show ipv6 ospf database")
    assert "                Net Link States (Area 0)" in db
    assert db.split("Net Link States")[1].split("\n")[3].startswith("2.2.2.2         ")


# ── configuration, errors and show output ───────────────────────────────────

def test_ios_errors_and_messages():
    sim = build(["r1"], [])
    s = cli(sim, "r1")
    s.execute("configure terminal")
    assert s.execute("ipv6 router ospf 1") == "% IPv6 routing not enabled"
    s.execute("interface gi0/0")
    assert s.execute("ipv6 ospf 1 area 0") == "% IPv6 routing not enabled"
    s.execute("exit")
    s.execute("ipv6 unicast-routing")
    assert s.execute("ipv6 router ospf 1") == (
        "%OSPFv3-4-NORTRID: Process OSPFv3-1-IPv6 could not pick a router-id,\nplease configure manually")
    assert s.prompt().endswith("(config-rtr)#")
    assert s.execute("area 0 stub") == "% OSPFv3: Backbone can not be configured as stub area"
    assert "% Invalid input" in s.execute("area 1 authentication")
    assert "% Invalid input" in s.execute("network 10.0.0.0 0.0.0.255 area 0")
    assert s.execute("router-id 1.1.1.1") == ""
    s.execute("interface gi0/0")
    assert "% Invalid input" in s.execute("ipv6 ospf priority 300")
    assert "% Invalid input" in s.execute("ipv6 ospf network nbma")
    assert s.execute("ipv6 ospf 1 area 0") == ""
    s.execute("end")
    assert " Routing Process" not in show(sim, "r1", "show ipv6 ospf")


def test_changing_the_router_id_with_neighbors_needs_a_clear():
    sim = lab()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    s.execute("ipv6 router ospf 1")
    assert s.execute("router-id 9.9.9.9") == (
        '% OSPFv3: Reload or use "clear ipv6 ospf process" command, for this to take effect')
    s.execute("end")
    s.execute("clear ipv6 ospf process")
    assert s.prompt() == "Reset ALL OSPF processes? [no]: "
    s.execute("yes")
    sim.advance_time(60)
    assert "9.9.9.9" in nbrs(sim, "r2")


def test_passive_interface_sends_no_hellos_but_its_prefix_is_advertised():
    sim = lab(r1=r1_lines("passive-interface GigabitEthernet0/0"))
    r1_mac = sim.topology.devices["r1"].interfaces["Gi0/0"].mac
    hellos = [e for e in sim.trace if getattr(e, "frame", None) is not None
              and e.frame.src_mac == r1_mac and e.frame.ethertype == EthernetFrame.ETHERTYPE_IPV6
              and e.frame.payload.ospfv3 is not None]
    assert hellos == []
    assert routes(sim, "r3")["2001:DB8:1::/64"][0] == "OI"
    assert "    No Hellos (Passive interface)" in show(sim, "r1", "show ipv6 ospf interface gi0/0")


def test_running_config_lines_and_loading_them_back():
    sim = lab(r1=r1_lines("passive-interface GigabitEthernet0/0", "default-information originate always",
                          "auto-cost reference-bandwidth 1000"),
              r2=r2_lines("area 1 stub", area1=("ipv6 ospf cost 5",)), r3=r3_lines("area 1 stub"))
    run = show(sim, "r2", "show running-config")
    assert (" ipv6 address 2001:DB8:23::2/64\n ipv6 ospf network point-to-point\n"
            " ipv6 ospf cost 5\n ipv6 ospf 1 area 1\n") in run
    assert "ipv6 router ospf 1\n router-id 2.2.2.2\n area 1 stub\n" in run
    r1 = show(sim, "r1", "show running-config")
    assert ("ipv6 router ospf 1\n router-id 1.1.1.1\n auto-cost reference-bandwidth 1000\n"
            " passive-interface GigabitEthernet0/0\n default-information originate always\n") in r1
    before = routes(sim, "r3")
    text = run.split("Current configuration")[1]
    text = text[text.index("\n") + 1:]
    fresh = lab(r1=r1_lines("passive-interface GigabitEthernet0/0", "default-information originate always",
                            "auto-cost reference-bandwidth 1000"),
                r2=(), r3=r3_lines("area 1 stub"), settle=1)
    assert not startup.load_config_text(fresh, "r2", text)
    fresh.advance_time(60)
    assert {k: v[:2] for k, v in routes(fresh, "r3").items()} == {k: v[:2] for k, v in before.items()}


def test_ospfv3_settings_survive_a_reload_and_neighbors_come_back():
    sim = lab()
    sim.load_device("r2", sim.capture_device("r2"))
    st = sim._routers["r2"].__dict__["ospfv3"]
    assert st.processes[1].router_id_cfg == IPv4Address("2.2.2.2")
    assert st.iface_cfg["Gi0/2"].area == 1
    sim.refresh_interface_states()
    sim.advance_time(60)
    assert nbrs(sim, "r2") == {"1.1.1.1": "FULL", "3.3.3.3": "FULL"}
    assert routes(sim, "r1")["2001:DB8:3::/64"][0] == "OI"


def test_no_ipv6_router_ospf_removes_the_process_and_its_routes():
    sim = lab()
    conf6(sim, "r3", "no ipv6 router ospf 1")
    assert "ipv6 ospf 1 area 1" not in show(sim, "r3", "show running-config")
    assert routes(sim, "r3") == {}
    sim.advance_time(45)                    # R2's dead timer
    assert "2001:DB8:3::/64" not in routes(sim, "r1")


def test_ospfv2_and_ospfv3_run_side_by_side_and_v3_takes_the_ipv4_router_id():
    sim = lab(r1=tuple(l for l in r1_lines() if l != "router-id 1.1.1.1"),
              r2=tuple(l for l in r2_lines() if l != "router-id 2.2.2.2"), settle=1)
    conf6(sim, "r1", "interface loopback1", "ip address 10.1.1.1 255.255.255.255",
         "interface gi0/1", "ip address 10.0.12.1 255.255.255.0",
         "router ospf 1", "network 10.0.0.0 0.255.255.255 area 0")
    conf6(sim, "r2", "interface loopback1", "ip address 10.2.2.2 255.255.255.255",
         "interface gi0/1", "ip address 10.0.12.2 255.255.255.0",
         "router ospf 1", "network 10.0.0.0 0.255.255.255 area 0")
    for dev in ("r1", "r2"):
        s = cli(sim, dev)
        s.execute("clear ipv6 ospf process")
        s.execute("yes")
    sim.advance_time(60)
    assert nbrs(sim, "r1") == {"10.2.2.2": "FULL"}
    assert "10.2.2.2" in show(sim, "r1", "show ip ospf neighbor")
    assert "OSPFv3 Router with ID (10.1.1.1)" in show(sim, "r1", "show ipv6 ospf neighbor")


# ── multilayer switches and the trace ───────────────────────────────────────

def test_a_multilayer_switch_runs_ospfv3_on_svis_and_routed_ports():
    sim = build(["r1"], [("pc1:eth0", "ml:Te1/0/1"), ("ml:Te1/0/8", "r1:Gi0/0"), ("r1:Gi0/1", "pc3:eth0")],
                l3_switches=["ml"],
                hosts=[("pc1", "192.168.1.10/24", "192.168.1.1"), ("pc3", "192.168.3.10/24", "192.168.3.1")])
    conf6(sim, "ml", "ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 9.9.9.9", "vlan 10",
         "interface te1/0/1", "switchport mode access", "switchport access vlan 10",
         "interface vlan 10", "ipv6 address 2001:db8:10::1/64", "ipv6 ospf 1 area 0", "no shutdown",
         "interface te1/0/8", "no switchport", "ipv6 address 2001:db8:12::1/64", "ipv6 ospf 1 area 0",
         "no shutdown")
    conf6(sim, "r1", "ipv6 unicast-routing", "ipv6 router ospf 1", "router-id 1.1.1.1",
         "interface gi0/0", "ipv6 address 2001:db8:12::2/64", "ipv6 ospf 1 area 0", "no shutdown",
         "interface gi0/1", "ipv6 address 2001:db8:3::1/64", "ipv6 ospf 1 area 0", "no shutdown")
    sim.advance_time(60)
    pc(sim, "pc1", "ipv6config autoconfig")
    pc(sim, "pc3", "ipv6config autoconfig")
    sim.advance_time(10)
    assert routes(sim, "r1")["2001:DB8:10::/64"] == ("O", 2, [(ll(sim, "ml", "Te1/0/8"), "Gi0/0")])
    assert routes(sim, "ml")["2001:DB8:3::/64"][0] == "O"
    assert ok(pc(sim, "pc1", f"ping {slaac(sim, 'pc3')}")[0])
    assert " ipv6 ospf 1 area 0" in show(sim, "ml", "show running-config interface vlan 10")


def test_hellos_are_link_local_multicasts_and_round_trip_through_the_trace():
    sim = lab()
    v6 = lambda events: [e.frame.payload for e in events if getattr(e, "frame", None) is not None
                         and e.frame.ethertype == EthernetFrame.ETHERTYPE_IPV6]
    hellos = [p for p in v6(sim.trace) if p.ospfv3 is not None]
    assert hellos
    assert all(p.dst == IPv6Address("FF02::5") and V6.is_link_local(p.src) and p.hop_limit == 1
               and p.next_header == 89 for p in hellos)
    kind, text = V6.describe(hellos[-1])
    assert kind == "OSPFv3" and text.startswith("Hello from ")
    assert v6(trace_from_json(trace_to_json(sim.trace))) == v6(sim.trace)

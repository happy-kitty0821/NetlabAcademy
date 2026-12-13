"""
IPv6 addressing, neighbour discovery, router advertisements, SLAAC and
ping (l3/ipv6.py, cli/ipv6.py) on routers and PCs.
"""

from __future__ import annotations

from ipaddress import IPv6Address, IPv6Network

from simulator_core import startup
from simulator_core.addresses import MACAddress
from simulator_core.frames import EthernetFrame, ICMPv6Message
from simulator_core.l3 import ipv6 as V6
from simulator_core.serialisation import trace_from_json, trace_to_json

from tests.test_ospf import build, cli, conf, logs, show


# ---------------------------------------------------------------------------
# Topology: PC1, PC3 - SW1 - R1 Gi0/0 (2001:DB8:1::/64)
#           R1 Gi0/1 - R2 Gi0/1 (2001:DB8:12::/64)
#           R1 Gi0/2 - PC2      (2001:DB8:2::/64)
# ---------------------------------------------------------------------------

def lab(*r1_extra, routing=True):
    sim = build(["r1", "r2"],
                [("pc1:eth0", "sw1:Fa0/1"), ("pc3:eth0", "sw1:Fa0/2"), ("sw1:Fa0/8", "r1:Gi0/0"),
                 ("r1:Gi0/1", "r2:Gi0/1"), ("r1:Gi0/2", "pc2:eth0")],
                switches=["sw1"],
                hosts=[("pc1", "192.168.1.10/24", "192.168.1.1"),
                       ("pc2", "192.168.2.10/24", "192.168.2.1"),
                       ("pc3", "192.168.1.11/24", "192.168.1.1")])
    conf(sim, "r1", *(["ipv6 unicast-routing"] if routing else []),
         "interface gi0/0", "ipv6 address 2001:db8:1::1/64", "no shutdown",
         "interface gi0/1", "ipv6 address 2001:db8:12::1/64", "no shutdown",
         "interface gi0/2", "ipv6 address 2001:db8:2::1/64", "no shutdown", *r1_extra)
    conf(sim, "r2", "interface gi0/1", "ipv6 address 2001:db8:12::2/64", "no shutdown")
    return sim


def pc(sim, dev, *lines) -> list[str]:
    s = cli(sim, dev)
    return [s.execute(l) for l in lines]


def ok(out: str) -> bool:
    return "Success rate is 100 percent" in out


def iface(sim, dev, name):
    return sim.topology.devices[dev].interfaces[name]


def ra_frames(sim, sender="r1") -> list:
    return [e for e in sim.trace if type(e).__name__ == "FrameTransmit" and e.device_id == sender
            and e.frame.ethertype == EthernetFrame.ETHERTYPE_IPV6
            and e.frame.payload.icmp.type == ICMPv6Message.ROUTER_ADVERTISEMENT]


# ── addresses ───────────────────────────────────────────────────────────────

def test_modified_eui64_flips_the_universal_local_bit():
    mac = MACAddress("00:1a:2b:3c:4d:5e")
    assert V6.eui64_address(IPv6Network("2001:db8:1::/64"), mac) == \
        IPv6Address("2001:db8:1:0:21a:2bff:fe3c:4d5e")
    assert V6.solicited_node(IPv6Address("2001:db8::1:2:3")) == IPv6Address("ff02::1:ff02:3")
    assert V6.multicast_mac(IPv6Address("ff02::1:ff02:3")).value == "33:33:ff:02:00:03"


def test_a_global_address_brings_an_eui64_link_local():
    sim = lab()
    gi0 = iface(sim, "r1", "Gi0/0")
    ll = V6.link_local(gi0)
    assert ll == IPv6Address(int(IPv6Address("fe80::")) | V6.eui64_id(gi0.mac))
    out = show(sim, "r1", "show ipv6 interface brief")
    assert "GigabitEthernet0/0     [up/up]" in out
    assert V6.fmt(ll) in out and "2001:DB8:1::1" in out
    assert "GigabitEthernet0/3     [down/down]\n    unassigned" in out
    conf(sim, "r1", "interface gi0/3", "shutdown")
    assert "GigabitEthernet0/3     [administratively down/down]\n    unassigned" in \
        show(sim, "r1", "show ipv6 interface brief")


def test_manual_link_local_eui64_and_ipv6_enable():
    sim = lab("interface gi0/3", "ipv6 address fe80::1 link-local", "ipv6 address 2001:db8:3::/64 eui-64",
              "no shutdown")
    gi3 = iface(sim, "r1", "Gi0/3")
    out = show(sim, "r1", "show ipv6 interface gi0/3")
    assert "link-local address is FE80::1" in out
    eui = V6.fmt(V6.eui64_address(IPv6Network("2001:db8:3::/64"), gi3.mac))
    assert f"{eui}, subnet is 2001:DB8:3::/64 [EUI]" in out
    conf(sim, "r2", "interface gi0/2", "ipv6 enable")
    out = show(sim, "r2", "show ipv6 interface gi0/2")
    assert "IPv6 is enabled" in out and "No global unicast address is configured" in out


def test_bad_addresses_are_refused():
    sim = lab()
    s = cli(sim, "r1")
    for line in ("configure terminal", "interface gi0/3"):
        s.execute(line)
    assert "%" in s.execute("ipv6 address 2001:db8::1")
    assert "%" in s.execute("ipv6 address fe80::5/64")
    assert "%" in s.execute("ipv6 address ff02::1/64")
    assert "overlaps" in s.execute("ipv6 address 2001:db8:1::9/64")
    assert "%" in s.execute("ipv6 address 2001:db8:9::/80 eui-64")


def test_running_config_and_reload_from_startup_config():
    sim = lab("interface gi0/0", "ipv6 nd ra suppress", "interface gi0/3",
              "ipv6 address fe80::3 link-local", "ipv6 address 2001:db8:3::/64 eui-64")
    run = show(sim, "r1", "show running-config")
    assert "ipv6 unicast-routing\n" in run
    assert ("interface GigabitEthernet0/0\n no ip address\n ipv6 address 2001:DB8:1::1/64\n"
            " ipv6 nd ra suppress\n") in run
    assert " ipv6 address FE80::3 link-local\n ipv6 address 2001:DB8:3::/64 eui-64\n" in run
    text = run.split("Current configuration")[1]
    text = text[text.index("\n") + 1:]
    fresh = lab(routing=False)
    errors = startup.load_config_text(fresh, "r1", text)
    assert not errors, errors
    assert fresh._routers["r1"].ipv6.unicast_routing
    assert iface(fresh, "r1", "Gi0/0").ipv6_ra_suppress == "ra"
    assert iface(fresh, "r1", "Gi0/3").ipv6_addresses == [("2001:db8:3::", 64, True)]


def test_no_forms_remove_ipv6():
    sim = lab()
    conf(sim, "r1", "interface gi0/2", "no ipv6 address 2001:db8:2::1/64")
    assert iface(sim, "r1", "Gi0/2").ipv6_addresses == []
    assert "2001:DB8:2::/64" not in show(sim, "r1", "show ipv6 route")
    conf(sim, "r1", "interface gi0/0", "no ipv6 address")
    assert V6.link_local(iface(sim, "r1", "Gi0/0")) is None
    conf(sim, "r1", "no ipv6 unicast-routing")
    assert "ipv6 unicast-routing" not in show(sim, "r1", "show running-config")


# ── router advertisements and SLAAC ─────────────────────────────────────────

def test_slaac_builds_an_eui64_address_and_learns_the_gateway():
    sim = lab()
    pc(sim, "pc1", "ipv6config autoconfig")
    eth = iface(sim, "pc1", "eth0")
    want = V6.eui64_address(IPv6Network("2001:db8:1::/64"), eth.mac)
    assert eth.ipv6_slaac == [(str(want), 64)]
    gw = sim._hosts["pc1"].ipv6.gateway(eth)
    assert gw == V6.link_local(iface(sim, "r1", "Gi0/0"))
    out = pc(sim, "pc1", "ipconfig")[0]
    assert f"IPv6 Address....................: {V6.fmt(want)}/64" in out
    assert f"IPv6 Default Gateway............: {V6.fmt(gw)}" in out
    # The IPv4 lines are unchanged.
    assert "IPv4 Address....................: 192.168.1.10" in out


def test_a_router_without_unicast_routing_sends_no_ra():
    sim = lab(routing=False)
    pc(sim, "pc1", "ipv6config autoconfig")
    assert iface(sim, "pc1", "eth0").ipv6_slaac == []
    assert not ra_frames(sim)


def test_ra_suppress_stops_slaac_and_all_stops_answers_too():
    sim = lab("interface gi0/0", "ipv6 nd ra suppress all")
    pc(sim, "pc1", "ipv6config autoconfig")
    assert iface(sim, "pc1", "eth0").ipv6_slaac == []
    sim2 = lab("interface gi0/0", "ipv6 nd ra suppress")
    sim2.advance_time(600)
    pc(sim2, "pc1", "ipv6config autoconfig")       # the RS is still answered
    assert iface(sim2, "pc1", "eth0").ipv6_slaac


def test_three_initial_ras_16_seconds_apart_then_every_200_seconds():
    sim = lab()
    first = len(ra_frames(sim))
    assert first == 3                              # one per IPv6 interface
    for _ in range(2):
        sim.advance_time(15)
        assert len(ra_frames(sim)) == first
        sim.advance_time(1)
        first += 3
        assert len(ra_frames(sim)) == first
    sim.advance_time(199)
    assert len(ra_frames(sim)) == first
    sim.advance_time(1)
    assert len(ra_frames(sim)) == first + 3


def test_slaac_on_a_router_with_address_autoconfig():
    sim = lab()
    conf(sim, "r2", "interface gi0/2", "no shutdown")   # unrelated
    conf(sim, "r2", "interface gi0/1", "no ipv6 address", "ipv6 address autoconfig")
    want = V6.eui64_address(IPv6Network("2001:db8:12::/64"), iface(sim, "r2", "Gi0/1").mac)
    assert f"{V6.fmt(want)}, subnet is 2001:DB8:12::/64 [EUI/CAL/PRE]" in \
        show(sim, "r2", "show ipv6 interface gi0/1")


# ── neighbour discovery and ping ────────────────────────────────────────────

def test_first_ping_is_not_lost_to_neighbour_discovery():
    sim = lab()
    pc(sim, "pc1", "ipv6config autoconfig")
    assert ok(pc(sim, "pc1", "ping 2001:db8:1::1")[0])
    out = show(sim, "r2", "ping 2001:db8:12::1")
    assert "Sending 5, 100-byte ICMP Echos to 2001:DB8:12::1, timeout is 2 seconds:\n!!!!!" in out


def test_pcs_route_through_the_router():
    sim = lab()
    pc(sim, "pc1", "ipv6config autoconfig")
    pc(sim, "pc2", "ipv6config 2001:db8:2::10/64 2001:db8:2::1")
    assert ok(pc(sim, "pc1", "ping 2001:db8:2::10")[0])
    assert ok(pc(sim, "pc2", "ping 2001:db8:12::1")[0])
    # R2 has no route back to the PCs' networks yet (static routes: PR 2).
    assert "no route" in show(sim, "r2", "ping 2001:db8:2::10")


def test_static_pcs_on_one_switch_ping_without_a_router():
    sim = lab(routing=False)
    pc(sim, "pc1", "ipv6config 2001:db8:1::10/64")
    pc(sim, "pc3", "ipv6config 2001:db8:1::11/64")
    assert ok(pc(sim, "pc1", "ping 2001:db8:1::11")[0])
    assert "Success rate is 0 percent" in pc(sim, "pc1", "ping 2001:db8:9::1")[0]


def test_neighbor_cache_states_age_and_clear():
    sim = lab()
    pc(sim, "pc1", "ipv6config 2001:db8:1::10/64 2001:db8:1::1")
    pc(sim, "pc1", "ping 2001:db8:1::1")
    stack = sim._hosts["pc1"].ipv6
    assert stack.neighbors[("eth0", IPv6Address("2001:db8:1::1"))].state == "REACH"
    sim.advance_time(31)
    assert stack.neighbors[("eth0", IPv6Address("2001:db8:1::1"))].state == "STALE"
    out = show(sim, "r1", "show ipv6 neighbors")
    assert out.startswith("IPv6 Address                              Age Link-layer Addr State Interface")
    assert "2001:DB8:1::10" in out and "Gi0/0" in out
    show(sim, "r1", "clear ipv6 neighbors")
    assert show(sim, "r1", "show ipv6 neighbors").count("\n") == 0


def test_duplicate_address_is_detected_and_logged():
    sim = lab()
    pc(sim, "pc1", "ipv6config 2001:db8:1::10/64")
    pc(sim, "pc3", "ipv6config 2001:db8:1::10/64")
    assert ("eth0", IPv6Address("2001:db8:1::10")) in sim._hosts["pc3"].ipv6.duplicates
    assert any("Duplicate address 2001:DB8:1::10" in l for l in logs(sim, "DUPLICATE"))
    conf(sim, "r2", "interface gi0/1", "ipv6 address 2001:db8:12::1/64")
    assert "2001:DB8:12::1 [DUP]" in show(sim, "r2", "show ipv6 interface brief")


def test_link_local_ping_asks_for_the_output_interface():
    sim = lab()
    target = V6.fmt(V6.link_local(iface(sim, "r2", "Gi0/1")))
    s = cli(sim, "r1")
    assert s.execute(f"ping {target}") == ""
    assert s.prompt() == "Output Interface: "
    assert ok(s.execute("gi0/1"))


def test_ping_ipv6_keyword_and_repeat():
    sim = lab()
    out = show(sim, "r1", "ping ipv6 2001:db8:12::2 repeat 3")
    assert "Sending 3, 100-byte ICMP Echos" in out and "!!!" in out


def test_a_shut_interface_clears_its_neighbours():
    sim = lab()
    show(sim, "r1", "ping 2001:db8:12::2")
    assert any(k[0] == "Gi0/1" for k in sim._routers["r1"].ipv6.neighbors)
    conf(sim, "r1", "interface gi0/1", "shutdown")
    assert not any(k[0] == "Gi0/1" for k in sim._routers["r1"].ipv6.neighbors)
    assert "2001:DB8:12::/64" not in show(sim, "r1", "show ipv6 route")


def test_show_ipv6_route_has_connected_and_local_entries():
    out = show(lab(), "r1", "show ipv6 route")
    assert out.startswith("IPv6 Routing Table - default - 7 entries")
    assert "C   2001:DB8:1::/64 [0/0]\n     via GigabitEthernet0/0, directly connected" in out
    assert "L   2001:DB8:1::1/128 [0/0]\n     via GigabitEthernet0/0, receive" in out
    assert "L   FF00::/8 [0/0]\n     via Null0, receive" in out


# ── saved state, reload, trace ──────────────────────────────────────────────

def test_pc_ipv6_settings_are_kept_with_the_lab():
    sim = lab()
    pc(sim, "pc2", "ipv6config 2001:db8:2::10/64 2001:db8:2::1")
    pc(sim, "pc1", "ipv6config autoconfig")
    s2 = startup.lab_state(sim, "pc2")
    assert s2["ipv6"] == {"address": "2001:DB8:2::10/64", "gateway": "2001:DB8:2::1", "auto": False}
    assert startup.lab_state(sim, "pc1")["ipv6"] == {"address": None, "gateway": None, "auto": True}
    assert "ipv6" not in startup.lab_state(sim, "pc3")
    fresh = lab()
    assert startup.apply_lab_state(fresh, "pc2", s2) == []
    assert ok(pc(fresh, "pc2", "ping 2001:db8:2::1")[0])
    assert startup.apply_lab_state(fresh, "pc1", {"ipv6": {"auto": True}}) == []
    assert iface(fresh, "pc1", "eth0").ipv6_slaac
    assert startup.apply_lab_state(fresh, "pc3", {"ipv6": {"address": "nonsense"}})


def test_reload_forgets_neighbours_and_slaac_addresses():
    sim = lab()
    conf(sim, "r2", "interface gi0/1", "no ipv6 address", "ipv6 address autoconfig")
    show(sim, "r2", "ping 2001:db8:12::1")
    assert iface(sim, "r2", "Gi0/1").ipv6_slaac and sim._routers["r2"].ipv6.neighbors
    sim.set_device_offline("r1", True)               # no RA while R2 boots
    sim.load_device("r2", sim.capture_device("r2"))
    stack = sim._routers["r2"].ipv6
    assert not stack.neighbors
    assert iface(sim, "r2", "Gi0/1").ipv6_slaac == []
    assert iface(sim, "r2", "Gi0/1").ipv6_autoconfig
    assert stack._device is sim.topology.devices["r2"]


def test_trace_round_trips_and_is_deterministic():
    def run():
        sim = lab()
        pc(sim, "pc1", "ipv6config autoconfig")
        pc(sim, "pc1", "ping 2001:db8:2::1")
        return sim
    a, b = run(), run()
    ja, jb = trace_to_json(a.trace), trace_to_json(b.trace)
    strip = lambda j: [{k: v for k, v in e.items() if k != "frame"} for e in j]
    assert strip(ja) == strip(jb)
    back = trace_from_json(ja)
    v6 = [e for e in back if getattr(e, "frame", None) is not None
          and e.frame.ethertype == EthernetFrame.ETHERTYPE_IPV6]
    assert v6 and v6[0].frame.payload == [e for e in a.trace if getattr(e, "frame", None) is not None
                                          and e.frame.ethertype == EthernetFrame.ETHERTYPE_IPV6][0].frame.payload
    kinds = {V6.describe(e.frame.payload)[1].split(" ")[0] for e in v6}
    assert {"neighbor", "router", "echo"} <= kinds

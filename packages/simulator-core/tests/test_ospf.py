"""
OSPFv2 (l3/ospf.py, cli/ospf.py): hellos as packets through the switches,
neighbour states, DR / BDR election, multi-area, stub areas, externals,
the show commands and the running configuration.
"""

from __future__ import annotations

import random

import pytest

from simulator_core import device_state
from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


def build(routers, links, switches=(), hosts=(), l3_switches=()) -> Simulation:
    """Routers r* with Gi0/0-3, switches with Fa0/1-8, l3 switches (C9500) with Te1/0/1-8."""
    rng = random.Random(7)
    topo = Topology()
    for name in routers:
        d = Device(id=name, model=DeviceModel.ROUTER, hostname=name.upper())
        d.supports_svi = d.supports_l3_routing = True
        for n in range(4):
            d.add_interface(Interface(name=f"Gi0/{n}", mac=MACAddress.generate(rng)))
        topo.add_device(d)
    for name in switches:
        d = Device(id=name, model=DeviceModel.SWITCH, hostname=name.upper())
        for n in range(1, 9):
            d.add_interface(Interface(name=f"Fa0/{n}", mac=MACAddress.generate(rng)))
        topo.add_device(d)
    for name in l3_switches:
        d = Device(id=name, model=DeviceModel.SWITCH, hostname=name.upper())
        d.supports_svi = d.supports_l3_routing = True
        d.platform = "C9500"
        for n in range(1, 9):
            d.add_interface(Interface(name=f"Te1/0/{n}", mac=MACAddress.generate(rng)))
        topo.add_device(d)
    for name, ip, gw in hosts:
        d = Device(id=name, model=DeviceModel.HOST, hostname=name.upper())
        eth = Interface(name="eth0", mac=MACAddress.generate(rng))
        eth.set_ip(ip)
        eth.set_gateway(gw)
        d.add_interface(eth)
        topo.add_device(d)
    for i, (a, b) in enumerate(links):
        topo.add_link(Link(id=f"l{i}", endpoint_a=tuple(a.split(":")), endpoint_b=tuple(b.split(":"))))
    return Simulation(topo, seed=7)


def cli(sim, dev) -> CLISession:
    s = CLISession(device_id=dev, simulation=sim)
    s.execute("enable")
    return s


def conf(sim, dev, *lines, ok=True) -> list[str]:
    s = cli(sim, dev)
    outs = [s.execute(l) for l in ("configure terminal", *lines, "end")]
    if ok:
        for line, out in zip(("configure terminal", *lines), outs):
            assert "%" not in out, f"{dev}: {line}: {out}"
    return outs


def show(sim, dev, cmd) -> str:
    return cli(sim, dev).execute(cmd)


def nbr_states(sim, dev) -> dict:
    """{neighbour router ID: state} across the device's OSPF interfaces."""
    owner = sim._routers.get(dev) or sim._switches.get(dev)
    out = {}
    for proc in owner.ospf.processes.values():
        for oi in proc.ifaces.values():
            for rid, n in oi.neighbors.items():
                out[str(rid)] = n.state
    return out


def ospf_routes(sim, dev) -> dict:
    owner = sim._routers.get(dev) or sim._switches.get(dev)
    return {str(r.network): (r.ospf_type, r.ospf_cost, str(r.next_hop))
            for r in owner.routing_table.routes if r.ospf_type}


def logs(sim, mnemonic) -> list[str]:
    return [f"{e.hostname} {e.message}" for e in sim.syslog if e.mnemonic == mnemonic]


# ---------------------------------------------------------------------------
# Point-to-point pair
# ---------------------------------------------------------------------------

def pair(network_type="point-to-point", r2_extra=()):
    sim = build(["r1", "r2"], [("r1:Gi0/0", "r2:Gi0/0")])
    conf(sim, "r1", "interface gi0/0", "ip address 10.0.12.1 255.255.255.252",
         f"ip ospf network {network_type}", "no shutdown",
         "interface loopback0", "ip address 1.1.1.1 255.255.255.255",
         "router ospf 1", "network 10.0.12.0 0.0.0.3 area 0", "network 1.1.1.1 0.0.0.0 area 0")
    conf(sim, "r2", "interface gi0/0", "ip address 10.0.12.2 255.255.255.252",
         f"ip ospf network {network_type}", "no shutdown",
         "interface loopback0", "ip address 2.2.2.2 255.255.255.255",
         "router ospf 1", "network 10.0.12.0 0.0.0.3 area 0", "network 2.2.2.2 0.0.0.0 area 0",
         *r2_extra)
    return sim


def test_point_to_point_neighbours_go_full_at_once():
    sim = pair()
    sim.advance_time(1)
    assert nbr_states(sim, "r1") == {"2.2.2.2": "FULL"}
    out = show(sim, "r1", "show ip ospf neighbor")
    assert "2.2.2.2           0   FULL/  -" in out or "FULL/  -" in out
    assert "GigabitEthernet0/0" in out
    assert ospf_routes(sim, "r1") == {"2.2.2.2/32": ("O", 2, "10.0.12.2")}
    assert "R1 Process 1, Nbr 2.2.2.2 on GigabitEthernet0/0 from LOADING to FULL, Loading Done" \
        in logs(sim, "ADJCHG")


def test_router_id_is_highest_loopback_and_hellos_are_packets():
    sim = pair()
    sim.advance_time(1)
    assert "with ID 1.1.1.1" in show(sim, "r1", "show ip ospf")
    hellos = [e for e in sim.trace if getattr(getattr(e, "frame", None), "payload", None) is not None
              and getattr(e.frame.payload, "ospf", None) is not None]
    assert hellos, "hellos travel as frames"
    pkt = hellos[0].frame.payload
    assert str(pkt.dst) == "224.0.0.5" and pkt.protocol == 89 and pkt.ttl == 1
    assert hellos[0].frame.dst_mac.value == "01:00:5e:00:00:05"


def test_ping_over_ospf_route():
    sim = pair()
    sim.advance_time(1)
    out = cli(sim, "r1").execute("ping 2.2.2.2")
    assert "Success rate is" in out and "(0/" not in out


def test_interface_down_drops_the_neighbour_at_once():
    sim = pair()
    sim.advance_time(1)
    conf(sim, "r1", "interface gi0/0", "shutdown")
    assert nbr_states(sim, "r1") == {}
    assert nbr_states(sim, "r2") == {}
    assert any("from FULL to DOWN, Neighbor Down: Interface down or detached" in l
               for l in logs(sim, "ADJCHG"))
    assert ospf_routes(sim, "r2") == {}


def test_hello_interval_mismatch_blocks_the_adjacency():
    sim = pair(r2_extra=("interface gi0/0", "ip ospf hello-interval 5"))
    sim.advance_time(60)
    assert nbr_states(sim, "r1") == {}
    conf(sim, "r2", "interface gi0/0", "no ip ospf hello-interval")
    sim.advance_time(15)
    assert nbr_states(sim, "r1") == {"2.2.2.2": "FULL"}


def test_area_mismatch_is_logged():
    sim = pair(r2_extra=("no network 10.0.12.0 0.0.0.3 area 0", "network 10.0.12.0 0.0.0.3 area 1"))
    sim.advance_time(30)
    assert nbr_states(sim, "r1") == {}
    assert any("R1 Received invalid packet: mismatched area ID" in l for l in logs(sim, "ERRRCV"))


def test_md5_authentication():
    sim = pair(r2_extra=("area 0 authentication message-digest", "interface gi0/0",
                         "ip ospf message-digest-key 1 md5 CISCO"))
    sim.advance_time(60)
    assert nbr_states(sim, "r1") == {}, "r1 sends no authentication"
    conf(sim, "r1", "router ospf 1", "area 0 authentication message-digest",
         "interface gi0/0", "ip ospf message-digest-key 1 md5 WRONG")
    sim.advance_time(60)
    assert nbr_states(sim, "r1") == {}, "the keys differ"
    conf(sim, "r1", "interface gi0/0", "ip ospf message-digest-key 1 md5 CISCO")
    sim.advance_time(15)
    assert nbr_states(sim, "r1") == {"2.2.2.2": "FULL"}
    assert "Cryptographic authentication enabled" in show(sim, "r1", "show ip ospf interface gi0/0")


def test_passive_interface_sends_no_hellos_but_is_advertised():
    sim = pair(r2_extra=("passive-interface gi0/0",))
    sim.advance_time(60)
    assert nbr_states(sim, "r1") == {}
    assert "No Hellos (Passive interface)" in show(sim, "r2", "show ip ospf interface gi0/0")
    assert "Passive Interface(s):" in show(sim, "r2", "show ip protocols")


def test_network_type_mismatch_is_full_but_installs_no_routes():
    sim = pair()
    conf(sim, "r2", "interface gi0/0", "ip ospf network broadcast")
    sim.advance_time(90)
    assert nbr_states(sim, "r1") == {"2.2.2.2": "FULL"}
    assert nbr_states(sim, "r2") == {"1.1.1.1": "FULL"}
    # The two-way check fails: r1 lists a point-to-point link, r2 a transit network.
    assert "2.2.2.2/32" not in ospf_routes(sim, "r1")


def test_router_id_change_needs_clear_process():
    sim = pair()
    sim.advance_time(1)
    s = cli(sim, "r1")
    s.execute("configure terminal")
    s.execute("router ospf 1")
    out = s.execute("router-id 9.9.9.9")
    assert 'Reload or use "clear ip ospf process" command' in out
    s.execute("end")
    assert "with ID 1.1.1.1" in show(sim, "r1", "show ip ospf")
    s.execute("clear ip ospf process")
    assert s.prompt() == "Reset ALL OSPF processes? [no]: "
    s.execute("yes")
    assert any("Adjacency forced to reset" in l for l in logs(sim, "ADJCHG"))
    sim.advance_time(1)
    assert "with ID 9.9.9.9" in show(sim, "r1", "show ip ospf")
    assert nbr_states(sim, "r2").get("9.9.9.9") == "FULL"


def test_duplicate_router_id_is_logged():
    sim = pair(r2_extra=("router-id 1.1.1.1",))
    sim.advance_time(20)
    assert nbr_states(sim, "r1") == {}
    assert any("duplicate router-id 1.1.1.1" in l for l in logs(sim, "DUP_RTRID_NBR"))


# ---------------------------------------------------------------------------
# A broadcast segment: DR / BDR election
# ---------------------------------------------------------------------------

def lan(priorities):
    names = [f"r{i}" for i in range(1, len(priorities) + 1)]
    sim = build(names, [(f"{n}:Gi0/0", f"sw:Fa0/{i}") for i, n in enumerate(names, 1)], switches=["sw"])
    for i, (n, prio) in enumerate(zip(names, priorities), 1):
        conf(sim, n, "interface gi0/0", f"ip address 10.0.0.{i} 255.255.255.0",
             f"ip ospf priority {prio}", "no shutdown",
             "router ospf 1", f"router-id {i}.{i}.{i}.{i}", "network 10.0.0.0 0.0.0.255 area 0")
    return sim, names


def test_dr_bdr_election_and_drothers_stay_two_way():
    sim, _ = lan([1, 1, 50, 100])
    sim.advance_time(20)
    assert "WAIT" in show(sim, "r1", "show ip ospf interface brief")
    sim.advance_time(30)
    brief = {n: show(sim, n, "show ip ospf interface brief").splitlines()[1].split()[5]
             for n in ("r1", "r2", "r3", "r4")}
    assert brief == {"r1": "DROTH", "r2": "DROTH", "r3": "BDR", "r4": "DR"}
    assert nbr_states(sim, "r1") == {"2.2.2.2": "2WAY", "3.3.3.3": "FULL", "4.4.4.4": "FULL"}
    out = show(sim, "r1", "show ip ospf neighbor")
    assert "2WAY/DROTHER" in out and "FULL/DR" in out and "FULL/BDR" in out
    db = show(sim, "r1", "show ip ospf database")
    assert "Net Link States (Area 0)" in db and "10.0.0.4        4.4.4.4" in db


def test_priority_zero_never_becomes_dr():
    sim, _ = lan([0, 0])
    sim.advance_time(60)
    assert nbr_states(sim, "r1") == {"2.2.2.2": "2WAY"}
    assert "No designated router on this network" in show(sim, "r1", "show ip ospf interface gi0/0")


def test_dr_is_not_preempted_and_backup_takes_over():
    sim, _ = lan([1, 1, 1])
    conf(sim, "r3", "interface gi0/0", "shutdown")
    sim.advance_time(60)
    assert "DR" == show(sim, "r2", "show ip ospf interface brief").splitlines()[1].split()[5]
    conf(sim, "r3", "interface gi0/0", "ip ospf priority 255", "no shutdown")
    sim.advance_time(60)
    roles = {n: show(sim, n, "show ip ospf interface brief").splitlines()[1].split()[5]
             for n in ("r1", "r2", "r3")}
    assert roles == {"r1": "BDR", "r2": "DR", "r3": "DROTH"}, "a higher priority does not pre-empt"
    # The DR dies: the BDR takes over after the dead timer and r3 becomes BDR.
    conf(sim, "r2", "interface gi0/0", "shutdown")
    sim.advance_time(30)
    assert nbr_states(sim, "r1").get("2.2.2.2") == "FULL", "not dead yet"
    sim.advance_time(15)
    assert "2.2.2.2" not in nbr_states(sim, "r1")
    assert any("R1 Process 1, Nbr 2.2.2.2 on GigabitEthernet0/0 from FULL to DOWN, "
               "Neighbor Down: Dead timer expired" in l for l in logs(sim, "ADJCHG"))
    sim.advance_time(10)          # r3 learns r1's new role from its next hello
    roles = {n: show(sim, n, "show ip ospf interface brief").splitlines()[1].split()[5]
             for n in ("r1", "r3")}
    assert roles == {"r1": "DR", "r3": "BDR"}


# ---------------------------------------------------------------------------
# Multi-area, stub areas, externals, ECMP
# ---------------------------------------------------------------------------

def multi_area(r3_area1="area 1 stub", r4_area1="area 1 stub"):
    """
    R1 (ASBR, Lo0, default) -p2p- R2 -LAN- R3 (ABR) -area 1- R4 - PC
    """
    sim = build(["r1", "r2", "r3", "r4"],
                [("r1:Gi0/0", "r2:Gi0/0"), ("r2:Gi0/1", "sw:Fa0/1"), ("r3:Gi0/0", "sw:Fa0/2"),
                 ("r3:Gi0/1", "r4:Gi0/0"), ("r4:Gi0/1", "pc:eth0")],
                switches=["sw"], hosts=[("pc", "192.168.4.10/24", "192.168.4.1")])
    conf(sim, "r1", "interface gi0/0", "ip address 10.0.12.1 255.255.255.252",
         "ip ospf network point-to-point", "no shutdown",
         "interface loopback0", "ip address 1.1.1.1 255.255.255.255",
         "interface loopback1", "ip address 172.16.1.1 255.255.255.0",
         "exit",
         "router ospf 1", "router-id 1.1.1.1", "network 10.0.12.0 0.0.0.3 area 0",
         "network 1.1.1.1 0.0.0.0 area 0", "default-information originate always")
    conf(sim, "r2", "interface gi0/0", "ip address 10.0.12.2 255.255.255.252",
         "ip ospf network point-to-point", "no shutdown",
         "interface gi0/1", "ip address 10.0.23.2 255.255.255.0", "no shutdown",
         "router ospf 1", "router-id 2.2.2.2", "network 10.0.0.0 0.255.255.255 area 0")
    conf(sim, "r3", "interface gi0/0", "ip address 10.0.23.3 255.255.255.0", "no shutdown",
         "interface gi0/1", "ip address 10.0.34.3 255.255.255.0", "no shutdown",
         "router ospf 1", "router-id 3.3.3.3", "network 10.0.23.0 0.0.0.255 area 0",
         "network 10.0.34.0 0.0.0.255 area 1", *([r3_area1] if r3_area1 else []))
    conf(sim, "r4", "interface gi0/0", "ip address 10.0.34.4 255.255.255.0", "no shutdown",
         "interface gi0/1", "ip address 192.168.4.1 255.255.255.0", "no shutdown",
         "router ospf 1", "router-id 4.4.4.4", "network 10.0.34.0 0.0.0.255 area 1",
         "network 192.168.4.0 0.0.0.255 area 1", "passive-interface gi0/1",
         *([r4_area1] if r4_area1 else []))
    sim.advance_time(60)
    return sim


def test_inter_area_routes_and_abr():
    sim = multi_area(r3_area1="", r4_area1="")
    assert ospf_routes(sim, "r1")["192.168.4.0/24"] == ("O IA", 4, "10.0.12.2")
    assert ospf_routes(sim, "r4")["1.1.1.1/32"] == ("O IA", 4, "10.0.34.3")
    assert ospf_routes(sim, "r4")["0.0.0.0/0"] == ("O E2", 1, "10.0.34.3")
    assert "It is an area border router" in show(sim, "r3", "show ip ospf")
    assert "It is an autonomous system boundary router" in show(sim, "r1", "show ip ospf")
    route = show(sim, "r1", "show ip route")
    assert "O IA  192.168.4.0/24 [110/4] via 10.0.12.2" in route
    assert "Gateway of last resort is 10.0.34.3 to network 0.0.0.0" in show(sim, "r4", "show ip route")
    assert "O*E2  0.0.0.0/0 [110/1] via 10.0.34.3" in show(sim, "r4", "show ip route")
    out = cli(sim, "pc").execute("ping 1.1.1.1")
    assert "Received = " in out or "Reply from" in out or "Success" in out


def test_stub_area_gets_default_instead_of_externals():
    sim = multi_area()
    routes = ospf_routes(sim, "r4")
    assert routes["0.0.0.0/0"] == ("O IA", 2, "10.0.34.3")
    assert "1.1.1.1/32" in routes and routes["1.1.1.1/32"][0] == "O IA"
    assert "Type-5" not in show(sim, "r4", "show ip ospf database")


def test_totally_stubby_area_gets_only_the_default():
    sim = multi_area(r3_area1="area 1 stub no-summary")
    assert ospf_routes(sim, "r4") == {"0.0.0.0/0": ("O IA", 2, "10.0.34.3")}
    assert "It is a stub area, no summary LSA in this area" in show(sim, "r3", "show ip ospf")


def test_stub_flag_mismatch_blocks_the_adjacency():
    sim = multi_area(r3_area1="area 1 stub", r4_area1="")
    assert "3.3.3.3" not in nbr_states(sim, "r4")


def test_redistribute_static_external_types():
    sim = multi_area(r3_area1="", r4_area1="")
    out = conf(sim, "r4", "ip route 198.51.100.0 255.255.255.0 192.168.4.10",
               "router ospf 1", "redistribute static", ok=False)
    assert "% Only classful networks will be redistributed" in out
    sim.advance_time(1)
    assert ospf_routes(sim, "r1")["198.51.100.0/24"] == ("O E2", 20, "10.0.12.2")
    conf(sim, "r4", "router ospf 1", "redistribute static metric 50 metric-type 1 subnets")
    sim.advance_time(1)
    assert ospf_routes(sim, "r1")["198.51.100.0/24"] == ("O E1", 53, "10.0.12.2")
    assert "Type-5 AS External Link States" in show(sim, "r2", "show ip ospf database")
    assert " redistribute static metric 50 metric-type 1 subnets" in show(sim, "r4", "show running-config")


def test_equal_cost_paths():
    sim = build(["r1", "r2", "r3", "r4"],
                [("r1:Gi0/0", "r2:Gi0/0"), ("r1:Gi0/1", "r3:Gi0/0"),
                 ("r2:Gi0/1", "r4:Gi0/0"), ("r3:Gi0/1", "r4:Gi0/1")])
    addrs = {"r1": [("gi0/0", "10.0.12.1"), ("gi0/1", "10.0.13.1")],
             "r2": [("gi0/0", "10.0.12.2"), ("gi0/1", "10.0.24.2")],
             "r3": [("gi0/0", "10.0.13.3"), ("gi0/1", "10.0.34.3")],
             "r4": [("gi0/0", "10.0.24.4"), ("gi0/1", "10.0.34.4")]}
    for dev, ports in addrs.items():
        lines = []
        for port, ip in ports:
            lines += [f"interface {port}", f"ip address {ip} 255.255.255.0",
                      "ip ospf network point-to-point", "no shutdown"]
        n = dev[1]
        lines += ["interface loopback0", f"ip address {n}.{n}.{n}.{n} 255.255.255.255",
                  "router ospf 1", "network 0.0.0.0 255.255.255.255 area 0"]
        conf(sim, dev, *lines)
    sim.advance_time(1)
    out = show(sim, "r1", "show ip route 4.4.4.4")
    assert "10.0.12.2, from 4.4.4.4" in out and "10.0.13.3, from 4.4.4.4" in out
    route = show(sim, "r1", "show ip route ospf")
    assert "O        4.4.4.4 [110/3] via 10.0.12.2" in route.replace("/32", "") or \
        "[110/3] via 10.0.13.3" in route
    conf(sim, "r1", "router ospf 1", "maximum-paths 1")
    sim.advance_time(1)
    assert len([r for r in sim._routers["r1"].routing_table.routes
                if str(r.network) == "4.4.4.4/32"]) == 1


def test_cost_and_reference_bandwidth():
    sim = pair()
    sim.advance_time(1)
    assert ospf_routes(sim, "r1")["2.2.2.2/32"][1] == 2
    conf(sim, "r1", "interface gi0/0", "ip ospf cost 50")
    sim.advance_time(1)
    assert ospf_routes(sim, "r1")["2.2.2.2/32"][1] == 51
    out = conf(sim, "r1", "interface gi0/0", "no ip ospf cost", "router ospf 1",
               "auto-cost reference-bandwidth 10000", ok=False)
    assert "Reference bandwidth is changed" in "\n".join(out)
    sim.advance_time(1)
    assert ospf_routes(sim, "r1")["2.2.2.2/32"][1] == 11     # 10 Gbit/1 Gbit + loopback 1


# ---------------------------------------------------------------------------
# Configuration: running-config, reload, interface enable, multilayer switch
# ---------------------------------------------------------------------------

def test_running_config_replays_to_the_same_ospf():
    sim = multi_area(r3_area1="area 1 stub no-summary")
    conf(sim, "r3", "interface gi0/1", "ip ospf hello-interval 5", "ip ospf cost 7",
         "router ospf 1", "auto-cost reference-bandwidth 1000", ok=False)
    conf(sim, "r4", "interface gi0/0", "ip ospf hello-interval 5", "ip ospf cost 7")
    sim.advance_time(60)
    run = show(sim, "r3", "show running-config")
    assert "router ospf 1" in run and " area 1 stub no-summary" in run
    assert " network 10.0.34.0 0.0.0.255 area 1" in run
    assert " ip ospf hello-interval 5" in run and " ip ospf cost 7" in run
    lines = [l.strip() for l in run.splitlines()
             if l and not l.startswith(("!", "Building", "Current", "version", "end"))]
    fresh = multi_area(r3_area1="area 1 stub no-summary")
    s = cli(fresh, "r3")
    s.execute("configure terminal")
    for l in lines:
        s.execute(l)
    s.execute("end")
    assert show(fresh, "r3", "show running-config") == run


def test_reload_clears_neighbours_and_routes_then_relearns():
    sim = pair()
    sim.advance_time(1)
    snap = device_state.capture(sim, "r1")
    device_state.load(sim, "r1", snap)
    sim.refresh_interface_states()
    assert ospf_routes(sim, "r1") == {}
    assert nbr_states(sim, "r1") == {}
    sim.advance_time(11)          # r2's next hello
    assert nbr_states(sim, "r1") == {"2.2.2.2": "FULL"}
    assert "2.2.2.2/32" in ospf_routes(sim, "r1")


def test_interface_enable_command():
    sim = build(["r1", "r2"], [("r1:Gi0/0", "r2:Gi0/0")])
    for dev, ip in (("r1", "10.0.0.1"), ("r2", "10.0.0.2")):
        conf(sim, dev, "interface gi0/0", f"ip address {ip} 255.255.255.0",
             "ip ospf network point-to-point", "ip ospf 7 area 0", "no shutdown")
    sim.advance_time(1)
    assert list(nbr_states(sim, "r1").values()) == ["FULL"]
    out = show(sim, "r1", "show ip ospf interface gi0/0")
    assert "Attached via Interface Enable" in out and "Process ID 7" in out
    assert " ip ospf 7 area 0" in show(sim, "r1", "show running-config")
    assert "Routing on Interfaces Configured Explicitly (Area 0):" in show(sim, "r1", "show ip protocols")


def test_no_router_ospf_withdraws_everything():
    sim = pair()
    sim.advance_time(1)
    conf(sim, "r1", "no router ospf 1")
    assert ospf_routes(sim, "r1") == {}
    assert "router ospf" not in show(sim, "r1", "show running-config")
    sim.advance_time(45)
    assert nbr_states(sim, "r2") == {}


def test_multilayer_switch_runs_ospf_on_svis_and_routed_ports():
    sim = build(["r1"], [("r1:Gi0/0", "core:Te1/0/1"), ("pc:eth0", "core:Te1/0/2")],
                l3_switches=["core"], hosts=[("pc", "10.1.10.10/24", "10.1.10.1")])
    out = conf(sim, "core", "router ospf 1", ok=False)
    assert "IP routing not enabled" in out[1]
    conf(sim, "core", "ip routing", "vlan 10", "exit",
         "interface te1/0/1", "no switchport", "ip address 10.0.0.2 255.255.255.252",
         "interface te1/0/2", "switchport access vlan 10",
         "interface vlan 10", "ip address 10.1.10.1 255.255.255.0", "no shutdown",
         "router ospf 1", "network 10.0.0.0 0.255.255.255 area 0", "passive-interface vlan 10")
    conf(sim, "r1", "interface gi0/0", "ip address 10.0.0.1 255.255.255.252", "no shutdown",
         "interface loopback0", "ip address 1.1.1.1 255.255.255.255",
         "router ospf 1", "network 0.0.0.0 255.255.255.255 area 0")
    sim.advance_time(60)
    assert list(nbr_states(sim, "core").values()) == ["FULL"]
    assert ospf_routes(sim, "r1")["10.1.10.0/24"][0] == "O"
    assert ospf_routes(sim, "core")["1.1.1.1/32"][0] == "O"
    assert "Success" in cli(sim, "r1").execute("ping 10.1.10.10") or \
        "!!" in cli(sim, "r1").execute("ping 10.1.10.10")
    conf(sim, "core", "no ip routing")
    assert ospf_routes(sim, "core") == {}
    assert "router ospf" not in show(sim, "core", "show running-config")


def test_long_idle_period_keeps_adjacencies():
    sim, _ = lan([1, 1])
    sim.advance_time(60)
    before = len(sim.trace)
    sim.advance_time(3600)
    assert nbr_states(sim, "r1") == {"2.2.2.2": "FULL"}
    assert len(sim.trace) - before < 400, "only the last two minutes are replayed"


def test_log_adjacency_changes_detail():
    sim = pair()
    conf(sim, "r1", "router ospf 1", "log-adjacency-changes detail")
    sim.advance_time(1)
    msgs = [l for l in logs(sim, "ADJCHG") if l.startswith("R1 ")]
    assert any("from DOWN to INIT, Received Hello" in l for l in msgs)
    assert any("from EXCHANGE to LOADING, Exchange Done" in l for l in msgs)
    assert " log-adjacency-changes detail" in show(sim, "r1", "show running-config")


def test_ospf_hello_serialises():
    from ipaddress import IPv4Address
    from simulator_core.frames import OSPFHello
    from simulator_core.serialisation import _ipv4_packet_from_dict, _ipv4_packet_to_dict
    from simulator_core.frames import IPv4Packet
    hello = OSPFHello(router_id=IPv4Address("1.1.1.1"), area=0, mask=IPv4Address("255.255.255.0"),
                      hello=10, dead=40, priority=1, dr=IPv4Address("10.0.0.1"),
                      bdr=IPv4Address("0.0.0.0"), neighbors=(IPv4Address("2.2.2.2"),))
    pkt = IPv4Packet(src=IPv4Address("10.0.0.1"), dst=IPv4Address("224.0.0.5"), protocol=89,
                     ttl=1, payload=hello)
    assert _ipv4_packet_from_dict(_ipv4_packet_to_dict(pkt)) == pkt
    assert hello.summary == "Hello from 1.1.1.1, area 0, DR 10.0.0.1"


@pytest.mark.parametrize("line,error", [
    ("network 10.0.0.0 0.0.0.255", "% Incomplete command."),
    ("area 0 stub", "% OSPF: Backbone can not be configured as stub area"),
    ("network 10.0.0.0 0.0.0.255 area x", "% Invalid input"),
])
def test_router_mode_errors(line, error):
    sim = pair()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    s.execute("router ospf 1")
    assert s.prompt() == "R1(config-router)#"
    assert error in s.execute(line)

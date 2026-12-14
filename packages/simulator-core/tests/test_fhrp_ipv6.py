"""HSRP version 2 and VRRPv3 for IPv6: SLAAC PCs learn the virtual gateway."""

from __future__ import annotations

from tests.test_fhrp_hsrp import state
from tests.test_fhrp_vrrp_glbp import xe
from tests.test_ipv6_routing import pc
from tests.test_ospf import build, cli, conf, logs, show


def lab6(r1=(), r2=(), xe_routers=False):
    sim = build(["r1", "r2", "r3"],
                [("pc1:eth0", "sw1:Fa0/1"), ("sw1:Fa0/7", "r1:Gi0/0"), ("sw1:Fa0/8", "r2:Gi0/0"),
                 ("r1:Gi0/1", "r3:Gi0/1"), ("r2:Gi0/1", "r3:Gi0/2")],
                switches=["sw1"], hosts=[("pc1", "192.168.1.10/24", "192.168.1.254")])
    if xe_routers:
        xe(sim, "r1", "r2")
    for dev, me, up, extra in (("r1", "1", "13::1", r1), ("r2", "2", "23::2", r2)):
        conf(sim, dev, "ipv6 unicast-routing", "interface gi0/1", f"ipv6 address 2001:db8:{up}/64",
             "no shutdown", f"ipv6 route 2001:db8:3::/64 2001:db8:{up[:2]}::3",
             "interface gi0/0", f"ipv6 address 2001:db8:1::{me}/64", *extra, "no shutdown")
    conf(sim, "r3", "ipv6 unicast-routing", "interface gi0/1", "ipv6 address 2001:db8:13::3/64", "no shutdown",
         "interface gi0/2", "ipv6 address 2001:db8:23::3/64", "no shutdown",
         "interface loopback0", "ipv6 address 2001:db8:3::3/64",
         "ipv6 route 2001:db8:1::/64 2001:db8:13::1", "ipv6 route 2001:db8:1::/64 2001:db8:23::2 5")
    pc(sim, "pc1", "ipv6config autoconfig")
    return sim


HSRP6 = (["standby version 2", "standby 1 ipv6 autoconfig", "standby 1 priority 110", "standby 1 preempt"],
         ["standby version 2", "standby 1 ipv6 autoconfig"])


def gateway(sim) -> str:
    out = pc(sim, "pc1", "ipconfig")[0]
    return next(l.split(":", 1)[1].strip() for l in out.splitlines() if "IPv6 Default Gateway" in l)


def test_hsrp_ipv6_needs_version_2():
    sim = lab6()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    s.execute("interface gi0/0")
    assert s.execute("standby 1 ipv6 autoconfig") == "% HSRP version 2 is required for IPv6 groups"
    assert s.execute("standby 1 ipv6 2001:db8:1::99") == "% Link-local address must be specified"
    s.execute("standby version 2")
    assert s.execute("standby 1 ipv6 autoconfig") == ""
    assert s.execute("standby 1 ip 192.168.1.254") == "% Group 1 is an IPv6 group"
    assert s.execute("standby version 1") == "% IPv6 groups require HSRP version 2"


def test_hsrp_ipv6_slaac_pc_uses_the_virtual_link_local_and_survives_failover():
    sim = lab6(*HSRP6)
    sim.advance_time(60)
    assert (state(sim, "r1", family=6), state(sim, "r2", family=6)) == ("Active", "Standby")
    assert gateway(sim) == "FE80::5:73FF:FEA0:1"
    assert pc(sim, "pc1", "ping 2001:db8:3::3")[0].splitlines()[-1].startswith("Success rate is 100 percent")
    out = show(sim, "r1", "show standby").splitlines()
    assert "  Link-Local Virtual IPv6 address is FE80::5:73FF:FEA0:1 (impl auto EUI64)" in out
    assert "  Active virtual MAC address is 0005.73a0.0001" in out
    sim.set_device_offline("r1", True)
    sim.advance_time(15)
    assert state(sim, "r2", family=6) == "Active"
    assert gateway(sim) == "FE80::5:73FF:FEA0:1"
    assert pc(sim, "pc1", "ping 2001:db8:3::3")[0].splitlines()[-1].startswith("Success rate is 100 percent")


def test_only_the_active_router_advertises_and_from_the_virtual_address():
    sim = lab6(*HSRP6)
    sim.advance_time(60)
    n = sim.trace_total
    sim.advance_time(400)
    events, _ = sim.trace_since(n)
    ras = [e.frame for e in events if type(e).__name__ == "FrameTransmit" and e.device_id in ("r1", "r2")
           and e.interface_name == "Gi0/0" and getattr(getattr(e.frame.payload, "payload", None), "type", None) == 134]
    assert ras
    assert {str(f.payload.src) for f in ras} == {"fe80::5:73ff:fea0:1"}
    assert {f.src_mac.value for f in ras} == {"00:05:73:a0:00:01"}


def test_hsrp_ipv6_global_virtual_address_answers_ping():
    sim = lab6([*HSRP6[0], "standby 1 ipv6 2001:db8:1::254/64"], HSRP6[1])
    sim.advance_time(60)
    assert pc(sim, "pc1", "ping 2001:db8:1::254")[0].splitlines()[-1].startswith("Success rate is 100 percent")
    assert " standby 1 ipv6 2001:DB8:1::254/64" in show(sim, "r1", "show running-config").splitlines()


def test_vrrpv3_ipv6_group():
    group = ["vrrp 2 address-family ipv6", "address FE80::1 primary", "address 2001:db8:1::254/64"]
    sim = lab6(xe_routers=True)
    conf(sim, "r1", "fhrp version vrrp v3", "interface gi0/0", *group, "priority 120", "exit-vrrp")
    conf(sim, "r2", "fhrp version vrrp v3", "interface gi0/0", *group, "exit-vrrp")
    sim.advance_time(40)
    assert (state(sim, "r1", 2, proto="vrrp", family=6), state(sim, "r2", 2, proto="vrrp", family=6)) == (
        "Master", "Backup")
    assert gateway(sim) == "FE80::1"
    assert pc(sim, "pc1", "ping 2001:db8:1::254")[0].splitlines()[-1].startswith("Success rate is 100 percent")
    out = show(sim, "r1", "show vrrp").splitlines()
    assert out[0] == "GigabitEthernet0/0 - Group 2 - Address-Family IPv6"
    assert "  Virtual MAC address is 0000.5E00.0202" in out
    assert "R1 GigabitEthernet0/0 IPv6 group 2 state BACKUP -> MASTER" in logs(sim, "STATE")

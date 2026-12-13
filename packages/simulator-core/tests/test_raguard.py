"""
IPv6 RA guard (l2/raguard.py, cli/raguard.py): policies with a device
role, attaching them to switch ports, dropping router advertisements from
a rogue router on a host port, the log and trace, show output, the
running-config, saved configurations and reloads.

The lab: PC1 on SW1 Fa0/1, the real router R1 on Fa0/8 (2001:DB8:1::/64)
and a rogue router R2 on Fa0/2 (2001:DB8:666::/64).
"""

from __future__ import annotations

from simulator_core import startup
from simulator_core.events import FrameDropped
from simulator_core.frames import EthernetFrame, ICMPv6Message
from simulator_core.l2 import raguard as RG

from tests.test_ipv6_routing import pc
from tests.test_ospf import build, cli, conf, show


def lab(*sw1, settle=60):
    sim = build(["r1", "r2"], [("pc1:eth0", "sw1:Fa0/1"), ("r2:Gi0/0", "sw1:Fa0/2"), ("sw1:Fa0/8", "r1:Gi0/0")],
                switches=["sw1"], hosts=[("pc1", "192.168.1.10/24", "192.168.1.1")])
    conf(sim, "r1", "ipv6 unicast-routing", "interface gi0/0", "ipv6 address 2001:db8:1::1/64", "no shutdown")
    conf(sim, "r2", "ipv6 unicast-routing", "interface gi0/0", "ipv6 address 2001:db8:666::1/64", "no shutdown")
    if sw1:
        conf(sim, "sw1", *sw1)
    sim.advance_time(settle)
    pc(sim, "pc1", "ipv6config autoconfig")
    sim.advance_time(20)
    return sim


HOSTS = ("ipv6 nd raguard policy HOSTS", "device-role host", "exit",
         "interface fa0/2", "ipv6 nd raguard attach-policy HOSTS")


def prefixes(sim) -> set[str]:
    eth = sim.topology.devices["pc1"].interfaces["eth0"]
    return {a.split(":0:")[0] if ":0:" in a else a for a, _ in eth.ipv6_slaac}


def gateway(sim) -> str:
    return pc(sim, "pc1", "ipconfig")[0].split("IPv6 Default Gateway............: ")[1].split("\n")[0]


def ll(sim, dev, iface) -> str:
    from simulator_core.l3 import ipv6 as V6
    return V6.fmt(V6.link_local(sim.topology.devices[dev].interfaces[iface]))


def ra_drops(sim) -> list:
    return [e for e in sim.trace if isinstance(e, FrameDropped) and e.reason == RG.DROP_REASON]


def test_without_ra_guard_the_rogue_router_hands_out_its_prefix():
    sim = lab()
    assert prefixes(sim) == {"2001:db8:1", "2001:db8:666"}
    assert ra_drops(sim) == []


def test_a_host_policy_drops_the_rogue_routers_advertisements():
    sim = lab(*HOSTS)
    assert prefixes(sim) == {"2001:db8:1"}
    assert gateway(sim) == ll(sim, "r1", "Gi0/0")
    drops = ra_drops(sim)
    assert drops and all(e.interface_name == "Fa0/2" and e.device_id == "sw1" for e in drops)
    assert all(e.frame.payload.icmp.type == ICMPv6Message.ROUTER_ADVERTISEMENT for e in drops)
    log = show(sim, "sw1", "show logging")
    mac = sim.topology.devices["r2"].interfaces["Gi0/0"].mac.value.replace(":", "")
    assert (f"%SISF-4-PAK_DROP: Message dropped A={ll(sim, 'r2', 'Gi0/0')} "
            f"M={mac[:4]}.{mac[4:8]}.{mac[8:]} V=1 I=Fa0/2 P=NDP::RA "
            f"Reason=Packet not authorized on port") in log


def test_other_ipv6_traffic_from_a_guarded_port_still_passes():
    sim = lab(*HOSTS)
    conf(sim, "r2", "interface gi0/0", "ipv6 address 2001:db8:1::2/64")
    sim.advance_time(5)
    assert "!!!!" in show(sim, "r2", "ping 2001:db8:1::1")


def test_the_default_policy_and_the_short_form_also_block():
    for line in ("ipv6 nd raguard attach-policy", "ipv6 nd raguard"):
        sim = lab("interface fa0/2", line)
        assert prefixes(sim) == {"2001:db8:1"}, line


def test_a_router_role_or_a_trusted_port_lets_advertisements_through():
    for extra in ("device-role router", "trusted-port"):
        sim = lab("ipv6 nd raguard policy UPLINK", extra, "exit",
                  "interface fa0/2", "ipv6 nd raguard attach-policy UPLINK")
        assert prefixes(sim) == {"2001:db8:1", "2001:db8:666"}, extra


def test_guarding_the_real_routers_port_by_mistake_breaks_slaac():
    sim = lab("ipv6 nd raguard policy HOSTS", "exit", "interface fa0/8", "ipv6 nd raguard attach-policy HOSTS",
              "interface fa0/2", "shutdown")
    assert prefixes(sim) == set()


def test_removing_the_policy_from_the_port_lets_advertisements_through_again():
    sim = lab(*HOSTS)
    conf(sim, "sw1", "interface fa0/2", "no ipv6 nd raguard attach-policy")
    sim.advance_time(220)                   # R2's next periodic RA
    assert "2001:db8:666" in prefixes(sim)


def test_cli_prompts_and_errors():
    sim = build([], [], switches=["sw1"])
    s = cli(sim, "sw1")
    s.execute("configure terminal")
    assert s.execute("ipv6 nd raguard policy HOSTS") == ""
    assert s.prompt() == "SW1(config-ra-guard)#"
    assert "% Invalid input" in s.execute("device-role switchx")
    assert s.execute("device-role router") == "" and s.execute("no device-role") == ""
    assert s.execute("exit") == "" and s.prompt() == "SW1(config)#"
    s.execute("interface fa0/2")
    assert s.execute("ipv6 nd raguard attach-policy NOPE") == "% Policy NOPE not found"
    assert s.execute("ipv6 nd raguard attach-policy HOSTS") == ""
    s.execute("exit")
    assert s.execute("no ipv6 nd raguard policy HOSTS") == (
        "% Policy HOSTS is attached to Fa0/2: remove it from the interface first")
    s.execute("interface range fa0/3 - 4")
    assert s.execute("ipv6 nd raguard attach-policy HOSTS") == ""
    s.execute("end")
    assert show(sim, "sw1", "show ipv6 nd raguard policy HOSTS") == (
        "Policy HOSTS configuration: \n"
        "  device-role host\n"
        "Policy applied on the following interfaces:\n"
        "  Fa0/2            vlan all\n"
        "  Fa0/3            vlan all\n"
        "  Fa0/4            vlan all")
    assert show(sim, "sw1", "show ipv6 nd raguard policy NOPE") == "% Policy NOPE not found"


def test_routers_have_no_ra_guard():
    sim = build(["r1"], [])
    s = cli(sim, "r1")
    s.execute("configure terminal")
    assert "% Invalid input" in s.execute("ipv6 nd raguard policy HOSTS")


def test_a_multilayer_switch_has_ra_guard_beside_its_ipv6_commands():
    sim = build([], [], l3_switches=["ml"])
    conf(sim, "ml", "ipv6 unicast-routing", "ipv6 nd raguard policy HOSTS", "device-role host", "exit",
         "interface te1/0/1", "ipv6 nd raguard attach-policy HOSTS",
         "interface vlan 1", "ipv6 address 2001:db8:1::1/64", "ipv6 nd ra suppress")
    s = cli(sim, "ml")
    s.execute("configure terminal")
    s.execute("interface vlan 1")
    assert s.execute("ipv6 nd raguard attach-policy HOSTS") == "% RA guard is not supported on this interface"
    run = show(sim, "ml", "show running-config")
    assert " ipv6 nd raguard attach-policy HOSTS" in run and " ipv6 nd ra suppress" in run


def test_running_config_and_loading_it_back():
    sim = lab("ipv6 nd raguard policy HOSTS", "device-role host", "exit",
              "ipv6 nd raguard policy UPLINK", "device-role router", "trusted-port", "exit",
              "interface fa0/2", "ipv6 nd raguard attach-policy HOSTS",
              "interface fa0/8", "ipv6 nd raguard attach-policy UPLINK",
              "interface fa0/3", "ipv6 nd raguard")
    run = show(sim, "sw1", "show running-config")
    assert ("ipv6 nd raguard policy HOSTS\n device-role host\n!\n"
            "ipv6 nd raguard policy UPLINK\n device-role router\n trusted-port\n!\n") in run
    assert "interface FastEthernet0/2\n ipv6 nd raguard attach-policy HOSTS\n" in run
    assert "interface FastEthernet0/3\n ipv6 nd raguard\n" in run
    assert "policy default" not in run
    assert show(sim, "sw1", "show running-config interface fa0/8").count(
        " ipv6 nd raguard attach-policy UPLINK") == 1
    text = run.split("Current configuration")[1]
    text = text[text.index("\n") + 1:]
    fresh = lab(settle=1)
    assert not startup.load_config_text(fresh, "sw1", text)
    a, b = RG.peek(sim._switches["sw1"]), RG.peek(fresh._switches["sw1"])
    assert a.policies == b.policies and a.attached == b.attached


def test_ra_guard_survives_a_reload():
    sim = lab(*HOSTS)
    sim.load_device("sw1", sim.capture_device("sw1"))
    st = RG.peek(sim._switches["sw1"])
    assert st.attached == {"Fa0/2": ("HOSTS", "attach")} and st.dropped == {}
    assert st.blocks("Fa0/2")


def test_drops_round_trip_through_the_trace():
    from simulator_core.serialisation import trace_from_json, trace_to_json
    sim = lab(*HOSTS)
    back = [e for e in trace_from_json(trace_to_json(sim.trace))
            if isinstance(e, FrameDropped) and e.reason == RG.DROP_REASON]
    assert [e.frame for e in back] == [e.frame for e in ra_drops(sim)]
    assert all(e.frame.ethertype == EthernetFrame.ETHERTYPE_IPV6 for e in back)

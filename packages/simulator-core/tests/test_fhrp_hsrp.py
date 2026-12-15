"""
HSRP (l3/fhrp.py, cli/fhrp.py): election, failover, preemption, tracking,
mismatches, show output and running configuration.

The lab: PC1 and PC2 on SW1, two gateways R1 (192.168.1.1) and R2
(192.168.1.2) sharing 192.168.1.254, and R3 upstream with 3.3.3.3.
"""

from __future__ import annotations

from dataclasses import replace

from simulator_core.frames import ARPMessage, HSRPMessage
from simulator_core.serialisation import trace_from_json, trace_to_json

from tests.test_ospf import build, cli, conf, logs, show

HOSTS = [("pc1", "192.168.1.10/24", "192.168.1.254"), ("pc2", "192.168.1.11/24", "192.168.1.254")]


def lab(r1=(), r2=(), hosts=HOSTS):
    sim = build(["r1", "r2", "r3"],
                [("pc1:eth0", "sw1:Fa0/1"), ("pc2:eth0", "sw1:Fa0/2"),
                 ("sw1:Fa0/7", "r1:Gi0/0"), ("sw1:Fa0/8", "r2:Gi0/0"),
                 ("r1:Gi0/1", "r3:Gi0/1"), ("r2:Gi0/1", "r3:Gi0/2")],
                switches=["sw1"], hosts=list(hosts))
    conf(sim, "r1", "interface gi0/1", "ip address 10.0.13.1 255.255.255.0", "no shutdown",
         "ip route 3.3.3.0 255.255.255.0 10.0.13.3",
         "interface gi0/0", "ip address 192.168.1.1 255.255.255.0", *r1, "no shutdown")
    conf(sim, "r2", "interface gi0/1", "ip address 10.0.23.2 255.255.255.0", "no shutdown",
         "ip route 3.3.3.0 255.255.255.0 10.0.23.3",
         "interface gi0/0", "ip address 192.168.1.2 255.255.255.0", *r2, "no shutdown")
    conf(sim, "r3", "interface gi0/1", "ip address 10.0.13.3 255.255.255.0", "no shutdown",
         "interface gi0/2", "ip address 10.0.23.3 255.255.255.0", "no shutdown",
         "interface loopback0", "ip address 3.3.3.3 255.255.255.0",
         "ip route 192.168.1.0 255.255.255.0 10.0.13.1",
         "ip route 192.168.1.0 255.255.255.0 10.0.23.2 5")
    return sim


PAIR = (["standby 1 ip 192.168.1.254", "standby 1 priority 110", "standby 1 preempt"],
        ["standby 1 ip 192.168.1.254"])


def state(sim, dev, number=1, iface="Gi0/0", proto="hsrp", family=4):
    owner = sim._routers.get(dev) or sim._switches.get(dev)
    return owner.__dict__["fhrp"].find(proto, iface, number, family).state


def ping(sim, dev, target) -> str:
    return show(sim, dev, f"ping {target}").splitlines()[-1]


def arp(sim, dev) -> str:
    return show(sim, dev, "arp -a")


# ---------------------------------------------------------------------------
# Election
# ---------------------------------------------------------------------------

def test_highest_priority_becomes_active_and_the_other_standby():
    sim = lab(*PAIR)
    sim.advance_time(40)
    assert (state(sim, "r1"), state(sim, "r2")) == ("Active", "Standby")
    assert logs(sim, "STATECHANGE") == [
        "R1 GigabitEthernet0/0 Grp 1 state Speak -> Standby",
        "R1 GigabitEthernet0/0 Grp 1 state Standby -> Active",
        "R2 GigabitEthernet0/0 Grp 1 state Speak -> Standby",
    ]


def test_equal_priorities_elect_the_highest_interface_address():
    sim = lab(["standby 1 ip 192.168.1.254"], ["standby 1 ip 192.168.1.254"])
    sim.advance_time(40)
    assert (state(sim, "r1"), state(sim, "r2")) == ("Standby", "Active")


def test_a_lone_router_walks_listen_speak_standby_active_on_lab_time():
    sim = lab(["standby 1 ip 192.168.1.254"], [])
    assert state(sim, "r1") == "Listen"
    sim.advance_time(9)
    assert state(sim, "r1") == "Listen"
    sim.advance_time(2)
    assert state(sim, "r1") == "Speak"
    sim.advance_time(10)
    assert state(sim, "r1") == "Active"


def test_a_group_without_an_address_learns_it_from_the_active_router():
    sim = lab(PAIR[0], ["standby 1 ip"])
    sim.advance_time(40)
    assert state(sim, "r2") == "Standby"
    out = show(sim, "r2", "show standby")
    assert "  Virtual IP address is 192.168.1.254 (learnt)" in out.splitlines()


# ---------------------------------------------------------------------------
# Data plane and failover
# ---------------------------------------------------------------------------

def test_pcs_reach_the_internet_through_the_virtual_gateway():
    sim = lab(*PAIR)
    sim.advance_time(40)
    assert ping(sim, "pc1", "3.3.3.3").startswith("Success rate is 100 percent")
    assert "192.168.1.254         0000.0c07.ac01        dynamic" in arp(sim, "pc1")
    assert ping(sim, "pc1", "192.168.1.254").startswith("Success rate is 100 percent")


def test_the_standby_takes_over_after_the_hold_time_when_the_active_dies():
    sim = lab(*PAIR)
    sim.advance_time(40)
    ping(sim, "pc1", "3.3.3.3")
    sim.set_device_offline("r1", True)
    sim.advance_time(5)
    assert state(sim, "r2") == "Standby"
    sim.advance_time(6)
    assert state(sim, "r2") == "Active"
    assert logs(sim, "STATECHANGE")[-1] == "R2 GigabitEthernet0/0 Grp 1 state Standby -> Active"
    # The PC keeps its ARP entry: the virtual MAC moved to R2's port.
    assert ping(sim, "pc1", "3.3.3.3").startswith("Success rate is 100 percent")


def test_shutting_the_active_interface_hands_over_at_once():
    sim = lab(*PAIR)
    sim.advance_time(40)
    conf(sim, "r1", "interface gi0/0", "shutdown")
    sim.advance_time(1)
    assert state(sim, "r2") == "Active"
    assert state(sim, "r1") == "Init"


def test_new_active_router_sends_gratuitous_arp_from_the_virtual_mac():
    sim = lab(*PAIR)
    sim.advance_time(40)
    n = sim.trace_total
    conf(sim, "r1", "interface gi0/0", "shutdown")
    sim.advance_time(1)
    events, _ = sim.trace_since(n)
    garp = [e for e in events if type(e).__name__ == "FrameTransmit" and e.device_id == "r2"
            and isinstance(e.frame.payload, ARPMessage)]
    assert garp
    frame = garp[0].frame
    assert frame.src_mac.value == "00:00:0c:07:ac:01"
    assert frame.dst_mac.value == "ff:ff:ff:ff:ff:ff"
    assert str(frame.payload.sender_ip) == str(frame.payload.target_ip) == "192.168.1.254"


def test_preempt_gives_the_active_role_back_and_without_it_the_standby_keeps_it():
    sim = lab(*PAIR)
    sim.advance_time(40)
    sim.set_device_offline("r1", True)
    sim.advance_time(15)
    sim.set_device_offline("r1", False)
    sim.advance_time(30)
    assert (state(sim, "r1"), state(sim, "r2")) == ("Active", "Standby")

    sim = lab(["standby 1 ip 192.168.1.254", "standby 1 priority 110"], PAIR[1])
    sim.advance_time(40)
    sim.set_device_offline("r1", True)
    sim.advance_time(15)
    sim.set_device_offline("r1", False)
    sim.advance_time(30)
    assert (state(sim, "r1"), state(sim, "r2")) == ("Standby", "Active")


def test_preempt_delay_waits_before_taking_over():
    sim = lab(["standby 1 ip 192.168.1.254", "standby 1 priority 110",
               "standby 1 preempt delay minimum 60", "shutdown"], PAIR[1])
    conf(sim, "r1", "interface gi0/0", "shutdown")
    sim.advance_time(40)
    assert state(sim, "r2") == "Active"
    conf(sim, "r1", "interface gi0/0", "no shutdown")
    sim.advance_time(40)
    assert (state(sim, "r1"), state(sim, "r2")) == ("Standby", "Active")
    sim.advance_time(25)
    assert (state(sim, "r1"), state(sim, "r2")) == ("Active", "Speak")


# ---------------------------------------------------------------------------
# Tracking
# ---------------------------------------------------------------------------

def test_a_tracked_uplink_going_down_lowers_priority_and_the_peer_preempts():
    sim = lab(["track 1 interface gi0/1 line-protocol", "exit", "interface gi0/0", *PAIR[0],
               "standby 1 track 1 decrement 20"],
              [*PAIR[1], "standby 1 preempt"])
    sim.advance_time(40)
    assert state(sim, "r1") == "Active"
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(1)
    # A coup: the old active router drops to Speak, then becomes standby.
    assert (state(sim, "r1"), state(sim, "r2")) == ("Speak", "Active")
    sim.advance_time(11)
    assert state(sim, "r1") == "Standby"
    assert logs(sim, "STATE")[-1] == "R1 1 interface Gi0/1 line-protocol Up -> Down"
    out = show(sim, "r1", "show standby").splitlines()
    assert "  Priority 90 (configured 110)" in out
    assert "    Track object 1 state Down decrement 20" in out
    conf(sim, "r1", "interface gi0/1", "no shutdown")
    sim.advance_time(5)
    assert state(sim, "r1") == "Active"


def test_legacy_interface_tracking_uses_the_default_decrement_of_ten():
    sim = lab([*PAIR[0], "standby 1 track gi0/1"], [*PAIR[1], "standby 1 priority 105", "standby 1 preempt"])
    sim.advance_time(40)
    assert state(sim, "r1") == "Active"
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(1)
    assert state(sim, "r2") == "Active"
    assert "    Track interface GigabitEthernet0/1 state Down decrement 10" in show(sim, "r1", "show standby").splitlines()


def test_show_track_lists_state_changes_and_the_groups_using_it():
    sim = lab(["track 1 interface gi0/1 line-protocol", "exit", "interface gi0/0", *PAIR[0],
               "standby 1 track 1 decrement 20"], PAIR[1])
    sim.advance_time(40)
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(5)
    assert show(sim, "r1", "show track") == "\n".join([
        "Track 1",
        "  Interface GigabitEthernet0/1 line-protocol",
        "  Line protocol is Down",
        "    1 change, last change 00:00:05",
        "  Tracked by:",
        "    HSRP GigabitEthernet0/0 1",
    ])
    assert show(sim, "r1", "show track brief").splitlines()[1] == (
        "1     interface   GigabitEthernet0/1         line-protocol    Down  00:00:05")


# ---------------------------------------------------------------------------
# Mismatches
# ---------------------------------------------------------------------------

def test_an_authentication_mismatch_makes_both_routers_active():
    sim = lab([*PAIR[0], "standby 1 authentication md5 key-string ONE"],
              [*PAIR[1], "standby 1 authentication md5 key-string TWO"])
    sim.advance_time(40)
    assert (state(sim, "r1"), state(sim, "r2")) == ("Active", "Active")
    assert logs(sim, "BADAUTHRCVD")


def test_matching_authentication_keeps_one_active():
    sim = lab([*PAIR[0], "standby 1 authentication text SECRET"],
              [*PAIR[1], "standby 1 authentication text SECRET"])
    sim.advance_time(40)
    assert (state(sim, "r1"), state(sim, "r2")) == ("Active", "Standby")


def test_a_version_mismatch_keeps_the_routers_apart():
    sim = lab(PAIR[0], ["standby version 2", *PAIR[1]])
    sim.advance_time(40)
    assert (state(sim, "r1"), state(sim, "r2")) == ("Active", "Active")


def test_a_different_virtual_ip_is_logged_once():
    sim = lab(PAIR[0], ["standby 1 ip 192.168.1.253"])
    sim.advance_time(60)
    assert logs(sim, "DIFFVIP1") == [
        "R2 GigabitEthernet0/0 Grp 1 active routers virtual IP address 192.168.1.254 "
        "is different to the locally configured address 192.168.1.253"]


# ---------------------------------------------------------------------------
# Show output
# ---------------------------------------------------------------------------

def test_show_standby_brief():
    sim = lab(*PAIR)
    sim.advance_time(40)
    assert show(sim, "r1", "show standby brief") == "\n".join([
        "                     P indicates configured to preempt.",
        "                     |",
        "Interface   Grp  Pri P State   Active          Standby         Virtual IP",
        "Gi0/0       1    110 P Active  local           192.168.1.2     192.168.1.254",
    ])
    assert show(sim, "r2", "show standby brief").splitlines()[-1] == (
        "Gi0/0       1    100   Standby 192.168.1.1     local           192.168.1.254")


def test_show_standby_detail():
    sim = lab(*PAIR)
    sim.advance_time(40)
    out = show(sim, "r2", "show standby gi0/0 1").splitlines()
    assert out[0] == "GigabitEthernet0/0 - Group 1"
    assert out[1] == "  State is Standby"
    assert out[3] == "  Virtual IP address is 192.168.1.254"
    assert out[4] == "  Active virtual MAC address is 0000.0c07.ac01"
    assert out[5] == "    Local virtual MAC address is 0000.0c07.ac01 (v1 default)"
    assert out[6] == "  Hello time 3 sec, hold time 10 sec"
    assert "  Preemption disabled" in out
    assert any(l.startswith("  Active router is 192.168.1.1, priority 110 (expires in ") for l in out)
    assert "  Standby router is local" in out
    assert "  Priority 100 (default 100)" in out
    assert out[-1] == '  Group name is "hsrp-Gi0/0-1" (default)'


def test_version_2_uses_its_own_virtual_mac_and_group_numbers_up_to_4095():
    sim = lab(["standby version 2", "standby 1000 ip 192.168.1.254"], [])
    out = show(sim, "r1", "show standby").splitlines()
    assert out[0] == "GigabitEthernet0/0 - Group 1000 (version 2)"
    assert "    Local virtual MAC address is 0000.0c9f.f3e8 (v2 default)" in out


def test_hellos_appear_in_the_trace_and_survive_serialisation():
    sim = lab(*PAIR)
    sim.advance_time(40)
    n = sim.trace_total
    sim.advance_time(3)
    events, _ = sim.trace_since(n)
    hellos = [e for e in events if type(e).__name__ == "FrameTransmit" and e.device_id != "sw1"
              and isinstance(getattr(e.frame.payload, "payload", None), HSRPMessage)]
    assert {e.device_id for e in hellos} == {"r1", "r2"}
    active = next(e for e in hellos if e.device_id == "r1").frame
    assert active.src_mac.value == "00:00:0c:07:ac:01"
    assert str(active.payload.dst) == "224.0.0.2"
    msg = active.payload.payload
    assert (msg.state, msg.priority, str(msg.vip)) == ("Active", 110, "192.168.1.254")
    again = trace_from_json(trace_to_json(events))
    assert [e.frame.payload.payload for e in again if type(e).__name__ == "FrameTransmit"
            and e.device_id != "sw1" and isinstance(getattr(e.frame.payload, "payload", None), HSRPMessage)
            ] == [replace(e.frame.payload.payload, auth="") for e in hellos], "all but the key"
    assert hellos[0].frame.payload.payload.auth == "cisco", "the IOS default key stays on the device"


def test_the_same_lab_gives_the_same_log():
    a, b = lab(*PAIR), lab(*PAIR)
    for sim in (a, b):
        sim.advance_time(40)
        conf(sim, "r1", "interface gi0/0", "shutdown")
        sim.advance_time(20)
    assert [(e.hostname, e.message) for e in a.syslog] == [(e.hostname, e.message) for e in b.syslog]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def test_cli_errors_as_ios_prints_them():
    sim = lab()
    s = cli(sim, "r1")
    for line in ("configure terminal", "interface gi0/0"):
        s.execute(line)
    assert s.execute("standby 1 ip 10.9.9.9") == "% Warning: address is not within a subnet on this interface"
    assert s.execute("standby 1 ip 192.168.1.1") == "% Address cannot equal interface IP address."
    assert s.execute("standby 1 ip 192.168.1.254") == ""
    assert s.execute("standby 2 ip 192.168.1.254") == "% Address 192.168.1.254 in group 1 already assigned"
    assert s.execute("standby 1 timers 5 3") == "% Hold time must be greater than hello time"
    assert s.execute("standby 1 priority") == "% Incomplete command."
    assert "% Invalid input" in s.execute("standby 256 ip")
    assert s.execute("standby 1 ipv6 autoconfig") == "% Group 1 is an IPv4 group"
    # The rejected command left no group 2 behind.
    assert "standby 2" not in show(sim, "r1", "show running-config")


def test_question_mark_help():
    sim = lab()
    s = cli(sim, "r1")
    for line in ("configure terminal", "interface gi0/0"):
        s.execute(line)
    assert s.execute("standby 1 timers ?") == "\n".join([
        "  <1-254>  Hello interval in seconds",
        "  msec     Specify hello interval in milliseconds",
    ])
    assert s.execute("standby 1 ip ?") == "\n".join([
        "  A.B.C.D  Virtual IP address",
        "  <cr>",
    ])
    assert "  version         HSRP version" in s.execute("standby ?").splitlines()


def test_running_config_lines_load_back_the_same():
    lines = ["standby version 2", "standby 1 ip 192.168.1.254", "standby 1 ip 192.168.1.250 secondary",
             "standby 1 timers msec 500 2", "standby 1 priority 120", "standby 1 preempt delay minimum 30",
             "standby 1 authentication md5 key-string KEY1", "standby 1 name GATEWAY",
             "standby 1 track 7 decrement 25", "standby 0 ip 192.168.1.253"]
    sim = lab(["track 7 interface gi0/1 line-protocol", "exit", "interface gi0/0", *lines])
    block = show(sim, "r1", "show running-config interface gi0/0").splitlines()
    assert block[block.index("interface GigabitEthernet0/0") + 1:-2] == [
        " ip address 192.168.1.1 255.255.255.0",
        " standby version 2",
        " standby ip 192.168.1.253",
        " standby 1 ip 192.168.1.254",
        " standby 1 ip 192.168.1.250 secondary",
        " standby 1 timers msec 500 2",
        " standby 1 priority 120",
        " standby 1 preempt delay minimum 30",
        " standby 1 authentication md5 key-string KEY1",
        " standby 1 name GATEWAY",
        " standby 1 track 7 decrement 25",
    ]
    assert "track 7 interface GigabitEthernet0/1 line-protocol" in show(sim, "r1", "show running-config").splitlines()
    full = show(sim, "r1", "show running-config")
    fresh = lab()
    conf(fresh, "r1", "track 7 interface gi0/1 line-protocol", "exit", "interface gi0/0",
         *[l.strip() for l in block if l.startswith(" standby")])
    assert show(fresh, "r1", "show running-config") == full


def test_no_standby_removes_the_group_and_the_peer_takes_over():
    sim = lab(*PAIR)
    sim.advance_time(40)
    conf(sim, "r1", "interface gi0/0", "no standby 1")
    sim.advance_time(1)
    assert state(sim, "r2") == "Active"
    assert "standby" not in show(sim, "r1", "show running-config interface gi0/0")
    assert show(sim, "r1", "show standby") == ""


def test_hsrp_on_multilayer_switch_svis():
    sim = build([], [("ms1:Te1/0/1", "sw1:Fa0/7"), ("ms2:Te1/0/1", "sw1:Fa0/8"), ("pc1:eth0", "sw1:Fa0/1")],
                switches=["sw1"], l3_switches=["ms1", "ms2"], hosts=[HOSTS[0]])
    for name, ip, prio in (("ms1", "192.168.1.1", "110"), ("ms2", "192.168.1.2", "100")):
        conf(sim, name, "ip routing", "vlan 10", "exit", "interface te1/0/1", "switchport mode access",
             "switchport access vlan 10", "interface vlan 10", f"ip address {ip} 255.255.255.0",
             "standby 1 ip 192.168.1.254", f"standby 1 priority {prio}", "no shutdown")
    conf(sim, "sw1", "interface range fa0/1 - 8", "switchport mode access")
    sim.advance_time(40)
    assert (state(sim, "ms1", iface="Vlan10"), state(sim, "ms2", iface="Vlan10")) == ("Active", "Standby")
    assert ping(sim, "pc1", "192.168.1.254").startswith("Success rate is 100 percent")
    # GLBP is not offered on Catalyst switches.
    s = cli(sim, "ms1")
    s.execute("configure terminal")
    s.execute("interface vlan 10")
    assert "glbp" not in s.execute("?")
    # A switchport cannot run a group.
    s.execute("interface te1/0/1")
    assert "% Invalid input" in s.execute("standby 1 ip 192.168.1.254")


def test_a_layer_2_switch_has_no_fhrp_commands():
    sim = lab()
    s = cli(sim, "sw1")
    s.execute("configure terminal")
    assert "track" not in s.execute("?")
    assert "standby" not in s.execute("show ?")


def test_snapshot_reload_keeps_the_configuration_and_restarts_the_election():
    sim = lab(*PAIR)
    sim.advance_time(40)
    snap = sim.capture_device("r1")
    sim.load_device("r1", snap)
    assert state(sim, "r1") in ("Init", "Listen")
    assert "standby 1 priority 110" in show(sim, "r1", "show running-config")
    sim.advance_time(40)
    assert state(sim, "r1") == "Active"


def test_hsrp_on_router_on_a_stick_subinterfaces():
    sim = build(["r1", "r2"], [("pc1:eth0", "sw1:Fa0/1"), ("sw1:Fa0/7", "r1:Gi0/0"), ("sw1:Fa0/8", "r2:Gi0/0")],
                switches=["sw1"], hosts=[("pc1", "192.168.10.10/24", "192.168.10.254")])
    conf(sim, "sw1", "vlan 10", "exit", "interface fa0/1", "switchport mode access", "switchport access vlan 10",
         "interface range fa0/7 - 8", "switchport mode trunk")
    for r, ip, prio in (("r1", "192.168.10.1", "110"), ("r2", "192.168.10.2", "100")):
        conf(sim, r, "interface gi0/0", "no shutdown", "interface gi0/0.10", "encapsulation dot1Q 10",
             f"ip address {ip} 255.255.255.0", "standby 10 ip 192.168.10.254", f"standby 10 priority {prio}")
    sim.advance_time(40)
    assert (state(sim, "r1", 10, "Gi0/0.10"), state(sim, "r2", 10, "Gi0/0.10")) == ("Active", "Standby")
    conf(sim, "r1", "interface gi0/0.10", "shutdown")
    sim.advance_time(1)
    assert state(sim, "r2", 10, "Gi0/0.10") == "Active"
    assert ping(sim, "pc1", "192.168.10.254").startswith("Success rate is 100 percent")

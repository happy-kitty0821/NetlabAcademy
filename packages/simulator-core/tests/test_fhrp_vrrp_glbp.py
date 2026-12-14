"""VRRP (v2 and v3) and GLBP on the lab of tests/test_fhrp_hsrp.py."""

from __future__ import annotations

from simulator_core.frames import GLBPMessage, VRRPMessage

from tests.test_fhrp_hsrp import arp, lab, ping, state
from tests.test_ospf import cli, conf, logs, show


def xe(sim, *devs):
    for dev in devs:
        sim.topology.devices[dev].platform = "ISR4331"


# ---------------------------------------------------------------------------
# VRRPv2
# ---------------------------------------------------------------------------

VRRP = (["vrrp 1 ip 192.168.1.254", "vrrp 1 priority 110"], ["vrrp 1 ip 192.168.1.254"])


def test_vrrp_elects_a_master_and_preempts_by_default():
    sim = lab(*VRRP)
    sim.advance_time(10)
    assert (state(sim, "r1", proto="vrrp"), state(sim, "r2", proto="vrrp")) == ("Master", "Backup")
    assert logs(sim, "STATECHANGE") == [
        "R1 Gi0/0 Grp 1 state Init -> Backup",
        "R2 Gi0/0 Grp 1 state Init -> Backup",
        "R1 Gi0/0 Grp 1 state Backup -> Master",
    ]
    assert ping(sim, "pc1", "3.3.3.3").startswith("Success rate is 100 percent")
    assert "192.168.1.254         0000.5e00.0101        dynamic" in arp(sim, "pc1")


def test_vrrp_backup_takes_over_after_the_master_down_interval():
    sim = lab(*VRRP)
    sim.advance_time(10)
    sim.set_device_offline("r1", True)
    sim.advance_time(3)
    assert state(sim, "r2", proto="vrrp") == "Backup"
    sim.advance_time(1)
    assert state(sim, "r2", proto="vrrp") == "Master"
    assert ping(sim, "pc1", "3.3.3.3").startswith("Success rate is 100 percent")
    sim.set_device_offline("r1", False)
    sim.advance_time(10)
    assert (state(sim, "r1", proto="vrrp"), state(sim, "r2", proto="vrrp")) == ("Master", "Backup")


def test_no_preempt_leaves_the_new_master_in_place():
    sim = lab([*VRRP[0], "no vrrp 1 preempt"], VRRP[1])
    sim.advance_time(10)
    sim.set_device_offline("r1", True)
    sim.advance_time(5)
    sim.set_device_offline("r1", False)
    sim.advance_time(10)
    assert (state(sim, "r1", proto="vrrp"), state(sim, "r2", proto="vrrp")) == ("Backup", "Master")
    assert " no vrrp 1 preempt" in show(sim, "r1", "show running-config interface gi0/0").splitlines()


def test_the_address_owner_has_priority_255_and_always_wins():
    sim = lab(["vrrp 1 ip 192.168.1.2"], ["vrrp 1 ip 192.168.1.2"])
    sim.advance_time(10)
    assert state(sim, "r2", proto="vrrp") == "Master"
    assert show(sim, "r2", "show vrrp brief").splitlines()[1] == (
        "Gi0/0              1   255 3003  Y   Y   Master  192.168.1.2     192.168.1.2")


def test_vrrp_tracking_and_show_vrrp():
    sim = lab(["track 1 interface gi0/1 line-protocol", "exit", "interface gi0/0", *VRRP[0],
               "vrrp 1 track 1 decrement 20"], VRRP[1])
    sim.advance_time(10)
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(5)
    assert (state(sim, "r1", proto="vrrp"), state(sim, "r2", proto="vrrp")) == ("Backup", "Master")
    out = show(sim, "r1", "show vrrp").splitlines()
    assert out[:7] == [
        "GigabitEthernet0/0 - Group 1",
        "  State is Backup",
        "  Virtual IP address is 192.168.1.254",
        "  Virtual MAC address is 0000.5e00.0101",
        "  Advertisement interval is 1.000 sec",
        "  Preemption enabled",
        "  Priority is 90",
    ]
    assert "    Track object 1 state Down decrement 20" in out
    assert "  Master Router is 192.168.1.2, priority is 100" in out
    assert "Tracked by:" in show(sim, "r1", "show track 1")
    assert "    VRRPv2 GigabitEthernet0/0 1" in show(sim, "r1", "show track 1").splitlines()


def test_vrrp_authentication_mismatch_is_logged_and_both_become_master():
    sim = lab([*VRRP[0], "vrrp 1 authentication text ONE"], [*VRRP[1], "vrrp 1 authentication text TWO"])
    sim.advance_time(10)
    assert (state(sim, "r1", proto="vrrp"), state(sim, "r2", proto="vrrp")) == ("Master", "Master")
    assert logs(sim, "BADAUTH")


def test_vrrp_advertisements_use_protocol_112_to_224_0_0_18():
    sim = lab(*VRRP)
    sim.advance_time(10)
    n = sim.trace_total
    sim.advance_time(1)
    events, _ = sim.trace_since(n)
    adverts = [e.frame for e in events if type(e).__name__ == "FrameTransmit" and e.device_id == "r1"
               and isinstance(getattr(e.frame.payload, "payload", None), VRRPMessage)]
    assert adverts
    packet = adverts[0].payload
    assert (str(packet.dst), packet.protocol, packet.ttl) == ("224.0.0.18", 112, 255)
    assert adverts[0].src_mac.value == "00:00:5e:00:01:01"


def test_vrrp_running_config():
    sim = lab(["vrrp 5 description Gateway", "vrrp 5 ip 192.168.1.254", "vrrp 5 ip 192.168.1.250 secondary",
               "vrrp 5 timers advertise 3", "vrrp 5 priority 120", "vrrp 5 authentication text KEY"])
    block = show(sim, "r1", "show running-config interface gi0/0").splitlines()
    assert block[block.index("interface GigabitEthernet0/0") + 2:-2] == [
        " vrrp 5 description Gateway",
        " vrrp 5 ip 192.168.1.254",
        " vrrp 5 ip 192.168.1.250 secondary",
        " vrrp 5 timers advertise 3",
        " vrrp 5 priority 120",
        " vrrp 5 authentication text KEY",
    ]


# ---------------------------------------------------------------------------
# VRRPv3 (IOS XE)
# ---------------------------------------------------------------------------

def test_vrrpv3_needs_ios_xe_and_fhrp_version_vrrp_v3():
    sim = lab()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    assert "fhrp" not in s.execute("?")              # ISR 2911: VRRPv2 only
    xe(sim, "r1")
    s = cli(sim, "r1")
    s.execute("configure terminal")
    s.execute("interface gi0/0")
    assert "% Invalid input" in s.execute("vrrp 1 address-family ipv4")
    s.execute("vrrp 1 ip 192.168.1.254")
    s.execute("exit")
    assert s.execute("fhrp version vrrp v3") == "% Please remove all VRRPv2 groups first"
    s.execute("interface gi0/0")
    s.execute("no vrrp 1")
    s.execute("exit")
    assert s.execute("fhrp version vrrp v3") == ""
    s.execute("interface gi0/0")
    assert "% Invalid input" in s.execute("vrrp 1 ip 192.168.1.254")
    assert s.execute("vrrp 1 address-family ipv4") == ""
    assert s.prompt() == "R1(config-if-vrrp)#"
    assert s.execute("address 192.168.1.254 primary") == ""
    s.execute("exit-vrrp")
    assert s.prompt() == "R1(config-if)#"


def test_vrrpv3_election_show_and_running_config():
    sim = lab()
    xe(sim, "r1", "r2")
    conf(sim, "r1", "fhrp version vrrp v3", "interface gi0/0", "vrrp 1 address-family ipv4",
         "address 192.168.1.254 primary", "priority 120", "timers advertise 500", "exit-vrrp")
    conf(sim, "r2", "fhrp version vrrp v3", "interface gi0/0", "vrrp 1 address-family ipv4",
         "address 192.168.1.254", "exit-vrrp")
    sim.advance_time(10)
    assert (state(sim, "r1", proto="vrrp"), state(sim, "r2", proto="vrrp")) == ("Master", "Backup")
    assert "R1 GigabitEthernet0/0 IPv4 group 1 state BACKUP -> MASTER" in logs(sim, "STATE")
    out = show(sim, "r1", "show vrrp").splitlines()
    assert out[:2] == ["GigabitEthernet0/0 - Group 1 - Address-Family IPv4", "  State is MASTER"]
    assert "  Virtual MAC address is 0000.5E00.0101" in out
    assert "  Advertise time 500 msec" in out
    assert show(sim, "r2", "show vrrp brief").splitlines()[1] == (
        "  Gi0/0                1 IPv4 100     0  N   Y  BACKUP  192.168.1.1 192.168.1.254")
    run = show(sim, "r1", "show running-config").splitlines()
    assert "fhrp version vrrp v3" in run
    i = run.index(" vrrp 1 address-family ipv4")
    assert run[i:i + 5] == [" vrrp 1 address-family ipv4", "  address 192.168.1.254 primary",
                            "  timers advertise 500", "  priority 120", "  exit-vrrp"]
    assert ping(sim, "pc1", "3.3.3.3").startswith("Success rate is 100 percent")


# ---------------------------------------------------------------------------
# GLBP
# ---------------------------------------------------------------------------

GLBP = (["glbp 1 ip 192.168.1.254", "glbp 1 priority 110"], ["glbp 1 ip"])


def test_glbp_elects_avg_and_shares_the_load_across_both_routers():
    sim = lab(*GLBP)
    sim.advance_time(60)
    assert (state(sim, "r1", proto="glbp"), state(sim, "r2", proto="glbp")) == ("Active", "Standby")
    assert ping(sim, "pc1", "3.3.3.3").startswith("Success rate is 100 percent")
    assert ping(sim, "pc2", "3.3.3.3").startswith("Success rate is 100 percent")
    assert "192.168.1.254         0007.b400.0101        dynamic" in arp(sim, "pc1")
    assert "192.168.1.254         0007.b400.0102        dynamic" in arp(sim, "pc2")
    assert show(sim, "r1", "show glbp brief") == "\n".join([
        "Interface   Grp  Fwd Pri State    Address         Active router   Standby router",
        "Gi0/0       1    -   110 Active   192.168.1.254   local           192.168.1.2",
        "Gi0/0       1    1   -   Active   0007.b400.0101  local           -",
        "Gi0/0       1    2   -   Listen   0007.b400.0102  192.168.1.2     -",
    ])


def test_glbp_avf_takes_over_a_dead_routers_forwarder():
    sim = lab(*GLBP)
    sim.advance_time(60)
    ping(sim, "pc2", "3.3.3.3")
    sim.set_device_offline("r2", True)
    sim.advance_time(11)
    assert show(sim, "r1", "show glbp brief").splitlines()[-1] == (
        "Gi0/0       1    2   -   Active   0007.b400.0102  local           -")
    assert ping(sim, "pc2", "3.3.3.3").startswith("Success rate is 100 percent")
    assert any("Fwd 2 state Listen -> Active" in l for l in logs(sim, "FWDSTATECHANGE"))


def test_glbp_hellos_go_to_224_0_0_102_from_the_burned_in_mac():
    sim = lab(*GLBP)
    sim.advance_time(60)
    n = sim.trace_total
    sim.advance_time(3)
    events, _ = sim.trace_since(n)
    hellos = [e.frame for e in events if type(e).__name__ == "FrameTransmit" and e.device_id == "r1"
              and isinstance(getattr(e.frame.payload, "payload", None), GLBPMessage)]
    assert hellos
    assert str(hellos[0].payload.dst) == "224.0.0.102"
    assert hellos[0].src_mac == sim.topology.devices["r1"].interfaces["Gi0/0"].mac


def test_glbp_weighting_thresholds_and_running_config():
    sim = lab(["track 1 interface gi0/1 line-protocol", "exit", "interface gi0/0", *GLBP[0],
               "glbp 1 weighting 110 lower 95 upper 105", "glbp 1 weighting track 1 decrement 20",
               "glbp 1 load-balancing weighted", "glbp 1 preempt", "glbp 1 name GW"], GLBP[1])
    block = show(sim, "r1", "show running-config interface gi0/0").splitlines()
    assert block[block.index("interface GigabitEthernet0/0") + 2:-2] == [
        " glbp 1 ip 192.168.1.254",
        " glbp 1 priority 110",
        " glbp 1 preempt",
        " glbp 1 weighting 110 lower 95 upper 105",
        " glbp 1 load-balancing weighted",
        " glbp 1 name GW",
        " glbp 1 weighting track 1 decrement 20",
    ]
    sim.advance_time(60)
    conf(sim, "r1", "interface gi0/1", "shutdown")
    sim.advance_time(5)
    out = show(sim, "r1", "show glbp").splitlines()
    assert "  Weighting 90 (configured 110), thresholds: lower 95, upper 105" in out
    # Below the lower threshold R1 gives up forwarding: R2 forwards for both.
    assert show(sim, "r2", "show glbp brief").splitlines()[2:] == [
        "Gi0/0       1    1   -   Active   0007.b400.0101  local           -",
        "Gi0/0       1    2   -   Active   0007.b400.0102  local           -",
    ]


def test_glbp_errors():
    sim = lab()
    s = cli(sim, "r1")
    s.execute("configure terminal")
    s.execute("interface gi0/0")
    assert s.execute("glbp 1 weighting 100 lower 120") == "% Lower threshold must be less than maximum weighting"
    assert s.execute("glbp 1 timers 5 2") == "% Hold time must be greater than hello time"
    assert "% Invalid input" in s.execute("glbp 1024 ip")

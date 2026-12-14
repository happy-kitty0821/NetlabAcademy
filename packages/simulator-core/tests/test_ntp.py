"""
Device clocks and NTP (l3/ntp.py, cli/ntp.py): the unset IOS clock, clock
set and timezones, ntp master / server / source, polling on lab time,
synchronisation and losing it, show clock / show ntp, log timestamps.

The lab: PC1 and PC2 on SW1 with R1 (192.168.1.1) and R2 (192.168.1.2); R1
and R2 both reach R3 (10.0.13.3 / 10.0.23.3, Loopback0 3.3.3.3).
"""

from __future__ import annotations

from simulator_core.frames import NTPMessage
from simulator_core.serialisation import trace_from_json, trace_to_json

from tests.test_fhrp_hsrp import lab
from tests.test_ospf import cli, conf, logs, show


def synced(sim, dev) -> bool:
    return show(sim, dev, "show ntp status").startswith("Clock is synchronized")


def master_and_client(*r2_extra):
    sim = lab()
    conf(sim, "r1", "ntp master 4")
    conf(sim, "r2", "ntp server 192.168.1.1", *r2_extra)
    return sim


# ---------------------------------------------------------------------------
# The clock
# ---------------------------------------------------------------------------

def test_the_unset_clock_starts_on_1_march_1993_and_runs_on_lab_time():
    sim = lab()
    sim.advance_time(30)
    assert show(sim, "r1", "show clock") == "*00:00:30.000 UTC Mon Mar 1 1993"
    sim.advance_time(3600)
    assert show(sim, "r1", "show clock") == "*01:00:30.000 UTC Mon Mar 1 1993"
    assert show(sim, "r1", "show clock detail") == ("*01:00:30.000 UTC Mon Mar 1 1993\n"
                                                    "No time source")


def test_clock_set_and_timezone():
    sim = lab()
    s = cli(sim, "r1")
    assert s.execute("clock set 14:30:00 15 January 2026") == ""
    assert s.execute("show clock") == "14:30:00.000 UTC Thu Jan 15 2026"
    assert s.execute("show clock detail").endswith("Time source is user configuration")
    sim.advance_time(90)
    assert s.execute("show clock") == "14:31:30.000 UTC Thu Jan 15 2026"
    s.execute("configure terminal")
    s.execute("clock timezone IST 5 30")
    s.execute("end")
    assert s.execute("show clock") == "20:01:30.000 IST Thu Jan 15 2026"
    # clock set takes local time.
    s.execute("clock set 09:00:00 Feb 2 2026")
    assert s.execute("show clock") == "09:00:00.000 IST Mon Feb 2 2026"
    assert "clock timezone IST 5 30" in s.execute("show running-config")


def test_clock_set_rejects_bad_dates():
    sim = lab()
    s = cli(sim, "r1")
    assert "% Invalid input" in s.execute("clock set 25:00:00 1 Jan 2026")
    assert s.execute("clock set 10:00:00 31 Feb 2026") == "% Invalid date."
    assert s.execute("clock set 10:00:00") == "% Incomplete command."
    assert show(sim, "r1", "show clock").startswith("*")


def test_reload_forgets_the_clock():
    sim = lab()
    cli(sim, "r1").execute("clock set 14:30:00 15 January 2026")
    sim.load_device("r1", sim.capture_device("r1"))
    assert show(sim, "r1", "show clock").endswith("Mar 1 1993")


def test_log_lines_carry_the_device_clock():
    sim = lab()
    sim.advance_time(5)
    cli(sim, "r1").execute("clock set 14:30:00 15 January 2026")
    conf(sim, "r1", "interface loopback 1")
    lines = show(sim, "r1", "show logging").splitlines()
    assert lines[-1].startswith("Jan 15 14:30:00.000: %")
    assert any(line.startswith("*Mar  1 00:00:00.000: %SYS-5-CONFIG_I") for line in lines)
    assert "*tick" not in "\n".join(lines)
    conf(sim, "r1", "no service timestamps log datetime msec")
    conf(sim, "r1", "interface loopback 2")
    assert show(sim, "r1", "show logging").splitlines()[-1].startswith("%")


# ---------------------------------------------------------------------------
# NTP
# ---------------------------------------------------------------------------

def test_ntp_master_is_its_own_reference():
    sim = lab()
    conf(sim, "r1", "ntp master")
    assert show(sim, "r1", "show ntp status").splitlines()[0] == \
        "Clock is synchronized, stratum 8, reference is 127.127.1.1"
    assoc = show(sim, "r1", "show ntp associations").splitlines()
    assert assoc[2].startswith("*~127.127.1.1    .LOCL.            7")
    assert "ntp master" in show(sim, "r1", "show running-config")
    conf(sim, "r1", "ntp master 3")
    assert "stratum 3" in show(sim, "r1", "show ntp status")
    assert "ntp master 3" in show(sim, "r1", "show running-config")


def test_a_client_synchronises_after_two_good_replies():
    sim = master_and_client()
    cli(sim, "r1").execute("clock set 14:30:00 15 January 2026")
    sim.advance_time(1)
    assert not synced(sim, "r2")
    row = show(sim, "r2", "show ntp associations").splitlines()[2]
    assert row.startswith(" ~192.168.1.1    127.127.1.1       4") and " 1 " in row
    sim.advance_time(64)
    status = show(sim, "r2", "show ntp status").splitlines()
    assert status[0] == "Clock is synchronized, stratum 5, reference is 192.168.1.1"
    row = show(sim, "r2", "show ntp associations").splitlines()[2]
    assert row.startswith("*~192.168.1.1    127.127.1.1       4")
    assert show(sim, "r2", "show clock") == show(sim, "r1", "show clock")
    assert show(sim, "r2", "show clock detail").endswith("Time source is NTP")
    assert logs(sim, "PEERSYNC") == ["R2 NTP synced to peer 192.168.1.1"]


def test_ntp_runs_through_the_network_and_shows_in_the_trace():
    sim = lab()
    conf(sim, "r3", "ntp master 2")
    conf(sim, "r1", "ntp server 3.3.3.3")
    n = sim.trace_total
    sim.advance_time(70)
    events, _ = sim.trace_since(n)
    msgs = [(e.device_id, e.frame.payload.payload) for e in events
            if type(e).__name__ == "FrameTransmit"
            and isinstance(getattr(e.frame.payload, "payload", None), NTPMessage)]
    assert [(d, m.mode) for d, m in msgs][:2] == [("r1", "client"), ("r3", "server")]
    assert msgs[1][1].summary == "NTP Server, stratum 2"
    again = trace_from_json(trace_to_json(events))
    assert [e.frame.payload.payload for e in again if type(e).__name__ == "FrameTransmit"
            and isinstance(getattr(e.frame.payload, "payload", None), NTPMessage)] == \
        [m for _d, m in msgs]
    assert synced(sim, "r1")
    assert "stratum 3, reference is 3.3.3.3" in show(sim, "r1", "show ntp status")


def test_a_chain_of_clients_counts_strata():
    sim = lab()
    conf(sim, "r3", "ntp master 2")
    conf(sim, "r1", "ntp server 3.3.3.3")
    conf(sim, "r2", "ntp server 192.168.1.1")
    sim.advance_time(200)
    assert "stratum 3" in show(sim, "r1", "show ntp status")
    assert "stratum 4, reference is 192.168.1.1" in show(sim, "r2", "show ntp status")


def test_an_unsynchronised_server_is_not_followed():
    sim = lab()
    conf(sim, "r1", "ntp server 3.3.3.3")      # nobody answers for 3.3.3.3
    conf(sim, "r2", "ntp server 192.168.1.1")
    sim.advance_time(200)
    assert not synced(sim, "r2")
    row = show(sim, "r2", "show ntp associations").splitlines()[2]
    assert row.startswith(" ~192.168.1.1    .INIT.           16")


def test_no_ntp_service_means_no_answer():
    sim = lab()
    conf(sim, "r2", "ntp server 192.168.1.1")
    sim.advance_time(200)
    assert show(sim, "r2", "show ntp status").startswith(
        "Clock is unsynchronized, stratum 16, no reference clock")
    assert " 0 " in show(sim, "r2", "show ntp associations").splitlines()[2]


def test_an_acl_blocking_udp_123_stops_ntp():
    sim = master_and_client()
    conf(sim, "r1", "access-list 101 deny udp any any eq ntp",
         "access-list 101 permit ip any any", "interface gi0/0", "ip access-group 101 in")
    sim.advance_time(200)
    assert not synced(sim, "r2")


def test_losing_the_server_unsynchronises_after_eight_polls():
    sim = master_and_client()
    sim.advance_time(70)
    assert synced(sim, "r2")
    conf(sim, "r1", "no ntp master")
    sim.advance_time(64 * 4)
    assert synced(sim, "r2")                  # the reach register still has replies
    sim.advance_time(64 * 5)
    assert not synced(sim, "r2")
    assert logs(sim, "PEERUNREACH") == ["R2 Peer 192.168.1.1 is unreachable"]


def test_an_idle_lab_catches_up_without_replaying_every_poll():
    sim = master_and_client()
    sim.advance_time(70)
    n = sim.trace_total
    sim.advance_time(3600)
    events, _ = sim.trace_since(n)
    polls = [e for e in events if type(e).__name__ == "FrameTransmit" and e.device_id == "r2"
             and isinstance(getattr(e.frame.payload, "payload", None), NTPMessage)]
    assert len(polls) <= 2
    assert synced(sim, "r2")


def test_ntp_corrects_a_clock_set_by_hand():
    sim = master_and_client()
    sim.advance_time(70)
    cli(sim, "r2").execute("clock set 01:00:00 1 Jan 2000")
    sim.advance_time(140)
    assert show(sim, "r2", "show clock") == show(sim, "r1", "show clock")


def test_prefer_picks_the_server():
    sim = lab()
    conf(sim, "r1", "ntp master 6")
    conf(sim, "r3", "ntp master 3")
    conf(sim, "r2", "ntp server 10.0.23.3", "ntp server 192.168.1.1 prefer")
    sim.advance_time(200)
    assert "reference is 192.168.1.1" in show(sim, "r2", "show ntp status")
    run = show(sim, "r2", "show running-config")
    assert "ntp server 10.0.23.3\nntp server 192.168.1.1 prefer" in run


def test_ntp_source_sets_the_request_address():
    sim = lab()
    conf(sim, "r3", "ntp master 2")
    conf(sim, "r1", "interface loopback 0", "ip address 1.1.1.1 255.255.255.255", "exit",
         "ntp source loopback0", "ntp server 3.3.3.3")
    conf(sim, "r3", "ip route 1.1.1.1 255.255.255.255 10.0.13.1")
    n = sim.trace_total
    sim.advance_time(70)
    events, _ = sim.trace_since(n)
    request = next(e.frame.payload for e in events if type(e).__name__ == "FrameTransmit"
                   and e.device_id == "r1"
                   and isinstance(getattr(e.frame.payload, "payload", None), NTPMessage))
    assert str(request.src) == "1.1.1.1"
    assert synced(sim, "r1")
    assert "ntp source Loopback0" in show(sim, "r1", "show running-config")


def test_no_ntp_server_removes_the_association():
    sim = master_and_client()
    sim.advance_time(70)
    conf(sim, "r2", "no ntp server 192.168.1.1")
    sim.advance_time(1)
    assert "192.168.1.1" not in show(sim, "r2", "show ntp associations")
    assert "ntp server" not in show(sim, "r2", "show running-config")


def test_associations_detail():
    sim = master_and_client()
    sim.advance_time(70)
    out = show(sim, "r2", "show ntp associations detail")
    assert out.startswith("192.168.1.1 configured, ipv4, our_master, sane, valid, stratum 4")


def test_question_mark_help():
    sim = lab()
    s = cli(sim, "r1")
    assert "  clock" in s.execute("show ?")
    assert s.execute("show ntp ?").splitlines() == [
        "  associations  NTP associations", "  status        NTP status"]
    assert "  set  Set the time and date" in s.execute("clock ?")
    s.execute("configure terminal")
    assert "  master" in s.execute("ntp ?") and "  server" in s.execute("ntp ?")
    assert "  <1-15>  Stratum number" in s.execute("ntp master ?")


def test_the_same_lab_gives_the_same_clocks():
    def clocks():
        sim = lab()
        conf(sim, "r3", "ntp master 2")
        conf(sim, "r1", "ntp server 3.3.3.3")
        conf(sim, "r2", "ntp server 192.168.1.1")
        sim.advance_time(500)
        return [show(sim, d, "show ntp associations") + show(sim, d, "show clock")
                for d in ("r1", "r2", "r3")]
    assert clocks() == clocks()


def test_reset_clears_ntp():
    sim = master_and_client()
    sim.advance_time(70)
    assert synced(sim, "r2")
    sim.reset()
    # The configuration stays, the synchronisation does not.
    assert not synced(sim, "r2")

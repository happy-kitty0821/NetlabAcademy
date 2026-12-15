"""
File transfer (l3/file_transfer.py, l3/file_server.py, cli/file_transfer.py):
TFTP with transfer IDs, FTP with a passive data connection, SCP over the
SSH server of another router, flash files, and what a copy changes only
once the whole file arrived.

The lab (tests/test_aaa.py): PC1 (192.168.1.10) and the Server SRV
(192.168.1.100) on SW1 with R1 (192.168.1.1); R3 (10.0.13.3) behind R1.
"""

from __future__ import annotations

import json
from ipaddress import IPv4Address

from simulator_core.frames import FTPMessage, IPv4Packet, TCPSegment, TFTPMessage
from simulator_core.l3 import file_server as F
from simulator_core.l3 import tcp as T
from simulator_core.serialisation import trace_from_json, trace_to_json
from simulator_core.startup import apply_lab_state, lab_state

from tests.test_aaa import CON, KEY, TACACS, aaa_lab, server
from tests.test_ospf import cli, conf
from tests.test_ssh_telnet import SSH_READY

SRV = "192.168.1.100"
BACKUP = "ftpbackup"
BACKUP_PW = "Bk1Backup"


def lab(tftp=True, ftp=True, **extra):
    sim = aaa_lab()
    server(sim).configure({"files": {"tftp": tftp, "ftp": ftp, **extra,
                                     "accounts": [{"username": BACKUP, "password": BACKUP_PW}]}})
    return sim


def files(sim):
    return server(sim).files


def run(s, *lines) -> str:
    return "\n".join(s.execute(line) for line in lines)


def packets(sim, n) -> list[IPv4Packet]:
    """The IPv4 packets sent since trace event *n* (each hop once per send)."""
    events, _ = sim.trace_since(n)
    out = []
    for e in events:
        if type(e).__name__ == "FrameTransmit" and isinstance(e.frame.payload, IPv4Packet):
            out.append(e.frame.payload)
    return out


def tftp_msgs(sim, n) -> list[tuple]:
    """(src, dst, TFTPMessage) of TFTP packets, without the copies each hop makes."""
    seen, out = set(), []
    for p in packets(sim, n):
        if p.tftp is not None:
            key = (p.src, p.dst, p.tftp)
            if key not in seen:
                seen.add(key)
                out.append((p.src, p.dst, p.tftp))
    return out


def ftp_segments(sim, n) -> list[TCPSegment]:
    seen, out = set(), []
    for p in packets(sim, n):
        if p.tcp is not None and p.tcp.app in ("ftp", "ftp-data"):
            key = (p.src, p.dst, p.tcp)
            if key not in seen:
                seen.add(key)
                out.append(p.tcp)
    return out


def text_of(sim, dev) -> str:
    return cli(sim, dev)._running_config_text()


# ---------------------------------------------------------------------------
# TFTP
# ---------------------------------------------------------------------------

def test_backup_the_running_config_to_tftp():
    sim = lab()
    s = cli(sim, "r1")
    assert s.execute("copy running-config tftp:") == ""
    assert s.prompt() == "Address or name of remote host []? "
    s.execute(SRV)
    assert s.prompt() == "Destination filename [r1-confg]? "
    out = s.execute("")
    assert out.startswith("!!\n") and "bytes copied in" in out
    assert files(sim).file_text("r1-confg") == text_of(sim, "r1")
    rec = files(sim).log[-1]
    assert (rec.protocol, rec.client, rec.filename, rec.direction, rec.result) == \
        ("tftp", "192.168.1.1", "r1-confg", "upload", "ok")


def test_the_url_form_asks_only_for_the_destination_name():
    sim = lab()
    s = cli(sim, "r1")
    s.execute(f"copy running-config tftp://{SRV}/r1-backup")
    assert s.prompt() == "Destination filename [r1-backup]? "
    assert "bytes copied" in s.execute("")
    assert files(sim).file_text("r1-backup") is not None


def test_the_server_answers_from_its_own_transfer_id():
    sim = lab()
    files(sim).configure({"tftp": True, "files": [{"name": "big", "text": "x" * 1400}]})
    n = sim.trace_total
    s = cli(sim, "r3")
    run(s, f"copy tftp://{SRV}/big flash:", "")
    msgs = [m for _s, _d, m in tftp_msgs(sim, n)]
    rrq = msgs[0]
    assert rrq.op == "RRQ" and rrq.dst_port == 69
    client = rrq.src_port
    server_tid = msgs[1].src_port
    assert server_tid != 69                 # its own transfer ID (each device counts from 49152)
    for m in msgs[1:]:
        assert {m.src_port, m.dst_port} == {client, server_tid}
    data = [m for m in msgs if m.op == "DATA"]
    assert [(m.block, m.size) for m in data] == [(1, 512), (2, 512), (3, 376)]
    assert [m.block for m in msgs if m.op == "ACK"] == [1, 2, 3]


def test_a_multiple_of_512_ends_with_an_empty_block():
    sim = lab()
    files(sim).configure({"tftp": True, "files": [{"name": "even", "text": "y" * 1024}]})
    n = sim.trace_total
    run(cli(sim, "r3"), f"copy tftp://{SRV}/even flash:", "")
    data = [m for _s, _d, m in tftp_msgs(sim, n) if m.op == "DATA"]
    assert [(m.block, m.size) for m in data] == [(1, 512), (2, 512), (3, 0)]
    assert sim.topology.devices["r3"].config.flash_files["even"].text == "y" * 1024


def test_an_image_is_sent_in_summarised_consecutive_blocks():
    sim = lab()
    image = "c2960-lanbasek9-mz.150-2.SE4.bin"
    n = sim.trace_total
    out = run(cli(sim, "r3"), f"copy tftp://{SRV}/{image} flash:", "")
    assert "[OK - 11593728 bytes]" in out
    data = [m for _s, _d, m in tftp_msgs(sim, n) if m.op == "DATA"]
    assert len(data) <= F.MAX_PIECES + 1
    expect = 1
    for m in data:
        assert m.block == expect
        expect = max(m.block, m.last_block) + 1
    assert sum(m.size for m in data) == 11593728 and data[-1].size < 512
    f = sim.topology.devices["r3"].config.flash_files[image]
    assert (f.kind, f.size) == ("image", 11593728)


def test_tftp_error_codes():
    sim = lab()
    s = cli(sim, "r1")
    assert "(No such file or directory)" in run(s, f"copy tftp://{SRV}/missing flash:", "")
    # The running images on the server are read-only.
    out = run(s, "copy running-config tftp:", SRV, "c2960-lanbasek9-mz.150-2.SE4.bin")
    assert "(Permission denied)" in out
    files(sim).configure({"tftp": False})
    assert "(Permission denied)" in run(s, f"copy running-config tftp://{SRV}/r1", "")
    assert files(sim).log[-1].result == "TFTP is off"


def test_a_full_server_answers_disk_full():
    sim = lab()
    files(sim).configure({"tftp": True, "files": [{"name": f"f{i}", "text": "!"}
                                                   for i in range(F.MAX_FILES)]})
    out = run(cli(sim, "r1"), f"copy running-config tftp://{SRV}/one-more", "")
    assert "(No space left on device)" in out
    assert "one-more" not in files(sim).files


def test_a_packet_from_an_unknown_transfer_id_gets_error_5():
    sim = lab()
    r1 = sim._routers["r1"]
    n = sim.trace_total
    T.send(r1, None, IPv4Address(SRV),
           TFTPMessage(op="DATA", src_port=50123, dst_port=60000, block=1, size=3, chunk="abc"),
           protocol=IPv4Packet.PROTOCOL_UDP)
    sim.run()
    errors = [m for _s, _d, m in tftp_msgs(sim, n) if m.op == "ERROR"]
    assert errors and errors[0].error_code == TFTPMessage.UNKNOWN_TID
    assert errors[0].dst_port == 50123


def test_one_lost_reply_is_retransmitted(monkeypatch):
    sim = lab()
    real = F.receive_tftp
    dropped = []

    def lossy(sim_, host, pkt):
        if pkt.tftp.op == "RRQ" and not dropped:
            dropped.append(pkt)
            return
        real(sim_, host, pkt)
    monkeypatch.setattr(F, "receive_tftp", lossy)
    files(sim).configure({"tftp": True, "files": [{"name": "cfg", "text": "hostname X\n"}]})
    n = sim.trace_total
    out = run(cli(sim, "r1"), f"copy tftp://{SRV}/cfg flash:", "")
    assert "[OK - 11 bytes]" in out
    assert [m.op for _s, _d, m in tftp_msgs(sim, n)].count("RRQ") == 1      # same packet, sent twice
    assert sum(1 for p in packets(sim, n) if p.tftp is not None and p.tftp.op == "RRQ"
               and p.src == IPv4Address("192.168.1.1")) >= 2


def test_no_answer_times_out_after_one_retransmission():
    sim = lab()
    out = run(cli(sim, "r1"), "copy tftp://192.168.1.77/cfg flash:", "")
    assert "%Error opening tftp://192.168.1.77/cfg (Timed out)" in out
    assert sim.topology.devices["r1"].config.flash_files == {}


def test_a_pc_answers_port_unreachable():
    sim = lab()
    out = run(cli(sim, "r1"), "copy tftp://192.168.1.10/cfg flash:", "")
    assert "(Socket error)" in out


def test_an_acl_that_permits_only_port_69_breaks_tftp():
    sim = lab()
    conf(sim, "r1", f"access-list 120 permit udp any host {SRV} eq 69", "access-list 120 deny ip any any",
         "interface gi0/1", "ip access-group 120 in")
    out = run(cli(sim, "r3"), f"copy running-config tftp://{SRV}/r3-confg", "")
    # The request passes; R3's DATA to the server's transfer ID does not
    # (R1 answers it with an ICMP administratively prohibited).
    assert "%Error opening tftp://192.168.1.100/r3-confg (Socket error)" in out
    assert "r3-confg" not in files(sim).files


NAT = ("access-list 1 permit 10.0.13.0 0.0.0.255",
       "ip nat inside source list 1 interface gi0/0 overload",
       "interface gi0/1", "ip nat inside", "interface gi0/0", "ip nat outside", "exit")


def test_through_pat_the_client_keeps_one_port():
    sim = lab()
    conf(sim, "r1", *NAT)
    n = sim.trace_total
    out = run(cli(sim, "r3"), f"copy running-config tftp://{SRV}/r3-confg", "")
    assert "bytes copied" in out
    rec = files(sim).log[-1]
    assert (rec.client, rec.result) == ("192.168.1.1", "ok")
    ports = {m.src_port for src, d, m in tftp_msgs(sim, n) if str(d) == SRV and str(src) == "192.168.1.1"}
    assert len(ports) == 1


def test_a_switch_restores_its_config_from_tftp():
    sim = lab()
    conf(sim, "sw1", "interface vlan 1", "ip address 192.168.1.2 255.255.255.0", "no shutdown", "exit",
         "ip default-gateway 192.168.1.1")
    files(sim).configure({"tftp": True, "files": [{"name": "sw1-confg",
                                                    "text": "hostname SW1-RESTORED\nvlan 30\n name VOICE\n"}]})
    s = cli(sim, "sw1")
    out = run(s, f"copy tftp://{SRV}/sw1-confg running-config", "")
    assert "Loading sw1-confg from 192.168.1.100 (via Vlan1): !" in out
    assert s.prompt() == "SW1-RESTORED#"
    assert files(sim).log[-1].client == "192.168.1.2"


# ---------------------------------------------------------------------------
# FTP
# ---------------------------------------------------------------------------

def test_ftp_uses_a_control_and_a_passive_data_connection():
    sim = lab()
    conf(sim, "r1", f"ip ftp username {BACKUP}", f"ip ftp password {BACKUP_PW}")
    n = sim.trace_total
    out = run(cli(sim, "r1"), f"copy running-config ftp://{SRV}/r1-ftp", "")
    assert "Writing r1-ftp !" in out
    segs = ftp_segments(sim, n)
    control = [s for s in segs if s.app == "ftp"]
    data = [s for s in segs if s.app == "ftp-data"]
    assert {s.dst_port for s in control if s.flags == "SYN"} == {21}
    pasv = next(s.ftp for s in control if s.ftp is not None and s.ftp.code == 227)
    assert F.PASV_FIRST <= pasv.pasv_port <= F.PASV_LAST
    assert {s.dst_port for s in data if s.flags == "SYN"} == {pasv.pasv_port}
    summaries = [s.summary for s in control]
    assert any("FTP Request PASS ****" in x for x in summaries)
    assert files(sim).file_text("r1-ftp") == text_of(sim, "r1")
    # Everything is closed and released afterwards.
    assert files(sim).ftp == {} and files(sim).pasv == {}
    assert sim.get_host("srv").__dict__["tcp"].conns == {}
    assert sim._routers["r1"].__dict__["tcp"].conns == {}


def test_ftp_download_into_startup_config():
    sim = lab()
    files(sim).configure({"ftp": True, "accounts": [{"username": BACKUP, "password": BACKUP_PW}],
                          "files": [{"name": "r1-new", "text": "hostname R1-NEW\n"}]})
    s = cli(sim, "r1")
    out = run(s, f"copy ftp://{BACKUP}:{BACKUP_PW}@{SRV}/r1-new startup-config", "")
    assert "[OK - 16 bytes]\n[OK]" in out
    assert run(s, "show startup-config").endswith("hostname R1-NEW\n") or \
        "hostname R1-NEW" in run(s, "show startup-config")


def test_ftp_wrong_password_is_530_and_permission_denied():
    sim = lab()
    n = sim.trace_total
    out = run(cli(sim, "r1"), f"copy running-config ftp://{BACKUP}:nope@{SRV}/x", "")
    assert "%Error opening ftp://192.168.1.100/x (Permission denied)" in out
    assert any(s.ftp is not None and s.ftp.code == 530 for s in ftp_segments(sim, n))
    assert files(sim).log[-1].result == "login incorrect"


def test_ftp_off_resets_the_connection():
    sim = lab(ftp=False)
    out = run(cli(sim, "r1"), f"copy running-config ftp://{BACKUP}:{BACKUP_PW}@{SRV}/x", "")
    assert "(Connection refused)" in out


def test_anonymous_ftp_reads_but_cannot_write():
    sim = lab(anonymous=True)
    files(sim).configure({"ftp": True, "anonymous": True, "files": [{"name": "pub", "text": "!\n"}]})
    s = cli(sim, "r1")
    assert "[OK - 2 bytes]" in run(s, f"copy ftp://{SRV}/pub flash:", "")
    assert "(Permission denied)" in run(s, f"copy running-config ftp://{SRV}/r1", "")
    files(sim).configure({"ftp": True, "anonymous": False})
    assert "(Permission denied)" in run(s, f"copy ftp://{SRV}/pub flash:x", "")


def test_an_acl_on_the_data_port_fails_after_a_good_login_and_cleans_up():
    sim = lab()
    conf(sim, "r1", f"access-list 121 permit tcp any host {SRV} eq 21",
         "access-list 121 deny ip any any", "interface gi0/1", "ip access-group 121 in")
    n = sim.trace_total
    out = run(cli(sim, "r3"), f"copy running-config ftp://{BACKUP}:{BACKUP_PW}@{SRV}/r3", "")
    assert "%Error opening ftp://192.168.1.100/r3 (Timed out)" in out
    codes = [s.ftp.code for s in ftp_segments(sim, n) if s.ftp is not None and s.ftp.code]
    assert 230 in codes and 227 in codes
    assert "r3" not in files(sim).files
    assert files(sim).ftp == {} and files(sim).pasv == {}
    assert sim.get_host("srv").__dict__["tcp"].conns == {}
    assert sim._routers["r3"].__dict__["tcp"].conns == {}


def test_ftp_through_pat():
    sim = lab()
    conf(sim, "r1", *NAT)
    out = run(cli(sim, "r3"), f"copy running-config ftp://{BACKUP}:{BACKUP_PW}@{SRV}/r3", "")
    assert "Writing r3 !" in out
    assert files(sim).log[-1].client == "192.168.1.1"


def test_a_server_behind_static_nat_gets_its_227_translated():
    sim = lab()
    conf(sim, "r1", "ip nat inside source static 192.168.1.100 203.0.113.100",
         "interface gi0/0", "ip nat inside", "interface gi0/1", "ip nat outside", "exit")
    conf(sim, "r3", "ip route 203.0.113.0 255.255.255.0 10.0.13.1")
    files(sim).configure({"ftp": True, "accounts": [{"username": BACKUP, "password": BACKUP_PW}],
                          "files": [{"name": "cfg", "text": "hostname Z\n"}]})
    n = sim.trace_total
    out = run(cli(sim, "r3"), f"copy ftp://{BACKUP}:{BACKUP_PW}@203.0.113.100/cfg flash:", "")
    assert "[OK - 11 bytes]" in out
    seen = [str(p.tcp.ftp.pasv_address) for p in packets(sim, n)
            if p.tcp is not None and p.tcp.ftp is not None and p.tcp.ftp.code == 227]
    assert "192.168.1.100" in seen and "203.0.113.100" in seen    # before and after R1


# ---------------------------------------------------------------------------
# SCP over the other router's SSH server
# ---------------------------------------------------------------------------

SCP_SERVER = ("aaa new-model", CON[0], "aaa authentication login default local",
              "aaa authorization exec default local",
              "username admin privilege 15 secret Adm1nPass", "username low privilege 1 secret L0wPass",
              *CON[1:], "line vty 0 4", "transport input ssh", "exit", "ip scp server enable")


def scp_lab(*extra):
    sim = lab()
    conf(sim, "r3", *SSH_READY[:2], ok=False)
    conf(sim, "r3", *SCP_SERVER, *extra)
    return sim


def scp(sim, line, password, dev="r1"):
    s = cli(sim, dev)
    out = s.execute(line)
    while s.pending_input == "xfer" and s.prompt() != "Password: ":
        out += s.execute("")
    assert s.input_hidden
    return out + s.execute(password)


def test_scp_upload_and_download_free_the_vty():
    sim = scp_lab()
    out = scp(sim, "copy running-config scp://admin@10.0.13.3/r1-confg", "Adm1nPass")
    assert "Writing r1-confg !" in out
    r3 = sim.topology.devices["r3"].config
    assert r3.flash_files["r1-confg"].text == text_of(sim, "r1")
    out = scp(sim, "copy scp://admin@10.0.13.3/r1-confg flash:", "Adm1nPass")
    assert "[OK - " in out
    assert sim.topology.devices["r1"].config.flash_files["r1-confg"].text == r3.flash_files["r1-confg"].text
    assert T.state(sim._routers["r3"]).servers() == []
    assert sim._routers["r1"].__dict__["tcp"].conns == {}


def test_scp_into_the_other_routers_startup_config():
    sim = scp_lab()
    out = scp(sim, "copy running-config scp://admin@10.0.13.3/nvram:startup-config", "Adm1nPass")
    assert "bytes copied" in out
    assert "hostname R1" in sim.topology.devices["r3"].config.saved_configs["startup-config"].text


def test_scp_needs_privilege_15_and_the_right_password():
    sim = scp_lab()
    assert "(Permission denied)" in scp(sim, "copy running-config scp://low@10.0.13.3/x", "L0wPass")
    assert "(Permission denied)" in scp(sim, "copy running-config scp://admin@10.0.13.3/x", "nope")
    assert T.state(sim._routers["r3"]).total_failures == 1
    assert "x" not in sim.topology.devices["r3"].config.flash_files


def test_scp_needs_the_scp_server_and_exec_authorization():
    sim = scp_lab("no ip scp server enable")
    assert "(Permission denied)" in scp(sim, "copy running-config scp://admin@10.0.13.3/x", "Adm1nPass")
    sim = scp_lab("no aaa authorization exec default")
    assert "(Permission denied)" in scp(sim, "copy running-config scp://admin@10.0.13.3/x", "Adm1nPass")


def test_scp_respects_the_ssh_servers_refusals():
    # No RSA keys: no SSH server.
    sim = lab()
    conf(sim, "r3", *SCP_SERVER)
    assert "(Connection refused)" in scp(sim, "copy running-config scp://admin@10.0.13.3/x", "Adm1nPass")
    # transport input telnet only.
    sim = scp_lab("line vty 0 15", "transport input telnet", "exit")
    assert "(Connection refused)" in scp(sim, "copy running-config scp://admin@10.0.13.3/x", "Adm1nPass")
    # access-class: R1's address is not permitted.
    sim = scp_lab("access-list 5 permit 192.168.1.10", "line vty 0 15", "access-class 5 in", "exit")
    assert "(Connection refused)" in scp(sim, "copy running-config scp://admin@10.0.13.3/x", "Adm1nPass")
    # login block-for: quiet mode after a failed login.
    sim = scp_lab("login block-for 60 attempts 1 within 60")
    scp(sim, "copy running-config scp://admin@10.0.13.3/x", "nope")
    assert "(Connection refused)" in scp(sim, "copy running-config scp://admin@10.0.13.3/x", "Adm1nPass")


def test_scp_login_through_tacacs():
    sim = lab()
    server(sim).configure({"aaa": {"tacacs": True, "clients": [{"address": "10.0.13.3", "key": KEY}],
                                   "users": [{"username": "netadmin", "password": "Adm1nPass",
                                              "privilege": 15}]}})
    conf(sim, "r3", *SSH_READY[:2], ok=False)
    conf(sim, "r3", *TACACS, "aaa authentication login default group tacacs+ local",
         "aaa authorization exec default group tacacs+ local", "ip scp server enable")
    assert "Writing r1 !" in scp(sim, "copy running-config scp://netadmin@10.0.13.3/r1", "Adm1nPass")
    assert [r.kind for r in server(sim).aaa.log][:2] == ["authen", "author"]


# ---------------------------------------------------------------------------
# Flash
# ---------------------------------------------------------------------------

def test_existing_listings_are_unchanged():
    sim = lab()
    out = run(cli(sim, "r1"), "dir flash:")
    assert out.splitlines()[2].endswith("c2900-universalk9-mz.SPA.151-4.M4.bin")
    assert len(out.splitlines()) == 5
    s = cli(sim, "sw1")
    run(s, "write memory")
    names = [l.split()[-1] for l in run(s, "dir").splitlines()[2:-2]]
    assert names == sorted(["c2960-lanbasek9-mz.150-2.SE4.bin", "vlan.dat", "config.text"])


def test_router_flash_lists_copied_files_and_free_space():
    sim = lab()
    s = cli(sim, "r1")
    before = run(s, "show flash:").splitlines()[-1]
    out = run(s, "copy running-config flash:backup-confg", "")
    assert "bytes copied" in out
    listing = run(s, "dir")
    assert "backup-confg" in listing
    size = sim.topology.devices["r1"].config.flash_files["backup-confg"].length
    free = lambda line: int(line.split("(")[1].split()[0])    # noqa: E731
    assert free(before) - free(listing.splitlines()[-1]) == size


def test_the_running_image_cannot_be_replaced_or_deleted():
    sim = lab()
    s = cli(sim, "r1")
    image = "c2900-universalk9-mz.SPA.151-4.M4.bin"
    assert "(Permission denied)" in run(s, f"delete flash:{image}", "", "")
    files(sim).configure({"tftp": True, "files": [{"name": image, "kind": "image", "size": 5}]})
    out = run(s, f"copy tftp://{SRV}/{image} flash:", "", "")
    assert "(Permission denied)" in out


def test_delete_and_overwrite_ask_first():
    sim = lab()
    s = cli(sim, "r1")
    run(s, "copy running-config flash:keep", "")
    files(sim).configure({"tftp": True, "files": [{"name": "keep", "text": "NEW\n"}]})
    s.execute(f"copy tftp://{SRV}/keep flash:")
    s.execute("")
    assert "Do you want to over write? [confirm]" in s.prompt()
    s.execute("n")                                   # declined: nothing copied
    assert sim.topology.devices["r1"].config.flash_files["keep"].text != "NEW\n"
    run(s, f"copy tftp://{SRV}/keep flash:", "", "")
    assert sim.topology.devices["r1"].config.flash_files["keep"].text == "NEW\n"
    s.execute("delete flash:keep")
    assert s.prompt() == "Delete filename [keep]? "
    s.execute("")
    assert s.prompt() == "Delete flash0:/keep? [confirm]"
    s.execute("")
    assert "keep" not in sim.topology.devices["r1"].config.flash_files
    assert "(No such file or directory)" in run(s, "delete flash:keep", "", "")


def test_not_enough_space_writes_nothing():
    sim = lab()
    conf(sim, "sw1", "interface vlan 1", "ip address 192.168.1.2 255.255.255.0", "no shutdown")
    image = "cat9k_iosxe.17.06.04.SPA.bin"
    out = run(cli(sim, "sw1"), f"copy tftp://{SRV}/{image} flash:", "")
    assert f"%Error copying tftp://192.168.1.100/{image} (Not enough space on device)" in out
    assert sim.topology.devices["sw1"].config.flash_files == {}


def test_copy_flash_file_to_running_config_on_a_router():
    sim = lab()
    files(sim).configure({"tftp": True, "files": [{"name": "add", "text": "ip domain-name merged.lab\n"}]})
    s = cli(sim, "r1")
    run(s, f"copy tftp://{SRV}/add flash:", "")
    out = run(s, "copy flash:add running-config", "")
    assert "bytes copied" in out
    assert sim.topology.devices["r1"].config.ip_domain_name == "merged.lab"


def test_flash_files_and_server_files_survive_the_lab_state():
    sim = lab()
    s = cli(sim, "r1")
    run(s, "copy running-config flash:keep", "", f"copy running-config tftp://{SRV}/r1-confg", "")
    state_r1, state_srv = lab_state(sim, "r1"), lab_state(sim, "srv")
    assert state_r1["flash"][0]["name"] == "keep"
    assert state_srv["services"]["files"]["files"][0]["name"] == "r1-confg"
    assert BACKUP_PW not in json.dumps(state_srv)
    fresh = aaa_lab()
    assert apply_lab_state(fresh, "r1", state_r1) == []
    assert apply_lab_state(fresh, "srv", state_srv) == []
    assert fresh.topology.devices["r1"].config.flash_files["keep"].text == \
        sim.topology.devices["r1"].config.flash_files["keep"].text
    assert server(fresh).files.file_text("r1-confg") == files(sim).file_text("r1-confg")
    assert server(fresh).files.accounts[BACKUP].password_hash == F.password_hash(BACKUP_PW)
    # An older lab, saved before flash files existed.
    old = aaa_lab()
    assert apply_lab_state(old, "r1", {"startup_config": None, "config_register": 0x2102}) == []
    assert old.topology.devices["r1"].config.flash_files == {}


# ---------------------------------------------------------------------------
# Only a whole file changes anything
# ---------------------------------------------------------------------------

def test_a_broken_transfer_changes_nothing(monkeypatch):
    sim = lab()
    s = cli(sim, "r1")
    run(s, "write memory", "copy running-config flash:cfg", "")
    config = sim.topology.devices["r1"].config
    startup, flash, running = config.saved_configs["startup-config"].text, config.flash_files["cfg"].text, \
        text_of(sim, "r1")
    files(sim).configure({"tftp": True, "files": [{"name": "cfg", "text": "hostname BROKEN\n" + "!\n" * 600}]})
    real = F.receive_tftp

    def stalls(sim_, host, pkt):
        if pkt.tftp.op == "ACK" and pkt.tftp.block >= 1:
            return                                   # the server never sends block 2
        real(sim_, host, pkt)
    monkeypatch.setattr(F, "receive_tftp", stalls)
    for dest in ("startup-config", "running-config", "flash:"):
        out = run(s, f"copy tftp://{SRV}/cfg {dest}", "", "")
        assert "(Timed out)" in out
    config = sim.topology.devices["r1"].config
    assert config.saved_configs["startup-config"].text == startup
    assert config.flash_files["cfg"].text == flash
    assert text_of(sim, "r1") == running
    assert files(sim).tftp == {}


def test_running_config_merges_and_startup_config_is_replaced():
    sim = lab()
    conf(sim, "r1", "username keepme privilege 15 secret Keep1Pass")
    files(sim).configure({"tftp": True, "files": [{"name": "part", "text": "hostname MERGED\n"}]})
    s = cli(sim, "r1")
    run(s, f"copy tftp://{SRV}/part running-config", "")
    running = text_of(sim, "r1")
    assert "hostname MERGED" in running and "username keepme" in running
    run(s, f"copy tftp://{SRV}/part startup-config", "")
    assert sim.topology.devices["r1"].config.saved_configs["startup-config"].text == "hostname MERGED\n"


def test_invalid_lines_print_their_errors_and_the_rest_applies():
    sim = lab()
    files(sim).configure({"tftp": True, "files": [{"name": "mixed",
                                                    "text": "frobnicate the router\nip domain-name ok.lab\n"}]})
    out = run(cli(sim, "r1"), f"copy tftp://{SRV}/mixed running-config", "")
    assert "frobnicate the router: % Invalid input" in out
    assert sim.topology.devices["r1"].config.ip_domain_name == "ok.lab"


def test_a_merge_does_not_bring_up_shut_interfaces():
    sim = lab()
    files(sim).configure({"tftp": True, "files": [{"name": "if", "text": "interface Gi0/2\n description x\n"}]})
    conf(sim, "r1", "interface gi0/2", "shutdown")
    run(cli(sim, "r1"), f"copy tftp://{SRV}/if running-config", "")
    from simulator_core.types import InterfaceState
    assert sim.topology.devices["r1"].interfaces["Gi0/2"].admin_state != InterfaceState.UP


def test_a_copied_startup_config_is_read_at_the_next_boot():
    sim = lab()
    files(sim).configure({"tftp": True, "files": [{"name": "boot", "text": "hostname BOOTED\n"}]})
    s = cli(sim, "r1")
    run(s, f"copy tftp://{SRV}/boot startup-config", "")
    assert s.prompt() == "R1#"                       # not until the device boots
    run(s, "reload", "no", "", "", "")
    assert s.prompt() == "BOOTED>"
    assert sim.topology.devices["r1"].config.saved_configs["startup-config"].snapshot is not None


# ---------------------------------------------------------------------------
# Configuration, packets, trace
# ---------------------------------------------------------------------------

def test_ip_ftp_tftp_scp_commands_in_the_running_config():
    sim = lab()
    conf(sim, "r1", "ip ftp username backup", "ip ftp password Plain1Pw", "ip ftp source-interface gi0/0",
         "ip tftp source-interface gi0/1", "ip scp server enable")
    running = text_of(sim, "r1")
    for line in ("ip ftp username backup", "ip ftp password Plain1Pw", "ip ftp source-interface Gi0/0",
                 "ip tftp source-interface Gi0/1", "ip scp server enable"):
        assert line in running
    conf(sim, "r1", "service password-encryption")
    running = text_of(sim, "r1")
    assert "ip ftp password 7 " in running and "Plain1Pw" not in running
    seven = next(l for l in running.splitlines() if l.startswith("ip ftp password 7 "))
    conf(sim, "r1", "no ip ftp password", seven)
    assert sim.topology.devices["r1"].config.ftp_password == "Plain1Pw"
    conf(sim, "r1", "no ip ftp username", "no ip tftp source-interface", "no ip scp server enable")
    running = text_of(sim, "r1")
    assert "ip ftp username" not in running and "ip tftp" not in running and "ip scp" not in running


def test_the_source_interface_sets_the_address_the_server_sees():
    sim = lab()
    conf(sim, "r1", "interface loopback0", "ip address 1.1.1.1 255.255.255.255", "exit",
         "ip tftp source-interface loopback0")
    run(cli(sim, "r1"), f"copy running-config tftp://{SRV}/lo", "")
    assert files(sim).log[-1].client == "1.1.1.1"


def test_copy_help_lists_the_remote_file_systems():
    sim = lab()
    s = cli(sim, "r1")
    help_text = s.execute("copy ?")
    for word in ("tftp:", "ftp:", "scp:", "flash:", "running-config", "startup-config"):
        assert word in help_text
    assert "tftp:" in s.execute("copy running-config ?")


def test_no_password_or_file_text_in_the_trace_and_json_round_trips():
    sim = lab()
    conf(sim, "r1", "username secretuser privilege 15 secret Very5ecret")
    n = sim.trace_total
    s = cli(sim, "r1")
    run(s, f"copy running-config ftp://{BACKUP}:{BACKUP_PW}@{SRV}/r1", "",
        f"copy running-config tftp://{SRV}/r1t", "")
    events, _ = sim.trace_since(n)
    data = trace_to_json(events)
    blob = json.dumps(data)
    assert BACKUP_PW not in blob and "secretuser" not in blob and "hostname R1" not in blob
    assert "TFTP DATA block 1" in blob and "FTP Request PASS ****" in blob
    assert trace_to_json(trace_from_json(data)) == data
    assert all(BACKUP_PW not in h for h in s.history)
    assert any(f"ftp://{BACKUP}:****@{SRV}/r1" in h for h in s.history)
    assert BACKUP_PW not in json.dumps(server(sim).to_dict(0.0)["files"])


def test_the_same_transfer_twice_gives_the_same_trace():
    def once():
        sim = lab()
        n = sim.trace_total
        run(cli(sim, "r3"), f"copy running-config ftp://{BACKUP}:{BACKUP_PW}@{SRV}/r3", "",
            f"copy running-config tftp://{SRV}/r3t", "")
        data = trace_to_json(sim.trace_since(n)[0])
        for item in data:
            item.get("frame", {}).pop("frame_id", None)
        return json.dumps(data)
    assert once() == once()


def test_server_configure_validates_and_keeps_images():
    sim = lab()
    svc = files(sim)
    for bad in ({"accounts": [{"username": "anonymous", "password": "x"}]},
                {"accounts": [{"username": "a"}]},
                {"files": [{"name": "../etc", "text": ""}]},
                {"files": [{"name": "big", "text": "x" * (F.MAX_TEXT + 1)}]}):
        try:
            svc.configure(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    svc.configure({"tftp": True, "files": [{"name": "a", "text": "!"}]})
    assert "c2900-universalk9-mz.SPA.151-4.M4.bin" in svc.files and svc.files["a"].text == "!"
    assert svc.delete("a") and not svc.delete("c2900-universalk9-mz.SPA.151-4.M4.bin")
    assert svc.accounts == {}                            # accounts are replaced, not merged

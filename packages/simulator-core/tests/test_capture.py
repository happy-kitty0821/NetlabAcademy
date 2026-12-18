"""
tests.test_capture
------------------
The packet capture view (simulator_core/capture.py): every frame decoded
layer by layer with Wireshark's names, the flat field map display filters
use, realistic lengths, the lab time of each event, the text export, and
no password, key or credential anywhere in any of it.
"""

from __future__ import annotations

import json

import pytest

from simulator_core import capture
from simulator_core.cli import CLISession
from simulator_core.events import FrameDropped, FrameTransmit
from simulator_core.simulation import Simulation

from tests.test_aaa import KEY, RADIUS, TACACS, USERS, aaa_lab, telnet, telnet_ready
from tests.test_dns_server import net  # noqa: F401  (fixture)
from tests.test_file_transfer import BACKUP, BACKUP_PW, SRV
from tests.test_file_transfer import lab as ftp_lab
from tests.test_ospf import build, cli, conf, pair
from tests.test_server_services import lab  # noqa: F401  (fixture)
from tests.test_snmp import AUTH_PW, PRIV_PW, get, v2, v3
from tests.test_snmp import lab as snmp_lab
from tests.test_ssh_telnet import ready as ssh_ready
from tests.test_web_server import web  # noqa: F401  (fixture)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def decoded(sim: Simulation, proto: str | None = None, kind=FrameTransmit) -> list:
    """(event, dissection) for every *kind* frame event carrying *proto*."""
    out = []
    for e in sim.trace:
        if isinstance(e, kind):
            d = capture.dissect(e.frame)
            if proto is None or proto in d.fields:
                out.append((e, d))
    return out


def first(sim, proto, where=lambda d: True):
    for _e, d in decoded(sim, proto):
        if where(d):
            return d
    raise AssertionError(f"no {proto} frame")


def layer(d, field: str) -> dict:
    return next(L for L in d.layers if L["field"] == field)


def find(fields: list, label: str) -> str:
    """The value of the first field called *label*, searching nested fields."""
    for f in fields:
        if f["label"] == label:
            return f["value"]
        if f.get("children"):
            try:
                return find(f["children"], label)
            except KeyError:
                pass
    raise KeyError(label)


def everything(sim) -> str:
    """Every dissection of the trace, and its text export, as one string."""
    dumps, packets = [], []
    for n, (e, d) in enumerate(decoded(sim, kind=(FrameTransmit, FrameDropped)), start=1):
        dumps.append(json.dumps(d.to_dict()))
        packets.append({"no": n, "time": 0.0, "src": d.src, "dst": d.dst, "protocol": "x",
                        "length": d.length, "info": "", "layers": d.layers})
    return "\n".join(dumps) + capture.export_text(packets)


def pc(sim, dev="pc1") -> CLISession:
    return CLISession(device_id=dev, simulation=sim)


# ---------------------------------------------------------------------------
# Ethernet, ARP, IPv4, ICMP
# ---------------------------------------------------------------------------

def test_a_pc_ping_decodes_arp_and_icmp_with_wireshark_lengths():
    sim = aaa_lab()
    pc(sim).execute("ping 192.168.1.1")
    arp = first(sim, "arp", lambda d: d.fields["arp.opcode"] == [1])
    assert arp.length == 60, "42 bytes, padded to Ethernet's minimum"
    assert find(layer(arp, "eth")["fields"], "Destination").startswith("Broadcast")
    assert arp.fields["arp.dst.proto_ipv4"] == ["192.168.1.1"]
    assert [L["field"] for L in arp.layers] == ["eth", "arp"]

    echo = first(sim, "icmp", lambda d: d.fields["icmp.type"] == [8])
    assert echo.length == 74, "a Windows ping: 32 bytes of data"
    assert (echo.src, echo.dst) == ("192.168.1.10", "192.168.1.1")
    assert [L["field"] for L in echo.layers] == ["eth", "ip", "icmp"]
    ip = layer(echo, "ip")["fields"]
    assert find(ip, "Protocol") == "ICMP (1)"
    assert find(ip, "Total Length") == "60"
    assert echo.fields["ip.addr"] == ["192.168.1.10", "192.168.1.1"]
    assert first(sim, "icmp", lambda d: d.fields["icmp.type"] == [0]).length == 74


def test_a_router_ping_is_an_ios_100_byte_datagram():
    sim = aaa_lab()
    cli(sim, "r1").execute("ping 10.0.13.3")
    echo = first(sim, "icmp", lambda d: d.fields["icmp.type"] == [8] and d.src == "10.0.13.1")
    assert echo.length == 114 and echo.fields["ip.len"] == [100]
    assert echo.fields["ip.ttl"] == [255]


def test_an_acl_drop_and_the_icmp_error_quote_the_packet():
    sim = aaa_lab()
    conf(sim, "r1", "access-list 1 deny any", "interface gi0/1", "ip access-group 1 in")
    cli(sim, "r3").execute("ping 192.168.1.10")
    error = first(sim, "icmp", lambda d: d.fields["icmp.type"] == [3])
    icmp = layer(error, "icmp")["fields"]
    assert find(icmp, "Code") == "13 (Communication administratively filtered)"
    assert find(icmp, "Original packet").startswith("10.0.13.3 → 192.168.1.10")
    assert error.length == 70
    dropped = decoded(sim, "icmp", kind=FrameDropped)
    assert dropped and dropped[0][1].fields["icmp.type"] == [8]


def test_a_trunk_frame_carries_an_802_1q_tag():
    sim = build([], [("pc1:eth0", "sw1:Fa0/1"), ("sw1:Fa0/8", "sw2:Fa0/8"), ("sw2:Fa0/1", "pc2:eth0")],
                switches=["sw1", "sw2"],
                hosts=[("pc1", "10.0.10.1/24", "10.0.10.254"), ("pc2", "10.0.10.2/24", "10.0.10.254")])
    for sw in ("sw1", "sw2"):
        conf(sim, sw, "vlan 10", "exit", "interface fa0/1", "switchport mode access",
             "switchport access vlan 10", "interface fa0/8", "switchport mode trunk")
    pc(sim).execute("ping 10.0.10.2")
    tagged = [(e, d) for e, d in decoded(sim, "vlan") if e.interface_name == "Fa0/8"]
    assert tagged, "frames between the switches are tagged"
    _e, d = tagged[0]
    assert [L["field"] for L in d.layers][:2] == ["eth", "vlan"]
    assert d.fields["vlan.id"] == [10] and d.fields["eth.type"] == [0x8100]
    untagged = [d for e, d in decoded(sim, "arp") if e.device_id == "pc1"]
    assert "vlan" not in untagged[0].fields
    assert tagged[0][1].length == untagged[0].length + 4


# ---------------------------------------------------------------------------
# Layer 2 protocols
# ---------------------------------------------------------------------------

def test_stp_bpdu_and_cdp():
    sim = aaa_lab()
    sim.send_bpdus(tick=sim.clock)
    sim.start_cdp_timers(sim.clock)
    sim.run()
    bpdu = first(sim, "stp")
    assert [L["field"] for L in bpdu.layers] == ["eth", "llc", "stp"]
    stp = layer(bpdu, "stp")["fields"]
    assert find(stp, "Protocol Version Identifier") in ("Rapid Spanning Tree (2)", "Spanning Tree (0)")
    assert " / 1 / " in find(stp, "Root Identifier")
    assert bpdu.dst == "01:80:c2:00:00:00" and bpdu.length == 60
    cdp = first(sim, "cdp")
    assert cdp.fields["cdp.deviceid"][0] in ("R1", "R3", "SW1", "PC1", "SRV")
    assert cdp.dst == "01:00:0c:cc:cc:cc" and "cdp.portid" in cdp.fields
    assert find(layer(cdp, "llc")["fields"], "PID") == "CDP (0x2000)"


# ---------------------------------------------------------------------------
# UDP applications
# ---------------------------------------------------------------------------

def test_dhcp_dora_with_options():
    sim = build(["r1"], [("pc1:eth0", "sw1:Fa0/1"), ("sw1:Fa0/8", "r1:Gi0/0")], switches=["sw1"],
                hosts=[("pc1", "10.9.9.9/24", "10.9.9.1")])
    conf(sim, "r1", "interface gi0/0", "ip address 10.0.0.1 255.255.255.0", "no shutdown", "exit",
         "ip dhcp pool LAN", "network 10.0.0.0 255.255.255.0", "default-router 10.0.0.1",
         "dns-server 10.0.0.53", "domain-name lab.local")
    assert "10.0.0." in pc(sim).execute("ipconfig /renew")
    kinds = [d.fields["dhcp.option.dhcp"][0] for e, d in decoded(sim, "dhcp") if e.device_id != "sw1"]
    assert kinds[:4] == [1, 2, 3, 5], "Discover, Offer, Request, Ack"
    discover = first(sim, "dhcp")
    assert discover.fields["udp.srcport"] == [68] and discover.fields["udp.dstport"] == [67]
    assert discover.length == 342, "a BOOTP message is at least 300 bytes"
    ack = first(sim, "dhcp", lambda d: d.fields["dhcp.option.dhcp"] == [5])
    assert ack.fields["dhcp.option.router"] == ["10.0.0.1"]
    assert ack.fields["dhcp.option.domain_name_server"] == ["10.0.0.53"]
    assert ack.fields["dhcp.option.domain_name"] == ["lab.local"]
    assert ack.fields["dhcp.option.subnet_mask"] == ["255.255.255.0"]
    assert [L["field"] for L in ack.layers] == ["eth", "ip", "udp", "dhcp"]


def test_dns_query_and_answer(net):                                             # noqa: F811
    sim, s = net
    s["pc1"].execute("nslookup www.lab.local")
    query = first(sim, "dns", lambda d: d.fields["dns.flags.response"] == [0])
    answer = first(sim, "dns", lambda d: d.fields["dns.flags.response"] == [1])
    assert query.fields["dns.qry.name"] == ["www.lab.local"] and query.fields["udp.dstport"] == [53]
    assert answer.fields["udp.srcport"] == [53]
    assert answer.fields["udp.dstport"] == query.fields["udp.srcport"], "the reply comes back to the client's port"
    assert answer.fields["dns.count.answers"][0] >= 1 and answer.fields["dns.a"]


def test_snmp_v2c_shows_the_community_and_v3_priv_hides_the_pdu():
    sim = snmp_lab()
    get(sim, v2())
    get_req = first(sim, "snmp", lambda d: d.fields.get("snmp.community") == ["LabRead"])
    assert get_req.fields["snmp.version"] == [1] and get_req.fields["udp.dstport"] == [161]
    get(sim, v3())
    sealed = first(sim, "snmp", lambda d: "snmp.encryptedPDU" in d.fields)
    assert sealed.fields["snmp.msgUserName"] == ["nms"] and "snmp.name" not in sealed.fields


# ---------------------------------------------------------------------------
# OSPF and FHRP
# ---------------------------------------------------------------------------

def test_ospf_hello_and_md5_authentication_without_the_key():
    sim = pair(r2_extra=("area 0 authentication message-digest", "interface gi0/0",
                         "ip ospf message-digest-key 1 md5 CISCO"))
    sim.advance_time(15)
    hello = first(sim, "ospf", lambda d: d.fields["ospf.srcrouter"] == ["2.2.2.2"])
    assert hello.dst == "224.0.0.5" and hello.fields["ospf.area_id"] == ["0.0.0.0"]
    assert hello.fields["ospf.auth.type"] == [2] and hello.fields["ospf.auth.crypt.key_id"] == [1]
    assert hello.fields["ospf.hello.hello_interval"] == [10]
    assert hello.fields["ip.dsfield.dscp"] == [48]
    assert "CISCO" not in everything(sim)


def test_hsrp_text_authentication_is_hidden():
    from tests.test_fhrp_hsrp import PAIR
    from tests.test_fhrp_hsrp import lab as hsrp_lab
    sim = hsrp_lab([*PAIR[0], "standby 1 authentication text S3cretHsrp"],
                   [*PAIR[1], "standby 1 authentication text S3cretHsrp"])
    sim.advance_time(15)
    hello = first(sim, "hsrp")
    assert hello.fields["udp.port"] == [1985, 1985] and hello.dst == "224.0.0.2"
    assert hello.fields["hsrp.virt_ip"] == ["192.168.1.254"] and hello.fields["hsrp.auth"] == ["text"]
    assert "S3cretHsrp" not in everything(sim)


# ---------------------------------------------------------------------------
# TCP applications
# ---------------------------------------------------------------------------

def test_tcp_handshake_flags_and_telnet():
    sim = telnet_ready(aaa_lab(), "r1", "line vty 0 4", "password T3lnetPw", "login")
    telnet(sim, None, "T3lnetPw")
    segs = [d for e, d in decoded(sim, "tcp") if 23 in d.fields["tcp.port"] and e.device_id != "sw1"]
    syn = segs[0]
    assert syn.fields["tcp.flags.syn"] == [1] and syn.fields["tcp.flags.ack"] == [0]
    assert syn.fields["tcp.dstport"] == [23] and syn.fields["tcp.hdr_len"] == [24]
    assert segs[1].fields["tcp.flags.syn"] == [1] and segs[1].fields["tcp.flags.ack"] == [1]
    data = [d for d in segs if "telnet" in d.fields]
    assert data and "clear text" in find(layer(data[0], "telnet")["fields"], "Data")
    assert "T3lnetPw" not in everything(sim)


def test_ssh_is_encrypted():
    sim = ssh_ready(aaa_lab())
    s = pc(sim)
    s.execute("ssh -l admin 192.168.1.1")
    s.execute("cisco")
    ssh = [d for _e, d in decoded(sim, "ssh")]
    assert any("key exchange" in str(d.fields.get("ssh.message_code")) for d in ssh)
    assert any(d.fields.get("ssh.encrypted_packet") == [1] for d in ssh)
    assert all(d.fields["tcp.port"].count(22) == 1 for d in ssh)


def test_tacacs_and_radius_hide_keys_and_passwords():
    sim = telnet_ready(aaa_lab(), "r1", *TACACS, "aaa authentication login default group tacacs+ local",
                       "aaa authorization exec default group tacacs+ local")
    telnet(sim, USERS[0]["username"], USERS[0]["password"])
    start = first(sim, "tacplus")
    assert start.fields["tcp.dstport"] == [49] and start.fields["tacplus.type"] == [1]
    assert start.fields["tacplus.user"] == ["netadmin"]
    radius_sim = telnet_ready(aaa_lab(), "r1", *RADIUS, "aaa authentication login default group radius local")
    telnet(radius_sim, USERS[0]["username"], USERS[0]["password"])
    request = first(radius_sim, "radius", lambda d: d.fields["radius.code"] == [1])
    assert request.fields["radius.User_Name"] == ["netadmin"] and request.fields["udp.dstport"] == [1812]
    for lab_sim in (sim, radius_sim):
        text = everything(lab_sim)
        for secret in (KEY, USERS[0]["password"], "L0calPass"):
            assert secret not in text


def test_ftp_login_hides_the_password_and_file_contents():
    sim = ftp_lab()
    conf(sim, "r1", "hostname R1-Marker-Hostname")
    s = cli(sim, "r1")
    out = "\n".join(s.execute(line) for line in (f"copy running-config ftp://{BACKUP}:{BACKUP_PW}@{SRV}/r1", ""))
    assert "bytes copied" in out
    commands = [d.fields["ftp.request.command"][0] for e, d in decoded(sim, "ftp")
                if "ftp.request.command" in d.fields and e.device_id == "r1"]
    assert commands[:2] == ["USER", "PASS"]
    assert "ftp-data" in {L["field"] for _e, d in decoded(sim, "ftp-data") for L in d.layers}
    text = everything(sim)
    assert BACKUP_PW not in text and "R1-Marker-Hostname" not in text


def test_tftp_shows_blocks_not_contents():
    sim = ftp_lab()
    conf(sim, "r1", "hostname R1-Tftp-Marker")
    s = cli(sim, "r1")
    s.execute(f"copy running-config tftp://{SRV}/r1-backup")
    s.execute("")
    request = first(sim, "tftp", lambda d: d.fields["tftp.opcode"] == [2])
    assert request.fields["tftp.source_file"] == ["r1-backup"] and request.fields["udp.dstport"] == [69]
    assert first(sim, "tftp", lambda d: d.fields["tftp.opcode"] == [3])
    assert "R1-Tftp-Marker" not in everything(sim)


def test_http_shows_the_request_and_https_only_its_size(web):                  # noqa: F811
    sim, s = web
    s["pc1"].execute("curl http://web.lab.local/")
    s["pc1"].execute("curl -k https://web.lab.local/")
    get_req = first(sim, "http", lambda d: d.fields.get("http.request.method") == ["GET"])
    assert get_req.fields["tcp.dstport"] == [80] and get_req.fields["http.host"] == ["web.lab.local"]
    assert first(sim, "http", lambda d: d.fields.get("http.response.code") == [200])
    hello = first(sim, "tls", lambda d: d.fields.get("tls.handshake.type") == [1])
    assert hello.fields["tls.handshake.extensions_server_name"] == ["web.lab.local"]
    assert first(sim, "tls", lambda d: "tls.app_data" in d.fields)


# ---------------------------------------------------------------------------
# IPv6
# ---------------------------------------------------------------------------

def test_ipv6_neighbour_discovery_and_ping():
    from tests.test_ipv6 import lab as v6_lab
    from tests.test_ipv6 import pc as v6_pc
    sim = v6_lab()
    v6_pc(sim, "pc1", "ipv6config autoconfig")
    sim.advance_time(20)
    v6_pc(sim, "pc1", "ping 2001:db8:1::1")
    ra = first(sim, "icmpv6", lambda d: d.fields["icmpv6.type"] == [134])
    assert ra.fields["icmpv6.opt.prefix"] == ["2001:db8:1::"] and [L["field"] for L in ra.layers] == [
        "eth", "ipv6", "icmpv6"]
    echo = first(sim, "icmpv6", lambda d: d.fields["icmpv6.type"] == [128])
    assert echo.fields["ipv6.dst"] == ["2001:db8:1::1"] and echo.fields["ipv6.nxt"] == [58]
    ns = first(sim, "icmpv6", lambda d: d.fields["icmpv6.type"] == [135])
    assert "icmpv6.nd.ns.target_address" in ns.fields


# ---------------------------------------------------------------------------
# Lab time and the text export
# ---------------------------------------------------------------------------

def test_each_event_keeps_its_lab_time_spaced_by_ticks():
    sim = aaa_lab()
    sim.advance_time(30)
    pc(sim).execute("ping 192.168.1.1")
    times = [sim.capture_time(e) for e, _d in decoded(sim, "icmp")]
    assert all(t is not None and t >= 30 for t in times)
    assert times == sorted(times) and times[-1] > times[0], "frames of one ping are spaced apart"


def test_a_rolling_trace_forgets_the_times_of_dropped_events():
    sim = aaa_lab()
    small = Simulation(sim.topology, seed=1, max_trace=40, rolling_trace=True)
    pc(small).execute("ping 192.168.1.1")
    pc(small).execute("ping 192.168.1.1")
    assert len(small._trace_times) == len(small.trace)
    assert all(small.capture_time(e) is not None for e in small.trace)


def test_export_text_lists_packets_and_their_layers():
    sim = aaa_lab()
    pc(sim).execute("ping 192.168.1.1")
    _e, d = decoded(sim, "icmp")[0]
    text = capture.export_text(
        [{"no": 1, "time": 0.25, "src": d.src, "dst": d.dst, "protocol": "ICMP", "length": d.length,
          "info": "echo request", "where": "PC1 eth0", "layers": d.layers},
         {"no": 2, "time": 0.5, "src": "a", "dst": "b", "protocol": "ARP", "length": 60, "info": "",
          "dropped": "port down", "layers": None}], title="Lab capture")
    lines = text.splitlines()
    assert lines[0] == "Lab capture" and lines[2].split()[:3] == ["No.", "Time", "Source"]
    assert "0.250000" in lines[3] and "echo request" in lines[3]
    assert "        Captured at PC1 eth0" in lines
    assert "Internet Control Message Protocol" in lines
    assert "    Type: 8 (Echo (ping) request)" in lines
    assert "        Dropped: port down" in lines
    assert "    (no longer in the lab's capture buffer)" in lines


@pytest.mark.parametrize("password", [AUTH_PW, PRIV_PW])
def test_snmpv3_keys_never_appear(password):
    sim = snmp_lab()
    get(sim, v3())
    get(sim, v3(user="mon", level="auth", auth="md5"))
    assert password not in everything(sim)

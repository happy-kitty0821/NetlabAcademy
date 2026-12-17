"""
The Server appliance's DNS server: record types, zones, delegation, the
forwarder and its cache, the query log; DNS over IPv6; nslookup, ping by name
and the IOS name commands.
"""

import copy

import pytest

from simulator_core.cli import CLISession
from simulator_core.frames import DNSMessage, EthernetFrame, IPv6Packet
from simulator_core.l3.dns_server import DNSService, Forward
from simulator_core.serialisation import _dns_from_dict, _dns_to_dict
from simulator_core.startup import apply_lab_state, lab_state
from tests.test_server_services import _cfg, _configure, lab  # noqa: F401  (fixture)

S1, S2 = "10.0.0.100", "192.168.10.100"
ZONE = [
    {"name": "lab.local", "type": "NS", "value": "ns1.lab.local"},
    {"name": "lab.local", "type": "MX", "value": "mail2.lab.local", "priority": 20},
    {"name": "lab.local", "type": "MX", "value": "mail.lab.local", "priority": 10},
    {"name": "lab.local", "type": "TXT", "value": "v=spf1 mx -all"},
    {"name": "ns1.lab.local", "type": "A", "value": S1},
    {"name": "mail.lab.local", "type": "A", "value": "10.0.0.25"},
    {"name": "srv2.lab.local", "type": "A", "value": S2, "ttl": 300},
    {"name": "www.lab.local", "type": "CNAME", "value": "srv2.lab.local"},
    {"name": "v6only.lab.local", "type": "AAAA", "value": "2001:db8:10::100"},
    {"name": "_sip._tcp.lab.local", "type": "SRV", "value": "srv2.lab.local",
     "priority": 10, "weight": 5, "port": 5060},
    {"name": S2, "type": "PTR", "value": "srv2.lab.local"},
    {"name": "*.apps.lab.local", "type": "A", "value": "10.0.0.80"},
]


def _dns(sim, dev="srv1"):
    return sim.get_host(dev).services.dns


def _serve(sim, dev, records=(), zones=(), forwarder="", enabled=True):
    sim.get_host(dev).services.configure({"dns": {
        "enabled": enabled, "records": list(records), "zones": list(zones), "forwarder": forwarder}})


@pytest.fixture
def net(lab):                                                                   # noqa: F811
    """The lab with the zone on SRV1 and PC1 (192.168.10.21) using it."""
    sim, s = lab
    _serve(sim, "srv1", ZONE, ["lab.local", "10.168.192.in-addr.arpa"])
    s["pc1"].execute("ipconfig 192.168.10.21 255.255.255.0 192.168.10.1")
    s["pc1"].execute(f"ipconfig /dns {S1}")
    return sim, s


def _ipv6(sim, s):
    """2001:db8:10::/64 on the PCs' LAN and 2001:db8:a::/64 on SRV1's, through R1."""
    lan = next(n for n, i in sim.topology.devices["r1"].interfaces.items()
               if i.ip_config is not None and str(i.ip_config.address) == "192.168.10.1")
    srv = next(n for n, i in sim.topology.devices["r1"].interfaces.items()
               if i.ip_config is not None and str(i.ip_config.address) == "10.0.0.1")
    _cfg(s["r1"], "ipv6 unicast-routing", f"interface {lan}", "ipv6 address 2001:db8:10::1/64",
         "exit", f"interface {srv}", "ipv6 address 2001:db8:a::1/64")
    for dev, text in (("pc1", "2001:db8:10::21/64 2001:db8:10::1"),
                      ("srv1", "2001:db8:a::100/64 2001:db8:a::1"),
                      ("srv2", "2001:db8:10::100/64 2001:db8:10::1")):
        assert CLISession(device_id=dev, simulation=sim).execute(f"ipv6config {text}") == ""


# -- records -------------------------------------------------------------------

def test_every_record_type_with_nslookup(net):
    sim, s = net
    ask = s["pc1"].execute
    assert "Name:    srv2.lab.local\nAddress:  192.168.10.100\nAliases:  www.lab.local" in ask("nslookup www.lab.local")
    out = ask("nslookup -type=mx lab.local")
    assert "lab.local\tMX preference = 10, mail exchanger = mail.lab.local" in out
    assert out.index("mail.lab.local") < out.index("mail2.lab.local")       # by preference
    assert "mail.lab.local\tinternet address = 10.0.0.25" in out            # additional
    assert "lab.local\tnameserver = ns1.lab.local" in ask("nslookup -q=ns lab.local")
    assert '"v=spf1 mx -all"' in ask("nslookup -querytype=TXT lab.local")
    assert "www.lab.local\tcanonical name = srv2.lab.local" in ask("nslookup -type=cname www.lab.local")
    out = ask("nslookup -type=srv _sip._tcp.lab.local")
    assert "port           = 5060" in out and "svr hostname   = srv2.lab.local" in out
    assert "primary name server = ns1.lab.local" in ask("nslookup -type=soa lab.local")
    assert "Address:  2001:DB8:10::100" in ask("nslookup -type=aaaa v6only.lab.local")
    # No IPv4 address: a plain lookup asks for the IPv6 one.
    assert "Address:  2001:DB8:10::100" in ask("nslookup v6only.lab.local")


def test_reverse_lookup(net):
    _sim, s = net
    assert f"Name:    srv2.lab.local\nAddress:  {S2}" in s["pc1"].execute(f"nslookup {S2}")
    assert "name = srv2.lab.local" in s["pc1"].execute(f"nslookup -type=ptr {S2}")
    assert "can't find 192.168.10.99: Non-existent domain" in s["pc1"].execute("nslookup 192.168.10.99")


def test_wildcard_nodata_and_errors(net):
    _sim, s = net
    ask = s["pc1"].execute
    assert "Address:  10.0.0.80" in ask("nslookup blog.apps.lab.local")
    assert "*** No mail exchange (MX) records available for ns1.lab.local" in ask("nslookup -type=mx ns1.lab.local")
    assert "Non-existent domain" in ask("nslookup nope.lab.local")
    assert "unknown query type: FOO" in ask("nslookup -type=FOO lab.local")
    assert "Invalid option" in ask("nslookup -x lab.local")
    assert "Incomplete" in ask("nslookup")


def test_several_addresses_take_turns(net):
    sim, s = net
    _serve(sim, "srv1", [{"name": "web.lab.local", "type": "A", "value": f"10.0.0.{n}"} for n in (1, 2)])
    first, second = (s["pc1"].execute("nslookup web.lab.local") for _ in range(2))
    assert "Addresses:  10.0.0.1\n          10.0.0.2" in first
    assert "Addresses:  10.0.0.2\n          10.0.0.1" in second


def test_cname_loop_is_a_server_failure(net):
    sim, s = net
    _serve(sim, "srv1", [{"name": "a.lab.local", "type": "CNAME", "value": "b.lab.local"},
                         {"name": "b.lab.local", "type": "CNAME", "value": "a.lab.local"}])
    assert "can't find a.lab.local: Server failed" in s["pc1"].execute("nslookup a.lab.local")


@pytest.mark.parametrize("record, reason", [
    ({"name": "x.y", "type": "A", "value": "2001:db8::1"}, "Use an AAAA record"),
    ({"name": "x.y", "type": "AAAA", "value": "10.0.0.1"}, "Use an A record"),
    ({"name": "x.y", "type": "CNAME", "value": "10.0.0.1"}, "points to a name"),
    ({"name": "x.y", "type": "CNAME", "value": "x.y"}, "itself"),
    ({"name": "x y", "type": "A", "value": "10.0.0.1"}, "not a valid host name"),
    ({"name": "x.y", "type": "HINFO", "value": "z"}, "record type"),
    ({"name": "x.y", "type": "A", "value": "10.0.0.1", "ttl": -1}, "TTL"),
    ({"name": "x.y", "type": "MX", "value": "m.y", "priority": 70000}, "priority"),
    ({"name": "x.y", "type": "TXT", "value": "a" * 256}, "255"),
    ({"name": "x.y", "type": "MX", "value": ""}, "needs a value"),
])
def test_bad_records_are_refused_and_change_nothing(record, reason):
    dns = DNSService()
    dns.configure({"enabled": True, "records": ZONE, "zones": ["lab.local"]})
    before = dns.saved()
    with pytest.raises(ValueError, match=reason):
        dns.configure({"enabled": False, "records": [record]})
    assert dns.saved() == before


def test_conflicting_records_are_refused():
    dns = DNSService()
    a = {"name": "x.y", "type": "A", "value": "10.0.0.1"}
    with pytest.raises(ValueError, match="listed twice"):
        dns.configure({"records": [a, a]})
    with pytest.raises(ValueError, match="CNAME can't have other records"):
        dns.configure({"records": [a, {"name": "x.y", "type": "CNAME", "value": "z.y"}]})
    with pytest.raises(ValueError, match="zone"):
        dns.configure({"zones": ["not a zone"]})
    with pytest.raises(ValueError, match="forwarder"):
        dns.configure({"forwarder": "dns.lab"})


def test_labs_saved_before_record_types_still_load():
    dns = DNSService()
    dns.configure({"enabled": True, "records": [{"name": "www.lab.local", "address": S2}]})
    assert dns.saved()["records"] == [{"name": "www.lab.local", "type": "A", "value": S2, "ttl": 3600}]


def test_saved_and_restored(net):
    sim, _s = net
    _serve(sim, "srv1", ZONE, ["lab.local"], "8.8.8.8")
    state = lab_state(sim, "srv1")
    other = copy.deepcopy(sim)
    _serve(other, "srv1", enabled=False)
    assert apply_lab_state(other, "srv1", state) == []
    assert _dns(other).saved() == _dns(sim).saved()


# -- zones, forwarding, delegation ------------------------------------------------

def test_forwarder_asks_the_other_server_and_keeps_the_answer(net):
    sim, s = net
    _serve(sim, "srv2", [{"name": "www.other.net", "type": "A", "value": "10.9.9.9", "ttl": 60}])
    _serve(sim, "srv1", ZONE, ["lab.local"], S2)
    out = s["pc1"].execute("nslookup www.other.net")
    assert "Non-authoritative answer:" in out and "Address:  10.9.9.9" in out
    assert _dns(sim, "srv2").log[-1].client == S1           # SRV1 asked, not the PC
    # Asked again: from the cache, until its TTL runs out.
    s["pc1"].execute("nslookup www.other.net")
    assert _dns(sim, "srv2").queries == 1
    assert _dns(sim).log[-1].source == "cache"
    sim.advance_time(61)
    s["pc1"].execute("nslookup www.other.net")
    assert _dns(sim, "srv2").queries == 2
    # A name in the server's own zone is never forwarded.
    assert "Non-existent domain" in s["pc1"].execute("nslookup missing.lab.local")
    assert _dns(sim, "srv2").queries == 2


def test_without_the_zone_an_unknown_name_is_forwarded(net):
    sim, s = net
    _serve(sim, "srv2", [{"name": "ftp.lab.local", "type": "A", "value": "10.9.9.8"}])
    _serve(sim, "srv1", ZONE, [], S2)
    assert "10.9.9.8" in s["pc1"].execute("nslookup ftp.lab.local")


def test_delegated_names_go_to_their_server(net):
    sim, s = net
    _serve(sim, "srv2", [{"name": "www.branch.lab.local", "type": "A", "value": "10.9.9.7"}],
           ["branch.lab.local"])
    _serve(sim, "srv1", ZONE + [
        {"name": "branch.lab.local", "type": "NS", "value": "ns.branch.lab.local"},
        {"name": "ns.branch.lab.local", "type": "A", "value": S2}], ["lab.local"])
    assert "10.9.9.7" in s["pc1"].execute("nslookup www.branch.lab.local")


def test_two_servers_forwarding_to_each_other_end_in_a_failure(net):
    sim, s = net
    _serve(sim, "srv1", forwarder=S2)
    _serve(sim, "srv2", forwarder=S1)
    sim.get_host("srv2")._primary_interface().set_gateway("192.168.10.1")
    assert "Server failed" in s["pc1"].execute("nslookup www.nowhere.net")


def test_a_silent_forwarder_times_out_and_shows_in_the_log(net):
    sim, s = net
    _serve(sim, "srv1", forwarder=S2)               # SRV2's DNS is off
    assert "DNS request timed out" in s["pc1"].execute("nslookup www.nowhere.net")
    assert _dns(sim).log[-1].result == f"no answer from {S2}"


def test_query_log_and_clear(net):
    sim, s = net
    s["pc1"].execute("nslookup www.lab.local")
    data = _dns(sim).to_dict(sim.lab_time)
    entry = data["log"][-1]
    assert (entry["client"], entry["name"], entry["type"], entry["source"]) == (
        "192.168.10.21", "www.lab.local", "A", "records")
    assert entry["result"] == "CNAME srv2.lab.local, A 192.168.10.100"
    _dns(sim).clear_log()
    assert _dns(sim).to_dict(0)["log"] == []


def test_answer_never_forwards_to_itself():
    from ipaddress import ip_address
    dns = DNSService()
    dns.configure({"enabled": True, "forwarder": S1})
    query = DNSMessage(ident=1, name="x.y")
    assert dns.answer(query, {ip_address(S1)}, 0).rcode == "NXDOMAIN"
    assert isinstance(dns.answer(query, set(), 0), Forward)


# -- the server itself, the chosen server ------------------------------------------

def test_the_server_uses_its_own_dns(net):
    sim, _s = net
    srv = CLISession(device_id="srv1", simulation=sim)
    srv.execute(f"ipconfig /dns {S1}")
    assert "Address:  192.168.10.100" in srv.execute("nslookup www.lab.local")
    assert "Success rate is" in srv.execute("ping www.lab.local")
    assert _dns(sim).log[-1].client == "this server"
    # ... also for names its forwarder knows
    _serve(sim, "srv2", [{"name": "www.other.net", "type": "A", "value": "10.9.9.9"}])
    _serve(sim, "srv1", ZONE, ["lab.local"], S2)
    assert "10.9.9.9" in srv.execute("nslookup www.other.net")
    # Its own address answers a ping, by name too.
    assert "Success rate is 100 percent" in srv.execute("ping ns1.lab.local")


def test_nslookup_asks_the_server_given(net):
    sim, s = net
    _serve(sim, "srv2", [{"name": "only.here", "type": "A", "value": "10.1.1.1"}])
    out = s["pc1"].execute(f"nslookup only.here {S2}")
    assert f"Server:  [{S2}]" in out and "Address:  10.1.1.1" in out
    assert "Address:  10.1.1.1" in s["pc1"].execute("nslookup only.here srv2.lab.local")
    assert "Can't find address for server nobody" in s["pc1"].execute("nslookup only.here nobody")


# -- IPv6 --------------------------------------------------------------------------

def test_dns_over_ipv6_through_the_router(net):
    sim, s = net
    _ipv6(sim, s)
    pc = s["pc1"].execute
    pc("ipconfig /dns none")
    assert pc("ipconfig /dns 2001:db8:a::100") == ""
    assert "IPv6 DNS Server.................: 2001:DB8:A::100" in pc("ipv6config")
    out = pc("nslookup v6only.lab.local")
    assert "Server:  [2001:DB8:A::100]" in out and "Address:  2001:DB8:10::100" in out
    frames = [e.frame for e in sim.trace if getattr(e, "frame", None) is not None
              and isinstance(e.frame, EthernetFrame) and isinstance(e.frame.payload, IPv6Packet)
              and e.frame.payload.dns is not None]
    assert frames and frames[0].payload.next_header == IPv6Packet.NEXT_HEADER_UDP
    from simulator_core.l3.ipv6 import describe, packet_from_dict, packet_to_dict
    assert describe(frames[0].payload)[0] == "DNS"
    assert packet_from_dict(packet_to_dict(frames[0].payload)) == frames[0].payload


def test_ping_and_tracert_by_name_over_ipv6(net):
    sim, s = net
    _ipv6(sim, s)
    out = s["pc1"].execute("ping v6only.lab.local")
    assert "Echos to 2001:DB8:10::100" in out and "Success rate is 100 percent" in out
    assert "2001:DB8:10::100" in s["pc1"].execute("tracert v6only.lab.local")
    _serve(sim, "srv1", [{"name": "dual.lab.local", "type": "A", "value": S2},
                         {"name": "dual.lab.local", "type": "AAAA", "value": "2001:db8:10::100"}])
    assert "Echos to 2001:DB8:10::100" in s["pc1"].execute("ping dual.lab.local")       # IPv6 first
    assert f"Echos to {S2}" in s["pc1"].execute("ping -4 dual.lab.local")
    assert "2001:DB8:10::100\n          192.168.10.100" in s["pc1"].execute("nslookup dual.lab.local")


def test_a_silent_ipv4_server_falls_back_to_the_ipv6_one(net):
    sim, s = net
    _ipv6(sim, s)
    s["pc1"].execute(f"ipconfig /dns {S2}")                 # SRV2's DNS is off
    s["pc1"].execute("ipconfig /dns 2001:db8:a::100")
    assert "domain server (2001:DB8:A::100) [OK]" in s["pc1"].execute("ping ns1.lab.local")


# -- routers and switches --------------------------------------------------------------

def test_router_names_over_ipv6(net):
    sim, s = net
    _ipv6(sim, s)
    r1 = s["r1"]
    _cfg(r1, "ip name-server 2001:db8:a::100")
    out = r1.execute("ping v6only.lab.local")
    assert 'Translating "v6only.lab.local"...domain server (2001:DB8:A::100) [OK]' in out
    assert "Echos to 2001:DB8:10::100" in out and "Success rate is 100" in out
    assert "Echos to 2001:DB8:10::100" in r1.execute("ping ipv6 v6only.lab.local")
    assert "2001:DB8:10::100" in r1.execute("traceroute v6only.lab.local")
    assert f"Echos to {S2}" in r1.execute("ping ip srv2.lab.local")
    hosts = r1.execute("show hosts")
    assert "Name servers are 2001:DB8:A::100" in hosts
    assert "IPv6  2001:DB8:10::100" in hosts


def test_ipv6_host_table(net):
    sim, s = net
    _ipv6(sim, s)
    r1 = s["r1"]
    _cfg(r1, "ipv6 host files 2001:db8:10::100", f"ip host files {S2}")
    run = r1.execute("show running-config")
    assert "ipv6 host files 2001:DB8:10::100" in run and f"ip host files {S2}" in run
    assert f"Echos to {S2}" in r1.execute("ping files")
    assert "Echos to 2001:DB8:10::100" in r1.execute("ping ipv6 files")
    _cfg(r1, "no ipv6 host files")
    assert "ipv6 host" not in r1.execute("show running-config")
    r1.execute("configure terminal")
    assert "Invalid input" in r1.execute("ipv6 host files 10.1.1.1")


def test_ip_domain_with_a_space(net):
    _sim, s = net
    _cfg(s["r1"], "ip domain name lab.local", "no ip domain lookup")
    run = s["r1"].execute("show running-config")
    assert "ip domain-name lab.local" in run and "no ip domain-lookup" in run
    _cfg(s["r1"], "ip domain lookup", "no ip domain name")
    run = s["r1"].execute("show running-config")
    assert "domain-name" not in run and "domain-lookup" not in run


# -- traces ---------------------------------------------------------------------------

def test_messages_in_traces_load_old_and_new():
    dns = DNSService()
    dns.configure({"enabled": True, "records": ZONE, "zones": ["lab.local"]})
    reply = dns.answer(DNSMessage(ident=7, name="lab.local", qtype="MX"), set(), 0)
    assert _dns_from_dict(_dns_to_dict(reply)) == reply
    assert reply.summary.startswith("DNS response lab.local MX 10 mail.lab.local")
    old = {"ident": 1, "name": "www.x", "is_response": True, "answer": "10.0.0.1", "rcode": "NOERROR"}
    assert _dns_from_dict(old).all_records()[0].value == "10.0.0.1"

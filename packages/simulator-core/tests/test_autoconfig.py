"""
A PC on DHCP that nobody answers takes a 169.254.x.x address by itself (APIPA,
RFC 3927), checks it with an ARP probe, and keeps asking for a real one.
"""
from ipaddress import IPv4Address, IPv4Network

from simulator_core.frames import ARPMessage, DHCPMessage
from tests.test_dhcp import _addr, _cfg, _pool, lab  # noqa: F401  (the fixture)

OWN = IPv4Network("169.254.0.0/16")


def _ip(sim, pc: str) -> IPv4Address:
    return IPv4Address(_addr(sim, pc)[0].split("/")[0])


def _discovers(sim, pc: str) -> int:
    return sum(1 for e in sim.trace if type(e).__name__ == "FrameTransmit" and e.device_id == pc
               and getattr(getattr(e.frame.payload, "dhcp", None), "msg_type", "") == DHCPMessage.DISCOVER)


def test_no_answer_gives_an_automatic_address(lab):
    sim, s = lab
    assert s["pc1"].execute("ipconfig /renew") == "DHCP request failed. "
    ip, gateway = _addr(sim, "pc1")
    assert ip.endswith("/16") and _ip(sim, "pc1") in OWN and gateway is None
    assert IPv4Address("169.254.1.0") <= _ip(sim, "pc1") <= IPv4Address("169.254.254.255")
    for command in ("ipconfig", "ipconfig /all"):
        out = s["pc1"].execute(command)
        assert f"Autoconfiguration IPv4 Address..: {_ip(sim, 'pc1')}" in out
        assert "Subnet Mask.....................: 255.255.0.0" in out
    assert "no adapter" in s["pc1"].execute("ipconfig /release")


def test_the_old_static_address_goes(lab):
    sim, s = lab
    s["pc1"].execute("ipconfig 192.168.10.50 255.255.255.0 192.168.10.1")
    s["pc1"].execute("ipconfig /renew")
    assert _ip(sim, "pc1") in OWN and _addr(sim, "pc1")[1] is None


def test_two_such_pcs_reach_each_other_and_nothing_else(lab):
    sim, s = lab
    _cfg(s["r1"], "ip route 0.0.0.0 0.0.0.0 10.0.0.2")       # a router that could answer by proxy ARP
    s["pc1"].execute("ipconfig /renew"), s["pc2"].execute("ipconfig /renew")
    assert _ip(sim, "pc1") != _ip(sim, "pc2")
    out = s["pc1"].execute(f"ping {_ip(sim, 'pc2')}")
    assert "Success rate is 100" in out or "Success rate is 80" in out
    r1 = sim.topology.devices["r1"].interfaces["GigabitEthernet0/0"].mac
    assert r1 not in sim.get_host("pc1").arp_cache.values()
    assert "Success rate is 0" in s["pc1"].execute("ping 10.0.0.2")
    arp = s["r1"].execute("show ip arp")
    assert "0.0.0.0" not in arp and "169.254" not in arp


def test_an_address_in_use_is_not_taken(lab):
    sim, s = lab
    s["pc1"].execute("ipconfig /renew")
    first = _ip(sim, "pc1")
    s["pc1"].execute("ipconfig 192.168.10.50 255.255.255.0")
    s["pc2"].execute(f"ipconfig {first} 255.255.0.0")
    s["pc1"].execute("ipconfig /renew")
    assert _ip(sim, "pc1") in OWN and _ip(sim, "pc1") != first
    probes = [e.message for e in sim.trace if type(e).__name__ == "ARPRequestSent" and e.device_id == "pc1"]
    assert {str(p.sender_ip) for p in probes if p.target_ip in OWN} == {"0.0.0.0"}
    assert all(p.operation == ARPMessage.ARP_REQUEST for p in probes)
    assert IPv4Address("0.0.0.0") not in sim.get_host("pc2").arp_cache


def test_the_same_address_every_time(lab):
    sim, s = lab
    s["pc1"].execute("ipconfig /renew")
    first = _ip(sim, "pc1")
    s["pc1"].execute("ipconfig /renew")
    assert _ip(sim, "pc1") == first


def test_it_keeps_asking_and_takes_the_lease(lab):
    sim, s = lab
    s["pc1"].execute("ipconfig /renew")
    for _ in range(60):
        sim.advance_time(1)
    assert _discovers(sim, "pc1") == 5          # at once, then after 4, 8, 16 and 32 s
    for _ in range(299):
        sim.advance_time(1)
    assert _discovers(sim, "pc1") == 5
    _pool(s["r1"])
    sim.advance_time(1)                          # every five minutes after that
    assert _addr(sim, "pc1") == ("192.168.10.11/24", "192.168.10.1")
    assert "   IPv4 Address....................: 192.168.10.11" in s["pc1"].execute("ipconfig")
    sent = _discovers(sim, "pc1")
    sim.advance_time(600)
    assert _discovers(sim, "pc1") == sent


def test_static_and_release_stop_it(lab):
    sim, s = lab
    s["pc1"].execute("ipconfig /renew")
    s["pc1"].execute("ipconfig 192.168.10.50 255.255.255.0")
    _pool(s["r1"])
    s["pc2"].execute("ipconfig /renew")
    s["pc2"].execute("ipconfig /release")
    sim.advance_time(600)
    assert _addr(sim, "pc1")[0] == "192.168.10.50/24"
    assert _addr(sim, "pc2") == (None, None)


def test_a_failed_renewal_keeps_a_good_lease_but_not_an_expired_one(lab):
    sim, s = lab
    _pool(s["r1"], extra=("lease 0 0 10",))
    s["pc1"].execute("ipconfig /renew")
    _cfg(s["r1"], "no service dhcp")
    assert s["pc1"].execute("ipconfig /renew") == "DHCP request failed. "
    assert _addr(sim, "pc1")[0] == "192.168.10.11/24"
    sim.advance_time(601)
    s["pc1"].execute("ipconfig /renew")
    assert _ip(sim, "pc1") in OWN


def test_no_cable_no_address_until_it_is_back(lab):
    sim, s = lab
    _pool(s["r1"])
    s["pc1"].execute("ipconfig 10.9.9.9 255.255.255.0")
    _cfg(s["sw1"], "interface f0/2", "shutdown")
    s["pc1"].execute("ipconfig /renew")
    assert _addr(sim, "pc1") == (None, None)
    sim.advance_time(100)
    assert _addr(sim, "pc1") == (None, None)
    _cfg(s["sw1"], "interface f0/2", "no shutdown")
    for _ in range(60):                          # the port's spanning tree delay
        sim.advance_time(1)
    assert _addr(sim, "pc1")[0] == "192.168.10.11/24"

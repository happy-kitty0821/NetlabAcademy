"""
The Internet cloud (devices/cloud.py): an ISP on each port, well-known
hosts and DNS resolvers beyond it, private sources dropped (so NAT is
needed), traceroute through the ISP, and two sites on the cloud reaching
each other's public addresses.
"""

from __future__ import annotations

import random

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.devices.cloud import LATENCY, InternetCloud
from simulator_core.simulation import Simulation
from simulator_core.startup import apply_lab_state, lab_state
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel

from tests.test_ospf import cli, conf, show

PAT = ("access-list 1 permit 192.168.1.0 0.0.0.255", "interface gi0/0", "ip nat inside",
       "interface gi0/1", "ip nat outside", "exit",
       "ip nat inside source list 1 interface gi0/1 overload")


def lab(*r1_extra, r2_extra=(), pc_dns="8.8.8.8"):
    """PC1 - R1 (Gi0/1 203.0.113.2) - cloud eth0; R2 (Gi0/1 198.51.100.2) - cloud eth1; R2 Gi0/0 - PC2."""
    rng = random.Random(3)
    topo = Topology()
    for name in ("r1", "r2"):
        d = Device(id=name, model=DeviceModel.ROUTER, hostname=name.upper())
        d.supports_svi = d.supports_l3_routing = True
        for n in range(2):
            d.add_interface(Interface(name=f"Gi0/{n}", mac=MACAddress.generate(rng)))
        topo.add_device(d)
    for name, ip, gw in (("pc1", "192.168.1.10/24", "192.168.1.1"),
                         ("pc2", "192.168.2.10/24", "192.168.2.1")):
        d = Device(id=name, model=DeviceModel.HOST, hostname=name.upper())
        eth = Interface(name="eth0", mac=MACAddress.generate(rng))
        eth.set_ip(ip)
        eth.set_gateway(gw)
        eth.dns_server = pc_dns
        d.add_interface(eth)
        topo.add_device(d)
    cloud = Device(id="inet", model=DeviceModel.HOST, hostname="Internet")
    cloud.is_cloud = True
    for n in range(3):
        cloud.add_interface(Interface(name=f"eth{n}", mac=MACAddress.generate(rng)))
    topo.add_device(cloud)
    for i, (a, b) in enumerate([("pc1:eth0", "r1:Gi0/0"), ("r1:Gi0/1", "inet:eth0"),
                                ("r2:Gi0/1", "inet:eth1"), ("r2:Gi0/0", "pc2:eth0")]):
        topo.add_link(Link(id=f"l{i}", endpoint_a=tuple(a.split(":")), endpoint_b=tuple(b.split(":"))))
    sim = Simulation(topo)
    conf(sim, "r1", "interface gi0/0", "ip address 192.168.1.1 255.255.255.0", "no shutdown",
         "interface gi0/1", "ip address 203.0.113.2 255.255.255.0", "no shutdown",
         "exit", "ip route 0.0.0.0 0.0.0.0 203.0.113.1", *r1_extra)
    conf(sim, "r2", "interface gi0/0", "ip address 192.168.2.1 255.255.255.0", "no shutdown",
         "interface gi0/1", "ip address 198.51.100.2 255.255.255.0", "no shutdown",
         "exit", "ip route 0.0.0.0 0.0.0.0 198.51.100.1", *r2_extra)
    return sim


def ok(out: str) -> bool:
    return "Success rate is" in out and "(0/" not in out or "Reply from" in out and "Lost = 0" in out


def ping(sim, dev, target) -> str:
    return cli(sim, dev).execute(f"ping {target}")


def drops(sim) -> list[str]:
    return [e.reason for e in sim.trace if type(e).__name__ == "FrameDropped"]


def test_the_cloud_is_its_own_device_with_isp_addresses():
    sim = lab()
    cloud = sim._hosts["inet"]
    assert isinstance(cloud, InternetCloud)
    ports = {p["port"]: p["address"] for p in cloud.config()["ports"]}
    assert ports == {"eth0": "203.0.113.1/24", "eth1": "198.51.100.1/24", "eth2": "192.0.2.1/24"}


def test_the_router_reaches_its_isp_and_the_internet():
    sim = lab()
    assert ok(ping(sim, "r1", "203.0.113.1"))
    assert ok(ping(sim, "r1", "8.8.8.8"))
    # Nothing answers at an unused address.
    assert not ok(ping(sim, "r1", "8.8.8.9"))
    assert any("nothing answers at 8.8.8.9" in r for r in drops(sim))


def test_a_private_pc_needs_nat():
    sim = lab()
    out = ping(sim, "pc1", "8.8.8.8")
    assert not ok(out)
    assert any("192.168.1.10 is a private address" in r and "NAT" in r for r in drops(sim))
    sim = lab(*PAT)
    assert ok(ping(sim, "pc1", "8.8.8.8"))


def test_internet_round_trips_are_longer_than_the_isp_link():
    sim = lab()
    near = ping(sim, "r1", "203.0.113.1")
    far = ping(sim, "r1", "8.8.8.8")

    def avg(out):
        return int(out.split("min/avg/max = ")[1].split("/")[1])
    assert avg(far) > avg(near) + LATENCY // 2


def test_dns_names_resolve_through_a_public_resolver():
    sim = lab(*PAT)
    out = cli(sim, "pc1").execute("nslookup www.cisco.com")
    assert "72.163.4.185" in out
    out = ping(sim, "pc1", "www.example.com")
    assert "93.184.215.14" in out and ok(out)
    out = cli(sim, "pc1").execute("nslookup nosuch.invalid")
    assert "72.163.4.185" not in out and "Non-existent" in out or "can't find" in out.lower()


def test_traceroute_shows_the_isp_edge_core_and_host():
    sim = lab(*PAT)
    out = cli(sim, "pc1").execute("tracert 8.8.8.8")
    lines = [l for l in out.splitlines() if l.strip()[:1].isdigit()]
    assert [l.split()[-1] for l in lines] == ["192.168.1.1", "203.0.113.1", "100.64.0.1", "8.8.8.8"]
    out = cli(sim, "r1").execute("traceroute 1.1.1.1")
    assert "203.0.113.1" in out and "100.64.0.1" in out and "1.1.1.1" in out


def test_two_sites_reach_each_other_through_the_cloud():
    sim = lab(*PAT, "ip nat inside source static 192.168.1.10 203.0.113.10",
              r2_extra=("access-list 1 permit 192.168.2.0 0.0.0.255", "interface gi0/0", "ip nat inside",
                        "interface gi0/1", "ip nat outside", "exit",
                        "ip nat inside source list 1 interface gi0/1 overload"))
    # PC2 (site 2, PAT) pings PC1's static public address at site 1.
    assert ok(ping(sim, "pc2", "203.0.113.10"))
    assert ok(ping(sim, "r2", "203.0.113.2"))


# -- the lab's own addresses and hosts ------------------------------------------

OWN = {"ports": [{"port": "eth0", "address": "100.20.30.1/30"}],
       "hosts": [{"address": "198.18.5.10", "name": "www.mycompany.com", "dns": False},
                 {"address": "198.18.5.53", "name": "", "dns": True}]}


def test_the_lab_can_give_its_own_hosts():
    sim = lab(*PAT, pc_dns="198.18.5.53")
    sim._hosts["inet"].configure({"hosts": OWN["hosts"]})
    assert ok(ping(sim, "pc1", "198.18.5.10"))
    assert ok(ping(sim, "pc1", "www.mycompany.com"))
    assert "198.18.5.10" in cli(sim, "pc1").execute("nslookup mycompany.com")
    # The built-in hosts are gone, and a host that isn't a DNS server doesn't resolve.
    assert not ok(ping(sim, "pc1", "8.8.8.8"))
    out = cli(sim, "pc1").execute("nslookup www.mycompany.com 198.18.5.10")
    assert "Address:  198.18.5.10\n\nName:" not in out


def test_changing_an_isp_address_cuts_off_the_old_one():
    sim = lab()
    assert ok(ping(sim, "r1", "8.8.8.8"))          # the ISP is in R1's ARP cache
    sim._hosts["inet"].configure(OWN | {"hosts": None}, bounce=True)
    sim.run()
    assert not ok(ping(sim, "r1", "8.8.8.8"))
    conf(sim, "r1", "interface gi0/1", "ip address 100.20.30.2 255.255.255.252", "exit",
         "no ip route 0.0.0.0 0.0.0.0 203.0.113.1", "ip route 0.0.0.0 0.0.0.0 100.20.30.1")
    assert ok(ping(sim, "r1", "100.20.30.1"))
    assert ok(ping(sim, "r1", "8.8.8.8"))
    assert ok(ping(sim, "r2", "8.8.8.8"))          # the other port didn't change
    assert ok(ping(sim, "r2", "100.20.30.2"))


def test_the_configuration_is_kept_with_the_lab():
    sim = lab()
    sim._hosts["inet"].configure(OWN | {"ports": OWN["ports"] + [{"port": "eth2", "address": ""}]})
    kept = lab_state(sim, "inet")
    again = lab()
    assert apply_lab_state(again, "inet", kept) == []
    assert lab_state(again, "inet") == kept
    ports = {p["port"]: p["address"] for p in kept["cloud"]["ports"]}
    assert ports == {"eth0": "100.20.30.1/30", "eth1": "198.51.100.1/24", "eth2": ""}
    # A lab saved before the cloud could be configured keeps the defaults.
    old = lab()
    default = lab_state(old, "inet")
    assert apply_lab_state(old, "inet", {}) == [] and lab_state(old, "inet") == default
    assert apply_lab_state(old, "inet", {"cloud": {"hosts": [{"address": "10.0.0.1"}]}})


def port(address, name="eth0"):
    return {"ports": [{"port": name, "address": address}]}


def hosts(*addresses, name=""):
    return {"hosts": [{"address": a, "name": name} for a in addresses]}


@pytest.mark.parametrize("data, why", [
    (port("192.168.1.1/24"), "private"),
    (port("100.64.9.1/24"), "private"),
    (port("224.1.1.1/24"), "multicast"),
    (port("203.0.113.0/24"), "not a host address"),
    (port("203.0.113.1"), "not a host address"),
    (port("20.0.0.1/99"), "not a host address"),
    (port("20.0.0.1/32"), "/8 to /31"),
    (port("198.51.100.9/25"), "overlap"),
    (port("8.8.8.1/24"), "inside the subnet of eth0"),
    (port("20.0.0.1/24", "eth9"), "no port eth9"),
    (hosts("10.1.1.1"), "private"),
    (hosts("239.1.1.1"), "multicast"),
    (hosts("nonsense"), "not an IPv4 address"),
    (hosts(""), "not an IPv4 address"),
    (hosts("20.0.0.1", "20.0.0.1"), "used twice"),
    (hosts("203.0.113.50"), "inside the subnet of eth0"),
    (hosts("20.0.0.1", name="bad name!"), "not a valid host name"),
    (hosts(*(f"20.0.0.{n}" for n in range(1, 102))), "At most 100"),
    ({"hosts": "x"}, "expected a list"),
    ({"ports": ["x"]}, "expected a list"),
])
def test_a_bad_value_is_refused_and_changes_nothing(data, why):
    cloud = lab()._hosts["inet"]
    before = cloud.config()
    with pytest.raises(ValueError, match=why):
        cloud.configure(data)
    assert cloud.config() == before

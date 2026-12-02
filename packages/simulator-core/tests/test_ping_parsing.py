"""
How ping reads its target, as IOS does: any dotted quad (a subnet's
broadcast address included), octets with leading zeros taken as decimal,
and "% Unrecognized host" for anything that is not an address.

    PC1 ── Fa0/1 SW1 (Vlan1 192.168.1.10) Fa0/2 ── PC2
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.cli.helpers import _parse_ipv4
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


@pytest.mark.parametrize("text, expected", [
    ("192.168.1.255", "192.168.1.255"),
    ("192.168.001.010", "192.168.1.10"),
    ("010.0.0.1", "10.0.0.1"),
    (" 10.0.0.1 ", "10.0.0.1"),
    ("192.168..255", None),
    ("192.168.1.256", None),
    ("192.168.1", None),
    ("192.168.1.1.1", None),
    ("1234.1.1.1", None),
    ("pc2", None),
])
def test_parse_ipv4(text, expected):
    result = _parse_ipv4(text)
    assert (str(result) if result is not None else None) == expected


@pytest.fixture()
def sw1():
    topo = Topology()
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1", supports_svi=True)
    for n in (1, 2):
        sw.add_interface(Interface(name=f"FastEthernet0/{n}", mac=MACAddress(f"aa:00:00:00:01:0{n}")))
    topo.add_device(sw)
    for i in (1, 2):
        pc = Device(id=f"pc{i}", model=DeviceModel.HOST, hostname=f"PC{i}")
        eth = Interface(name="eth0", mac=MACAddress(f"00:50:79:66:68:0{i}"))
        eth.set_ip(f"192.168.1.{i}/24")
        pc.add_interface(eth)
        topo.add_device(pc)
        topo.add_link(Link(id=f"l{i}", endpoint_a=(f"pc{i}", "eth0"),
                           endpoint_b=("sw1", f"FastEthernet0/{i}")))
    sim = Simulation(topo, seed=1)
    session = CLISession(device_id="sw1", simulation=sim)
    for command in ("enable", "configure terminal", "interface vlan 1",
                    "ip address 192.168.1.10 255.255.255.0", "no shutdown", "end"):
        session.execute(command)
    return session


def test_ping_with_leading_zeros(sw1):
    out = sw1.execute("ping 192.168.001.001")
    assert "Sending 5, 100-byte ICMP Echos to 192.168.1.1," in out
    assert ".!!!!" in out          # the first echo waits for ARP, as on IOS


def test_ping_the_subnet_broadcast_is_sent(sw1):
    out = sw1.execute("ping 192.168.1.255")
    assert "Unrecognized host" not in out
    assert "Sending 5, 100-byte ICMP Echos to 192.168.1.255," in out


@pytest.mark.parametrize("target", ["192.168..255", "192.168.1.256", "nosuchhost"])
def test_ping_not_an_address(sw1, target):
    assert sw1.execute(f"ping {target}") == "% Unrecognized host or address, or protocol not running."

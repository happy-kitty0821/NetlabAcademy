"""
Catalyst 9300-48P, ISR 4331 and ASR 1001-X: what they say they are (CDP,
show version, flash, boot text), the ASR's lack of CME, and traffic across
their gigabit and 10G ports.

    PC1 10.0.10.10 ── Gi1/0/1 (VLAN 10)  C9300  SVIs 10.0.10.1, 10.0.99.1
                      Te1/1/1 (VLAN 99) ── Te0/0/0 ASR1 10.0.99.2
                                           Gi0/0/0 172.16.0.1/30 ── Gi0/0/0 ISR1 172.16.0.2/30
                                                                    Gi0/0/1 192.168.1.1 ── PC3
"""

from __future__ import annotations

import random

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel

ACCESS = ["ip routing", "vlan 10", "vlan 99", "exit",
          "interface gi1/0/1", "switchport mode access", "switchport access vlan 10",
          "interface te1/1/1", "switchport mode access", "switchport access vlan 99", "exit",
          "interface vlan 10", "ip address 10.0.10.1 255.255.255.0", "no shutdown",
          "interface vlan 99", "ip address 10.0.99.1 255.255.255.0", "no shutdown", "exit",
          "ip route 0.0.0.0 0.0.0.0 10.0.99.2"]
ASR = ["interface te0/0/0", "ip address 10.0.99.2 255.255.255.0", "no shutdown",
       "interface gi0/0/0", "ip address 172.16.0.1 255.255.255.252", "no shutdown", "exit",
       "ip route 10.0.0.0 255.255.0.0 10.0.99.1",
       "ip route 192.168.1.0 255.255.255.0 172.16.0.2"]
ISR = ["interface gi0/0/0", "ip address 172.16.0.2 255.255.255.252", "no shutdown",
       "interface gi0/0/1", "ip address 192.168.1.1 255.255.255.0", "no shutdown", "exit",
       "ip route 0.0.0.0 0.0.0.0 172.16.0.1"]


def _host(topo, rng, name, ip, gw):
    pc = Device(id=name, model=DeviceModel.HOST, hostname=name.upper())
    eth = Interface(name="eth0", mac=MACAddress.generate(rng))
    eth.set_ip(ip)
    eth.set_gateway(gw)
    pc.add_interface(eth)
    topo.add_device(pc)


def _router(topo, rng, dev_id, platform, ports):
    r = Device(id=dev_id, model=DeviceModel.ROUTER, hostname=dev_id.upper())
    r.supports_svi = r.supports_l3_routing = True
    r.platform = platform
    for name in ports:
        r.add_interface(Interface(name=name, mac=MACAddress.generate(rng)))
    topo.add_device(r)


@pytest.fixture()
def sim() -> Simulation:
    rng = random.Random(11)
    topo = Topology()
    sw = Device(id="access", model=DeviceModel.SWITCH, hostname="ACCESS")
    sw.supports_svi = sw.supports_l3_routing = True
    sw.platform = "C9300"
    for n in range(1, 49):
        sw.add_interface(Interface(name=f"Gi1/0/{n}", mac=MACAddress.generate(rng)))
    for n in range(1, 9):
        sw.add_interface(Interface(name=f"Te1/1/{n}", mac=MACAddress.generate(rng)))
    topo.add_device(sw)
    _router(topo, rng, "asr1", "ASR1001X",
            [f"Gi0/0/{n}" for n in range(6)] + ["Te0/0/0", "Te0/0/1"])
    _router(topo, rng, "isr1", "ISR4331", [f"Gi0/0/{n}" for n in range(3)])
    _host(topo, rng, "pc1", "10.0.10.10/24", "10.0.10.1")
    _host(topo, rng, "pc3", "192.168.1.10/24", "192.168.1.1")
    for i, (a, b) in enumerate([(("pc1", "eth0"), ("access", "Gi1/0/1")),
                                (("access", "Te1/1/1"), ("asr1", "Te0/0/0")),
                                (("asr1", "Gi0/0/0"), ("isr1", "Gi0/0/0")),
                                (("isr1", "Gi0/0/1"), ("pc3", "eth0"))]):
        topo.add_link(Link(id=f"l{i}", endpoint_a=a, endpoint_b=b))
    sim = Simulation(topo, seed=11)
    for device, lines in (("access", ACCESS), ("asr1", ASR), ("isr1", ISR)):
        c = CLISession(device_id=device, simulation=sim)
        for line in ["enable", "configure terminal", *lines, "end"]:
            c.execute(line)
    sim.advance_time(60)
    sim.run()
    return sim


def cli(sim: Simulation, device: str) -> CLISession:
    s = CLISession(device_id=device, simulation=sim)
    s.execute("enable")
    return s


def test_traffic_crosses_gigabit_and_10g_ports(sim):
    out = cli(sim, "pc1").execute("ping 192.168.1.10")
    assert "!!!!!" in out


def test_cdp_names_each_platform(sim):
    on_asr = cli(sim, "asr1").execute("show cdp neighbors detail")
    assert "Platform: C9300-48P" in on_asr and "Platform: ISR4331/K9" in on_asr
    assert "Platform: ASR1001-X" in cli(sim, "isr1").execute("show cdp neighbors detail")
    assert "ASR1001-X" in cli(sim, "access").execute("show cdp neighbors")


def test_show_version_9300(sim):
    out = cli(sim, "access").execute("show version")
    assert "Cisco IOS XE Software, Version 17.06.04" in out
    assert "cisco C9300-48P (X86) processor" in out
    assert "48 Gigabit Ethernet interfaces" in out
    assert "8 Ten Gigabit Ethernet interfaces" in out
    assert "*    1 56    C9300-48P" in out
    assert 'System image file is "flash:cat9k_iosxe.17.06.04.SPA.bin"' in out


def test_show_version_ios_xe_routers(sim):
    isr = cli(sim, "isr1").execute("show version")
    assert "ISR Software (X86_64_LINUX_IOSD-UNIVERSALK9-M)" in isr
    assert "cisco ISR4331/K9 (1RU) processor" in isr
    assert "3 Gigabit Ethernet interfaces" in isr and "Ten Gigabit" not in isr
    assert 'System image file is "bootflash:isr4300-universalk9.17.06.04.SPA.bin"' in isr
    assert "Configuration register is 0x2102" in isr
    asr = cli(sim, "asr1").execute("show version")
    assert "ASR1000 Software (X86_64_LINUX_IOSD-UNIVERSALK9-M)" in asr
    assert "cisco ASR1001-X (1NG) processor" in asr
    assert "6 Gigabit Ethernet interfaces" in asr
    assert "2 Ten Gigabit Ethernet interfaces" in asr
    assert asr == cli(sim, "asr1").execute("show version")       # same serial every time


def test_ios_xe_routers_keep_their_image_in_bootflash(sim):
    out = cli(sim, "isr1").execute("dir bootflash:")
    assert out.startswith("Directory of bootflash:/")
    assert "isr4300-universalk9.17.06.04.SPA.bin" in out
    assert "asr1001x-universalk9.17.06.04.SPA.bin" in cli(sim, "asr1").execute("dir")


def test_reload_shows_the_platform(sim):
    isr = cli(sim, "isr1")
    isr.execute("write memory")
    isr.execute("reload")
    banner = isr.execute("")
    assert "simulated ISR 4331 ROM monitor" in banner
    assert "ISR4331/K9 platform with 4194304 Kbytes of main memory" in banner
    assert "Loading bootflash:isr4300-universalk9.17.06.04.SPA.bin" in banner
    assert "NetLab Academy IOS (simulated), ISR4300 (ISR 4331)" in isr.execute("")


def test_asr_has_no_cme_but_keeps_sip_trunks(sim):
    asr = cli(sim, "asr1")
    asr.execute("configure terminal")
    for command in ("telephony-service", "ephone-dn 1", "ephone 1"):
        assert "Invalid input" in asr.execute(command), command
    assert "Invalid input" not in asr.execute("voice service voip")
    asr.execute("end")
    assert "Invalid input" in asr.execute("show telephony-service")
    isr = cli(sim, "isr1")
    isr.execute("configure terminal")
    assert "Invalid input" not in isr.execute("telephony-service")

"""A PC's console is a command prompt, not IOS: no enable or configure mode."""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.cli.session import CLIMode
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel


@pytest.fixture()
def lab():
    topo = Topology()
    for n, dev_id in enumerate(("pc1", "pc2")):
        pc = Device(id=dev_id, model=DeviceModel.HOST, hostname=dev_id.upper())
        pc.add_interface(Interface(name="eth0", mac=MACAddress(f"aa:00:00:00:00:{n + 1:02x}")))
        topo.add_device(pc)
    sw = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    for n in range(1, 3):
        sw.add_interface(Interface(name=f"Fa0/{n}", mac=MACAddress(f"aa:00:00:00:01:{n:02x}")))
    topo.add_device(sw)
    topo.add_link(Link(id="l1", endpoint_a=("pc1", "eth0"), endpoint_b=("sw1", "Fa0/1")))
    topo.add_link(Link(id="l2", endpoint_a=("pc2", "eth0"), endpoint_b=("sw1", "Fa0/2")))
    sim = Simulation(topo, seed=1)
    return sim, {d: CLISession(device_id=d, simulation=sim) for d in ("pc1", "pc2", "sw1")}


@pytest.mark.parametrize("command", [
    "enable", "en", "configure", "conf t", "wr", "write memory", "do wr",
    "copy running-config startup-config", "show running-config", "sh ip int br",
])
def test_ios_commands_explain_instead_of_changing_mode(lab, command):
    _, s = lab
    out = s["pc1"].execute(command)
    assert "end device" in out and "ipconfig" in out
    assert s["pc1"].mode == CLIMode.USER_EXEC
    assert s["pc1"].prompt() == "PC1>"


def test_unknown_word_is_still_invalid_input(lab):
    _, s = lab
    out = s["pc1"].execute("frobnicate")
    assert "% Invalid input detected at '^' marker." in out
    assert "end device" not in out


def test_help_lists_only_pc_commands(lab):
    _, s = lab
    words = [line.split()[0] for line in s["pc1"].execute("?").splitlines() if line.strip()]
    assert words == ["arp", "curl", "exit", "help", "ipconfig", "ipv6config", "nslookup", "ping",
                     "ssh", "telnet", "tracert"]
    assert s["pc1"].execute("help") == s["pc1"].execute("?")
    # A switch keeps its IOS commands.
    assert "enable" in s["sw1"].execute("?")


def test_ping_with_windows_count_and_arp(lab):
    _, s = lab
    assert s["pc1"].execute("arp -a") == "No ARP Entries Found"
    s["pc1"].execute("ipconfig 10.0.0.1 255.255.255.0")
    s["pc2"].execute("ipconfig 10.0.0.2 255.255.255.0")
    out = s["pc1"].execute("ping 10.0.0.2 -n 2")
    assert "Sending 2," in out and "(2/2)" in out
    arp = s["pc1"].execute("arp -a")
    assert "10.0.0.2" in arp and "aa00.0000.0002" in arp and "dynamic" in arp
    assert "Usage" in s["pc1"].execute("arp")

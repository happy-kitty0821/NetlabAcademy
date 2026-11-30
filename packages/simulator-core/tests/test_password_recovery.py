"""
Reload and password recovery.

    R1 Gi0/0 ── Fa0/1 SW1 Fa0/3 ── PC1

A student who sets ``login local`` on the console with no ``username``
(or forgets the enable secret) and saves is locked out, as on real IOS.
They get back in the way real equipment allows:

- Router: power cycle, Break → ``rommon``, ``confreg 0x2142``, ``reset``;
  IOS boots without the startup-config; ``copy startup-config
  running-config``, fix the credentials, ``config-register 0x2102``, save.
- Switch: power cycle, Mode button → ``switch:``, ``flash_init``,
  ``rename flash:config.text flash:config.old``, ``boot``; then rename it
  back, ``copy flash:config.text running-config``, fix, save.
"""

from __future__ import annotations

import pytest

from simulator_core.addresses import MACAddress
from simulator_core.cli import CLISession
from simulator_core.cli.engine import CLIMode
from simulator_core.simulation import Simulation
from simulator_core.topology import Device, Interface, Link, Topology
from simulator_core.types import DeviceModel, InterfaceState


@pytest.fixture()
def lab():
    topo = Topology()
    r1 = Device(id="r1", model=DeviceModel.ROUTER, hostname="R1")
    r1.supports_svi = r1.supports_l3_routing = True
    for n in range(2):
        r1.add_interface(Interface(name=f"GigabitEthernet0/{n}",
                                   mac=MACAddress(f"aa:bb:cc:00:01:{n:02x}")))
    sw1 = Device(id="sw1", model=DeviceModel.SWITCH, hostname="SW1")
    sw1.supports_svi = True
    for n in range(1, 5):
        sw1.add_interface(Interface(name=f"FastEthernet0/{n}",
                                    mac=MACAddress(f"aa:00:00:00:01:{n:02x}")))
    pc = Device(id="pc1", model=DeviceModel.HOST, hostname="PC1")
    pc.add_interface(Interface(name="FastEthernet0", mac=MACAddress("00:50:79:66:68:01")))
    for d in (r1, sw1, pc):
        topo.add_device(d)
    topo.add_link(Link(id="l0", endpoint_a=("r1", "GigabitEthernet0/0"),
                       endpoint_b=("sw1", "FastEthernet0/1")))
    topo.add_link(Link(id="l1", endpoint_a=("pc1", "FastEthernet0"),
                       endpoint_b=("sw1", "FastEthernet0/3")))
    sim = Simulation(topo, seed=1)
    s = {d: CLISession(device_id=d, simulation=sim) for d in ("r1", "sw1")}
    for sess in s.values():
        sess.execute("enable")
    return sim, s


def _cfg(session: CLISession, *lines: str) -> list[str]:
    session.execute("configure terminal")
    out = [session.execute(line) for line in lines]
    session.execute("end")
    return out


def _save(session: CLISession) -> None:
    assert session.execute("write memory") == "Building configuration...\n[OK]"


def _lock_out(session: CLISession) -> None:
    """The reported mistake: enable secret + login local, no users, saved."""
    _cfg(session, "enable secret class", "line con 0", "login local")
    _save(session)
    session.execute("exit")
    session.execute("")


def _assert_locked_out(session: CLISession) -> None:
    assert session.pending_input == "login_user"
    session.execute("admin")
    assert session.execute("cisco").startswith("% Login invalid")
    assert session.pending_input == "login_user"


def _boot_to_exec(session: CLISession, *, setup_dialog: bool) -> str:
    """Let the boot window pass, answer the setup dialog, press RETURN."""
    assert session.boot_window
    return _ios_loaded(session, session.execute(""), setup_dialog=setup_dialog)


def _ios_loaded(session: CLISession, out: str, *, setup_dialog: bool) -> str:
    """After IOS has loaded: answer the setup dialog, press RETURN."""
    if setup_dialog:
        assert "System Configuration Dialog" in out
        assert session.prompt().startswith("Would you like to enter the initial")
        session.execute("no")
    else:
        assert "Press RETURN to get started" in out
    assert session.pending_input == "press_return"
    return session.execute("")


def _ip_brief(session: CLISession, iface: str) -> str:
    out = session.execute("show ip interface brief")
    return next(l for l in out.splitlines() if l.startswith(iface + " "))


# ---------------------------------------------------------------------------
# The lockout, and reload
# ---------------------------------------------------------------------------

def test_power_cycle_keeps_the_saved_lockout(lab):
    """Rebooting normally loads the saved config, so the lockout stays."""
    sim, s = lab
    _lock_out(s["sw1"])
    _assert_locked_out(s["sw1"])
    s["sw1"].power_cycle()
    out = _boot_to_exec(s["sw1"], setup_dialog=False)
    assert "User Access Verification" in out
    _assert_locked_out(s["sw1"])


def test_break_is_ignored_while_ios_runs(lab):
    sim, s = lab
    assert s["r1"].send_break() == ""
    assert s["r1"].boot_loader is None
    assert s["r1"].prompt() == "R1#"


def test_reload_loses_unsaved_changes(lab):
    sim, s = lab
    _cfg(s["r1"], "hostname EDGE", "interface g0/0", "ip address 10.0.0.1 255.255.255.0")
    _save(s["r1"])
    _cfg(s["r1"], "hostname OOPS")
    assert s["r1"].execute("reload") == ""
    assert s["r1"].prompt() == "System configuration has been modified. Save? [yes/no]: "
    assert s["r1"].execute("maybe") == "% Please answer 'yes' or 'no'."
    assert s["r1"].execute("no") == ""
    assert s["r1"].prompt() == "Proceed with reload? [confirm]"
    assert "ROM monitor" in s["r1"].execute("")
    _boot_to_exec(s["r1"], setup_dialog=False)
    assert s["r1"].prompt() == "EDGE>"
    s["r1"].execute("enable")
    assert "10.0.0.1" in _ip_brief(s["r1"], "GigabitEthernet0/0")


def test_reload_can_save_first(lab):
    sim, s = lab
    _cfg(s["sw1"], "hostname ACCESS1")
    s["sw1"].execute("reload")
    assert s["sw1"].execute("yes") == "Building configuration...\n[OK]"
    s["sw1"].execute("")
    _boot_to_exec(s["sw1"], setup_dialog=False)
    assert s["sw1"].prompt() == "ACCESS1>"


def test_reload_not_confirmed_does_nothing(lab):
    sim, s = lab
    s["r1"].execute("reload")
    assert s["r1"].prompt() == "Proceed with reload? [confirm]"
    assert s["r1"].execute("n") == ""
    assert s["r1"].prompt() == "R1#"
    assert not s["r1"].booting


def test_unsaved_device_boots_into_the_setup_dialog(lab):
    sim, s = lab
    _cfg(s["r1"], "hostname EDGE")
    s["r1"].power_cycle()
    _boot_to_exec(s["r1"], setup_dialog=True)
    assert s["r1"].prompt() == "R1>"


def test_neighbours_see_the_link_down_while_the_device_reboots(lab):
    sim, s = lab
    port = sim.topology.devices["r1"].interfaces["GigabitEthernet0/0"]
    assert port.oper_state == InterfaceState.UP
    s["sw1"].power_cycle()
    assert port.oper_state == InterfaceState.DOWN
    s["sw1"].send_break()
    assert port.oper_state == InterfaceState.DOWN
    s["sw1"].execute("boot")
    assert port.oper_state == InterfaceState.UP


def test_saved_config_restores_switch_state(lab):
    """
    Switchports come back from the saved config, not just the passwords.
    VLANs are in flash:vlan.dat, so they reflect the latest changes, saved
    or not, as on a 2960 in VTP server mode.
    """
    sim, s = lab
    _cfg(s["sw1"], "vlan 10", "name USERS", "vlan 30", "exit",
         "interface fa0/3", "switchport access vlan 10")
    _save(s["sw1"])
    _cfg(s["sw1"], "interface fa0/3", "switchport access vlan 30", "exit", "no vlan 10")
    s["sw1"].power_cycle()
    _boot_to_exec(s["sw1"], setup_dialog=False)
    s["sw1"].execute("enable")
    assert sim.topology.devices["sw1"].interfaces["FastEthernet0/3"].vlan == 10
    vlans = s["sw1"].execute("show vlan brief")
    assert "USERS" not in vlans and "VLAN0030" in vlans


# ---------------------------------------------------------------------------
# Router: ROMMON and the configuration register
# ---------------------------------------------------------------------------

def test_router_password_recovery(lab):
    sim, s = lab
    r1 = s["r1"]
    _cfg(r1, "hostname EDGE", "interface g0/0", "ip address 10.0.0.1 255.255.255.0",
         "no shutdown")
    _lock_out(r1)
    _assert_locked_out(r1)

    # Power cycle and Break into ROM monitor.
    assert "Send Break" in r1.power_cycle()
    assert r1.boot_window
    assert "aborted due to user interrupt" in r1.send_break()
    assert r1.prompt() == "rommon 1 > "
    assert r1.execute("show run") == 'monitor: command "show" not found'
    assert r1.prompt() == "rommon 2 > "
    assert r1.execute("confreg 0x2142") == (
        "\nYou must reset or power cycle for new config to take effect")
    assert "ignore system config info" in r1.execute("confreg")
    r1.execute("reset")

    # IOS boots without the startup-config: no passwords, lab hostname.
    _boot_to_exec(r1, setup_dialog=True)
    assert r1.prompt() == "R1>"
    assert r1.execute("enable") == ""
    assert r1.prompt() == "R1#"
    assert "Configuration register is 0x2142" in r1.execute("show version")
    assert "enable secret" in r1.execute("show startup-config")
    assert "config-register 0x2142" in r1.execute("show running-config")

    # Bring the saved configuration back, then fix the login.
    assert r1.execute("copy startup-config running-config") == ""
    assert r1.prompt() == "Destination filename [running-config]? "
    assert "bytes copied" in r1.execute("")
    assert r1.prompt() == "EDGE#"
    assert "10.0.0.1" in _ip_brief(r1, "GigabitEthernet0/0")
    _cfg(r1, "username admin privilege 15 secret cisco", "config-register 0x2102")
    assert "(will be 0x2102 at next reload)" in r1.execute("show version")
    _save(r1)

    # A normal reload now boots the fixed configuration.
    r1.execute("reload")
    r1.execute("")
    out = _boot_to_exec(r1, setup_dialog=False)
    assert "User Access Verification" in out
    r1.execute("admin")
    assert r1.execute("cisco") == ""
    assert r1.prompt() == "EDGE#"
    assert "Configuration register is 0x2102\n" in r1.execute("show version")
    assert "config-register" not in r1.execute("show running-config")


def test_forgotten_enable_secret_is_replaced(lab):
    sim, s = lab
    r1 = s["r1"]
    _cfg(r1, "enable secret forgotten")
    _save(r1)
    r1.execute("disable")
    r1.execute("enable")
    assert r1.input_hidden
    for _ in range(3):
        r1.execute("guess")
    assert r1.mode == CLIMode.USER_EXEC
    r1.power_cycle()
    r1.send_break()
    r1.execute("confreg 0x2142")
    r1.execute("boot")
    r1.execute("no")
    r1.execute("")
    r1.execute("enable")
    r1.execute("copy startup-config running-config")
    r1.execute("")
    _cfg(r1, "enable secret newpass", "config-register 0x2102")
    _save(r1)
    r1.power_cycle()
    _boot_to_exec(r1, setup_dialog=False)
    r1.execute("enable")
    assert r1.execute("newpass") == ""
    assert r1.mode == CLIMode.PRIV_EXEC


def test_rommon_rejects_bad_confreg(lab):
    sim, s = lab
    s["r1"].power_cycle()
    s["r1"].send_break()
    assert "invalid value" in s["r1"].execute("confreg 0xZZ")
    assert "invalid value" in s["r1"].execute("confreg 0x12345")
    assert "confreg" in s["r1"].execute("?")


def test_config_register_is_router_only(lab):
    sim, s = lab
    s["sw1"].execute("configure terminal")
    assert "Invalid input" in s["sw1"].execute("config-register 0x2142")
    s["r1"].execute("configure terminal")
    assert "Invalid input" in s["r1"].execute("config-register 0xFFFFF")
    assert s["r1"].execute("config-register 0x2142") == ""


# ---------------------------------------------------------------------------
# Switch: the Mode button and flash:config.text
# ---------------------------------------------------------------------------

def test_switch_password_recovery(lab):
    sim, s = lab
    sw = s["sw1"]
    _cfg(sw, "hostname ACCESS1", "vlan 10", "name USERS", "exit",
         "interface fa0/3", "switchport access vlan 10")
    _lock_out(sw)
    _assert_locked_out(sw)

    # Power cycle with the Mode button held: the boot loader.
    assert "Mode button" in sw.power_cycle()
    assert "flash_init" in sw.send_break()
    assert sw.prompt() == "switch: "
    assert "flash_init" in sw.execute("dir flash:")      # not initialised yet
    assert "done Initializing Flash" in sw.execute("flash_init")
    assert "config.text" in sw.execute("dir flash:")
    assert sw.execute("rename flash:config.text flash:config.old") == ""
    listing = sw.execute("dir flash:")
    assert "config.old" in listing and "config.text" not in listing
    assert sw.execute("bogus") == "Unknown cmd: bogus"

    # No config.text: the switch boots unconfigured.
    _ios_loaded(sw, sw.execute("boot"), setup_dialog=True)
    assert sw.prompt() == "SW1>"
    sw.execute("enable")
    assert sw.prompt() == "SW1#"
    assert sw.execute("show startup-config") == "startup-config is not present"

    # Put the file back and load it.
    assert sw.execute("rename flash:config.old flash:config.text") == ""
    assert sw.execute("copy flash:config.text running-config") == ""
    assert "bytes copied" in sw.execute("")
    assert sw.prompt() == "ACCESS1#"
    assert "USERS" in sw.execute("show vlan brief")
    _cfg(sw, "username admin privilege 15 secret cisco")
    _save(sw)

    sw.power_cycle()
    out = _boot_to_exec(sw, setup_dialog=False)
    assert "User Access Verification" in out
    sw.execute("admin")
    assert sw.execute("cisco") == ""
    assert sw.prompt() == "ACCESS1#"


def test_switch_copy_from_renamed_file(lab):
    """Students may also load config.old directly, then save."""
    sim, s = lab
    sw = s["sw1"]
    _lock_out(sw)
    sw.power_cycle()
    sw.send_break()
    sw.execute("flash_init")
    sw.execute("rename flash:config.text flash:config.old")
    sw.execute("boot")
    sw.execute("no")
    sw.execute("")
    sw.execute("enable")
    assert "%Error opening flash:missing" in sw.execute("copy flash:missing running-config")
    sw.execute("copy flash:config.old system:running-config")
    sw.execute("")
    _cfg(sw, "line con 0", "no login")
    _save(sw)
    assert "config.old" in sw.execute("dir flash:")
    sw.power_cycle()
    out = _boot_to_exec(sw, setup_dialog=False)
    assert "User Access Verification" not in out
    assert sw.prompt() == "SW1>"


def test_console_is_quiet_while_booting(lab):
    sim, s = lab
    s["sw1"].drain_console()
    s["sw1"].power_cycle()
    s["sw1"].send_break()
    assert s["sw1"].drain_console() == []
    s["sw1"].execute("boot")
    assert any("changed state to up" in m for m in s["sw1"].drain_console())


# ---------------------------------------------------------------------------
# The boot window without a console, and what a reload keeps
# ---------------------------------------------------------------------------

def test_boot_finishes_on_its_own_without_a_console(lab):
    """Power cycled and the console closed: the device still comes back."""
    from simulator_core.cli.boot import BOOT_WINDOW_SECONDS
    sim, s = lab
    _save(s["r1"])
    s["r1"].power_cycle()
    assert sim.is_offline("r1")
    sim.advance_time(BOOT_WINDOW_SECONDS - 1)
    assert sim.is_offline("r1") and s["r1"].boot_window
    sim.advance_time(1)
    assert not sim.is_offline("r1")
    assert s["r1"].pending_input == "press_return"
    assert any("Press RETURN to get started" in m for m in s["r1"].drain_console())


def test_break_or_boot_cancels_the_boot_timer(lab):
    sim, s = lab
    s["r1"].power_cycle()
    s["r1"].send_break()
    sim.advance_time(60)
    assert s["r1"].prompt() == "rommon 1 > "     # still in ROM monitor
    s["sw1"].power_cycle()
    s["sw1"].execute("")                            # the console continued it
    sim.advance_time(60)
    assert s["sw1"].pending_input == "setup_dialog"


def test_typing_during_the_boot_window_is_ignored(lab):
    sim, s = lab
    s["r1"].power_cycle()
    assert s["r1"].execute("enable") == ""
    assert s["r1"].boot_window                     # still booting
    s["r1"].send_break()
    assert s["r1"].prompt() == "rommon 1 > "


def test_reload_starts_learned_tables_empty(lab):
    from ipaddress import IPv4Address
    from simulator_core.l2.dhcp_snooping import SnoopingBinding
    from simulator_core.l2.port_security import (
        SECURE_DYNAMIC, SECURE_STICKY, SecureAddress)
    from simulator_core.l3.dhcp import DHCPBinding
    sim, s = lab
    _cfg(s["r1"], "ip dhcp pool LAN", "network 192.168.1.0 255.255.255.0")
    _cfg(s["sw1"], "ip dhcp snooping", "ip dhcp snooping vlan 1",
         "ip arp inspection vlan 1",
         "ip source binding 0050.7966.6802 vlan 1 192.168.1.20 interface fa0/4",
         "interface fa0/3", "switchport mode access", "switchport port-security",
         "switchport port-security maximum 3")
    router, switch = sim.get_router("r1"), sim.get_switch("sw1")
    ip = IPv4Address("192.168.1.11")
    router.dhcp.bindings[ip] = DHCPBinding(ip, "0050.7966.6801", "LAN", None)
    router.dhcp.received["DHCPDISCOVER"] = 1
    switch.snooping.bindings[("00:50:79:66:68:01", 1)] = SnoopingBinding(
        "00:50:79:66:68:01", ip, 1, "FastEthernet0/3", None)
    switch.dai.stats_for(1).dropped = 7
    psec = switch.port_security_config("FastEthernet0/3")
    psec.addresses[("00:50:79:66:68:01", 1)] = SecureAddress(SECURE_DYNAMIC)
    psec.addresses[("00:50:79:66:68:09", 1)] = SecureAddress(SECURE_STICKY)
    _save(s["r1"])
    _save(s["sw1"])

    for dev in ("r1", "sw1"):
        s[dev].power_cycle()
        _boot_to_exec(s[dev], setup_dialog=False)
    router, switch = sim.get_router("r1"), sim.get_switch("sw1")
    assert router.dhcp.bindings == {} and router.dhcp.received["DHCPDISCOVER"] == 0
    assert "LAN" in router.dhcp.pools                     # the pool is config
    assert switch.snooping.bindings == {}
    assert len(switch.snooping.static) == 1               # ip source binding stays
    assert switch.dai.stats == {}
    kinds = [a.kind for a in switch.port_security_config("FastEthernet0/3").addresses.values()]
    assert kinds == [SECURE_STICKY]


def test_vlans_survive_switch_password_recovery(lab):
    """VLANs are in flash:vlan.dat, not in config.text."""
    sim, s = lab
    _cfg(s["sw1"], "vlan 10", "name USERS", "vlan 20")
    _save(s["sw1"])
    sw = s["sw1"]
    sw.power_cycle()
    sw.send_break()
    for cmd in ("flash_init", "rename flash:config.text flash:config.old"):
        sw.execute(cmd)
    _ios_loaded(sw, sw.execute("boot"), setup_dialog=True)
    sw.execute("enable")
    out = sw.execute("show vlan brief")
    assert "USERS" in out and "VLAN0020" in out

"""
simulator_core.startup
~~~~~~~~~~~~~~~~~~~~~~
What a device keeps between runs of a lab, and booting it from that.

A lab document can carry, per device, what survives a power-off:

- routers and switches: the startup-config (what ``write memory`` saved),
  the configuration register (routers) and the VLAN database (switches,
  ``flash:vlan.dat``: VLANs are saved as soon as they are made, not by
  ``write memory``);
- the Server appliance: its services' settings, files and web pages;
- the Internet cloud: its ISP addresses and the hosts beyond it;
- PCs: their address, gateway and DNS server, or that they use DHCP.

``lab_state`` reads that from a running simulation; ``apply_lab_state``
puts it back when the lab starts.  A startup-config is loaded the way IOS
loads it: each line runs as a configuration command
(``load_config_text``), so what comes back is exactly what the
configuration says.

No host I/O, no socket imports.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from simulator_core.types import DeviceModel

if TYPE_CHECKING:
    from simulator_core.simulation import Simulation

#: Lines of a saved configuration that are not commands.
_NOT_COMMANDS = ("version ", "Building configuration", "Current configuration", "Using ")

#: Most configuration text a device keeps (IOS NVRAM on a 2911 is 256 KB).
MAX_CONFIG_TEXT = 256 * 1024


def _startup_name(device) -> str:
    return "config.text" if device.model == DeviceModel.SWITCH else "startup-config"


# ---------------------------------------------------------------------------
# Reading what a device keeps
# ---------------------------------------------------------------------------

def lab_state(sim: "Simulation", device_id: str) -> dict[str, Any]:
    """What *device_id* keeps when the lab stops (see the module docstring)."""
    device = sim.topology.devices[device_id]
    state: dict[str, Any] = {}
    if getattr(device, "is_hub", False):
        return {"ip": None, "gateway": None, "dns": None, "dhcp": False}
    if device.model in (DeviceModel.ROUTER, DeviceModel.SWITCH):
        if getattr(device, "generic_settings", None) is not None:
            # A generic device keeps its panel's settings (simulator_core.generic).
            state["generic"] = device.generic_settings
        saved = device.config.saved_configs.get(_startup_name(device))
        state["startup_config"] = saved.text if saved is not None else None
        # The RSA key pair is kept with the saved configuration, not in it.
        snapshot = getattr(saved, "snapshot", None) if saved is not None else None
        modulus = getattr(getattr(getattr(snapshot, "device", None), "config", None),
                          "rsa_modulus", None)
        if modulus:
            state["rsa"] = {"modulus": modulus}
        # SNMPv3 users are kept with the saved configuration, not in it
        # (key hashes only, l3/snmp.py).
        users = getattr(getattr(getattr(getattr(snapshot, "device", None), "config", None),
                                "snmp", None), "users", None)
        if users:
            state["snmp_users"] = [
                {"name": n, "group": u.group, "auth": u.auth, "auth_hash": u.auth_hash,
                 "priv": u.priv, "priv_hash": u.priv_hash, "acl": u.acl}
                for n, u in users.items()]
        if device.config.flash_files:
            # Files copied into flash (cli/file_transfer.py).
            state["flash"] = [
                {"name": n, "kind": f.kind, "size": f.length,
                 **({"text": f.text} if f.kind == "config" else {})}
                for n, f in device.config.flash_files.items()]
        if device.model == DeviceModel.ROUTER:
            state["config_register"] = device.config.next_config_register
        else:
            switch = sim.get_switch(device_id)
            state["vtp"] = switch.vtp.to_dict()
            state["vlans"] = [
                {"id": vid, "name": name,
                 "shutdown": vid in switch._vlan_shut,
                 "suspended": vid in switch._vlan_suspended}
                for vid, name in sorted(switch.vlans.items())
            ]
        return state

    if getattr(device, "is_phone", False):
        # An IP phone keeps nothing: it asks for an address by DHCP each run.
        return {"ip": None, "gateway": None, "dns": None, "dhcp": True}
    host = sim.get_host(device_id)
    if getattr(device, "is_cloud", False):
        return {"ip": None, "gateway": None, "dns": None, "dhcp": False, "cloud": host.config()}
    iface = host._primary_interface()
    state["ip"] = str(iface.ip_config) if iface.ip_config is not None else None
    state["gateway"] = iface.default_gateway
    state["dns"] = iface.dns_server
    state["dhcp"] = host.dhcp_enabled
    from simulator_core.l3.ipv6 import host_settings
    ipv6 = host_settings(iface)
    if ipv6 is not None:
        state["ipv6"] = ipv6
    if host.services is not None:
        full = host.services.to_dict(sim.lab_time)
        state["services"] = {
            "dhcp": {"enabled": full["dhcp"]["enabled"], "pools": [
                {k: v for k, v in p.items() if k != "leased"} for p in full["dhcp"]["pools"]]},
            "dns": host.services.dns.saved(),
            "syslog": {"enabled": full["syslog"]["enabled"]},
        }
        aaa = host.services.aaa.saved()
        if aaa["tacacs"] or aaa["radius"] or aaa["clients"] or aaa["users"]:
            state["services"]["aaa"] = aaa
        if not host.services.files.is_default():
            state["services"]["files"] = host.services.files.saved()
        if not host.services.snmp.is_default():
            state["services"]["snmp"] = host.services.snmp.saved()
        if not host.services.web.is_default():
            state["services"]["web"] = host.services.web.saved()
    if host.call_manager is not None:
        state["cucm"] = host.call_manager.config()
    return state


# ---------------------------------------------------------------------------
# Booting from it
# ---------------------------------------------------------------------------

def apply_lab_state(sim: "Simulation", device_id: str, state: dict[str, Any]) -> list[str]:
    """
    Boot *device_id* with what it kept: the VLAN database and configuration
    register first, then the startup-config (loaded line by line and kept as
    the device's saved configuration), or a server's services.  A PC's
    address comes from the lab document itself; one that used DHCP asks
    for a lease once every device is up (``renew_dhcp_clients``).

    Returns the configuration lines that failed, with IOS's message.
    """
    device = sim.topology.devices[device_id]
    errors: list[str] = []
    from simulator_core import generic
    if generic.is_generic(device):
        # A generic device boots from its panel's settings, or factory settings.
        try:
            return generic.apply(sim, device_id, state.get("generic") or {})
        except ValueError as exc:
            return [f"settings: {exc}"] + generic.apply(sim, device_id, {})
    if device.model == DeviceModel.SWITCH:
        switch = sim.get_switch(device_id)
        if isinstance(state.get("vtp"), dict):
            from simulator_core.l2.vtp import VTPState
            switch.vtp = VTPState.from_dict(state["vtp"])
        for vlan in state.get("vlans") or []:
            try:
                vid = int(vlan["id"])
                switch.create_vlan(vid)
                if vlan.get("name") and vid != 1:
                    switch.name_vlan(vid, str(vlan["name"])[:32])
                if vid != 1:
                    switch.set_vlan_shutdown(vid, bool(vlan.get("shutdown")))
                    switch.set_vlan_suspended(vid, bool(vlan.get("suspended")))
            except (KeyError, TypeError, ValueError) as exc:
                errors.append(f"vlan {vlan!r}: {exc}")
    if device.model == DeviceModel.ROUTER and state.get("config_register") is not None:
        try:
            register = int(state["config_register"])
            if 0 <= register <= 0xFFFF:
                device.config.config_register = device.config.next_config_register = register
        except (TypeError, ValueError):
            errors.append(f"config-register {state['config_register']!r}: not a number")

    flash = state.get("flash")
    if isinstance(flash, list) and device.model in (DeviceModel.ROUTER, DeviceModel.SWITCH):
        errors += _apply_flash(device, flash)
    rsa = state.get("rsa")
    if isinstance(rsa, dict) and device.model in (DeviceModel.ROUTER, DeviceModel.SWITCH):
        try:
            modulus = int(rsa.get("modulus"))
            if 360 <= modulus <= 4096:
                device.config.rsa_modulus = modulus
        except (TypeError, ValueError):
            errors.append(f"rsa {rsa!r}: not a key size")
    users = state.get("snmp_users")
    if isinstance(users, list) and device.model in (DeviceModel.ROUTER, DeviceModel.SWITCH):
        errors += _apply_snmp_users(device, users)
    text = state.get("startup_config")
    if text and device.model in (DeviceModel.ROUTER, DeviceModel.SWITCH):
        text = str(text)[:MAX_CONFIG_TEXT]
        ignore = (device.model == DeviceModel.ROUTER
                  and device.config.config_register & 0x0040)   # 0x2142: skip it
        if not ignore:
            errors += load_config_text(sim, device_id, text)
            from simulator_core.l3 import snmp
            snmp.booted(sim, device_id)
        from simulator_core.device_config import SavedConfig
        device = sim.topology.devices[device_id]
        device.config.saved_configs[_startup_name(device)] = SavedConfig(
            text=text, snapshot=sim.capture_device(device_id))
        device.config.config_modified = False

    services = state.get("services")
    if services and device.model == DeviceModel.HOST:
        host = sim.get_host(device_id)
        if host.services is not None:
            try:
                host.services.configure(services)
            except ValueError as exc:
                errors.append(f"services: {exc}")
    cucm = state.get("cucm")
    if cucm and device.model == DeviceModel.HOST:
        host = sim.get_host(device_id)
        if host.call_manager is not None:
            try:
                host.call_manager.configure(cucm)
            except ValueError as exc:
                errors.append(f"cucm: {exc}")
    ipv6 = state.get("ipv6")
    if ipv6 and device.model == DeviceModel.HOST and not (
            getattr(device, "is_phone", False) or getattr(device, "is_cloud", False)
            or getattr(device, "is_hub", False)):
        from simulator_core.l3.ipv6 import apply_host_settings
        try:
            apply_host_settings(sim.get_host(device_id)._primary_interface(), ipv6)
            sim.refresh_interface_states()
            sim.run()
        except ValueError as exc:
            errors.append(f"ipv6: {exc}")
    cloud = state.get("cloud")
    if isinstance(cloud, dict) and getattr(device, "is_cloud", False):
        try:
            sim.get_host(device_id).configure(cloud)
        except ValueError as exc:
            errors.append(f"cloud: {exc}")
    return errors


def _apply_flash(device, items: list) -> list[str]:
    """Files a router or switch kept in flash (at most 100; text at most 64 KB each)."""
    from simulator_core.device_config import FlashFile
    from simulator_core.l3.file_server import MAX_FILES, MAX_TEXT, valid_name
    errors = []
    for item in items[:MAX_FILES]:
        try:
            name = str(item["name"])
            if not valid_name(name):
                raise ValueError("not a file name")
            if item.get("kind", "config") == "config":
                text = str(item.get("text") or "")
                if len(text.encode()) > MAX_TEXT:
                    raise ValueError("too large")
                device.config.flash_files[name] = FlashFile(kind="config", text=text)
            else:
                size = int(item.get("size") or 0)
                if not 0 <= size <= 2 ** 34:
                    raise ValueError("not a size")
                device.config.flash_files[name] = FlashFile(kind="image", image=name, size=size)
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"flash {item!r}: {exc}")
    return errors


def renew_dhcp_clients(sim: "Simulation", device_ids: list[str]) -> None:
    """
    Routers with ``ip address dhcp``, then PCs that used DHCP
    (``ipconfig /renew``), ask for an address again.
    """
    sim.run_dhcp_clients()
    for device_id in device_ids:
        sim.get_host(device_id).dhcp_renew()
        sim.run()


def load_config_text(sim: "Simulation", device_id: str, text: str, boot: bool = True) -> list[str]:
    """
    Run configuration *text* (a startup-config) on *device_id*, the way IOS
    loads it at boot: every line is a configuration command; an indented
    line belongs to the block above it (interface, line, VLAN, DHCP pool).

    Two things are not plain commands:

    - an interface the configuration lists comes up unless its block says
      ``shutdown`` (a router's interfaces otherwise start shut down);
    - a multi-line ``banner ... ^C`` is read up to its closing ``^C``.

    With *boot* False the text is merged into a running configuration
    (``copy tftp: running-config``): an interface it lists keeps its state.

    Returns the lines that failed, with IOS's message.
    """
    from simulator_core.cli import CLISession
    from simulator_core.cli.engine import CLIMode

    session = CLISession(device_id=device_id, simulation=sim)
    session._session_started = True
    errors: list[str] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i].rstrip()
        i += 1
        command = raw.strip()
        if not command or command.startswith("!") or command == "end" \
                or command.startswith(_NOT_COMMANDS):
            continue
        if not raw[0].isspace():
            # A new top-level command: leave any block (interface, line ...).
            session.mode = CLIMode.GLOBAL_CONFIG
            session.current_iface = session.current_vlan = session.current_line = None
            session.current_pool = None
            session.current_voice = None
            session.current_range = []
            session.pending_input = None
        if command.startswith("banner ") and command.endswith("^C") and command.count("^C") == 1:
            body = []
            while i < len(lines) and lines[i].strip() != "^C":
                body.append(lines[i].rstrip())
                i += 1
            i += 1      # the closing ^C
            _set_banner(sim, device_id, command.split()[1].lower(), "\n".join(body))
            continue
        output = session.execute(command)
        if boot and command.lower().startswith("interface ") and session.mode == CLIMode.IFACE_CONFIG:
            session.execute("no shutdown")
        failure = _failure(output)
        if failure:
            errors.append(f"{command}: {failure}")
    return errors


def _set_banner(sim: "Simulation", device_id: str, kind: str, text: str) -> None:
    config = sim.topology.devices[device_id].config
    if kind in ("motd", "login", "exec"):
        setattr(config, f"banner_{kind}", text)


def _failure(output: str) -> Optional[str]:
    """IOS's error message in a command's output, if it failed."""
    for line in (output or "").splitlines():
        stripped = line.strip()
        if stripped.startswith(("% Warning", "%Warning")):
            return None         # the command took effect
        if stripped.startswith("%") or stripped.startswith("ERROR"):
            return stripped
    return None



def _apply_snmp_users(device, users: list) -> list[str]:
    """SNMPv3 users of a saved lab (key hashes, never passwords)."""
    import re
    from simulator_core.device_config import SnmpUser
    errors: list[str] = []
    for item in users[:50]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        auth, priv = str(item.get("auth") or ""), str(item.get("priv") or "")
        hashes = [str(item.get("auth_hash") or ""), str(item.get("priv_hash") or "")]
        if (not re.fullmatch(r"[A-Za-z0-9_.@-]{1,32}", name) or auth not in ("", "md5", "sha")
                or priv not in ("", "des", "3des", "aes128", "aes192", "aes256")
                or not all(re.fullmatch(r"[0-9a-f]{0,32}", h) for h in hashes)):
            errors.append(f"snmp user {name or '?'}: not valid")
            continue
        device.config.snmp.users[name] = SnmpUser(
            group=str(item.get("group") or "")[:32], auth=auth, auth_hash=hashes[0],
            priv=priv, priv_hash=hashes[1], acl=str(item.get("acl") or "")[:32])
    return errors

"""
simulator_core.cli.phone
------------------------
The console of an IP phone (devices/phone.py).  A phone has no IOS and no
command prompt of its own: this is its status screen, as on the phone's
Settings > Status pages, plus ping and a DHCP renew for troubleshooting.
"""

from __future__ import annotations

from typing import Optional

from .engine import Cmd

PHONE_HINT = (
    "% This is an IP phone: it has no IOS and nothing to configure here.\n"
    "% It takes its address by DHCP, in the voice VLAN the switch gives it\n"
    "% over CDP (switchport voice vlan <id> on the switch port).\n"
    "% Type status to see what it has, or ? for the commands."
)


class PhoneCommands:
    """Console commands of an IP phone (mixed into ``CLISession``)."""

    def _is_phone(self) -> bool:
        device = self.simulation.topology.devices.get(self.device_id)
        return bool(device is not None and getattr(device, "is_phone", False))

    def _phone_tree(self) -> list[Cmd]:
        return [
            Cmd("arp", "Show the ARP cache",
                args_hint="-a",
                handler=lambda s, t: s._cmd_arp(t)),
            Cmd("exit", "Close this console",
                handler=lambda s, t: s._logout()),
            Cmd("help", "List the commands",
                handler=lambda s, t: s._inline_help("?")),
            Cmd("ping", "Send ICMP echo requests",
                args_hint="<address> [-n <count>]",
                handler=lambda s, t: s._cmd_ping(t)),
            Cmd("renew", "Ask for an address again by DHCP",
                handler=lambda s, t: s._cmd_phone_renew()),
            Cmd("status", "Show the phone's network status",
                handler=lambda s, t: s._cmd_phone_status()),
        ]

    def _phone_fallback(self, tokens: list[str]) -> Optional[str]:
        """Any other command (IOS or a PC's) on a phone: say what a phone is."""
        return PHONE_HINT

    def _cmd_phone_renew(self) -> str:
        phone = self.simulation.get_host(self.device_id)
        phone._new_network()
        phone.tick(self.simulation.lab_time)
        self.simulation.run()
        if phone.dhcp_state() == "bound":
            return f"Address {phone._primary_interface().ip_config} from {phone.dhcp_lease.server}."
        return "No answer from a DHCP server. The phone keeps asking (every 32 seconds at most)."

    def _cmd_phone_status(self) -> str:
        from simulator_core.devices import phone as ph
        from simulator_core.naming import long_name
        from simulator_core.types import InterfaceState
        sim = self.simulation
        phone = sim.get_host(self.device_id)
        device = sim.topology.devices[self.device_id]
        uplink = phone._primary_interface()

        def row(label: str, value: object) -> str:
            return f"  {label:<20}{value}"

        mac = phone._own_mac().value.replace(":", "").lower()
        lines = [f"{device.hostname}  ({ph.MODEL})", "", "Network"]
        lines.append(row("Host name", phone.sep_name))
        lines.append(row("MAC address", ".".join(mac[i:i + 4] for i in range(0, 12, 4))))
        state = phone.dhcp_state()
        if state == "bound":
            lease = phone.dhcp_lease
            lines.append(row("DHCP", f"Bound (server {lease.server})"))
        elif state == "no answer":
            lines.append(row("DHCP", "Asking... no answer from a DHCP server yet"))
        else:
            lines.append(row("DHCP", "Waiting for the network"))
        lines.append(row("IP address", uplink.ip_config or "-"))
        lines.append(row("Default router", uplink.default_gateway or "-"))
        dns = phone.dns_server()
        lines.append(row("DNS server", dns or "-"))
        if isinstance(phone.voice_vlan, int):
            switch, port = phone.voice_vlan_from or ("?", "?")
            vlan = f"{phone.voice_vlan} (from CDP: {switch} {long_name(port)})"
        elif phone.voice_vlan == "dot1p":
            vlan = "none: priority-tagged (802.1p) in the data VLAN"
        else:
            vlan = "none: untagged in the data VLAN"
        lines.append(row("Voice VLAN", vlan))

        lines += ["", "Ports"]
        for name, label in ((ph.UPLINK, "SW (to the switch)"), (ph.PC_PORT, "PC (to a computer)")):
            iface = device.interfaces[name]
            peer = sim.topology.neighbours(self.device_id, name)
            if peer is None:
                text = "not connected"
            elif iface.oper_state != InterfaceState.UP:
                text = "down"
            else:
                other = sim.topology.devices[peer[0]]
                speed = f"{iface.oper_speed} Mb/s {iface.oper_duplex or 'full'}" if iface.oper_speed else "up"
                text = f"up, {speed}, to {other.hostname} {long_name(peer[1])}"
            lines.append(row(label, text))

        lines += ["", "Call control"]
        lines.append(row("Registration", phone.registration_text()))
        lines.append(row("TFTP server", phone.tftp_server or "- (DHCP option 150)"))
        lines.append(row("Call server", phone.call_server or "-"))
        for number, name in phone.lines:
            lines.append(row("Line", f"{number}  {name}".rstrip()))
        if phone.call_state != "onhook":
            lines.append(row("Call", phone.call_text()))
        return "\n".join(lines)

"""
simulator_core.platforms
~~~~~~~~~~~~~~~~~~~~~~~~
What a switch or router says it is: CDP and LLDP platform strings, the
image on its flash, the boot banner and ``show version``.  The device
catalog sets ``Device.platform``; a switch without one is the Catalyst
2960, a router without one the ISR 2911.

Switches: Catalyst 2960, 9300-48P (multilayer, gigabit access), 9500-16X.
Routers: ISR 2911 (IOS 15), ISR 4331 and ASR 1001-X (IOS-XE).
Generic (vendor-neutral) switch and router: configured from a panel in the
web app, not a console (simulator_core.generic); only LLDP shows these.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SwitchPlatform:
    name: str           # boot banner and boot loader: "Catalyst 2960"
    short: str          # boot banner: "C2960"
    cdp_platform: str   # show cdp neighbors / detail: "WS-C2960-24TT-L"
    cdp_long: str       # CDP manager's platform string
    software: str       # LLDP system description
    image: str          # flash file name
    image_size: int
    flash_total: int    # bytes of flash


CATALYST_2960 = SwitchPlatform(
    name="Catalyst 2960", short="C2960", cdp_platform="WS-C2960-24TT-L",
    cdp_long="Cisco Catalyst 2960",
    software="Cisco IOS Software, C2960 Software (C2960-LANBASEK9-M), NetLab Academy simulator",
    image="c2960-lanbasek9-mz.150-2.SE4.bin", image_size=11_593_728, flash_total=32_514_048,
)

CATALYST_9500 = SwitchPlatform(
    name="Catalyst 9500", short="C9500", cdp_platform="C9500-16X",
    cdp_long="Cisco Catalyst 9500",
    software=("Cisco IOS Software [Bengaluru], Catalyst L3 Switch Software (CAT9K_IOSXE), "
              "NetLab Academy simulator"),
    image="cat9k_iosxe.17.06.04.SPA.bin", image_size=812_545_627,
    flash_total=11_353_194_496,
)

CATALYST_9300 = SwitchPlatform(
    name="Catalyst 9300", short="C9300", cdp_platform="C9300-48P",
    cdp_long="Cisco Catalyst 9300",
    software=("Cisco IOS Software [Bengaluru], Catalyst L3 Switch Software (CAT9K_IOSXE), "
              "NetLab Academy simulator"),
    image="cat9k_iosxe.17.06.04.SPA.bin", image_size=812_545_627,
    flash_total=11_353_194_496,
)

GENERIC_SWITCH = SwitchPlatform(
    name="Generic switch", short="GENERIC", cdp_platform="Generic switch",
    cdp_long="Generic Ethernet switch",
    software="Generic managed Ethernet switch (802.1Q, 802.1AX LACP, 802.1w RSTP), NetLab Academy simulator",
    image="generic-switch.bin", image_size=16_777_216, flash_total=134_217_728,
)

_BY_NAME = {"C9500": CATALYST_9500, "C9300": CATALYST_9300, "C2960": CATALYST_2960,
            "GENERIC_SW": GENERIC_SWITCH}

#: Catalyst 9000 switches run IOS-XE: their own "show version".
CAT9K = ("C9300", "C9500")


def switch_platform(device) -> SwitchPlatform:
    """The platform of switch *device* (the 2960 unless the catalog says otherwise)."""
    return _BY_NAME.get(getattr(device, "platform", None) or "", CATALYST_2960)


@dataclass(frozen=True)
class RouterPlatform:
    name: str           # boot banner: "ISR 4331"
    short: str          # boot banner: "ISR4300"
    cdp_platform: str   # show cdp neighbors / detail: "ISR4331/K9"
    cdp_long: str       # CDP manager's platform string
    software: str       # LLDP system description
    image: str          # flash file name
    image_size: int
    flash: str          # file system: "flash0" (ISR G2) or "bootflash" (IOS-XE)
    flash_total: int    # bytes of flash
    rommon: str         # bootstrap line: "<platform> platform with N Kbytes of main memory"
    ios_xe: bool        # IOS-XE "show version"
    cme: bool           # runs Cisco Unified CME (telephony-service, ephones)
    xe_train: str = ""  # IOS-XE software family in show version: "ISR", "ASR1000"


ISR_2911 = RouterPlatform(
    name="ISR 2911", short="C2900", cdp_platform="CISCO2911/K9", cdp_long="Cisco ISR 2911",
    software="Cisco IOS Software, C2900 Software (C2900-UNIVERSALK9-M), NetLab Academy simulator",
    image="c2900-universalk9-mz.SPA.151-4.M4.bin", image_size=97_794_040,
    flash="flash0", flash_total=256_487_424,
    rommon="CISCO2911/K9 platform with 524288 Kbytes of main memory",
    ios_xe=False, cme=True,
)

ISR_4331 = RouterPlatform(
    name="ISR 4331", short="ISR4300", cdp_platform="ISR4331/K9", cdp_long="Cisco ISR 4331",
    software=("Cisco IOS Software [Bengaluru], ISR Software (X86_64_LINUX_IOSD-UNIVERSALK9-M), "
              "NetLab Academy simulator"),
    image="isr4300-universalk9.17.06.04.SPA.bin", image_size=640_172_543,
    flash="bootflash", flash_total=7_194_652_672,
    rommon="ISR4331/K9 platform with 4194304 Kbytes of main memory",
    ios_xe=True, cme=True, xe_train="ISR",
)

# The ASR 1001-X is an aggregation / WAN edge router: no CME (it can be a
# SIP border element, so dial-peers and voice service voip stay).
ASR_1001X = RouterPlatform(
    name="ASR 1001-X", short="ASR1000", cdp_platform="ASR1001-X", cdp_long="Cisco ASR 1001-X",
    software=("Cisco IOS Software [Bengaluru], ASR1000 Software (X86_64_LINUX_IOSD-UNIVERSALK9-M), "
              "NetLab Academy simulator"),
    image="asr1001x-universalk9.17.06.04.SPA.bin", image_size=786_301_420,
    flash="bootflash", flash_total=7_194_652_672,
    rommon="ASR1001-X platform with 8388608 Kbytes of main memory",
    ios_xe=True, cme=False, xe_train="ASR1000",
)

GENERIC_ROUTER = RouterPlatform(
    name="Generic router", short="GENERIC", cdp_platform="Generic router",
    cdp_long="Generic Ethernet router",
    software="Generic Ethernet router (static routes, OSPFv2, DHCP, NAT, firewall), NetLab Academy simulator",
    image="generic-router.bin", image_size=33_554_432,
    flash="flash", flash_total=268_435_456,
    rommon="Generic router with 1048576 Kbytes of main memory",
    ios_xe=False, cme=False,
)

_ROUTERS = {"ISR2911": ISR_2911, "ISR4331": ISR_4331, "ASR1001X": ASR_1001X,
            "GENERIC_RT": GENERIC_ROUTER}

#: The vendor-neutral platforms (no console; simulator_core.generic).
GENERIC = ("GENERIC_SW", "GENERIC_RT")


def router_platform(device) -> RouterPlatform:
    """The platform of router *device* (the ISR 2911 unless the catalog says otherwise)."""
    return _ROUTERS.get(getattr(device, "platform", None) or "", ISR_2911)


#: IOS interface-type names for "show version": "48 Gigabit Ethernet interfaces".
_PORT_WORDS = {"Fa": "FastEthernet", "Gi": "Gigabit Ethernet", "Te": "Ten Gigabit Ethernet"}


def port_counts(device) -> list[tuple[str, int]]:
    """Physical ports by type, as show version lists them: [("Gigabit Ethernet", 48), ...]."""
    counts: dict[str, int] = {}
    for name, iface in device.interfaces.items():
        if iface.is_svi or iface.is_loopback or iface.is_subinterface or iface.is_port_channel:
            continue
        word = _PORT_WORDS.get(name[:2])
        if word:
            counts[word] = counts.get(word, 0) + 1
    order = list(_PORT_WORDS.values())
    return sorted(counts.items(), key=lambda kv: order.index(kv[0]))


def _uptime(seconds: float) -> str:
    """IOS uptime words: ``2 hours, 5 minutes`` (``0 minutes`` at boot)."""
    seconds = int(seconds)
    parts = []
    for name, size in (("week", 604800), ("day", 86400), ("hour", 3600), ("minute", 60)):
        n, seconds = divmod(seconds, size)
        if n or (name == "minute" and not parts):
            parts.append(f"{n} {name}" + ("" if n == 1 else "s"))
    return ", ".join(parts)


def _serial(prefix: str, device_id: str) -> str:
    """A stable, made-up serial number for *device_id* (FCW + 8 characters)."""
    import zlib
    return f"{prefix}{zlib.crc32(device_id.encode()) & 0xFFFFFFFF:08X}"


def show_version_9500(hostname: str, device_id: str, uptime_seconds: float,
                      ten_gig_ports: int, base_mac: str) -> str:
    """``show version`` of a Catalyst 9500 (IOS-XE), trimmed to what labs use."""
    return show_version_cat9k(CATALYST_9500, hostname, device_id, uptime_seconds,
                              [("Ten Gigabit Ethernet", ten_gig_ports)], base_mac)


def show_version_cat9k(p: SwitchPlatform, hostname: str, device_id: str, uptime_seconds: float,
                       ports: list[tuple[str, int]], base_mac: str) -> str:
    """``show version`` of a Catalyst 9300 / 9500 (IOS-XE), trimmed to what labs use."""
    total_ports = sum(n for _, n in ports)
    serial = _serial("FCW", device_id)
    version = "17.06.04"
    return "\n".join([
        f"Cisco IOS XE Software, Version {version}",
        "Cisco IOS Software [Bengaluru], Catalyst L3 Switch Software (CAT9K_IOSXE), "
        "Version 17.6.4, RELEASE SOFTWARE (fc1)",
        "NetLab Academy simulator: educational use only, not Cisco software.",
        "",
        "ROM: IOS-XE ROMMON",
        "BOOTLDR: System Bootstrap, Version 17.6.1r[FC2], RELEASE SOFTWARE (P)",
        "",
        f"{hostname} uptime is {_uptime(uptime_seconds)}",
        f"Uptime for this control processor is {_uptime(uptime_seconds)}",
        "System returned to ROM by Reload Command",
        f'System image file is "flash:{p.image}"',
        "Last reload reason: Reload Command",
        "",
        "Technology Package License Information:",
        "",
        "------------------------------------------------------------------------------",
        "Technology-package                                     Technology-package",
        "Current                        Type                       Next reboot",
        "------------------------------------------------------------------------------",
        "network-advantage      Smart License                 network-advantage",
        "dna-advantage          Subscription Smart License    dna-advantage",
        "",
        f"cisco {p.cdp_platform} (X86) processor with 1863989K/6147K bytes of memory.",
        f"Processor board ID {serial}",
        "1 Virtual Ethernet interface",
        *(f"{n} {word} interfaces" for word, n in ports),
        "2048K bytes of non-volatile configuration memory.",
        "16777216K bytes of physical memory.",
        f"{p.flash_total // 1024}K bytes of Bootflash at bootflash:.",
        "",
        f"Base Ethernet MAC Address          : {base_mac.lower()}",
        f"Model Number                       : {p.cdp_platform}",
        f"System Serial Number               : {serial}",
        "",
        "Switch Ports Model              SW Version        SW Image              Mode",
        "------ ----- -----              ----------        ----------            ----",
        f"*    1 {total_ports:<5} {p.cdp_platform:<18} {version:<17} CAT9K_IOSXE           BUNDLE",
        "",
        "",
        "Configuration register is 0x102",
        "",
    ])


def show_version_router_xe(p: RouterPlatform, hostname: str, device_id: str,
                           uptime_seconds: float, ports: list[tuple[str, int]],
                           config_register_line: str) -> str:
    """``show version`` of an IOS-XE router (ISR 4331, ASR 1001-X), trimmed to what labs use."""
    serial = _serial("FDO", device_id)
    version = "17.06.04"
    chassis = "1RU" if p.cdp_platform.startswith("ISR") else "1NG"
    return "\n".join([
        f"Cisco IOS XE Software, Version {version}",
        f"Cisco IOS Software [Bengaluru], {p.xe_train} Software (X86_64_LINUX_IOSD-UNIVERSALK9-M), "
        "Version 17.6.4, RELEASE SOFTWARE (fc1)",
        "NetLab Academy simulator: educational use only, not Cisco software.",
        "",
        "ROM: IOS-XE ROMMON",
        "",
        f"{hostname} uptime is {_uptime(uptime_seconds)}",
        f"Uptime for this control processor is {_uptime(uptime_seconds)}",
        "System returned to ROM by Reload Command",
        f'System image file is "{p.flash}:{p.image}"',
        "Last reload reason: Reload Command",
        "",
        "Technology Package License Information:",
        "",
        "-----------------------------------------------------------------",
        "Technology    Type              Technology-package      Technology-package",
        "                                Current                 Next Reboot",
        "-----------------------------------------------------------------",
        "Smart License Perpetual         network-advantage       network-advantage",
        "",
        "The current throughput level is 1000000 kbps" if not p.cdp_platform.startswith("ISR")
        else "The current throughput level is 300000 kbps",
        "",
        "Smart Licensing Status: Registration Not Applicable/Not Applicable",
        "",
        f"cisco {p.cdp_platform} ({chassis}) processor with 3756331K/6147K bytes of memory.",
        f"Processor board ID {serial}",
        "Router operating mode: Autonomous",
        *(f"{n} {word} interfaces" for word, n in ports),
        "32768K bytes of non-volatile configuration memory.",
        f"{p.rommon.split(' with ')[1].split(' Kbytes')[0]}K bytes of physical memory.",
        f"{p.flash_total // 1024}K bytes of flash memory at {p.flash}:.",
        "",
        config_register_line,
        "",
    ])

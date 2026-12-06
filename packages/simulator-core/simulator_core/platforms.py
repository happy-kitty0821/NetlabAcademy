"""
simulator_core.platforms
~~~~~~~~~~~~~~~~~~~~~~~~
What a switch says it is: CDP and LLDP platform strings, the image on its
flash and the boot banner.  The device catalog sets ``Device.platform``;
a switch without one is the Catalyst 2960.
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

_BY_NAME = {"C9500": CATALYST_9500, "C2960": CATALYST_2960}


def switch_platform(device) -> SwitchPlatform:
    """The platform of switch *device* (the 2960 unless the catalog says otherwise)."""
    return _BY_NAME.get(getattr(device, "platform", None) or "", CATALYST_2960)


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
    p = CATALYST_9500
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
        f"{ten_gig_ports} Ten Gigabit Ethernet interfaces",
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
        f"*    1 {ten_gig_ports:<5} {p.cdp_platform:<18} {version:<17} CAT9K_IOSXE           BUNDLE",
        "",
        "",
        "Configuration register is 0x102",
        "",
    ])

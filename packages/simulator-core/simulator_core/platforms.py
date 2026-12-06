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

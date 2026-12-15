"""
Reload, the boot loaders and password recovery (mixed into ``CLISession``).

A device that reboots (``reload``, or a power cycle from the web console)
prints its bootstrap and then waits in a *boot window*: the next line from
the terminal continues booting, while Break (router) or the Mode button
(switch) stops in the boot loader instead.  This is how students get back
into a device they locked themselves out of, as on real equipment:

Router (ISR 2911), ROM monitor::

    rommon 1 > confreg 0x2142        ignore the startup-config at boot
    rommon 2 > reset
    ... (no) to the setup dialog
    Router> enable
    Router# copy startup-config running-config
    Router# configure terminal        fix the passwords / login
    Router(config)# config-register 0x2102
    Router# write memory

Switch (Catalyst 2960), boot loader::

    switch: flash_init
    switch: rename flash:config.text flash:config.old
    switch: boot                     no config.text: boots unconfigured
    Switch# rename flash:config.old flash:config.text
    Switch# copy flash:config.text running-config
    ... fix the passwords / login, then write memory

What is saved, and how booting loads it, is in ``simulator_core.device_state``.
"""

from __future__ import annotations

from typing import Optional

from simulator_core.cli.engine import CLIMode, _invalid_at
from simulator_core.device_config import CONFREG_IGNORE_CONFIG, SavedConfig


# A device's image and flash are in simulator_core.platforms.

# Lab seconds a booting device waits for Break / the Mode button before IOS
# loads by itself.  The web console continues the boot after 8 s, so this
# only fires when no console is open to do it.
BOOT_WINDOW_SECONDS = 10.0

# pending_input states owned by this module, with their prompts.
BOOT_PROMPTS = {
    "reload_save": "System configuration has been modified. Save? [yes/no]: ",
    "reload_confirm": "Proceed with reload? [confirm]",
    "boot_window": "",
    "setup_dialog": "Would you like to enter the initial configuration dialog? [yes/no]: ",
    "copy_run_dest": "Destination filename [running-config]? ",
}

_ROMMON_HELP = """\
alias               set and display aliases command
boot                boot up an external process
confreg             configuration register utility
dir                 list files in file system
help                monitor builtin command help
reset               system reset
set                 display the monitor variables"""

_SWITCH_LOADER_HELP = """\
boot          load and boot an executable image
delete        delete file(s)
dir           list files in directories
flash_init    initialize flash filesystem(s)
help          print a list of commands and their usage
rename        rename a file
reset         reset the system"""


def _parse_confreg(text: str) -> Optional[int]:
    """'0x2142' or '2142' (hexadecimal) → int, or None if not 0x0-0xFFFF."""
    digits = text.lower()
    if digits.startswith("0x"):
        digits = digits[2:]
    try:
        value = int(digits, 16)
    except ValueError:
        return None
    return value if 0 <= value <= 0xFFFF else None


def _flash_file(arg: str) -> Optional[str]:
    """'flash:config.text', 'flash:/config.text' or 'config.text' → 'config.text'."""
    if ":" in arg:
        fs, _, name = arg.partition(":")
        if fs.lower() not in ("flash", "flash0", "bootflash"):
            return None
    else:
        name = arg
    name = name.lstrip("/")
    return name or None


class BootCommands:
    """Reload, boot loaders (ROMMON / switch:) and saved configuration files."""

    # ── Saved configuration files ─────────────────────────────────────────────

    def _device_model(self):
        device = self.simulation.topology.devices.get(self.device_id)
        return device.model if device else None

    def _is_switch_device(self) -> bool:
        from simulator_core.types import DeviceModel
        return self._device_model() == DeviceModel.SWITCH

    def _switch_platform(self):
        """What this switch is (Catalyst 2960 or 9500): image, banner, CDP strings."""
        from simulator_core.platforms import switch_platform
        return switch_platform(self.simulation.topology.devices.get(self.device_id))

    def _router_platform(self):
        """What this router is (ISR 2911, ISR 4331, ASR 1001-X): image, banner, CDP strings."""
        from simulator_core.platforms import router_platform
        return router_platform(self.simulation.topology.devices.get(self.device_id))

    def _is_router_device(self) -> bool:
        from simulator_core.types import DeviceModel
        return self._device_model() == DeviceModel.ROUTER

    def _startup_name(self) -> str:
        """Where the startup-config lives: NVRAM, or flash:config.text on a 2960."""
        return "config.text" if self._is_switch_device() else "startup-config"

    def _startup(self) -> Optional[SavedConfig]:
        config = self._get_config()
        return config.saved_configs.get(self._startup_name()) if config else None

    def _save_startup_config(self) -> str:
        config = self._get_config()
        if config is None:
            return "% Device not found."
        config.saved_configs[self._startup_name()] = SavedConfig(
            text=self._running_config_text(),
            snapshot=self.simulation.capture_device(self.device_id),
        )
        config.config_modified = False
        return "Building configuration...\n[OK]"

    def _cmd_show_startup(self, tokens: list[str]) -> str:
        saved = self._startup()
        if saved is None:
            return "startup-config is not present"
        return f"Using {len(saved.text.encode())} out of 65536 bytes\n{saved.text}"

    def _cmd_erase_startup(self, tokens: list[str]) -> str:
        config = self._get_config()
        if config is not None:
            config.saved_configs.pop(self._startup_name(), None)
        return ("Erasing the nvram filesystem will remove all configuration files! "
                "Continue? [confirm]\n[OK]\nErase of nvram: complete")

    def _source_file(self, arg: str) -> Optional[str]:
        """A copy source ('startup-config', 'flash:config.old', ...) → saved file name."""
        low = arg.lower()
        if low.startswith("nvram:"):
            low = low[len("nvram:"):]
        if low and "startup-config".startswith(low):
            return self._startup_name()
        name = _flash_file(arg)
        config = self._get_config()
        if name is not None and (self._is_switch_device()
                                 or (config is not None and name in config.flash_files)):
            return name
        return None

    def _copy_to_running(self, src: str) -> str:
        """copy startup-config | flash:<file> running-config: ask for the destination."""
        if not (self._is_switch_device() or self._is_router_device()):
            return "% Copying into the running-config is not supported on this device."
        name = self._source_file(src)
        config = self._get_config()
        if name is None or config is None or (name not in config.saved_configs
                                              and name not in config.flash_files):
            return f"%Error opening {src} (No such file or directory)"
        flash = config.flash_files.get(name)
        if name not in config.saved_configs and flash is not None and flash.kind != "config":
            return f"%Error opening {src} (Invalid argument)"
        self._pending_arg = name
        self.pending_input = "copy_run_dest"
        return ""

    def _load_running_from(self, name: str) -> str:
        """
        Load a saved configuration into the running-config.  IOS merges the
        file into the running-config; after password recovery the running
        configuration is empty, so loading the saved state is the same.
        """
        config = self._get_config()
        saved = config.saved_configs.get(name) if config else None
        if saved is None or saved.snapshot is None:
            # A file copied in (copy tftp: ..., flash:x): merged line by line.
            text = saved.text if saved is not None else None
            flash = config.flash_files.get(name) if config else None
            if text is None and flash is not None and flash.kind == "config":
                text = flash.text
            if text is None:
                return f"%Error opening {name} (No such file or directory)"
            errors = self._merge_running(text, f"flash:{name}" if saved is None else name)
            size = len(text.encode())
            tail = "".join(f"\n{e}" for e in errors)
            return f"{tail}\n{size} bytes copied in 0.204 secs ({size * 5} bytes/sec)"
        self.simulation.load_device(self.device_id, saved.snapshot)
        self._get_config().config_modified = True
        size = len(saved.text.encode())
        return f"\n{size} bytes copied in 0.204 secs ({size * 5} bytes/sec)"

    def _cmd_dir(self, tokens: list[str]) -> str:
        """dir [flash:] — the files in flash (and the saved configurations)."""
        if len(tokens) > 1 and tokens[1].lower().rstrip("/") not in ("flash:", "flash0:", "bootflash:"):
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        return self._flash_listing()

    def _flash_listing(self) -> str:
        config = self._get_config()
        if self._is_switch_device():
            plat = self._switch_platform()
            files = [(plat.image, plat.image_size, "-rwx"), ("vlan.dat", 616, "-rwx")]
            for name, saved in sorted(config.saved_configs.items()):
                files.append((name, len(saved.text.encode()), "-rwx"))
            files += [(name, f.length, "-rwx") for name, f in config.flash_files.items()]
            header, total = "Directory of flash:/", plat.flash_total
        else:
            plat = self._router_platform()
            files = [(plat.image, plat.image_size, "-rw-")]
            files += [(name, f.length, "-rw-") for name, f in config.flash_files.items()]
            header, total = f"Directory of {plat.flash}:/", plat.flash_total
        used = sum(size for _, size, _ in files)
        lines = [header, ""]
        for n, (name, size, perm) in enumerate(sorted(files), start=2):
            lines.append(f"{n:>5}  {perm}  {size:>10}  {name}")
        lines += ["", f"{total} bytes total ({total - used} bytes free)"]
        return "\n".join(lines)

    def _cmd_rename(self, tokens: list[str]) -> str:
        """rename flash:<src> flash:<dst> (IOS, switch flash)."""
        if len(tokens) < 3:
            return "% Incomplete command."
        return self._rename_flash(tokens[1], tokens[2])

    def _rename_flash(self, src_arg: str, dst_arg: str) -> str:
        config = self._get_config()
        src, dst = _flash_file(src_arg), _flash_file(dst_arg)
        if src is None or dst is None or config is None:
            return f"%Error renaming {src_arg} (Invalid argument)"
        if src not in config.saved_configs:
            return f"%Error renaming {src_arg} (No such file or directory)"
        config.saved_configs[dst] = config.saved_configs.pop(src)
        return ""

    # ── reload ────────────────────────────────────────────────────────────────

    def _cmd_reload(self, tokens: list[str]) -> str:
        if not (self._is_switch_device() or self._is_router_device()):
            return "% reload: not supported on this device."
        config = self._get_config()
        self.pending_input = "reload_save" if config.config_modified else "reload_confirm"
        return ""

    def power_cycle(self) -> str:
        """Turn the device off and on again (the web console's Power button)."""
        if not (self._is_switch_device() or self._is_router_device()):
            return "% This device cannot be power cycled."
        self.close()        # Telnet / SSH sessions opened from here end (cli/remote.py)
        return self._power_on()

    def _power_on(self) -> str:
        """Start booting: the bootstrap runs and the boot window opens."""
        self.simulation.set_device_offline(self.device_id, True)
        self.mode = CLIMode.USER_EXEC
        self.current_iface = self.current_vlan = self.current_line = self.current_pool = None
        self.current_voice = None
        self.current_range = []
        self.boot_loader = None
        self._session_started = True
        self.pending_input = "boot_window"
        # The boot carries on by itself when the window passes, whether or
        # not a console is open (the web console continues it a little
        # sooner, after BOOT_WINDOW_MS).
        self.simulation.set_boot_timer(self.device_id, BOOT_WINDOW_SECONDS, self._boot_timeout)
        if self._is_switch_device():
            switch = self._get_switch()
            mac = switch._base_mac if switch is not None else "00:00:00:00:00:01"
            plat = self._switch_platform()
            return (
                f"\nNetLab Academy boot loader (simulated {plat.name})\n"
                f"Base ethernet MAC Address: {mac}\n"
                "Xmodem file system is available.\n"
                "The password-recovery mechanism is enabled.\n\n"
                f'Loading "flash:{plat.image}"...\n'
                "[Press the Mode button now to stop in the boot loader (switch:).]"
            )
        plat = self._router_platform()
        return (
            f"\nNetLab Academy System Bootstrap (simulated {plat.name} ROM monitor)\n"
            f"{plat.rommon}\n\n"
            "Readonly ROMMON initialized\n"
            f"Loading {plat.flash}:{plat.image} ...\n"
            "[Send Break now to stop in ROM monitor (rommon).]"
        )

    def _boot_timeout(self) -> None:
        """The boot window passed with no console continuing it: IOS loads."""
        if self.pending_input == "boot_window":
            self._console_backlog.append(self._finish_boot().strip("\n"))

    def send_break(self) -> str:
        """
        Break (router) or the Mode button (switch).  It only has an effect
        while the device boots: running IOS ignores it, as with the default
        configuration register.
        """
        if self.pending_input != "boot_window":
            return ""
        self.pending_input = None
        self.simulation.cancel_boot_timer(self.device_id)
        if self._is_switch_device():
            self.boot_loader = "switch"
            self._flash_ready = False
            return (
                "\nThe system has been interrupted prior to initializing the\n"
                "flash filesystem.  The following commands will initialize\n"
                "the flash filesystem, and finish loading the operating\n"
                "system software:\n\n"
                "    flash_init\n"
                "    boot\n"
            )
        self.boot_loader = "rommon"
        self._rommon_seq = 1
        return '\nmonitor: command "boot" aborted due to user interrupt'

    def _finish_boot(self) -> str:
        """Load IOS and the startup-config (unless told to ignore it)."""
        self.simulation.cancel_boot_timer(self.device_id)
        config = self._get_config()
        config.config_register = config.next_config_register
        self.boot_loader = None
        router = self._is_router_device()
        ignore = router and bool(config.config_register & CONFREG_IGNORE_CONFIG)
        saved = None if ignore else self._startup()
        self.simulation.load_device(self.device_id, saved.snapshot if saved else None)
        if saved is not None and saved.snapshot is None:
            # A startup-config copied in (copy tftp: startup-config): IOS
            # reads it line by line at boot.
            from simulator_core import startup
            startup.load_config_text(self.simulation, self.device_id, saved.text)
            saved.snapshot = self.simulation.capture_device(self.device_id)
            self._get_config().config_modified = False
        # Messages logged while the device was down are not shown; the
        # ports coming up are, after the boot messages.
        self._syslog_cursor = self.simulation.syslog_last_seq
        self.simulation.set_device_offline(self.device_id, False)
        if saved is not None:
            from simulator_core.l3 import snmp
            snmp.booted(self.simulation, self.device_id)        # coldStart
        self.history.clear()
        plat = self._router_platform() if router else self._switch_platform()
        platform = f"{plat.short} ({plat.name})"
        out = f"\nNetLab Academy IOS (simulated), {platform}\n"
        if saved is None:
            self.pending_input = "setup_dialog"
            return out + "\n\n         --- System Configuration Dialog ---\n"
        self.pending_input = "press_return"
        return out + "\n\nPress RETURN to get started!"

    # ── Interactive prompts ───────────────────────────────────────────────────

    def _handle_boot_input(self, kind: str, value: str) -> Optional[str]:
        """Answer one of the BOOT_PROMPTS; None when *kind* is not one of them."""
        answer = value.lower()
        if kind == "reload_save":
            if answer in ("y", "yes"):
                self.pending_input = "reload_confirm"
                return self._save_startup_config()
            if answer in ("n", "no"):
                self.pending_input = "reload_confirm"
                return ""
            return "% Please answer 'yes' or 'no'."
        if kind == "reload_confirm":
            if answer in ("", "y", "yes"):
                return self._power_on()
            self.pending_input = None
            return ""
        if kind == "boot_window":
            # The web console sends an empty line when the window passes:
            # nothing interrupted the boot, IOS loads.  Anything typed
            # while the device boots is ignored, as on a real console.
            return self._finish_boot() if value == "" else ""
        if kind == "setup_dialog":
            if answer in ("n", "no"):
                self.pending_input = "press_return"
                return "\n\nPress RETURN to get started!"
            if answer in ("y", "yes"):
                self.pending_input = "press_return"
                return ("% The initial configuration dialog is not available in this "
                        "simulator; configure the device from the CLI.\n\n"
                        "Press RETURN to get started!")
            return "% Please answer 'yes' or 'no'."
        if kind == "copy_run_dest":
            self.pending_input = None
            name, self._pending_arg = self._pending_arg, None
            if value and not "running-config".startswith(answer) and answer != "system:running-config":
                return "% Only running-config is supported as a destination in this simulator."
            return self._load_running_from(name)
        return None

    # ── Boot loaders ──────────────────────────────────────────────────────────

    def _loader_prompt(self) -> str:
        if self.boot_loader == "rommon":
            return f"rommon {self._rommon_seq} > "
        return "switch: "

    def _loader_execute(self, raw: str) -> str:
        tokens = raw.split()
        if not tokens:
            return ""
        if self.boot_loader == "rommon":
            self._rommon_seq += 1
            return self._rommon_command(tokens)
        return self._switch_loader_command(tokens)

    def _rommon_command(self, tokens: list[str]) -> str:
        config = self._get_config()
        cmd = tokens[0].lower()
        if cmd in ("?", "help"):
            return _ROMMON_HELP
        if cmd == "confreg":
            if len(tokens) == 1:
                reg = config.next_config_register
                ignore = "ignore system config info\n " if reg & CONFREG_IGNORE_CONFIG else ""
                return (f"\nConfiguration Summary\n(Virtual Configuration Register: {reg:#06x})\n"
                        f"enabled are:\n {ignore}break/abort has effect\n console baud: 9600\n"
                        "boot: image specified by the boot system commands\n"
                        f"      or default to: the first image in {self._router_platform().flash}:")
            value = _parse_confreg(tokens[1])
            if value is None:
                return f'confreg: invalid value "{tokens[1]}" (use 0x0-0xFFFF)'
            config.next_config_register = value
            return "\nYou must reset or power cycle for new config to take effect"
        if cmd in ("reset", "i"):
            return self._power_on()
        if cmd == "boot":
            return self._finish_boot()
        if cmd == "dir":
            return self._flash_listing()
        if cmd == "set":
            plat = self._router_platform()
            return (f"PS1=rommon ! > \nRET_2_RTS=\nBOOT={plat.flash}:{plat.image},1;\n"
                    f"CONFREG={config.next_config_register:#06x}")
        return f'monitor: command "{tokens[0]}" not found'

    def _switch_loader_command(self, tokens: list[str]) -> str:
        cmd = tokens[0].lower()
        if cmd in ("?", "help"):
            return _SWITCH_LOADER_HELP
        if cmd == "flash_init":
            self._flash_ready = True
            return ("Initializing Flash...\n"
                    "flashfs[0]: 4 files, 1 directories\n"
                    "flashfs[0]: 0 orphaned files, 0 orphaned directories\n"
                    "flashfs[0]: Total bytes: 32514048\n"
                    "...done Initializing Flash.")
        if cmd == "boot":
            return (f'Loading "flash:{self._switch_platform().image}"...@@@@@@@@@@@@@@@@@@@@\n'
                    + self._finish_boot())
        if cmd == "reset":
            return self._power_on()
        if cmd in ("dir", "rename", "delete"):
            if not self._flash_ready:
                return "unable to stat flash:/: the flash file system is not initialized (run flash_init)"
            if cmd == "dir":
                return self._flash_listing()
            if cmd == "rename":
                if len(tokens) < 3:
                    return "usage: rename <source> <destination>"
                out = self._rename_flash(tokens[1], tokens[2])
                return out.replace("%Error renaming", "unable to rename") if out else ""
            if len(tokens) < 2:
                return "usage: delete <file>"
            name = _flash_file(tokens[1])
            config = self._get_config()
            if name is None or name not in config.saved_configs:
                return f"unable to delete {tokens[1]}: no such file or directory"
            del config.saved_configs[name]
            return f'File "{tokens[1]}" deleted'
        return f"Unknown cmd: {tokens[0]}"

    def _cmd_config_register(self, tokens: list[str]) -> str:
        """config-register <0x0-0xFFFF> (global configuration, routers)."""
        if len(tokens) < 2:
            return "% Incomplete command."
        value = _parse_confreg(tokens[1])
        if value is None:
            return _invalid_at(" ".join(tokens[:2]), tokens[1])
        self._get_config().next_config_register = value
        return ""

    def _config_register_line(self) -> str:
        config = self._get_config()
        line = f"Configuration register is {config.config_register:#06x}"
        if config.next_config_register != config.config_register:
            line += f" (will be {config.next_config_register:#06x} at next reload)"
        return line

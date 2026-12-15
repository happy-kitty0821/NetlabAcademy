"""
Copying files to and from a router or switch: TFTP, FTP and SCP, flash
files and ``delete`` (mixed into ``CLISession``; the transfers are in
l3/file_transfer.py, the Server appliance's services in l3/file_server.py).

    R1# copy running-config tftp:
    Address or name of remote host []? 192.168.1.100
    Destination filename [r1-confg]?
    !!
    1234 bytes copied in 0.074 secs (16676 bytes/sec)
    R1# copy tftp://192.168.1.100/r1-confg startup-config
    R1# copy ftp://backup:Pass@192.168.1.100/r1-confg running-config
    R1# copy flash:c2900-universalk9-mz.SPA.151-4.M4.bin tftp:
    R1# copy running-config scp://admin@10.0.0.2/r1-confg
    R1(config)# ip ftp username backup | ip ftp password Pass
    R1(config)# ip tftp source-interface Loopback0 | ip ftp source-interface Gi0/0
    R1(config)# ip scp server enable
    R1# delete flash:old-confg

What a copy brings in is used only once it arrived in full:

- ``... running-config`` merges the file into the running configuration,
  line by line as IOS does (lines the file does not mention stay; a line
  IOS rejects prints its error and the rest still apply);
- ``... startup-config`` replaces the startup-config (it is read the next
  time the device boots, as on IOS);
- ``... flash:`` stores the file, replacing one of the same name after
  "[confirm]"; the running IOS image cannot be replaced or deleted.

SCP runs over the SSH server of the other router or switch (cli/remote.py):
its SSH settings, vty lines, ``access-class``, ``login block-for`` and
login method lists all apply, and, as on IOS, ``ip scp server enable``
needs ``aaa new-model`` with exec authorization, and a user who gets
privilege level 15.
"""

from __future__ import annotations

import re
from ipaddress import IPv4Address
from typing import Optional

from simulator_core.cli import arghelp as H
from simulator_core.cli.engine import CLIMode, Cmd
from simulator_core.cli.fhrp import _walk
from simulator_core.device_config import FlashFile, SavedConfig, type7_decode
from simulator_core.l3 import file_server as F
from simulator_core.l3 import file_transfer as X
from simulator_core.types import DeviceModel

REMOTE = ("tftp", "ftp", "scp")
_FLASH_FS = ("flash", "flash0", "bootflash")


# ---------------------------------------------------------------------------
# Flash: the files of a device (shared with the SCP server side)
# ---------------------------------------------------------------------------

def _platform(device):
    from simulator_core.platforms import router_platform, switch_platform
    return switch_platform(device) if device.model == DeviceModel.SWITCH else router_platform(device)


def _startup_name(device) -> str:
    return "config.text" if device.model == DeviceModel.SWITCH else "startup-config"


def flash_used(device) -> int:
    plat = _platform(device)
    used = plat.image_size + sum(f.length for f in device.config.flash_files.values())
    if device.model == DeviceModel.SWITCH:
        used += 616 + sum(len(s.text.encode()) for s in device.config.saved_configs.values())
    return used


def flash_get(device, name: str):
    """A flash file: ("config", text, size), ("image", None, size) or None."""
    plat = _platform(device)
    if name == plat.image:
        return "image", None, plat.image_size
    config = device.config
    if device.model == DeviceModel.SWITCH and name in config.saved_configs:
        text = config.saved_configs[name].text
        return "config", text, len(text.encode())
    f = config.flash_files.get(name)
    if f is None:
        return None
    return f.kind, (f.text if f.kind == "config" else None), f.length


def flash_put(device, name: str, text: Optional[str], size: int) -> Optional[str]:
    """Store a file that arrived in full; IOS's reason when it cannot."""
    plat = _platform(device)
    if name == plat.image or name == "vlan.dat":
        return "Permission denied"
    old = flash_get(device, name)
    new_size = len(text.encode()) if text is not None else size
    if flash_used(device) - (old[2] if old else 0) + new_size > plat.flash_total:
        return "Not enough space on device"
    config = device.config
    if device.model == DeviceModel.SWITCH and (name == "config.text" or name in config.saved_configs):
        if text is None:
            return "Invalid argument"
        config.saved_configs[name] = SavedConfig(text=text, snapshot=None)
        config.flash_files.pop(name, None)
        return None
    config.flash_files[name] = (FlashFile(kind="config", text=text) if text is not None
                                else FlashFile(kind="image", image=name, size=size))
    return None


def flash_delete(device, name: str) -> Optional[str]:
    plat = _platform(device)
    if name == plat.image or name == "vlan.dat":
        return "Permission denied"
    config = device.config
    if device.model == DeviceModel.SWITCH and name in config.saved_configs:
        del config.saved_configs[name]
        return None
    if config.flash_files.pop(name, None) is None:
        return "No such file or directory"
    return None


def _flash_name(token: str) -> Optional[str]:
    """'flash:x', 'flash:/x', 'bootflash:x' -> 'x' ('' for the file system alone); None otherwise."""
    fs, sep, name = token.partition(":")
    if not sep or fs.lower() not in _FLASH_FS:
        return None
    return name.lstrip("/")


def _is_flash(token: str) -> bool:
    return _flash_name(token) is not None


def parse_url(token: str):
    """'tftp:', 'tftp://h/f', 'ftp://u:p@h/f', 'scp://u@h/f' -> (scheme, host, path, user, password)."""
    scheme, _, rest = token.partition(":")
    scheme = scheme.lower()
    host = path = user = password = None
    if rest.startswith("//"):
        rest = rest[2:]
        hostpart, _, path = rest.partition("/")
        if "@" in hostpart:
            cred, _, hostpart = hostpart.rpartition("@")
            user, _, pw = cred.partition(":")
            password = pw or None
        host = hostpart or None
        path = path or None
    elif rest:
        path = rest.lstrip("/") or None
    return scheme, host, path, user, password


_URL_PASSWORD = re.compile(r"(?i)\b((?:ftp|scp)://[^\s:/@]+:)[^\s@/]+@")


def mask_url_password(line: str) -> str:
    """A password typed in an ftp:// or scp:// URL, hidden (command history, accounting)."""
    return _URL_PASSWORD.sub(r"\1****@", line)


def _remote_scheme(token: str) -> Optional[str]:
    low = token.lower()
    for scheme in REMOTE:
        if low.startswith(scheme + ":"):
            return scheme
    return None


# ---------------------------------------------------------------------------
# Grammar
# ---------------------------------------------------------------------------

def _dest_nodes(local: list) -> list[Cmd]:
    copy = lambda s, t: s._cmd_copy(t)      # noqa: E731
    remote = [Cmd(f"{scheme}:", f"Copy to {scheme}: file system",
                  arg=lambda t, scheme=scheme: _remote_scheme(t) == scheme, handler=copy)
              for scheme in REMOTE]
    return local + remote + [Cmd("flash:", "Copy to flash: file system", arg=_is_flash, handler=copy)]


def copy_children(to_running) -> list[Cmd]:
    """The copy command's words: sources, then destinations."""
    copy = lambda s, t: s._cmd_copy(t)      # noqa: E731
    startup = Cmd("startup-config", "Copy to startup configuration", handler=copy)
    from_remote = to_running() + [startup, Cmd("flash:", "Copy to flash: file system",
                                                arg=_is_flash, handler=copy)]
    return [
        Cmd("running-config", "Copy from current system configuration",
            children=_dest_nodes([startup])),
        Cmd("startup-config", "Copy from startup configuration",
            children=_dest_nodes(to_running())),
        *[Cmd(f"{scheme}:", f"Copy from {scheme}: file system",
              arg=lambda t, scheme=scheme: _remote_scheme(t) == scheme, children=from_remote)
          for scheme in REMOTE],
        Cmd("flash:", "Copy from flash: file system",
            arg=lambda t: True, children=_dest_nodes(to_running())),
    ]


def ip_ftp_walk(w, negate: bool, names: list[str]) -> dict:
    word = w.word([("password", "Specify password for FTP connections"),
                   ("source-interface", "Specify interface for source address in FTP connections"),
                   ("username", "Specify username for FTP connections")])
    if negate:
        w.end()
        return {word: ""}
    if word == "source-interface":
        name = H.interface(w, names)
        w.end()
        return {word: name}
    if word == "username":
        user = w.take([("WORD", "Username for FTP connections")])
        w.end()
        return {word: user}
    tok = w.take([("0", "Specifies an UNENCRYPTED password will follow"),
                  ("7", "Specifies a HIDDEN password will follow"),
                  ("LINE", "The UNENCRYPTED (cleartext) password")])
    if tok in ("0", "7"):
        value = w.take([("LINE", "The password")])
        if tok == "7":
            value = type7_decode(value)
            if value is None:
                raise w.bad()
    else:
        value = tok
    w.end()
    return {word: value}


def ip_tftp_walk(w, negate: bool, names: list[str]) -> dict:
    w.word([("source-interface", "Specify interface for source address in TFTP connections")])
    if negate:
        w.end()
        return {"source-interface": ""}
    name = H.interface(w, names)
    w.end()
    return {"source-interface": name}


def ip_scp_walk(w, negate: bool) -> dict:
    w.word([("server", "Configure SCP server")])
    w.word([("enable", "Enable SCP server")])
    w.end()
    return {}


def _leaf(keyword: str, help_str: str, walker, what: str, depth: int) -> Cmd:
    return Cmd(keyword, help_str,
               handler=lambda s, t: s._xfer_run(t, walker, depth, what),
               arg_help=lambda s, t, i: _walk(lambda w: walker(s, w), t, i, False))


def ip_global_cmds(negate: bool) -> list[Cmd]:
    d = 3 if negate else 2
    n = negate
    return [
        _leaf("ftp", "FTP configuration commands",
              lambda s, w, n=n: ip_ftp_walk(w, n, s._ntp_iface_names()), "ftp", d),
        _leaf("scp", "Scp commands", lambda s, w, n=n: ip_scp_walk(w, n), "scp", d),
        _leaf("tftp", "tftp configuration commands",
              lambda s, w, n=n: ip_tftp_walk(w, n, s._ntp_iface_names()), "tftp", d),
    ]


def exec_cmds() -> list[Cmd]:
    return [Cmd("delete", "Delete a file", children=[
        Cmd("flash:", "File to be deleted", arg=lambda t: True,
            handler=lambda s, t: s._cmd_delete(t))])]


def show_cmds() -> list[Cmd]:
    return [Cmd("flash:", "display information about flash: file system",
                handler=lambda s, t: s._cmd_dir(["dir"]))]


def _secs(size: int, rate: int) -> float:
    return max(0.004, round(size / rate, 3))


def _copied(size: int, rate: int) -> str:
    secs = _secs(size, rate)
    return f"{size} bytes copied in {secs:.3f} secs ({int(size / secs)} bytes/sec)"


#: Bytes per second, for the "copied in" line.
_RATE = {"tftp": 131072, "ftp": 1048576, "scp": 524288}


# ---------------------------------------------------------------------------
# Handlers (mixed into CLISession)
# ---------------------------------------------------------------------------

class FileTransferCommands:

    def _xfer_run(self, tokens: list[str], walker, depth: int, what: str) -> str:
        negate = tokens[0].lower() == "no"
        cmd = _walk(lambda w: walker(self, w), tokens, depth, True)
        if isinstance(cmd, str):
            return cmd
        if isinstance(cmd, list):
            return "% Incomplete command."
        config = self._get_config()
        if config is None or self._aaa_owner() is None:
            return "% Not supported on this device."
        if what == "scp":
            config.scp_server = not negate
        elif what == "tftp":
            config.tftp_source = cmd["source-interface"]
        elif "username" in cmd:
            config.ftp_username = cmd["username"]
        elif "password" in cmd:
            config.ftp_password = cmd["password"]
        else:
            config.ftp_source = cmd["source-interface"]
        return ""

    # -- the prompts ------------------------------------------------------------

    def _xfer_start(self, steps: list, run) -> str:
        """Ask *steps* ((key, prompt, default, hidden), ...) in turn, then *run*(values)."""
        self._xfer = {"steps": steps, "i": 0, "values": {}, "run": run}
        return self._xfer_next()

    def _xfer_next(self) -> str:
        state = self._xfer
        while state["i"] < len(state["steps"]):
            step = state["steps"][state["i"]]
            if callable(step):
                step = step(state["values"])
                if step is None:
                    state["i"] += 1
                    continue
                state["steps"][state["i"]] = step
            self.pending_input = "xfer"
            return ""
        self.pending_input = None
        self._xfer = None
        return state["run"](state["values"])

    def _xfer_prompt(self) -> str:
        state = getattr(self, "_xfer", None)
        if not state:
            return ""
        _key, prompt, _default, _hidden = state["steps"][state["i"]]
        return prompt

    def _xfer_hidden(self) -> bool:
        state = getattr(self, "_xfer", None)
        return bool(state) and state["steps"][state["i"]][3]

    def _xfer_input(self, raw: str) -> str:
        state = self._xfer
        key, _prompt, default, _hidden = state["steps"][state["i"]]
        value = raw if key == "password" else raw.strip()
        if key == "confirm":
            if value.lower() not in ("", "y", "yes"):
                self.pending_input = None
                self._xfer = None
                return ""
        elif not value:
            value = default
        if key in ("host", "path", "name") and not value:
            self.pending_input = None
            self._xfer = None
            return "%Error parsing filename (Invalid argument)" if key != "host" else \
                "%Error parsing hostname (Invalid argument)"
        state["values"][key] = value
        state["i"] += 1
        return self._xfer_next()

    # -- copy --------------------------------------------------------------------

    def _default_name(self) -> str:
        device = self.simulation.topology.devices.get(self.device_id)
        return f"{device.hostname.lower()}-confg"

    def _xfer_copy(self, tokens: list[str]) -> Optional[str]:
        """copy with a tftp: / ftp: / scp: / flash: end; None when it is not one."""
        src, dst = tokens[1], tokens[2]
        s_scheme, d_scheme = _remote_scheme(src), _remote_scheme(dst)
        d_flash = _flash_name(dst)
        if s_scheme is None and d_scheme is None and d_flash is None:
            return None
        device = self.simulation.topology.devices.get(self.device_id)
        if self._aaa_owner() is None or device is None:
            return "% Not supported on this device."
        if s_scheme and d_scheme:
            return _invalid(tokens, 2)
        low_dst = dst.lower()
        if s_scheme:
            if "running-config".startswith(low_dst) or low_dst == "system:running-config":
                target = ("running", None)
            elif "startup-config".startswith(low_dst) or low_dst == "nvram:startup-config":
                target = ("startup", None)
            elif d_flash is not None:
                target = ("flash", d_flash)
            else:
                return _invalid(tokens, 2)
            return self._xfer_download(parse_url(src), target)
        low_src = src.lower()
        if "running-config".startswith(low_src) or low_src == "system:running-config":
            origin = ("running", None)
        elif "startup-config".startswith(low_src) or low_src == "nvram:startup-config":
            origin = ("startup", None)
        elif _flash_name(src) is not None or ":" not in src:
            origin = ("flash", _flash_name(src) if ":" in src else src)
        else:
            return _invalid(tokens, 1)
        if d_scheme:
            return self._xfer_upload(origin, parse_url(dst))
        if origin[0] == "flash":
            return "%Error: copying between flash files is not supported in this simulator"
        return self._xfer_local_to_flash(origin, d_flash)

    def _origin_file(self, origin) -> tuple[Optional[str], Optional[str], int, str]:
        """(error, text, size, label) of what is being copied out."""
        device = self.simulation.topology.devices.get(self.device_id)
        kind, name = origin
        if kind == "running":
            text = self._running_config_text()
            return None, text, len(text.encode()), "running-config"
        if kind == "startup":
            saved = device.config.saved_configs.get(_startup_name(device))
            if saved is None:
                return "%Error opening nvram:startup-config (No such file or directory)", None, 0, ""
            return None, saved.text, len(saved.text.encode()), "startup-config"
        found = flash_get(device, name)
        if found is None:
            return f"%Error opening flash:{name} (No such file or directory)", None, 0, ""
        _kind, text, size = found
        return None, text, size, name

    def _xfer_upload(self, origin, url) -> str:
        scheme, host, path, user, password = url
        device = self.simulation.topology.devices.get(self.device_id)
        if origin[0] == "startup" or (origin[0] == "flash" and origin[1]):
            error = self._origin_file(origin)[0]
            if error:
                return error
        steps = []
        if origin[0] == "flash" and not origin[1]:
            steps.append(("name", "Source filename []? ", "", False))
        if host is None:
            steps.append(("host", "Address or name of remote host []? ", "", False))
        if scheme == "scp" and user is None:
            steps.append(("user", f"Destination username [{device.hostname}]? ", device.hostname, False))

        def dest_step(values):
            name = values.get("name") or origin[1]
            default = path or (name if origin[0] == "flash" else self._default_name())
            return ("path", f"Destination filename [{default}]? ", default, False)
        steps.append(dest_step)
        if scheme == "scp" and password is None:
            steps.append(("password", "Password: ", "", True))

        def run(values):
            src = ("flash", values.get("name") or origin[1]) if origin[0] == "flash" else origin
            error, text, size, _label = self._origin_file(src)
            if error:
                return error
            return self._xfer_go(scheme, values.get("host") or host, values["path"],
                                 values.get("user") or user, values.get("password", password),
                                 put=True, text=text, size=size)
        return self._xfer_start(steps, run)

    def _xfer_download(self, url, target) -> str:
        scheme, host, path, user, password = url
        device = self.simulation.topology.devices.get(self.device_id)
        steps = []
        if host is None:
            steps.append(("host", "Address or name of remote host []? ", "", False))
        if scheme == "scp" and user is None:
            steps.append(("user", f"Source username [{device.hostname}]? ", device.hostname, False))
        if path is None:
            steps.append(("path", "Source filename []? ", "", False))

        def dest_step(values):
            if target[0] == "running":
                return ("dest", "Destination filename [running-config]? ", "running-config", False)
            if target[0] == "startup":
                return ("dest", "Destination filename [startup-config]? ", "startup-config", False)
            default = target[1] or (values.get("path") or path or "").rsplit("/", 1)[-1]
            return ("dest", f"Destination filename [{default}]? ", default, False)
        steps.append(dest_step)

        def overwrite_step(values):
            if target[0] != "flash":
                return None
            name = _flash_name(values["dest"]) if ":" in values["dest"] else values["dest"]
            if not name or flash_get(device, name) is None:
                return None
            return ("confirm", "%Warning:There is a file already existing with this name\n"
                    "Do you want to over write? [confirm]", "", False)
        steps.append(overwrite_step)
        if scheme == "scp" and password is None:
            steps.append(("password", "Password: ", "", True))

        def run(values):
            dest = target
            if target[0] == "flash":
                name = _flash_name(values["dest"]) if ":" in values["dest"] else values["dest"]
                if not name:
                    return "%Error parsing filename (Invalid argument)"
                dest = ("flash", name)
            return self._xfer_go(scheme, values.get("host") or host, values.get("path") or path,
                                 values.get("user") or user, values.get("password", password),
                                 put=False, dest=dest)
        return self._xfer_start(steps, run)

    def _xfer_local_to_flash(self, origin, name) -> str:
        device = self.simulation.topology.devices.get(self.device_id)
        default = name or ("running-config" if origin[0] == "running" else "startup-config")
        steps = [("dest", f"Destination filename [{default}]? ", default, False)]

        def run(values):
            error, text, size, _label = self._origin_file(origin)
            if error:
                return error
            target = _flash_name(values["dest"]) if ":" in values["dest"] else values["dest"]
            why = flash_put(device, target, text, size)
            if why:
                return f"%Error copying flash:{target} ({why})"
            return f"{size} bytes copied in 0.204 secs ({size * 5} bytes/sec)"
        return self._xfer_start(steps, run)

    # -- running a transfer ---------------------------------------------------------

    def _xfer_go(self, scheme: str, host: str, path: str, user, password, put: bool,
                 text: Optional[str] = None, size: int = 0, dest=None) -> str:
        device = self.simulation.topology.devices.get(self.device_id)
        owner = self._aaa_owner()
        config = device.config
        lookup, address = self._remote_resolve(host)
        url = f"{scheme}://{host}/{path}"
        if address is None:
            return f"{lookup}%Error parsing {url} (Invalid argument)"
        url = f"{scheme}://{address}/{path}"
        if scheme == "tftp":
            outcome = X.tftp(self.simulation, owner, address, path, put=put, text=text, size=size,
                             source=X.source_address(owner, config.tftp_source))
        elif scheme == "ftp":
            if user is None:
                user = config.ftp_username or "anonymous"
                if password is None:
                    password = config.ftp_password or f"{device.hostname}@{config.ip_domain_name or 'local'}"
            outcome = X.ftp(self.simulation, owner, address, user, password or "", path, put=put,
                            text=text, size=size, source=X.source_address(owner, config.ftp_source))
        else:
            outcome = self._scp(address, user or device.hostname, password or "", path, put,
                                text, size)
        head = lookup
        if put:
            if not outcome.ok:
                return f"{head}%Error opening {url} ({outcome.error})"
            mark = "!!" if scheme == "tftp" else f"Writing {path} !"
            return f"{head}{mark}\n{_copied(outcome.size, _RATE[scheme])}"
        head += f"Accessing {url}...\n"
        if not outcome.ok:
            return f"{head}%Error opening {url} ({outcome.error})"
        via = self._xfer_via(outcome.source)
        loading = f"Loading {path} from {address}{via}: !\n[OK - {outcome.size} bytes]\n"
        kind, name = dest
        if kind in ("running", "startup") and outcome.text is None:
            return f"{head}{loading}%Error opening {url} (Invalid argument)"
        if kind == "flash":
            why = flash_put(device, name, outcome.text, outcome.size)
            if why:
                return f"{head}{loading}%Error copying {url} ({why})"
            return f"{head}{loading}\n{_copied(outcome.size, _RATE[scheme])}"
        if kind == "startup":
            config.saved_configs[_startup_name(device)] = SavedConfig(text=outcome.text, snapshot=None)
            return f"{head}{loading}[OK]\n{_copied(outcome.size, _RATE[scheme])}"
        errors = self._merge_running(outcome.text, url)
        tail = "".join(f"\n{e}" for e in errors)
        return f"{head}{loading}{tail}\n{_copied(outcome.size, _RATE[scheme])}"

    def _xfer_via(self, source) -> str:
        device = self.simulation.topology.devices.get(self.device_id)
        for name, iface in device.interfaces.items():
            if iface.ip_config is not None and iface.ip_config.address == source:
                return f" (via {name})"
        return ""

    def _merge_running(self, text: str, origin: str) -> list[str]:
        """Merge configuration *text* into the running-config, as IOS does."""
        from simulator_core import startup
        errors = startup.load_config_text(self.simulation, self.device_id, text, boot=False)
        config = self._get_config()
        if config is not None:
            config.config_modified = True
        self.simulation.log_event(self.device_id, "SYS", 5, "CONFIG_I",
                                  f"Configured from {origin} by console")
        return errors

    # -- SCP: the other device's SSH server ------------------------------------------

    def _scp(self, address: IPv4Address, user: str, password: str, path: str, put: bool,
             text: Optional[str], size: int) -> X.Outcome:
        from simulator_core.cli.session import CLISession
        from simulator_core.l3 import tcp as T
        sim = self.simulation
        owner = self._aaa_owner()
        conn = T.open_connection(sim, owner, address, T.SSH_PORT, "ssh")
        if conn.state != "established":
            return X.Outcome(error="Connection refused" if conn.result == T.REFUSED else "Timed out")
        src = conn.local_ip
        server_id, server = T.find_server(sim, conn)
        if server is None:
            T.close(sim, owner, conn)
            return X.Outcome(error="Connection refused", source=src)
        server_owner = T.owner_of(sim, server_id)
        device = server_owner._device
        config = device.config
        line = next(v for v in config.vty_lines if v.line_num == server.vty)
        child = CLISession(device_id=device.id, simulation=sim, line=("vty", server.vty),
                           transport="ssh")
        child._session_started = True
        child._depth = self._depth + 1
        child._vty_key = server.key
        child._peer_address = str(src)

        def finish(error: str = "", moved: int = 0, got: Optional[str] = None) -> X.Outcome:
            if child.mode in (CLIMode.USER_EXEC, CLIMode.PRIV_EXEC) and child.pending_input is None:
                child._logout()                     # AAA accounting stop
            if T.state(server_owner).conns.get(server.key) is server:
                T.close(sim, server_owner, server, notify=True)
            T.close(sim, owner, conn, notify=False)
            return X.Outcome(error=error, text=got, size=moved, source=src)

        if config.aaa.new_model:
            child._aaa_begin(user)
        else:
            child._login_user = user
            child.pending_input = "login_pw"
            child._ssh_local = line.login_local
        if child.pending_input == "login_pw":
            if not T.send_data(sim, owner, conn):
                return finish("Timed out")
            child.execute(password)
        if child._closed or child.pending_input is not None or child.mode != CLIMode.PRIV_EXEC:
            return finish("Permission denied")
        author = line.authorization_exec or "default"
        if not (config.scp_server and config.aaa.new_model and author in config.aaa.exec_author):
            return finish("Permission denied")
        name = path.lstrip("/")
        low = name.lower()
        if put:
            for _piece in F.stream_plan(text, len(text.encode()) if text is not None else size):
                if not T.send_data(sim, owner, conn):
                    return finish("Timed out")
            fs_name = _flash_name(name) if ":" in name else name
            if low in ("startup-config", "nvram:startup-config"):
                if text is None:
                    return finish("Invalid argument")
                config.saved_configs[_startup_name(device)] = SavedConfig(text=text, snapshot=None)
            else:
                why = flash_put(device, fs_name or "", text, size) if fs_name else "Invalid argument"
                if why:
                    return finish(why)
            return finish(moved=len(text.encode()) if text is not None else size)
        if low in ("startup-config", "nvram:startup-config"):
            saved = config.saved_configs.get(_startup_name(device))
            found = ("config", saved.text, len(saved.text.encode())) if saved else None
        else:
            fs_name = _flash_name(name) if ":" in name else name
            found = flash_get(device, fs_name) if fs_name else None
        if found is None:
            return finish("No such file or directory")
        _kind, got, got_size = found
        for _piece in F.stream_plan(got, got_size):
            if not T.send_data(sim, server_owner, server):
                return finish("Timed out")
        return finish(moved=got_size, got=got)

    # -- delete -------------------------------------------------------------------------

    def _cmd_delete(self, tokens: list[str]) -> str:
        device = self.simulation.topology.devices.get(self.device_id)
        if self._aaa_owner() is None or device is None:
            return "% Not supported on this device."
        arg = tokens[1] if len(tokens) > 1 else ""
        name = _flash_name(arg) if ":" in arg else arg
        if name is None:
            return _invalid(tokens, 1)
        fs = _platform(device).flash if device.model == DeviceModel.ROUTER else "flash"
        steps = [("name", f"Delete filename [{name}]? ", name, False),
                 lambda v: ("confirm", f"Delete {fs}:/{_strip(v['name'])}? [confirm]", "", False)]

        def run(values):
            target = _strip(values["name"])
            why = flash_delete(device, target)
            return f"%Error deleting {fs}:/{target} ({why})" if why else ""
        return self._xfer_start(steps, run)


def _strip(name: str) -> str:
    return (_flash_name(name) if ":" in name else name.lstrip("/")) or ""


def _invalid(tokens: list[str], at: int) -> str:
    from simulator_core.cli.engine import _invalid_at
    return _invalid_at(" ".join(tokens[:at + 1]), tokens[at])

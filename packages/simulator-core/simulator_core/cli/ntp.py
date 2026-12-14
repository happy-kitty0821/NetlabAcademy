"""
Clock and NTP commands (l3/ntp.py):

    Router# clock set 14:30:00 15 January 2026
    Router(config)# clock timezone IST 5 30
    Router(config)# ntp master [<1-15>]
    Router(config)# ntp server 10.1.1.1 [prefer]
    Router(config)# ntp source Loopback0
    Router# show clock [detail]
    Router# show ntp status
    Router# show ntp associations [detail]
"""

from __future__ import annotations

from datetime import datetime, timezone

from simulator_core.cli import arghelp as H
from simulator_core.cli.engine import Cmd
from simulator_core.cli.fhrp import _walk
from simulator_core.l3 import ntp as N

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december")


# ---------------------------------------------------------------------------
# Grammar (? help and parsing share it)
# ---------------------------------------------------------------------------

def _month(w, tok: str) -> int:
    found = H.pick(tok, _MONTHS)
    if found is None:
        raise w.bad()
    return _MONTHS.index(found) + 1


def clock_set_walk(w) -> dict:
    """clock set hh:mm:ss <1-31> MONTH <1993-2035> | hh:mm:ss MONTH <1-31> <1993-2035>"""
    tok = w.take([("hh:mm:ss", "Current Time")])
    parts = tok.split(":")
    if (len(parts) != 3 or not all(p.isdigit() for p in parts)
            or int(parts[0]) > 23 or int(parts[1]) > 59 or int(parts[2]) > 59):
        raise w.bad()
    first = w.take([("<1-31>", "Day of the month"), ("MONTH", "Month of the year")])
    if first.isdigit():
        day = int(first)
        if not 1 <= day <= 31:
            raise w.bad()
        month = _month(w, w.take([("MONTH", "Month of the year")]))
    else:
        month = _month(w, first)
        day_tok = w.take([("<1-31>", "Day of the month")])
        if not day_tok.isdigit() or not 1 <= int(day_tok) <= 31:
            raise w.bad()
        day = int(day_tok)
    year = w.take([("<1993-2035>", "Year")])
    if not year.isdigit() or not 1993 <= int(year) <= 2035:
        raise w.bad()
    w.end()
    try:
        when = datetime(int(year), month, day, int(parts[0]), int(parts[1]), int(parts[2]),
                        tzinfo=timezone.utc)
    except ValueError:
        raise w.stop("% Invalid date.")
    return {"when": when.timestamp()}


def timezone_walk(w, negate: bool) -> dict:
    if negate:
        w.end()
        return {}
    name = w.take([("WORD", "name of time zone")])
    hours = w.take([("<-23 - 23>", "Hours offset from UTC")])
    try:
        h = int(hours)
    except ValueError:
        raise w.bad()
    if not -23 <= h <= 23:
        raise w.bad()
    minutes = w.num("<0-59>", "Minutes offset from UTC", 0, 59, cr=True) or 0
    if minutes:
        w.end()
    return {"name": name[:7], "hours": h, "minutes": minutes}


def master_walk(w, negate: bool) -> dict:
    stratum = w.num("<1-15>", "Stratum number", 1, 15, cr=True)
    if stratum is not None:
        w.end()
    return {"stratum": stratum}


def server_walk(w, negate: bool) -> dict:
    tok = w.take([("A.B.C.D", "IP address of peer"), ("WORD", "Hostname of peer")])
    address = H.ip(tok)
    if address is None:
        raise w.bad()
    prefer = False
    if not negate:
        word = w.word([("prefer", "Prefer this peer when possible")], cr=True)
        prefer = word == "prefer"
        if prefer:
            w.end()
    else:
        w.end()
    return {"address": str(address), "prefer": prefer}


def source_walk(w, negate: bool, names: list[str]) -> dict:
    if negate:
        w.end()
        return {}
    name = H.interface(w, names)
    w.end()
    return {"interface": name}


def show_clock_walk(w) -> dict:
    word = w.word([("detail", "Display detailed information")], cr=True)
    if word is not None:
        w.end()
    return {"detail": word == "detail"}


def show_ntp_walk(w) -> dict:
    kind = w.word([("associations", "NTP associations"), ("status", "NTP status")])
    detail = False
    if kind == "associations":
        detail = w.word([("detail", "Show detail")], cr=True) == "detail"
        if detail:
            w.end()
    else:
        w.end()
    return {"kind": kind, "detail": detail}


# ---------------------------------------------------------------------------
# Command trees (grafted in cli/trees.py)
# ---------------------------------------------------------------------------

def _leaf(keyword: str, help_str: str, walker, run, depth: int) -> Cmd:
    return Cmd(keyword, help_str,
               handler=lambda s, t: s._ntp_run(t, walker, depth, run),
               arg_help=lambda s, t, i: _walk(lambda w: walker(s, w), t, i, False))


def global_cmds(negate: bool) -> list[Cmd]:
    d = 2 if negate else 1
    n = negate
    return [
        Cmd("clock", "Configure time-of-day clock", children=[
            _leaf("timezone", "Configure time zone",
                  lambda s, w, n=n: timezone_walk(w, n), "timezone", d + 1),
        ]),
        Cmd("ntp", "Configure NTP", children=[
            _leaf("master", "Act as NTP master clock",
                  lambda s, w, n=n: master_walk(w, n), "master", d + 1),
            _leaf("server", "Configure NTP server",
                  lambda s, w, n=n: server_walk(w, n), "server", d + 1),
            _leaf("source", "Configure interface for source address",
                  lambda s, w, n=n: source_walk(w, n, s._ntp_iface_names()), "source", d + 1),
        ]),
    ]


def exec_cmds() -> list[Cmd]:
    return [Cmd("clock", "Manage the system clock", children=[
        _leaf("set", "Set the time and date", lambda s, w: clock_set_walk(w), "set", 2),
    ])]


def show_cmds() -> list[Cmd]:
    return [
        _leaf("clock", "Display the system clock", lambda s, w: show_clock_walk(w), "show_clock", 2),
        _leaf("ntp", "Network time protocol", lambda s, w: show_ntp_walk(w), "show_ntp", 2),
    ]


def ntp_running_config(config) -> list[str]:
    """The ntp lines at the end of the running-config (after the lines, as on IOS)."""
    lines: list[str] = []
    if config.ntp_source:
        from simulator_core.naming import long_name
        lines.append(f"ntp source {long_name(config.ntp_source)}")
    if config.ntp_master is not None:
        lines.append("ntp master" if config.ntp_master == 8 else f"ntp master {config.ntp_master}")
    for address, prefer in config.ntp_servers:
        lines.append(f"ntp server {address}" + (" prefer" if prefer else ""))
    return (["!"] + lines) if lines else []


# ---------------------------------------------------------------------------
# Handlers (mixed into CLISession)
# ---------------------------------------------------------------------------

class NtpCommands:

    def _ntp_owner(self):
        return self._get_router() or self._get_switch()

    def _ntp_iface_names(self) -> list[str]:
        device = self.simulation.topology.devices.get(self.device_id)
        return list(device.interfaces) if device is not None else []

    def _ntp_run(self, tokens: list[str], walker, depth: int, what: str) -> str:
        negate = tokens[0].lower() == "no"
        cmd = _walk(lambda w: walker(self, w), tokens, depth, True)
        if isinstance(cmd, str):
            return cmd
        if isinstance(cmd, list):
            return "% Incomplete command."
        owner = self._ntp_owner()
        config = self._get_config()
        if owner is None or config is None:
            return "% Not supported on this device."
        if what == "timezone":
            config.clock_timezone = None if negate else (cmd["name"], cmd["hours"], cmd["minutes"])
            return ""
        if what == "master":
            config.ntp_master = None if negate else (cmd["stratum"] or 8)
            return ""
        if what == "server":
            servers = [(a, p) for a, p in config.ntp_servers if a != cmd["address"]]
            if not negate:
                index = next((i for i, (a, _p) in enumerate(config.ntp_servers)
                              if a == cmd["address"]), len(servers))
                servers.insert(index, (cmd["address"], cmd["prefer"]))
            config.ntp_servers = servers
            N.configured(self.simulation, owner)
            return ""
        if what == "source":
            config.ntp_source = "" if negate else cmd["interface"]
            return ""
        if what == "set":
            # The time typed is local time (clock timezone).
            _name, hours, minutes = config.clock_timezone or ("UTC", 0, 0)
            shift = hours * 3600 + (minutes if hours >= 0 else -minutes) * 60
            N.set_clock(self.simulation, owner, cmd["when"] - shift)
            return ""
        if what == "show_clock":
            return self._ntp_show_clock(owner, config, cmd["detail"])
        if what == "show_ntp":
            if cmd["kind"] == "status":
                return self._ntp_show_status(owner, config)
            return self._ntp_show_associations(owner, config, cmd["detail"])
        return ""

    # -- show ------------------------------------------------------------

    def _ntp_show_clock(self, owner, config, detail: bool) -> str:
        utc = N.now(self.simulation, owner)
        st = N.peek(owner)
        text = N.clock_text(utc, config, N.authoritative(owner))
        if not detail:
            return text
        source = {"ntp": "Time source is NTP", "user": "Time source is user configuration"}
        fallback = "Time source is NTP" if N.is_master(config) else "No time source"
        return f"{text}\n{source.get(st.source, fallback)}"

    def _ntp_show_status(self, owner, config) -> str:
        sim = self.simulation
        st = N.peek(owner)
        stratum = N.stratum(owner)
        ref = N.reference(owner)
        uptime = int((sim.lab_time - (st.boot or 0.0)) * 100)
        if ref is None:
            first = f"Clock is unsynchronized, stratum {N.UNSYNCED}, no reference clock"
            ref_time = "00000000.00000000 (00:00:00.000 UTC Mon Jan 1 1900)"
            last = "never"
            root_delay = "0.00"
        else:
            first = f"Clock is synchronized, stratum {stratum}, reference is {ref}"
            when = st.last_update if st.synced_to is not None and st.last_update is not None \
                else sim.lab_time
            utc = N.now(sim, owner) - (sim.lab_time - when)
            ref_time = f"{N.ntp_timestamp(utc)} ({N.clock_text(utc, config, True)})"
            last = f"{int(sim.lab_time - when)} sec ago"
            root_delay = "1.00" if st.synced_to is not None else "0.00"
        return "\n".join([
            first,
            "nominal freq is 250.0000 Hz, actual freq is 250.0000 Hz, precision is 2**10",
            f"ntp uptime is {uptime} (1/100 of seconds), resolution is 4000",
            f"reference time is {ref_time}",
            f"clock offset is 0.0000 msec, root delay is {root_delay} msec",
            "root dispersion is 1.94 msec, peer dispersion is 0.00 msec",
            "loopfilter state is 'CTRL' (Normal Controlled Loop), drift is 0.000000000 s/s",
            f"system poll interval is {N.POLL}, last update was {last}.",
        ])

    def _ntp_show_associations(self, owner, config, detail: bool) -> str:
        sim = self.simulation
        st = N.peek(owner)
        rows = []
        if N.is_master(config):
            mark = "*" if st.synced_to is None else " "
            rows.append((f"{mark}~{N.MASTER_REFERENCE}", ".LOCL.", config.ntp_master - 1,
                         0, 16, 377, 0.0, 0.0))
        prefer = {a for a, p in config.ntp_servers if p}
        for address, _p in config.ntp_servers:
            peer = st.peers.get(address)
            if peer is None:
                rows.append((f" ~{address}", ".INIT.", 16, None, N.POLL, 0, 0.0, 0.0))
                continue
            if st.synced_to == address:
                mark = "*"
            elif peer.good >= N.SYNC_AFTER and peer.stratum < N.UNSYNCED:
                mark = "+"
            else:
                mark = " "
            when = int(sim.lab_time - peer.last_reply) if peer.last_reply is not None else None
            ref = peer.ref_id or ".INIT."
            rows.append((f"{mark}~{address}", ref, peer.stratum, when, N.POLL,
                         int(oct(peer.reach)[2:]), peer.delay * 1000, peer.offset * 1000))
        if detail:
            return self._ntp_associations_detail(owner, config, rows)
        lines = ["", "  address         ref clock       st   when   poll reach  delay  offset   disp"]
        for addr, ref, stratum, when, poll, reach, delay, offset in rows:
            when_text = "-" if when is None else str(when)
            lines.append(f"{addr:<17}{ref:<16}{stratum:>3} {when_text:>6} {poll:>6} {reach:>5} "
                         f"{delay:>6.3f} {offset:>7.3f} {1.942 if reach else 15937.0:>6}")
        lines.append(" * sys.peer, # selected, + candidate, - outlyer, x falseticker, ~ configured")
        return "\n".join(lines)

    def _ntp_associations_detail(self, owner, config, rows) -> str:
        out = []
        for addr, ref, stratum, when, poll, reach, delay, offset in rows:
            role = {"*": "our_master", "+": "candidate"}.get(addr[0], "insane, invalid, unsynced")
            out.append(f"{addr[2:]} configured, ipv4, {role}, sane, valid, stratum {stratum}")
            out.append(f"ref ID {ref}, time {N.ntp_timestamp(N.now(self.simulation, owner))}")
            out.append(f"our mode client, peer mode server, our poll intvl {poll}, peer poll intvl {poll}")
            out.append(f"root delay 0.00 msec, root disp 0.00, reach {reach}, sync dist {delay:.3f}")
            out.append(f"delay {delay:.2f} msec, offset {offset:.4f} msec, dispersion 1.94, jitter 0.97 msec")
            out.append("")
        return "\n".join(out).rstrip() or "% No NTP associations"

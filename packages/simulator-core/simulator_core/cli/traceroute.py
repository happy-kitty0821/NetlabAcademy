"""
traceroute (routers and switches, IOS) and tracert (PCs, Windows), mixed
into ``CLISession``.

    traceroute [ip | ipv6] <address> [numeric] [probe <1-10>] [timeout <0-3600>]
               [ttl <1-255> <1-255>]
    tracert [-d] [-h <max-hops>] [-w <timeout>] <address | name>

An IPv6 address traces over IPv6 (l3/traceroute6.py, through cli/ipv6.py).
"""

from __future__ import annotations

from simulator_core.cli.engine import Cmd, _invalid_at
from simulator_core.cli.helpers import _parse_ipv4
from simulator_core.l3 import traceroute

_MAX_PROBES = 10


def _int_in(token: str, low: int, high: int):
    return int(token) if token.isdigit() and low <= int(token) <= high else None


class TracerouteCommands:
    """traceroute / tracert (mixed into ``CLISession``)."""

    def _tracer(self):
        """The device object that sends the probes: router, switch or PC."""
        try:
            return self.simulation.get_host(self.device_id)
        except KeyError:
            return self._get_router() or self._get_switch()

    def _cmd_traceroute(self, tokens: list[str]) -> str:
        if self._is_host():
            return self._cmd_tracert(["tracert"] + tokens[1:])
        args = tokens[1:]
        ipv6 = False
        if args and args[0].lower() == "ip":
            args = args[1:]
        elif args and len(args[0]) >= 3 and "ipv6".startswith(args[0].lower()):
            args, ipv6 = args[1:], True
        if not args:
            return "% Incomplete command."
        from simulator_core.l3.ipv6 import parse_address
        dst6 = parse_address(args[0])
        dst, translated = (dst6, "") if dst6 is not None or ipv6 else (_parse_ipv4(args[0]), "")
        if dst is None:
            translated, dst = self._lookup_name(args[0], ("AAAA",) if ipv6 else None)
            if dst is not None and dst.version == 6:
                dst6 = dst
        if dst is None:
            return f"{translated}% Unrecognized host or address, or protocol not running."
        probes, ttl_min, ttl_max = traceroute.DEFAULT_PROBES, 1, traceroute.DEFAULT_MAX_TTL
        rest = args[1:]
        typed = " ".join(tokens[:len(tokens) - len(rest)])
        # Options: keyword (matched by prefix) -> how many values follow.
        options = {"numeric": 0, "probe": 1, "timeout": 1, "ttl": 2}
        i = 0
        while i < len(rest):
            typed_here = f"{typed} {' '.join(rest[:i + 1])}"
            found = [o for o in options if o.startswith(rest[i].lower())]
            if len(found) > 1:
                return f'% Ambiguous command:  "{typed_here}"'
            if not found:
                return _invalid_at(typed_here, rest[i])
            option, values = found[0], rest[i + 1:i + 1 + options[found[0]]]
            if len(values) < options[option]:
                return "% Incomplete command."
            bounds = {"probe": (1, _MAX_PROBES), "timeout": (0, 3600), "ttl": (1, 255)}.get(option)
            numbers = []
            for k, value in enumerate(values):
                number = _int_in(value, *bounds)
                if number is None or (option == "ttl" and k == 1 and number < numbers[0]):
                    return _invalid_at(f"{typed_here} {' '.join(values[:k + 1])}", value)
                numbers.append(number)
            if option == "probe":
                probes = numbers[0]
            elif option == "ttl":
                ttl_min, ttl_max = numbers
            # numeric: addresses are never resolved; timeout: the simulator
            # does not wait, so it is accepted with no effect.
            i += 1 + len(values)
        if dst6 is not None:
            return translated + self._traceroute_ipv6(dst6, probes, ttl_min, ttl_max)
        tracer = self._tracer()
        if tracer is None or not hasattr(tracer, "trace_send"):
            return "% traceroute is not supported on this device type."
        return translated + traceroute.ios_traceroute(
            self.simulation, tracer.trace, tracer.trace_send,
            dst, probes=probes, ttl_min=ttl_min, ttl_max=ttl_max)

    def _cmd_tracert(self, tokens: list[str]) -> str:
        usage = ("\nUsage: tracert [-d] [-h maximum_hops] [-w timeout] target_name\n\n"
                 "Options:\n"
                 "    -d                 Do not resolve addresses to hostnames.\n"
                 "    -h maximum_hops    Maximum number of hops to search for target.\n"
                 "    -w timeout         Wait timeout milliseconds for each reply.\n"
                 "    -4                 Force using IPv4.\n"
                 "    -6                 Force using IPv6.")
        max_hops = traceroute.DEFAULT_MAX_TTL
        target = types = None
        args = tokens[1:]
        i = 0
        while i < len(args):
            arg = args[i].lower()
            if arg in ("-d", "/d"):
                i += 1
            elif arg in ("-4", "/4", "-6", "/6"):
                types = ("A",) if arg[1] == "4" else ("AAAA",)
                i += 1
            elif arg in ("-h", "/h", "-w", "/w"):
                if i + 1 >= len(args) or not args[i + 1].isdigit():
                    return f"A value must be supplied for option {args[i]}.\n{usage}"
                if arg[1] == "h":
                    max_hops = int(args[i + 1])
                    if not 1 <= max_hops <= 255:
                        return f"Bad value for option {args[i]}, valid range is from 1 to 255."
                i += 2
            elif arg.startswith(("-", "/")):
                return f"Bad option {args[i]}.\n{usage}"
            elif target is None:
                target = args[i]
                i += 1
            else:
                return f"Bad parameter {args[i]}.\n{usage}"
        if target is None:
            return usage.lstrip("\n")
        from simulator_core.l3.ipv6 import parse_address
        dst6 = parse_address(target)
        if dst6 is not None:
            return self._tracert_ipv6(dst6, max_hops)
        dst = _parse_ipv4(target)
        if dst is None:
            _asked, dst = self._lookup_name(target, types)
            if dst is None:
                return f"Unable to resolve target system name {target}."
            if dst.version == 6:
                return self._tracert_ipv6(dst, max_hops)
        host = self.simulation.get_host(self.device_id)
        return traceroute.windows_tracert(self.simulation, host.trace, host.trace_send,
                                          dst, target, max_hops=max_hops)


_IOS_HINT = "[ipv6] <address> [numeric] [probe <1-10>] [ttl <min> <max>]"


def traceroute_cmd() -> Cmd:
    return Cmd("traceroute", "Trace route to destination", args_hint=_IOS_HINT,
               handler=lambda s, t: s._cmd_traceroute(t))


def tracert_cmd() -> Cmd:
    return Cmd("tracert", "Trace the route to a host (Windows)",
               args_hint="[-d] [-h <max-hops>] <address | name>",
               handler=lambda s, t: s._cmd_tracert(t))

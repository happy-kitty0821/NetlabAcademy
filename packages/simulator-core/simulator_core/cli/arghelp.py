"""
A small walker for ``Cmd.arg_help`` functions: IOS ``?`` help for the words
of a command that its handler parses itself (an access-list entry, a NAT
rule), one position at a time.

A help function walks the typed words with a ``Walk``.  At each position it
names the choices there: ``take`` / ``offer`` stop the walk with those
choices once the words run out (that is where the ``?`` was typed), and a
word that fits none of them stops it with IOS's invalid-input marker under
that word.  ``run`` turns the outcome into what ``arg_help`` returns.
"""

from __future__ import annotations

from ipaddress import IPv4Address
from typing import Callable, Optional

from simulator_core.cli.engine import CR, ArgHelp, _invalid_at
from simulator_core.cli.helpers import _join_iface_tokens, _match_iface
from simulator_core.naming import long_name

Choices = list[tuple[str, str]]


class _Ask(Exception):
    """The words ran out: these are the choices for the next one."""

    def __init__(self, choices: Choices) -> None:
        super().__init__()
        self.choices = choices


class _Stop(Exception):
    """A typed word fits nowhere (or is not supported): this message."""


def pick(token: str, words) -> Optional[str]:
    """The keyword *token* abbreviates (unique prefix, or an exact match)."""
    t = token.lower()
    if t in words:
        return t
    found = [w for w in words if w.startswith(t)]
    return found[0] if len(found) == 1 else None


def ip(token: str) -> Optional[IPv4Address]:
    try:
        return IPv4Address(token)
    except ValueError:
        return None


class Walk:
    def __init__(self, tokens: list[str], start: int) -> None:
        self.tokens = tokens
        self.i = start

    def offer(self, choices: Choices) -> str:
        """The next word, not taken; at the end, stop with *choices*."""
        if self.i >= len(self.tokens):
            raise _Ask(choices)
        return self.tokens[self.i]

    def take(self, choices: Choices) -> str:
        """Take the next word; at the end, stop with *choices*."""
        tok = self.offer(choices)
        self.i += 1
        return tok

    def bad(self, back: int = 1) -> _Stop:
        """Invalid input under the word *back* places behind the walk."""
        at = self.i - back
        return _Stop(_invalid_at(" ".join(self.tokens[:at + 1]), self.tokens[at]))

    def stop(self, message: str) -> _Stop:
        return _Stop(message)

    def end(self, choices: Choices = None) -> None:
        """Nothing may follow: offer *choices* (default <cr>), else invalid."""
        self.offer(choices or [CR])
        self.i += 1
        raise self.bad()


def run(walker: Callable[[Walk], None], tokens: list[str], start: int) -> ArgHelp:
    """What ``arg_help`` returns for a walk over ``tokens[start:]``."""
    try:
        walker(Walk(tokens, start))
    except _Ask as ask:
        return ask.choices
    except _Stop as stop:
        return str(stop)
    return [CR]


# ---------------------------------------------------------------------------
# Interfaces
# ---------------------------------------------------------------------------

_IFACE_TYPE_HELP = {
    "Ethernet": "IEEE 802.3",
    "FastEthernet": "FastEthernet IEEE 802.3",
    "GigabitEthernet": "GigabitEthernet IEEE 802.3z",
    "TenGigabitEthernet": "Ten Gigabit Ethernet",
    "Loopback": "Loopback interface",
    "Port-channel": "Ethernet Channel of interfaces",
    "Serial": "Serial",
    "Tunnel": "Tunnel interface",
    "Vlan": "Catalyst Vlans",
}


def _iface_type(name: str) -> str:
    full = long_name(name)
    return full.rstrip("0123456789/.:")


def interface(w: Walk, names: list[str]) -> str:
    """An interface of the device (``Gi0/1`` or ``GigabitEthernet 0/1``)."""
    types = sorted({_iface_type(n) for n in names})
    tok = w.take([(t, _IFACE_TYPE_HELP.get(t, f"{t} interface")) for t in types])
    if tok.isalpha():
        # The type alone: the number comes next.
        kind = pick(tok, [t.lower() for t in types])
        if kind is None:
            raise w.bad()
        full = next(t for t in types if t.lower() == kind)
        slots = sorted({int(long_name(n)[len(full):].split("/")[0])
                        for n in names if _iface_type(n) == full
                        and long_name(n)[len(full):].split("/")[0].isdigit()})
        number = w.take([(f"<{slots[0]}-{slots[-1]}>" if slots else "<0-0>",
                          f"{full} interface number")])
        found = _match_iface(_join_iface_tokens([tok, number], 0)[0], names)
        if len(found) != 1:
            raise w.bad()
        return found[0]
    found = _match_iface(tok, names)
    if len(found) != 1:
        raise w.bad()
    return found[0]

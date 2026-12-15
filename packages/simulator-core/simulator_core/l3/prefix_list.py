"""
simulator_core.l3.prefix_list
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
IPv4 prefix lists (``ip prefix-list``), as IOS has them:

    ip prefix-list NAME [seq N] {permit | deny} A.B.C.D/LEN [ge G] [le L]
    ip prefix-list NAME description TEXT

An entry matches a prefix whose first LEN bits equal the entry's network
and whose length is in the entry's range: exactly LEN with neither ge nor
le, G to 32 with ge only, LEN to L with le only, G to L with both.  The
entries are tried in sequence order; the first that matches decides, and a
prefix no entry matches is denied (the implicit deny at the end).

Used by OSPF (``distribute-list prefix``, ``area filter-list prefix``,
l3/ospf.py).  A list that does not exist, or has no entries, permits every
prefix, as IOS treats a reference to an empty prefix list.

The hit count of an entry is the number of distinct prefixes it has
matched since the last ``clear ip prefix-list``: OSPF evaluates the lists
at every SPF run, and counting each run would make the number meaningless.

No host I/O, no sockets, no subprocess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import IPv4Network
from typing import Optional


@dataclass
class PrefixEntry:
    seq: int
    action: str                         # "permit" | "deny"
    network: IPv4Network
    ge: Optional[int] = None
    le: Optional[int] = None
    hits: set = field(default_factory=set, compare=False)

    def length_range(self) -> tuple[int, int]:
        if self.ge is None and self.le is None:
            return self.network.prefixlen, self.network.prefixlen
        low = self.ge if self.ge is not None else self.network.prefixlen
        high = self.le if self.le is not None else 32
        return low, high

    def matches(self, prefix: IPv4Network) -> bool:
        low, high = self.length_range()
        if not low <= prefix.prefixlen <= high:
            return False
        bits = self.network.prefixlen
        mask = (0xFFFFFFFF << (32 - bits)) & 0xFFFFFFFF if bits else 0
        return (int(prefix.network_address) & mask) == int(self.network.network_address)

    def text(self) -> str:
        out = f"seq {self.seq} {self.action} {self.network}"
        if self.ge is not None:
            out += f" ge {self.ge}"
        if self.le is not None:
            out += f" le {self.le}"
        return out

    @property
    def is_range(self) -> bool:
        return self.ge is not None or self.le is not None


@dataclass
class PrefixList:
    name: str
    entries: list = field(default_factory=list)      # PrefixEntry, by seq
    description: Optional[str] = None

    def next_seq(self) -> int:
        return (max(e.seq for e in self.entries) // 5 + 1) * 5 if self.entries else 5

    def add(self, entry: PrefixEntry) -> None:
        self.entries = [e for e in self.entries if e.seq != entry.seq] + [entry]
        self.entries.sort(key=lambda e: e.seq)

    def find(self, action: str, network: IPv4Network, ge, le) -> Optional[PrefixEntry]:
        for e in self.entries:
            if (e.action, e.network, e.ge, e.le) == (action, network, ge, le):
                return e
        return None

    def permits(self, prefix: IPv4Network, count: Optional[tuple] = None) -> bool:
        """
        First match decides; no match denies.  *count* (a context key) records
        the hit against the matching entry.
        """
        for e in self.entries:
            if e.matches(prefix):
                if count is not None:
                    e.hits.add((count, prefix))
                return e.action == "permit"
        return False


@dataclass
class PrefixListState:
    lists: dict = field(default_factory=dict)        # name -> PrefixList

    def clear_counters(self, name: Optional[str] = None) -> None:
        for pl in self.lists.values():
            if name is None or pl.name == name:
                for e in pl.entries:
                    e.hits.clear()

    def clear_runtime(self) -> None:
        self.clear_counters()


def state_of(owner) -> PrefixListState:
    """The device's prefix lists, created on first use."""
    st = owner.__dict__.get("prefix_lists")
    if st is None:
        st = owner.__dict__["prefix_lists"] = PrefixListState()
    return st


def peek_state(owner) -> Optional[PrefixListState]:
    return owner.__dict__.get("prefix_lists") if owner is not None else None


def permits(owner, name: str, prefix: IPv4Network, count: Optional[tuple] = None) -> bool:
    """Whether list *name* on *owner* permits *prefix*; a missing or empty list permits all."""
    st = peek_state(owner)
    pl = st.lists.get(name) if st is not None else None
    if pl is None or not pl.entries:
        return True
    return pl.permits(prefix, count)

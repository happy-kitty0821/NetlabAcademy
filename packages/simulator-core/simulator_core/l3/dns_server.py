"""
simulator_core.l3.dns_server
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
The DNS server of the Server appliance: its records, zones, forwarder,
cache and query log, set in the web app's Services panel.

How a question is answered, in order:

1. a record of that name and type (several A or AAAA records of one name
   take turns: round robin); a CNAME is followed, and ``*.zone`` records
   answer names that have none of their own;
2. a name that exists without that type gets an empty answer (NODATA);
3. an NS record below a zone's top delegates those names: the question goes
   to that server, whose address must be one of the records here (glue);
4. a name in one of the server's zones that isn't there is NXDOMAIN - the
   server is authoritative for it and asks nobody;
5. anything else: an answer kept from before (until its TTL runs out), then
   the forwarder; without one, NXDOMAIN.

This module decides; devices/host.py sends and receives the packets (over
IPv4 and IPv6).  A question that servers hand round in a circle ends with
SERVFAIL after ``MAX_HOPS`` of them.

Not modelled: zone transfers, dynamic updates, DNSSEC, DNS over TCP, TLS or
HTTPS, and iterative resolution from the root servers.

No host I/O, no socket imports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Any, Optional, Union

from simulator_core.frames import DNSMessage, DNSRecord

Address = Union[IPv4Address, IPv6Address]

#: The record types the panel takes (SOA is made from the zones).
RECORD_TYPES = ("A", "AAAA", "CNAME", "MX", "NS", "PTR", "SRV", "TXT")
#: The types a client can ask for.
QUERY_TYPES = RECORD_TYPES + ("SOA", "ANY")

DEFAULT_TTL = 3600
MAX_TTL = 604800                # a week
MAX_RECORDS = 500
MAX_ZONES = 50
MAX_LOG = 200
MAX_CACHE = 200
MAX_HOPS = 5
_MAX_CHAIN = 8                  # CNAMEs followed for one question
_MAX_PENDING = 100

#: First query ID of a forwarded question (apart from the clients' IDs).
_FORWARD_ID_BASE = 0x5A00

# Labels of letters, digits, '-' and '_' (service names such as _sip._tcp).
_LABEL = r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?"
_NAME_RE = re.compile(rf"^(?=.{{1,253}}$)(\*\.)?{_LABEL}(\.{_LABEL})*$")
_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)"
                      r"(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")


def normalize(name: str) -> str:
    """A name as the server keeps it: lower case, without the final dot."""
    return str(name or "").strip().rstrip(".").lower()


def parse_address(text: Any) -> Optional[Address]:
    try:
        return ip_address(str(text or "").strip())
    except ValueError:
        return None


def reverse_name(address: Address) -> str:
    """The name a reverse lookup of *address* asks for (in-addr.arpa, ip6.arpa)."""
    return address.reverse_pointer


def fmt(address: Address) -> str:
    """An address as IOS prints it (IPv6 in upper case)."""
    return str(address).upper() if address.version == 6 else str(address)


@dataclass
class LogEntry:
    """One question the server received."""
    seq: int
    time: float                 # lab time
    client: str
    name: str
    qtype: str
    result: str
    source: str                 # "records", "cache", "forwarder", ""


@dataclass(frozen=True)
class Forward:
    """Ask *server* for *name*: the rest of the answer is there."""
    server: Address
    name: str
    chain: tuple[DNSRecord, ...] = ()


@dataclass
class Pending:
    """A question handed to another server, waiting for its answer."""
    client: Any                 # how to answer (devices/host.py)
    query: DNSMessage
    forward: Forward
    entry: LogEntry


@dataclass
class _Cached:
    records: tuple[DNSRecord, ...]
    additional: tuple[DNSRecord, ...]
    stored: float
    expires: float


class DNSService:
    """Configuration and state of one DNS server."""

    def __init__(self) -> None:
        self.enabled: bool = False
        self.records: list[DNSRecord] = []
        self.zones: list[str] = []
        self.forwarder: Optional[Address] = None
        #: Zone serial number: goes up with every change of the records.
        self.serial: int = 1
        self.queries: int = 0
        self.log: list[LogEntry] = []
        self.pending: dict[int, Pending] = {}
        self._seq = 0
        self._forwarded = 0
        self._turn: dict[tuple[str, str], int] = {}
        self._cache: dict[tuple[str, str], _Cached] = {}

    # ------------------------------------------------------------------
    # Answering
    # ------------------------------------------------------------------

    def answer(self, query: DNSMessage, own: set, now: float) -> Union[DNSMessage, Forward]:
        """
        The answer to *query*, or the server to ask for it.  *own* are this
        server's addresses: it never hands a question to itself.
        """
        chain: list[DNSRecord] = []
        name, qtype = normalize(query.name), query.qtype
        for _ in range(_MAX_CHAIN):
            here = self._at(name)
            found = [r for r in here if qtype in (r.type, "ANY")]
            if qtype in ("SOA", "ANY") and name in self.zones:
                found.append(self._soa(name))
            if found:
                return self._reply(query, chain + self._in_turn(name, qtype, found))
            alias = next((r for r in here if r.type == "CNAME"), None)
            if alias is not None:
                chain.append(alias)
                name = alias.value
                continue
            if here or name in self.zones or any(r.name.endswith("." + name) for r in self.records):
                return self._reply(query, chain)            # exists, not with this type
            target, authoritative = self._delegated(name, own)
            if target is None and not authoritative:
                kept = self._from_cache(name, qtype, now)
                if kept is not None:
                    return self._reply(query, chain + list(kept.records), kept.additional,
                                       authoritative=False)
                if self.forwarder is not None and self.forwarder not in own:
                    target = self.forwarder
            if target is not None:
                if query.hops >= MAX_HOPS:
                    return self._reply(query, [], rcode="SERVFAIL", authoritative=False)
                return Forward(target, name, tuple(chain))
            # An alias that leads nowhere is still an answer about the alias.
            return self._reply(query, chain, rcode="NXDOMAIN")
        return self._reply(query, [], rcode="SERVFAIL")     # CNAMEs in a circle

    def _at(self, name: str) -> list[DNSRecord]:
        """The records of *name*: its own, else those of the closest ``*.`` above it."""
        found = [r for r in self.records if r.name == name]
        if found or "." not in name:
            return found
        parent = name
        while "." in parent:
            parent = parent.split(".", 1)[1]
            wild = [r for r in self.records if r.name == f"*.{parent}"]
            if wild:
                return [replace(r, name=name) for r in wild]
            if parent in self.zones:
                break
        return []

    def _in_turn(self, name: str, qtype: str, found: list[DNSRecord]) -> list[DNSRecord]:
        """Several addresses of a name start with the next one each time (round robin)."""
        if qtype not in ("A", "AAAA") or len(found) < 2:
            return sorted(found, key=lambda r: r.priority) if qtype in ("MX", "SRV") else found
        turn = self._turn.get((name, qtype), 0) % len(found)
        self._turn[(name, qtype)] = turn + 1
        return found[turn:] + found[:turn]

    def _delegated(self, name: str, own: set) -> tuple[Optional[Address], bool]:
        """
        (the server *name* is delegated to, True when this server is
        authoritative for it): whichever of a zone or an NS record below a
        zone's top is closer to the name decides.
        """
        point = name
        while point:
            if point in self.zones:
                return None, True
            for ns in (r for r in self.records if r.type == "NS" and r.name == point):
                for glue in self.records:
                    if glue.name == ns.value and glue.type in ("A", "AAAA"):
                        address = ip_address(glue.value)
                        if address not in own:
                            return address, False
            point = point.partition(".")[2]
        return None, False

    def _soa(self, zone: str) -> DNSRecord:
        primary = next((r.value for r in self.records if r.type == "NS" and r.name == zone), f"ns.{zone}")
        return DNSRecord(name=zone, type="SOA", ttl=DEFAULT_TTL,
                         value=f"{primary} hostmaster.{zone} {self.serial}")

    def _reply(self, query: DNSMessage, records: list[DNSRecord],
               additional: tuple[DNSRecord, ...] = (), rcode: str = "NOERROR",
               authoritative: bool = True) -> DNSMessage:
        if not additional:
            # The addresses of the servers an MX, NS or SRV answer names.
            names = [r.value for r in records if r.type in ("MX", "NS", "SRV")]
            additional = tuple(a for n in dict.fromkeys(names) for a in self.records
                               if a.name == n and a.type in ("A", "AAAA"))
        return response(query, records, additional, rcode, authoritative)

    # ------------------------------------------------------------------
    # Forwarding and the cache
    # ------------------------------------------------------------------

    def forward(self, client: Any, query: DNSMessage, what: Forward, entry: LogEntry) -> DNSMessage:
        """The query to send to ``what.server``; its answer goes to ``answered``."""
        self._forwarded += 1
        ident = _FORWARD_ID_BASE + self._forwarded % 0x1000
        self.pending[ident] = Pending(client, query, what, entry)
        while len(self.pending) > _MAX_PENDING:
            del self.pending[next(iter(self.pending))]
        entry.source = "forwarder"
        entry.result = f"no answer from {fmt(what.server)}"     # until it comes
        return DNSMessage(ident=ident, name=what.name, qtype=query.qtype, hops=query.hops + 1)

    def answered(self, msg: DNSMessage, source: Address, now: float) -> Optional[tuple[Any, DNSMessage]]:
        """(client, reply) when *msg* is the answer to a forwarded question."""
        waiting = self.pending.get(msg.ident)
        if waiting is None or waiting.forward.server != source:
            return None
        del self.pending[msg.ident]
        records = msg.all_records()
        if msg.rcode == "NOERROR" and records:
            ttl = min(r.ttl for r in records)
            if ttl > 0:
                self._cache[(waiting.forward.name, msg.qtype)] = _Cached(
                    records, msg.additional, now, now + ttl)
                while len(self._cache) > MAX_CACHE:
                    del self._cache[next(iter(self._cache))]
        reply = response(waiting.query, list(waiting.forward.chain) + list(records),
                         msg.additional, msg.rcode, authoritative=False)
        waiting.entry.result = f"{_result(reply)} (from {fmt(source)})"
        return waiting.client, reply

    def _from_cache(self, name: str, qtype: str, now: float) -> Optional[_Cached]:
        kept = self._cache.get((name, qtype))
        if kept is None:
            return None
        if now >= kept.expires:
            del self._cache[(name, qtype)]
            return None
        age = int(now - kept.stored)            # the TTL counts down while it is kept
        return replace(kept, records=tuple(replace(r, ttl=max(0, r.ttl - age)) for r in kept.records))

    def clear_cache(self) -> None:
        self._cache.clear()

    # ------------------------------------------------------------------
    # The query log
    # ------------------------------------------------------------------

    def received(self, query: DNSMessage, client: str, now: float) -> LogEntry:
        self.queries += 1
        self._seq += 1
        entry = LogEntry(seq=self._seq, time=now, client=client, name=normalize(query.name),
                         qtype=query.qtype, result="", source="")
        self.log.append(entry)
        del self.log[:-MAX_LOG]
        return entry

    @staticmethod
    def note(entry: LogEntry, reply: DNSMessage) -> None:
        entry.result = _result(reply)
        entry.source = "" if reply.rcode == "SERVFAIL" else "records" if reply.authoritative else "cache"

    def clear_log(self) -> None:
        self.log.clear()

    # ------------------------------------------------------------------
    # The Services panel's form
    # ------------------------------------------------------------------

    def configure(self, data: dict[str, Any]) -> None:
        """Replace the configuration; ValueError names the bad field, nothing changes then."""
        if not isinstance(data, dict):
            raise ValueError("dns must be an object.")
        zones = _parse_zones(data.get("zones") or [])
        records = _parse_records(data.get("records") or [])
        forwarder = None
        text = str(data.get("forwarder") or "").strip()
        if text:
            forwarder = parse_address(text)
            if forwarder is None or forwarder.is_multicast or forwarder.is_unspecified \
                    or forwarder.is_loopback or forwarder.is_link_local:
                raise ValueError(f"DNS forwarder: {text!r} is not the address of a DNS server.")
        if forwarder != self.forwarder:
            self._cache.clear()
        if (records, zones) != (self.records, self.zones):
            self.serial += 1
            self._turn.clear()
        self.enabled = bool(data.get("enabled"))
        self.records, self.zones, self.forwarder = records, zones, forwarder

    def saved(self) -> dict[str, Any]:
        """What a saved lab keeps."""
        return {
            "enabled": self.enabled,
            "zones": list(self.zones),
            "forwarder": fmt(self.forwarder) if self.forwarder is not None else "",
            "records": [_record_to_dict(r) for r in self.records],
        }

    def to_dict(self, now: float) -> dict[str, Any]:
        """Configuration and state for the panel."""
        return {
            **self.saved(),
            "queries": self.queries,
            "cache": [{"name": name, "type": qtype,
                       "value": ", ".join(r.data for r in kept.records),
                       "expires_in": int(kept.expires - now)}
                      for (name, qtype), kept in self._cache.items() if kept.expires > now],
            "log": [{"seq": e.seq, "time": e.time, "client": e.client, "name": e.name,
                     "type": e.qtype, "result": e.result, "source": e.source} for e in self.log],
        }


def response(query: DNSMessage, records: list[DNSRecord], additional: tuple[DNSRecord, ...] = (),
             rcode: str = "NOERROR", authoritative: bool = True) -> DNSMessage:
    first = next((IPv4Address(r.value) for r in records if r.type == "A"), None)
    return DNSMessage(ident=query.ident, name=query.name, is_response=True, answer=first,
                      rcode=rcode, qtype=query.qtype, records=tuple(records),
                      additional=tuple(additional), authoritative=authoritative)


def _result(reply: DNSMessage) -> str:
    if reply.rcode != "NOERROR":
        return reply.rcode
    return ", ".join(f"{r.type} {r.data}" for r in reply.records) or f"no {reply.qtype} record"


# ---------------------------------------------------------------------------
# Parsing the panel's form
# ---------------------------------------------------------------------------

def _record_to_dict(r: DNSRecord) -> dict[str, Any]:
    d: dict[str, Any] = {"name": r.name, "type": r.type, "value": r.data_value, "ttl": r.ttl}
    if r.type in ("MX", "SRV"):
        d["priority"] = r.priority
    if r.type == "SRV":
        d.update(weight=r.weight, port=r.port)
    return d


def _items(value: Any, what: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{what}: expected a list.")
    return value


def _parse_zones(items: Any) -> list[str]:
    zones: list[str] = []
    for item in _items(items, "DNS zones"):
        zone = normalize(item)
        if not _NAME_RE.match(zone) or zone.startswith("*"):
            raise ValueError(f"DNS zone {zone or '(empty)'!r}: not a valid domain name.")
        if zone in zones:
            raise ValueError(f"DNS zone {zone} is listed twice.")
        zones.append(zone)
    if len(zones) > MAX_ZONES:
        raise ValueError(f"At most {MAX_ZONES} DNS zones.")
    return zones


def _number(value: Any, default: int, low: int, high: int, what: str) -> int:
    if value in (None, ""):
        return default
    try:
        number = int(str(value))
    except ValueError:
        number = low - 1
    if not low <= number <= high:
        raise ValueError(f"{what} must be a number from {low} to {high}.")
    return number


def _parse_record(item: Any) -> DNSRecord:
    if not isinstance(item, dict):
        raise ValueError("DNS records: expected a list of objects.")
    kind = str(item.get("type") or "A").strip().upper()
    if kind not in RECORD_TYPES:
        raise ValueError(f"DNS record type {kind!r}: use {', '.join(RECORD_TYPES)}.")
    name = normalize(item.get("name"))
    if kind == "PTR":
        # A reverse record can be given by its address.
        address = parse_address(name)
        if address is not None:
            name = reverse_name(address)
    label = f"DNS record {name or '(empty)'}"
    if not (_NAME_RE if kind not in ("A", "AAAA", "MX") else _WILD_HOST_RE).match(name):
        raise ValueError(f"DNS record {name or '(empty)'!r}: not a valid host name "
                         "(letters, digits and '-', separated by dots).")
    # (Labs saved before there were record types have "address".)
    raw = item.get("value") if item.get("value") not in (None, "") else item.get("address")
    text = str(raw or "").strip()
    if not text:
        raise ValueError(f"{label} address is required." if kind in ("A", "AAAA")
                         else f"{label}: the {kind} record needs a value.")
    if kind in ("A", "AAAA"):
        address = parse_address(text)
        version = 4 if kind == "A" else 6
        if address is None or address.version != version:
            raise ValueError(f"{label} address: {text!r} is not an IPv{version} address."
                             + (" Use an AAAA record for it." if address is not None and version == 4
                                else " Use an A record for it." if address is not None else ""))
        value = str(address)
    elif kind == "TXT":
        if len(text) > 255 or not text.isprintable():
            raise ValueError(f"{label}: a TXT record holds up to 255 printable characters.")
        value = text
    else:
        value = normalize(text)
        if parse_address(value) is not None:
            raise ValueError(f"{label}: a {kind} record points to a name, not to the address {text}.")
        if not (_NAME_RE if kind in ("CNAME", "PTR") else _HOST_RE).match(value) or value.startswith("*"):
            raise ValueError(f"{label}: {text!r} is not a valid host name.")
        if kind == "CNAME" and value == name:
            raise ValueError(f"{label}: a CNAME can't point to itself.")
    return DNSRecord(
        name=name, type=kind, value=value,
        ttl=_number(item.get("ttl"), DEFAULT_TTL, 0, MAX_TTL, f"{label}: the TTL"),
        priority=_number(item.get("priority"), 10, 0, 65535, f"{label}: the priority")
        if kind in ("MX", "SRV") else 0,
        weight=_number(item.get("weight"), 0, 0, 65535, f"{label}: the weight") if kind == "SRV" else 0,
        port=_number(item.get("port"), 0, 0, 65535, f"{label}: the port") if kind == "SRV" else 0)


_WILD_HOST_RE = re.compile(r"^(\*\.)?" + _HOST_RE.pattern[1:])


def _parse_records(items: Any) -> list[DNSRecord]:
    records: list[DNSRecord] = []
    for item in _items(items, "DNS records"):
        r = _parse_record(item)
        for other in records:
            if other.name != r.name:
                continue
            if (other.type, other.value, other.port) == (r.type, r.value, r.port):
                raise ValueError(f"DNS record {r.name}: {r.type} {r.value} is listed twice.")
            if "CNAME" in (other.type, r.type):
                raise ValueError(f"DNS record {r.name}: a name with a CNAME can't have other records.")
        records.append(r)
    if len(records) > MAX_RECORDS:
        raise ValueError(f"At most {MAX_RECORDS} DNS records.")
    return records


__all__ = ["DEFAULT_TTL", "DNSService", "Forward", "QUERY_TYPES", "RECORD_TYPES", "fmt",
           "normalize", "parse_address", "response", "reverse_name"]

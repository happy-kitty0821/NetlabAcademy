"""
``nslookup`` on a PC or the Server appliance, as Windows prints it.

    nslookup <name>                    IPv4 and IPv6 addresses
    nslookup <address>                 reverse lookup (the PTR record)
    nslookup -type=<type> <name>       A, AAAA, CNAME, MX, NS, PTR, SOA, SRV, TXT, ANY
    nslookup ... <server>              ask this DNS server (an address or a name)

A plain lookup asks for the IPv4 address, and for the IPv6 one too when the
PC uses IPv6 or the name has no IPv4 address.  Only the first DNS server is
asked, as on Windows.  There is no interactive mode.
"""

from __future__ import annotations

from typing import Optional

from simulator_core.frames import DNSMessage
from simulator_core.l3 import ipv6 as V6
from simulator_core.l3.dns_server import QUERY_TYPES, fmt, parse_address, reverse_name

USAGE = "Usage: nslookup [-type=<type>] <host-name | address> [<server>]"

_WHAT = {
    "A": "IPv4 address (A)", "AAAA": "IPv6 address (AAAA)", "CNAME": "canonical name (CNAME)",
    "MX": "mail exchange (MX)", "NS": "name server (NS)", "PTR": "pointer (PTR)",
    "SOA": "start of authority (SOA)", "SRV": "service location (SRV)", "TXT": "text (TXT)",
    "ANY": "",
}


def nslookup(session, tokens: list[str]) -> str:
    qtype, words = None, []
    for token in tokens[1:]:
        if not token.startswith("-"):
            words.append(token)
            continue
        key, _, value = token[1:].partition("=")
        # Windows takes any abbreviation of querytype, and type as a synonym.
        key = key.lower()
        if not value or not (key == "type" or (key and "querytype".startswith(key))):
            return f"*** Invalid option: {token[1:]}\n{USAGE}"
        qtype = value.upper()
        if qtype not in QUERY_TYPES:
            return f"unknown query type: {value}\n{USAGE}"
    if not words:
        return f"% Incomplete command.\n{USAGE}"
    if len(words) > 2:
        return USAGE
    name = words[0].rstrip(".") or words[0]

    host = session.simulation.get_host(session.device_id)
    server = None
    if len(words) == 2:
        server = parse_address(words[1])
        if server is None:
            _lookup, server = session._resolve(words[1], session._address_types())
            if server is None:
                return f"*** Can't find address for server {words[1]}: Non-existent domain"

    def ask(question: str, kind: str):
        lookup = host.dns_lookup(question, kind, server)
        if lookup.state == "pending":
            session.simulation.run()
        return lookup

    address = parse_address(name)
    if address is not None and qtype in (None, "PTR"):
        question, kinds = reverse_name(address), ["PTR"]
    else:
        question, kinds = name, [qtype or "A"]
    lookup = ask(question, kinds[0])
    if lookup.state == "no-server":
        return ("*** Default servers are not available\n"
                "Set a DNS server with \"ipconfig /dns <address>\", or get one by DHCP.")
    shown = fmt(lookup.server)
    head = f"Server:  [{shown}]\nAddress:  {shown}\n"
    if lookup.state != "answered":
        return (f"{head}\nDNS request timed out.\n    timeout was 2 seconds.\n"
                f"*** Request to [{shown}] timed-out")
    replies = [lookup.reply]
    if kinds == ["A"] and qtype is None and lookup.rcode == "NOERROR" and (
            lookup.answer is None or V6.global_addresses(host._primary_interface())):
        more = ask(question, "AAAA")
        if more.state == "answered" and more.rcode == "NOERROR":
            replies.append(more.reply)
    if lookup.rcode != "NOERROR":
        why = "Server failed" if lookup.rcode == "SERVFAIL" else "Non-existent domain"
        return f"{head}\n*** [{shown}] can't find {name}: {why}"

    if address is not None and kinds == ["PTR"] and qtype is None:
        pointer = next((r for r in lookup.reply.all_records() if r.type == "PTR"), None)
        body = f"Name:    {pointer.value}\nAddress:  {fmt(address)}" if pointer else None
    elif qtype in (None, "A", "AAAA"):
        body = _addresses(name, replies)
    else:
        body = _records(lookup.reply)
    if body is None:
        what = f"{_WHAT[qtype or kinds[0]]} " if qtype != "ANY" else ""
        if qtype is None and address is None:
            what = "IPv4 or IPv6 address (A+AAAA) "
        return f"{head}\n*** No {what}records available for {name}"
    if not lookup.reply.authoritative:
        head += "\nNon-authoritative answer:"
        return f"{head}\n{body}"
    return f"{head}\n{body}"


def _addresses(name: str, replies: list[DNSMessage]) -> Optional[str]:
    records = [r for reply in replies for r in reply.all_records()]
    # IPv6 addresses first, as Windows lists them.
    found = ([r.data_value for r in records if r.type == "AAAA"]
             + [r.data_value for r in records if r.type == "A"])
    aliases = list(dict.fromkeys(r.name for r in records if r.type == "CNAME"))
    if not found:
        return None
    last = next(r.name for r in records if r.type in ("A", "AAAA"))
    lines = [f"Name:    {last if aliases else name}",
             f"{'Addresses' if len(found) > 1 else 'Address'}:  {found[0]}"]
    lines += [f"          {a}" for a in found[1:]]
    if aliases:
        lines.append(f"Aliases:  {aliases[0]}")
        lines += [f"          {a}" for a in aliases[1:]]
    return "\n".join(lines)


def _records(reply: DNSMessage) -> Optional[str]:
    if not reply.all_records():
        return None
    return "\n".join([_line(r) for r in reply.all_records()]
                     + ([""] if reply.additional else [])
                     + [_line(r) for r in reply.additional])


def _line(r) -> str:
    if r.type == "A":
        return f"{r.name}\tinternet address = {r.value}"
    if r.type == "AAAA":
        return f"{r.name}\tAAAA IPv6 address = {r.data_value}"
    if r.type == "CNAME":
        return f"{r.name}\tcanonical name = {r.value}"
    if r.type == "MX":
        return f"{r.name}\tMX preference = {r.priority}, mail exchanger = {r.value}"
    if r.type == "NS":
        return f"{r.name}\tnameserver = {r.value}"
    if r.type == "PTR":
        return f"{r.name}\tname = {r.value}"
    if r.type == "TXT":
        return f"{r.name}\ttext =\n\n\t\"{r.value}\""
    if r.type == "SRV":
        return (f"{r.name}\tSRV service location:\n"
                f"\t  priority       = {r.priority}\n\t  weight         = {r.weight}\n"
                f"\t  port           = {r.port}\n\t  svr hostname   = {r.value}")
    primary, mail, serial = r.value.split(" ")      # SOA
    return (f"{r.name}\n\tprimary name server = {primary}\n\tresponsible mail addr = {mail}\n"
            f"\tserial  = {serial}\n\tdefault TTL = {r.ttl}")


__all__ = ["nslookup"]

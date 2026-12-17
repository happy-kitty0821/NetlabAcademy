"""
apps.exams.kinds
~~~~~~~~~~~~~~~~
The question types that aren't plain options to tick.

    match    drag items to targets: pairs, or several items to a group.
             An item without a target is there to mislead.
    order    put the items in the right order
    blank    type the answer into one or more fields: text, a number or an
             IP address
    subnet   an IPv4 subnetting problem with other numbers for every attempt
    ai_answer  judge each part of an AI assistant's answer: correct, risky or
             wrong.  The text is the author's; no model is asked anything.

What a version stores, next to its ``options`` ([{id, text}]: the items, or
the fields) and ``answer``:

    match    config {"targets": [{id, text}], "many"}     answer ["item>target"]
    order    options in the right order                   answer ["item>1", ...]
    blank    config {"fields": {id: {"type", "unit"}}}    answer [{id, accept, tolerance}]
    subnet   config {"ask", "min", "max"}                 answer []: worked out from
             the attempt's own numbers (``AttemptItem.params``)
    ai_answer  the parts in order; config {"request", "notes": {id: why}}
             answer ["part>verdict"]

A student's answer is a list of strings for every kind: option ids for the
plain ones, "item>target" or "field>what they typed" here.
"""

from __future__ import annotations

import ipaddress
import random
import re
import secrets
from collections import Counter
from decimal import Decimal, InvalidOperation

from rest_framework import serializers

from .models import QuestionKind

PAIR_KINDS = {QuestionKind.MATCH, QuestionKind.ORDER, QuestionKind.BLANK, QuestionKind.SUBNET,
              QuestionKind.AI_ANSWER}
TYPED_KINDS = {QuestionKind.BLANK, QuestionKind.SUBNET}

MIN_ITEMS, MAX_ITEMS = 2, 10
MIN_TARGETS, MAX_TARGETS = 2, 8
MAX_FIELDS, MAX_ACCEPT, MAX_TYPED = 6, 20, 200
FIELD_TYPES = ("text", "number", "ip")

VERDICTS = [{"id": "correct", "text": "Correct"}, {"id": "risky", "text": "Risky"},
            {"id": "wrong", "text": "Wrong"}]

SUBNET_ASK = {
    "network": "Network address",
    "broadcast": "Broadcast address",
    "first": "First usable host address",
    "last": "Last usable host address",
    "hosts": "Number of usable host addresses",
    "mask": "Subnet mask",
    "wildcard": "Wildcard mask",
}
SUBNET_MIN, SUBNET_MAX = 8, 30
_PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]


def new_id(taken: set[str]) -> str:
    while True:
        new = secrets.token_hex(4)
        if new not in taken:
            return new


def _bad(field: str, message: str):
    raise serializers.ValidationError({field: [message]})


def pair(left: str, right) -> str:
    return f"{left}>{right}"


# ── Reading what was typed ────────────────────────────────────────────────────

def _text(value: str) -> str:
    return " ".join(value.split()).casefold()


def _number(value: str, unit: str = "") -> Decimal | None:
    value = value.strip()
    if unit and value.casefold().endswith(unit.casefold()):
        value = value[:-len(unit)]
    value = value.replace(" ", "")
    if re.fullmatch(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?", value):
        value = value.replace(",", "")
    if not re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)", value):
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _ip(value: str):
    """
    An address or mask, a network, or a prefix length; None if it isn't one.
    "/24" isn't taken for 255.255.255.0: the question may have given it.
    """
    value = value.strip().replace(" ", "")
    try:
        if value.startswith("/"):
            length = int(value[1:])
            return ("length", length) if 0 <= length <= 128 else None
        if "/" in value:
            address, _, length = value.partition("/")
            return ("prefix", ipaddress.ip_address(address), ipaddress.ip_network(f"{address}/{length}", strict=False).prefixlen)
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    return ("address", address)


def _same(kind: str, typed: str, accepted: str, tolerance=0, unit: str = "") -> bool:
    if kind == "number":
        a, b = _number(typed, unit), _number(accepted, unit)
        return a is not None and b is not None and abs(a - b) <= Decimal(str(tolerance or 0))
    if kind == "ip":
        a = _ip(typed)
        return a is not None and a == _ip(accepted)
    return _text(typed) == _text(accepted)


def guess_type(accept: list[str]) -> str:
    """The type of field that fits these answers (for imported questions)."""
    if accept and all(_number(a) is not None for a in accept):
        return "number"
    return "ip" if accept and all(_ip(a) is not None for a in accept) else "text"


# ── Writing a question ────────────────────────────────────────────────────────

def _entries(rows: list[dict], known: set[str], field: str, what: str) -> list[dict]:
    """[{id, text}] with ids kept from the version before, and no two the same."""
    stored, used = [], set()
    for row in rows:
        rid = row.get("id")
        if not rid or rid not in known or rid in used:
            rid = new_id(known | used)
        used.add(rid)
        stored.append({"id": rid, "text": row["text"].strip()})
    texts = [" ".join(s["text"].split()) for s in stored]
    if not all(texts):
        _bad(field, f"Every {what} needs text.")
    if len(set(texts)) != len(texts):
        _bad(field, f"Two {what}s are the same.")
    return stored


def content(kind: str, prompt: str, options: list[dict], targets: list[dict], subnet: dict,
            known: set[str], known_targets: set[str], ai_request: str = "") -> dict:
    """Check a question of one of these kinds; returns its options, answer and config."""
    if kind == QuestionKind.MATCH:
        return _match(options, targets, known, known_targets)
    if kind == QuestionKind.ORDER:
        _count(options)
        stored = _entries(options, known, "options", "item")
        return {"options": stored, "config": {},
                "answer": [pair(o["id"], n) for n, o in enumerate(stored, start=1)]}
    if kind == QuestionKind.BLANK:
        return _blank(options, known)
    if kind == QuestionKind.AI_ANSWER:
        return _ai_answer(options, known, ai_request)
    return _subnet(prompt, subnet)


def _count(options: list[dict]) -> None:
    if not MIN_ITEMS <= len(options) <= MAX_ITEMS:
        _bad("options", f"Give between {MIN_ITEMS} and {MAX_ITEMS} items.")


def _match(options, targets, known, known_targets) -> dict:
    if not MIN_TARGETS <= len(targets) <= MAX_TARGETS:
        _bad("targets", f"Give between {MIN_TARGETS} and {MAX_TARGETS} targets.")
    _count(options)
    items = _entries(options, known, "options", "item")
    places = _entries(targets, known_targets, "targets", "target")
    answer, used = [], Counter()
    for item, row in zip(items, options):
        index = row.get("target")
        if index is None:
            continue
        if not 0 <= index < len(places):
            _bad("options", f"“{item['text'][:40]}” goes to a target that doesn't exist.")
        used[index] += 1
        answer.append(pair(item["id"], places[index]["id"]))
    empty = [p["text"] for n, p in enumerate(places) if not used[n]]
    if empty:
        _bad("targets", f"No item goes to “{empty[0][:60]}”.")
    return {"options": items, "answer": answer,
            "config": {"targets": places, "many": max(used.values()) > 1}}


def _ai_answer(options, known, request: str) -> dict:
    if not MIN_ITEMS <= len(options) <= MAX_ITEMS:
        _bad("options", f"Give the answer in {MIN_ITEMS} to {MAX_ITEMS} parts.")
    stored = _entries(options, known, "options", "part")
    if any(not row.get("verdict") for row in options):
        _bad("options", "Say for every part whether it is correct, risky or wrong.")
    notes = {o["id"]: row["note"].strip() for o, row in zip(stored, options) if (row.get("note") or "").strip()}
    return {"options": stored, "answer": [pair(o["id"], row["verdict"]) for o, row in zip(stored, options)],
            "config": {"request": request.strip(), "notes": notes}}


def _blank(options, known) -> dict:
    if not 1 <= len(options) <= MAX_FIELDS:
        _bad("options", f"Give between 1 and {MAX_FIELDS} answer fields.")
    if len(options) == 1:
        # One field needs no label; _entries wants a text to compare.
        stored = _entries([{**options[0], "text": options[0]["text"].strip() or "Answer"}], known, "options", "field")
        stored[0]["text"] = options[0]["text"].strip()
    else:
        stored = _entries(options, known, "options", "field")
    fields, answer = {}, []
    for field, row in zip(stored, options):
        name = f"“{field['text'][:40]}”" if field["text"] else "The answer"
        kind, unit = row.get("type") or "text", (row.get("unit") or "").strip()
        accept = list(dict.fromkeys(a.strip() for a in row.get("accept") or [] if a.strip()))
        if not accept:
            _bad("options", f"{name}: give at least one accepted answer.")
        if len(accept) > MAX_ACCEPT:
            _bad("options", f"{name}: give {MAX_ACCEPT} accepted answers at most.")
        read = {"number": lambda a: _number(a, unit), "ip": _ip, "text": _text}[kind]
        wrong = next((a for a in accept if read(a) is None), None)
        if wrong is not None:
            _bad("options", f"{name}: “{wrong[:40]}” isn't {'a number' if kind == 'number' else 'an IP address, network or mask'}.")
        tolerance = float(row.get("tolerance") or 0) if kind == "number" else 0
        if tolerance != tolerance:      # "nan" passes the limits of a FloatField
            _bad("options", f"{name}: the tolerance isn't a number.")
        fields[field["id"]] = {"type": kind, "unit": unit if kind == "number" else ""}
        answer.append({"id": field["id"], "accept": accept,
                       "tolerance": tolerance})
    return {"options": stored, "answer": answer, "config": {"fields": fields}}


def _subnet(prompt: str, subnet: dict) -> dict:
    ask = [a for a in SUBNET_ASK if a in (subnet.get("ask") or [])]
    low, high = subnet.get("min", 24), subnet.get("max", 30)
    if not ask:
        _bad("subnet", "Choose at least one thing to work out.")
    if low > high:
        _bad("subnet", "The shortest prefix must not be longer than the longest.")
    if "{address}" not in prompt or not ("{prefix}" in prompt or "{mask}" in prompt):
        _bad("prompt", "Use {address} and {prefix} (or {mask}) where the numbers belong.")
    if "mask" in ask and "{mask}" in prompt:
        _bad("prompt", "The question gives away the mask it asks for.")
    return {"options": [{"id": a, "text": SUBNET_ASK[a]} for a in ask], "answer": [],
            "config": {"ask": ask, "min": low, "max": high}}


# ── One student's question ────────────────────────────────────────────────────

def make_params(version, rng: random.Random) -> dict:
    """The numbers of one attempt's subnetting problem; {} for other kinds."""
    if version.kind != QuestionKind.SUBNET:
        return {}
    prefix = rng.randint(version.config["min"], version.config["max"])
    pool = rng.choice([n for n in _PRIVATE if n.prefixlen <= prefix])
    network = ipaddress.ip_network(
        (int(pool.network_address) + (rng.getrandbits(32) & int(pool.hostmask)), prefix), strict=False)
    first, last = int(network.network_address) + 1, int(network.broadcast_address) - 1
    # A host that isn't one of the answers, where the subnet has room for one.
    host = rng.randint(first + 1, last - 1) if last - first >= 2 else first
    return {"address": str(ipaddress.ip_address(host)), "prefix": prefix}


def _subnet_answers(params: dict) -> dict[str, str]:
    net = ipaddress.ip_network(f"{params['address']}/{params['prefix']}", strict=False)
    return {
        "network": str(net.network_address), "broadcast": str(net.broadcast_address),
        "first": str(net.network_address + 1), "last": str(net.broadcast_address - 1),
        "hosts": str(net.num_addresses - 2), "mask": str(net.netmask), "wildcard": str(net.hostmask),
    }


def fill_in(text: str, params: dict) -> str:
    """The question with this attempt's numbers in it."""
    if not params:
        return text
    mask = str(ipaddress.ip_network(f"0.0.0.0/{params['prefix']}").netmask)
    for name, value in (("address", params["address"]), ("prefix", params["prefix"]), ("mask", mask)):
        text = text.replace("{%s}" % name, str(value))
    return text


def shape(version) -> dict:
    """What the page needs to draw the question, besides its options.  Nothing here gives the answer."""
    if version.kind == QuestionKind.MATCH:
        return {"targets": version.config["targets"], "many": version.config["many"]}
    if version.kind == QuestionKind.ORDER:
        return {"targets": [{"id": str(n), "text": str(n)} for n in range(1, len(version.options) + 1)],
                "many": False}
    if version.kind == QuestionKind.BLANK:
        return {"fields": version.config["fields"]}
    if version.kind == QuestionKind.SUBNET:
        return {"fields": {a: {"type": "number" if a == "hosts" else "ip", "unit": ""}
                           for a in version.config["ask"]}}
    if version.kind == QuestionKind.AI_ANSWER:
        return {"targets": VERDICTS, "many": True, "ai_request": version.config["request"]}
    return {}


def parts(version) -> int:
    """How many answers a complete answer has."""
    return len(version.options) if version.kind == QuestionKind.SUBNET else len(version.answer)


def right_answer(version, params: dict) -> list[str]:
    """The right answer, in the form a student's is stored in."""
    if version.kind == QuestionKind.BLANK:
        return [pair(a["id"], a["accept"][0]) for a in version.answer]
    if version.kind == QuestionKind.SUBNET:
        right = _subnet_answers(params)
        return [pair(a, right[a]) for a in version.config["ask"]]
    return version.answer


def clean_answer(version, answer) -> list[str]:
    """A student's answer, checked, in the order of the options."""
    ids = [o["id"] for o in version.options]
    if not isinstance(answer, list) or any(not isinstance(a, str) for a in answer):
        _bad("answer", "That isn't an answer to this question.")
    given = {}
    for entry in answer:
        left, sep, right = entry.partition(">")
        if not sep or left not in ids or left in given:
            _bad("answer", "That isn't an answer to this question.")
        given[left] = right.strip()
    if version.kind in TYPED_KINDS:
        if any(len(v) > MAX_TYPED for v in given.values()):
            _bad("answer", f"Type {MAX_TYPED} characters at most.")
        return [pair(i, given[i]) for i in ids if given.get(i)]
    info = shape(version)
    places = {t["id"] for t in info["targets"]}
    if any(v not in places for v in given.values()):
        _bad("answer", "That isn't an answer to this question.")
    if not info["many"] and len(set(given.values())) != len(given):
        _bad("answer", "Only one item goes in each place.")
    return [pair(i, given[i]) for i in ids if i in given]


def right_parts(version, answer: list[str], params: dict) -> set[str]:
    """The ids of the items or fields answered correctly."""
    if version.kind not in TYPED_KINDS:
        return {a.partition(">")[0] for a in set(answer) & set(version.answer)}
    given = dict(a.split(">", 1) for a in answer)
    if version.kind == QuestionKind.SUBNET:
        wanted = _subnet_answers(params)
        return {a for a in version.config["ask"]
                if a in given and _same("number" if a == "hosts" else "ip", given[a], wanted[a])}
    out = set()
    for a in version.answer:
        field = version.config["fields"][a["id"]]
        if a["id"] in given and any(
                _same(field["type"], given[a["id"]], ok, a["tolerance"], field["unit"]) for ok in a["accept"]):
            out.add(a["id"])
    return out


def credit(version, answer: list[str], partial: bool, params: dict) -> float:
    """
    0 to 1.  With ``partial`` every item or field counts for its share; an
    item that belongs nowhere takes one away when it is placed.
    """
    total = parts(version)
    right = len(right_parts(version, answer, params))
    stray = 0
    if version.kind == QuestionKind.MATCH:
        belongs = {a.partition(">")[0] for a in version.answer}
        stray = sum(a.partition(">")[0] not in belongs for a in answer)
    if right == total and not stray:
        return 1.0
    return max(0.0, (right - stray) / total) if partial else 0.0


# ── For instructors ───────────────────────────────────────────────────────────

def author_data(version) -> dict:
    """The question in the form it is written in, plus an example of a subnetting problem."""
    kind, config = version.kind, version.config
    if kind == QuestionKind.MATCH:
        index = {t["id"]: n for n, t in enumerate(config["targets"])}
        goes = dict(a.split(">", 1) for a in version.answer)
        return {"targets": config["targets"],
                "options": [{**o, "target": index.get(goes.get(o["id"]))} for o in version.options]}
    if kind == QuestionKind.ORDER:
        return {"options": version.options}
    if kind == QuestionKind.AI_ANSWER:
        verdicts = dict(a.split(">", 1) for a in version.answer)
        return {"ai_request": config["request"],
                "options": [{**o, "verdict": verdicts[o["id"]], "note": config["notes"].get(o["id"], "")}
                            for o in version.options]}
    if kind == QuestionKind.BLANK:
        answers = {a["id"]: a for a in version.answer}
        return {"options": [{**o, **config["fields"][o["id"]], "accept": answers[o["id"]]["accept"],
                             "tolerance": answers[o["id"]]["tolerance"]} for o in version.options]}
    params = make_params(version, random.Random(version.pk))
    return {"options": version.options, "subnet": config,
            "sample": {"prompt": fill_in(version.prompt, params), "correct": right_answer(version, params)}}


def stats(version, items: list) -> list[dict]:
    """Each item or field of the question: how many had it right, and the usual mistakes."""
    texts = {o["id"]: o["text"] for o in version.options}
    places = {t["id"]: t["text"] for t in shape(version).get("targets", [])}
    subnet = version.kind == QuestionKind.SUBNET
    right = {} if subnet else dict(a.split(">", 1) for a in right_answer(version, {}))
    counts, mistakes = Counter(), {i: Counter() for i in texts}
    for item in items:
        good = right_parts(version, item.answer, item.params)
        counts.update(good)
        for entry in item.answer:
            part, _, value = entry.partition(">")
            if part not in good:
                mistakes[part][places.get(value, value)] += 1
    rows = []
    for part, text in texts.items():
        if part in right or subnet:
            correct = places.get(right.get(part, ""), right.get(part, ""))
        else:
            correct = None       # belongs nowhere
            counts[part] = len(items) - sum(mistakes[part].values())
        rows.append({
            "text": text, "correct": correct, "right": counts[part],
            # Everyone has other numbers in a subnetting problem, so mistakes don't add up.
            "mistakes": [] if subnet else [
                {"text": t, "count": n} for t, n in mistakes[part].most_common(3)],
        })
    return rows

"""
apps.exams.importer
~~~~~~~~~~~~~~~~~~~
Add many questions to the bank from a CSV file.

    question      the question (Markdown)                              required
    type          single, multiple, true_false, match, order or fill; when
                  empty, one of the first three, worked out from the options
                  and the number of correct letters
    option_a …    the options, option_a to option_j                    required*
    correct       the letters of the correct options: "B" or "A C"     required*
    explanation, exhibit, topic, difficulty, track, domain             optional

    * A true/false question needs no options, and "true" or "false" in
      ``correct``.
    * match: each option is "item => target"; an item alone belongs nowhere.
    * order: the options are the items, in the right order.
    * fill: ``correct`` has the accepted answers, with || between them.

Subnetting problems, labs and AI answers to judge don't fit in a row: they
are written in the question form.

``run()`` checks every row with the rules the question form uses and says
what would happen; with ``commit=True`` it then adds the good rows.  Rows
whose question is already in the author's bank, or twice in the file, are
left out, so importing a file again only adds what is new.
"""

from __future__ import annotations

import csv
import io
import re

from django.db import transaction

from apps.accounts.importer import CSVImportError

from . import kinds
from .blueprints import BLUEPRINTS
from .models import Difficulty, Question, QuestionKind
from .question_serializers import QuestionSerializer

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 500
LETTERS = "abcdefghij"

_HEADERS = {
    "question": "prompt", "prompt": "prompt", "questiontext": "prompt",
    "type": "kind", "kind": "kind", "questiontype": "kind",
    "correct": "correct", "answer": "correct", "answers": "correct", "correctanswer": "correct",
    "correctanswers": "correct",
    "explanation": "explanation", "exhibit": "exhibit", "topic": "topic",
    "difficulty": "difficulty", "track": "track", "certification": "track", "domain": "domain",
    **{f"option{x}": f"option_{x}" for x in LETTERS},
    **{x: f"option_{x}" for x in LETTERS},
}

_KINDS = {
    "single": QuestionKind.SINGLE, "singleanswer": QuestionKind.SINGLE, "mcq": QuestionKind.SINGLE,
    "multiple": QuestionKind.MULTIPLE, "multipleselect": QuestionKind.MULTIPLE,
    "multi": QuestionKind.MULTIPLE,
    "truefalse": QuestionKind.TRUE_FALSE, "trueorfalse": QuestionKind.TRUE_FALSE,
    "tf": QuestionKind.TRUE_FALSE,
    "match": QuestionKind.MATCH, "matching": QuestionKind.MATCH, "draganddrop": QuestionKind.MATCH,
    "order": QuestionKind.ORDER, "ordering": QuestionKind.ORDER, "putinorder": QuestionKind.ORDER,
    "fill": QuestionKind.BLANK, "blank": QuestionKind.BLANK, "fillintheblank": QuestionKind.BLANK,
}

#: Types the bank has, but a CSV row can't hold.
_FORM_ONLY = {"subnet", "subnetting", "subnettingproblem", "lab", "aianswer", "judgeanaianswer"}


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _read(raw: bytes) -> list[tuple[int, dict]]:
    if len(raw) > MAX_BYTES:
        raise CSVImportError("The file is too big (2 MB at most).")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    # The header names the separator: questions themselves are full of commas.
    first = text.lstrip().split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    except csv.Error as err:
        raise CSVImportError(f"The file isn't valid CSV: {err}.") from err
    rows = [(n, r) for n, r in enumerate(rows, start=1) if any(c.strip() for c in r)]
    if not rows:
        raise CSVImportError("The file is empty.")
    header = [_HEADERS.get(_key(c), "") for c in rows[0][1]]
    for needed, label in (("prompt", "question"), ("correct", "correct")):
        if needed not in header:
            raise CSVImportError(f"The file needs a “{label}” column in its first row.")
    body = rows[1:]
    if not body:
        raise CSVImportError("The file has no questions, only a header row.")
    if len(body) > MAX_ROWS:
        raise CSVImportError(f"The file has {len(body)} questions; import {MAX_ROWS} at most at a time.")
    return [(n, {h: c for h, c in zip(header, r) if h}) for n, r in body]


def _blueprint(track: str, domain: str) -> tuple[str, str]:
    """Accept ids or names for the certification and its domain."""
    for b in BLUEPRINTS:
        if _key(track) in (_key(b["id"]), _key(b["name"])):
            track = b["id"]
            for d in b["domains"]:
                if _key(domain) == _key(d["name"]):
                    domain = d["id"]
            # A spreadsheet may turn 3 into 3.0.
            return track, re.sub(r"\.0$", "", domain)
    return track, domain


def _placed(kind: str, texts: list[str], correct: str) -> dict:
    """The options and targets of a drag and drop, ordering or fill-in row."""
    if kind == QuestionKind.ORDER:
        return {"options": [{"text": t} for t in texts]}
    if kind == QuestionKind.BLANK:
        accept = [a.strip() for a in correct.split("||") if a.strip()]
        return {"options": [{"text": "", "accept": accept, "type": kinds.guess_type(accept)}]}
    pairs = [[part.strip() for part in re.split(r"=>|→", t, maxsplit=1)] for t in texts]
    targets = list(dict.fromkeys(p[1] for p in pairs if len(p) == 2))
    return {"targets": [{"text": t} for t in targets],
            "options": [{"text": p[0], "target": targets.index(p[1]) if len(p) == 2 else None} for p in pairs]}


def _payload(row: dict) -> tuple[dict | None, str]:
    """The row as the question form would send it, or what is wrong with it."""
    get = lambda name: row.get(name, "").strip()  # noqa: E731
    correct = get("correct")
    options = {x: get(f"option_{x}") for x in LETTERS if get(f"option_{x}")}
    kind = _KINDS.get(_key(get("kind")))
    if _key(get("kind")) in _FORM_ONLY:
        return None, "Subnetting problems, labs and AI answers can't be imported: write them with “New question”."
    if get("kind") and kind is None:
        return None, f"Unknown type “{get('kind')}”: use single, multiple, true_false, match, order or fill."

    placed = {}
    truth = {"true": "true", "t": "true", "false": "false", "f": "false"}.get(correct.lower())
    if kind is None and not options and truth:
        kind = QuestionKind.TRUE_FALSE
    if kind == QuestionKind.TRUE_FALSE:
        if options and truth is None:     # option_a True, option_b False, correct A
            truth = options.get(correct.lower(), "").lower()
        listed = [{"text": t, "correct": t.lower() == truth} for t in ("True", "False")]
    elif kind in kinds.PAIR_KINDS:
        placed = _placed(kind, list(options.values()), correct)
        listed = []
    else:
        letters = [x for x in re.split(r"[^a-z]+", correct.lower()) if x]
        if len(letters) == 1:             # "AC" is A and C
            letters = list(letters[0])
        missing = [x.upper() for x in letters if x not in options]
        if not letters:
            return None, "Give the letters of the correct options."
        if missing:
            return None, f"“Correct” names option {', '.join(missing)}, which the row doesn't have."
        kind = kind or (QuestionKind.MULTIPLE if len(set(letters)) > 1 else QuestionKind.SINGLE)
        listed = [{"text": t, "correct": x in letters} for x, t in options.items()]

    track, domain = _blueprint(get("track"), get("domain"))
    return {
        "kind": kind, "prompt": get("prompt"), "options": listed,
        "exhibit": row.get("exhibit", ""), "explanation": get("explanation"),
        "topic": get("topic"), "difficulty": get("difficulty").lower() or Difficulty.MEDIUM,
        "track": track, "domain": domain, **placed,
    }, ""


def _same(prompt: str, exhibit: str) -> tuple[str, str]:
    """Questions that differ only in spacing or capitals are the same one."""
    return " ".join(prompt.split()).casefold(), " ".join(exhibit.split()).casefold()


def _messages(errors) -> list[str]:
    if isinstance(errors, dict):
        out = []
        for name, value in errors.items():
            for m in _messages(value):
                out.append(m if name in ("options", "targets", "non_field_errors", "text") else f"{name}: {m}")
        return out
    if isinstance(errors, (list, tuple)):
        return [m for e in errors for m in _messages(e)]
    return [str(errors)]


def run(raw: bytes, request, *, status: str, shared: bool, commit: bool) -> dict:
    seen = {
        _same(prompt, exhibit) for prompt, exhibit in Question.objects.filter(
            author=request.user, current__isnull=False)
        .values_list("current__prompt", "current__exhibit")}
    rows, ready = [], []
    for number, row in _read(raw):
        out = {"row": number, "prompt": row.get("prompt", "").strip()[:200], "kind": None,
               "action": "error", "error": ""}
        rows.append(out)
        payload, problem = _payload(row)
        if problem:
            out["error"] = problem
            continue
        out["kind"] = payload["kind"]
        serializer = QuestionSerializer(data=payload, context={"request": request})
        if not serializer.is_valid():
            out["error"] = " ".join(_messages(serializer.errors))
            continue
        key = _same(payload["prompt"], payload["exhibit"])
        if key in seen:
            out["action"] = "skip"
            continue
        seen.add(key)
        out["action"] = "add"
        ready.append(serializer)
    if commit:
        with transaction.atomic():
            for serializer in ready:
                serializer.save(author=request.user, status=status, shared=shared)
    counts = {a: sum(r["action"] == a for r in rows) for a in ("add", "skip", "error")}
    return {"committed": commit, "counts": counts, "rows": rows}

"""
apps.exams.labs
~~~~~~~~~~~~~~~
Lab questions: the student configures or repairs a lab, and the same automatic
checks assignments use (``apps.courses.checks``) grade it.

The author picks a starting lab, of which the question keeps its own copy, and
the checks.  Each student gets a copy of that (``AttemptLab``) when they open
the question.  The workspace saves their work as they go, running
configurations included, so nothing depends on ``write memory``.

A lab question always gives credit for the share of its points the checks
passed; an all-or-nothing group of checks makes it stricter.

Running the checks starts the lab, which takes a second or more, so it never
happens inside a database transaction: submitting an attempt leaves its labs
ungraded (``credit`` empty) and ``grade_pending`` grades them right after.  If
that is cut short, or the server closed the attempt at its deadline, the next
read of the attempt does it.  Until then the attempt has no score.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import timedelta

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.courses import check_suggest
from apps.courses import checks as lab_checks
from apps.labs.models import Lab
from apps.labs.services import saved_keys
from apps.labs.services import simulation_adapter as adapter

from .models import AttemptItem, AttemptLab, AttemptStatus, QuestionKind, QuestionLab

# What a lab question's answer says once the student has opened the lab.
OPENED = ["opened"]
# Checks that haven't finished in this time were cut short: run them again.
GRADING_LIMIT = timedelta(minutes=3)


# ── Writing a lab question ────────────────────────────────────────────────────

def own_or_shared_lab(user, lab_id) -> Lab:
    """A lab ``user`` may make a question from: their own, or a shared one."""
    try:
        lab = Lab.objects.visible_to(user).filter(pk=lab_id).first() if lab_id else None
    except (ValueError, TypeError, DjangoValidationError):
        lab = None
    if lab is None or (lab.owner_id != user.pk and not lab.is_shared):
        raise ValidationError({"lab_id": ["Choose one of your labs or a shared lab."]})
    return lab


def _digest(topology) -> str:
    return hashlib.sha256(json.dumps(topology, sort_keys=True).encode()).hexdigest()


def starting_lab(lab: Lab, current) -> QuestionLab:
    """The question's copy of ``lab``; the one it has (``current``) if that's the same."""
    topology = saved_keys.seal_canvas(lab.topology)
    try:
        lab_checks.lab_document(topology)
    except lab_checks.LabError as exc:
        raise ValidationError({"lab_id": [str(exc)]}) from None
    if current is not None and _digest(current.topology) == _digest(topology):
        return current
    return QuestionLab(topology=topology)


def clean_checks(checks, topology: dict) -> list[dict]:
    """The checks as a question stores them, or what is wrong with them."""
    if isinstance(checks, list) and len(checks) > lab_checks.MAX_CHECKS:
        raise ValidationError({"checks": [f"A question can have at most {lab_checks.MAX_CHECKS} checks."]})
    try:
        return lab_checks.clean_checks(checks, topology)
    except ValidationError as exc:
        raise ValidationError({"checks": exc.detail}) from None


def content(user, current, lab_id, checks) -> dict:
    """
    What a lab version stores: ``config`` and ``starting_lab`` (maybe not saved
    yet).  ``current`` is the version before, if it was a lab question too.
    """
    if lab_id is not None:
        lab = own_or_shared_lab(user, lab_id)
        start = starting_lab(lab, current.starting_lab if current else None)
        source = {"lab_id": str(lab.pk), "lab_name": lab.name,
                  "devices": lab_checks.canvas_devices(start.topology)}
    elif current is not None:
        start = current.starting_lab
        source = {k: current.config[k] for k in ("lab_id", "lab_name", "devices")}
    else:
        raise ValidationError({"lab_id": ["Choose the lab the question starts from."]})
    if checks is None:
        checks = current.config["checks"] if current else []
    if not checks:
        raise ValidationError({"checks": ["Add at least one check: they grade the question."]})
    return {"config": {**source, "checks": clean_checks(checks, start.topology)}, "starting_lab": start}


def author_data(version) -> dict:
    """The starting lab and the checks, for instructors."""
    return {
        "lab": {
            "id": version.config["lab_id"],
            "name": version.config["lab_name"],
            "devices": version.config["devices"],
        },
        "checks": version.config["checks"],
    }


def suggest(start: dict, solution: Lab, existing: list) -> dict:
    """Checks the finished lab passes and the starting lab doesn't."""
    try:
        return check_suggest.suggest(start, solution.topology, existing)
    except lab_checks.LabError as exc:
        raise ValidationError({"solution_id": [str(exc)]}) from None


def drop_unused() -> None:
    """Delete starting labs no question has any more."""
    QuestionLab.objects.filter(versions__isnull=True).delete()


# ── Working on one ────────────────────────────────────────────────────────────

def open_lab(item: AttemptItem, start_over: bool = False) -> AttemptLab:
    """The student's lab, made from the starting lab the first time (or again)."""
    start = item.exam_question.version.starting_lab.topology
    lab, created = AttemptLab.objects.get_or_create(item=item, defaults={"topology": start})
    if start_over and not created:
        lab.topology, lab.saved_at = start, None
        lab.save(update_fields=["topology", "saved_at"])
    if item.answer != OPENED:
        item.answer, item.answered_at = OPENED, timezone.now()
        item.save(update_fields=["answer", "answered_at"])
    return lab


def clean_canvas(canvas) -> dict:
    """A workspace canvas as saved: its nodes and edges, keys encrypted."""
    if not isinstance(canvas, dict) or not all(
            isinstance(canvas.get(k), list) and all(isinstance(x, dict) for x in canvas[k])
            for k in ("nodes", "edges")):
        raise ValidationError({"topology": ["Expected the lab's devices and cables."]})
    return saved_keys.seal_canvas({"nodes": canvas["nodes"], "edges": canvas["edges"]})


def running_configs(session) -> dict:
    """
    What each device would keep if every router and switch had just been told
    ``write memory``.  Worked out on a private copy: in the student's own lab
    nothing is saved until they save it.
    """
    copy = lab_checks.copy_session(session)
    for device in lab_checks.unsaved_devices(copy):
        adapter.run_device_command(copy, device["id"], "write memory")
    return adapter.get_lab_configs(copy)


# ── Grading ───────────────────────────────────────────────────────────────────

def credit(results: list[dict], checks: list[dict]) -> float:
    total = sum(c["points"] for c in checks)
    return sum(r["earned"] for r in results) / total if total else 0.0


def settled_credit(item: AttemptItem) -> float | None:
    """The credit known without running anything; None when the checks have to run."""
    if not hasattr(item, "lab"):
        return 0.0      # never opened
    return item.credit


def grade_item(item: AttemptItem) -> bool:
    """
    Run the checks on the saved lab and set the item's credit.  False when
    another request is already doing it.  Not inside a transaction.
    """
    now = timezone.now()
    claimed = AttemptLab.objects.filter(item=item).filter(
        Q(grading_since=None) | Q(grading_since__lt=now - GRADING_LIMIT)).update(grading_since=now)
    if not claimed:
        return False
    version = item.exam_question.version
    lab = AttemptLab.objects.get(item=item)
    checks = version.config["checks"]
    run = lab_checks.run_checks(checks, lab.topology, version.starting_lab.topology)
    with transaction.atomic():
        AttemptLab.objects.filter(item=item).update(
            results=run["results"], error=run["error"], grading_since=None)
        item.credit = credit(run["results"], checks)
        AttemptItem.objects.filter(pk=item.pk).update(credit=item.credit)
    return True


def grade_pending(attempts, budget: float | None = None) -> None:
    """
    Grade the labs of those of ``attempts`` (a queryset) that were handed in,
    and score them.  With ``budget`` seconds, no new lab is started after that
    long; the rest wait for the next read.
    """
    from . import engine
    started = time.monotonic()
    waiting = attempts.filter(status=AttemptStatus.SUBMITTED, earned=None)
    for pk in list(waiting.order_by("submitted_at").values_list("pk", flat=True)):
        items = AttemptItem.objects.filter(
            attempt=pk, credit=None, exam_question__version__kind=QuestionKind.LAB,
        ).select_related("exam_question__version__starting_lab")
        for item in items:
            if budget is not None and time.monotonic() - started > budget:
                return
            grade_item(item)
        engine.score_attempt(pk)


# ── What the results show ─────────────────────────────────────────────────────

def _public_checks(version) -> list[dict]:
    """The checks by label; naming their devices needs no more of the lab than ``config`` has."""
    devices = [{"id": d["id"], "data": d} for d in version.config["devices"]]
    return lab_checks.public_checks(version.config["checks"], {"nodes": devices})


def check_rows(version, results: list[dict]) -> list[dict]:
    """The checks as the student may see them once answers are shown, with how each went."""
    by_id = {r["id"]: r for r in results}
    rows = []
    for check in _public_checks(version):
        r = by_id.get(check["id"], {})
        rows.append({**check, "passed": bool(r.get("passed")), "earned": r.get("earned", 0),
                     "detail": r.get("detail", "Not run."), "group_failed": bool(r.get("group_failed"))})
    return rows


def stats(version, items: list) -> list[dict]:
    """Each check, and how many of these students passed it (as ``kinds.stats``)."""
    passed: dict[str, int] = {}
    for item in items:
        for r in item.lab.results if hasattr(item, "lab") else []:
            passed[r["id"]] = passed.get(r["id"], 0) + bool(r["passed"])
    return [{"text": c["label"], "correct": "", "right": passed.get(c["id"], 0), "mistakes": []}
            for c in _public_checks(version)]

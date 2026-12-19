"""
apps.exams.engine
~~~~~~~~~~~~~~~~~
How an exam runs: drawing the questions, the deadline, scoring, and what a
student may see.  The views only check who is asking.

Time is the server's.  An attempt's deadline is fixed when it starts; answers
that arrive after it (plus a few seconds for a slow connection) are refused,
and the attempt is closed at the deadline with whatever was saved.  Nothing
runs in the background for that: overdue attempts are closed the next time
anyone reads them, which gives the same result whenever it happens.
"""

from __future__ import annotations

import random
import secrets
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import kinds, labs
from .blueprints import domain_name, domain_weights
from .models import (
    AttemptItem,
    AttemptStatus,
    Exam,
    ExamAllowance,
    ExamAttempt,
    ExamStatus,
    Feedback,
    QuestionKind,
    QuestionVersion,
    ScorePolicy,
)

# Answers sent just before the deadline may arrive just after it.
GRACE = timedelta(seconds=5)


# ── The rules for one student ─────────────────────────────────────────────────

@dataclass
class Rules:
    """An exam's limits for one student, their allowance included."""

    closes_at: datetime | None
    minutes: int | None
    max_attempts: int | None


def rules_for(exam: Exam, allowance: ExamAllowance | None) -> Rules:
    closes, minutes, attempts = exam.closes_at, exam.time_limit, exam.max_attempts
    if allowance is not None:
        # An allowance only ever gives more.
        if closes is not None and allowance.closes_at is not None:
            closes = max(closes, allowance.closes_at)
        if minutes is not None:
            minutes += allowance.extra_minutes
        if attempts is not None:
            attempts += allowance.extra_attempts
    return Rules(closes, minutes, attempts)


def exam_state(exam: Exam, rules: Rules, now: datetime) -> str:
    """"upcoming", "open" or "closed" for this student."""
    if exam.opens_at and now < exam.opens_at:
        return "upcoming"
    if rules.closes_at and now >= rules.closes_at:
        return "closed"
    return "open"


def student_state(exam: Exam, attempts: list, allowance: ExamAllowance | None, now: datetime) -> str:
    """"in_progress", "submitted", "missing" (closed and never taken) or "not_started"."""
    if any(a.status == AttemptStatus.IN_PROGRESS for a in attempts):
        return "in_progress"
    if attempts:
        return "submitted"
    closed = exam_state(exam, rules_for(exam, allowance), now) == "closed"
    return "missing" if closed else "not_started"


def closed_for_everyone(exam: Exam, now: datetime) -> bool:
    """No student can still be taking the exam, so its answers can be shown."""
    if exam.closes_at is None or now < exam.closes_at + GRACE:
        return False
    last = exam.allowances.aggregate(last=Max("closes_at"))["last"]
    if last is not None and now < last + GRACE:
        return False
    # Moving the closing time forward doesn't cut short an attempt under way.
    return not exam.attempts.filter(
        Q(deadline=None) | Q(deadline__gte=now - GRACE), status=AttemptStatus.IN_PROGRESS).exists()


def answers_released(exam: Exam, now: datetime) -> bool:
    """Whether a submitted attempt shows its answers and explanations."""
    if exam.feedback in (Feedback.EACH, Feedback.SUBMIT):
        return True
    return exam.feedback == Feedback.CLOSE and closed_for_everyone(exam, now)


# ── Starting ──────────────────────────────────────────────────────────────────

def _topic_key(exam_question) -> tuple:
    q = exam_question.question
    return (q.track, q.domain, "" if q.domain else q.topic.casefold())


def draw(questions: list, count: int | None, rng: random.Random) -> list:
    """
    ``count`` of the questions at random, keeping their mix of topics: each
    topic gets its share, and the remainder goes to the topics furthest below
    theirs (ties at random).  The result keeps the exam's order.
    """
    if count is None or count >= len(questions):
        return list(questions)
    groups = defaultdict(list)
    for q in questions:
        groups[_topic_key(q)].append(q)
    shares = {k: count * len(g) / len(questions) for k, g in groups.items()}
    take = {k: int(share) for k, share in shares.items()}
    order = sorted(groups)
    rng.shuffle(order)
    order.sort(key=lambda k: take[k] - shares[k])
    for k in order[:count - sum(take.values())]:
        take[k] += 1
    picked = {q.pk for k in sorted(groups) for q in rng.sample(groups[k], take[k])}
    return [q for q in questions if q.pk in picked]


def domain_shares(blueprint: str, count: int) -> dict[str, int]:
    """How many of ``count`` questions each domain of the blueprint gets, by its weight."""
    weights = domain_weights(blueprint)
    total = sum(weights.values())
    shares = {d: count * w / total for d, w in weights.items()}
    take = {d: int(share) for d, share in shares.items()}
    for d in sorted(weights, key=lambda d: take[d] - shares[d])[:count - sum(take.values())]:
        take[d] += 1
    return take


def draw_by_weight(questions: list, blueprint: str, count: int, rng: random.Random) -> list:
    """
    ``count`` questions, each domain of the blueprint getting its weight.
    Publishing makes sure there are enough; if a question has been excluded
    since, others fill its place.
    """
    picked = set()
    for domain, n in domain_shares(blueprint, count).items():
        group = [q for q in questions if (q.question.track, q.question.domain) == (blueprint, domain)]
        picked.update(q.pk for q in rng.sample(group, min(n, len(group))))
    rest = [q for q in questions if q.pk not in picked]
    rest = [q for q in rest if q.question.track == blueprint] or rest
    short = min(count - len(picked), len(rest))
    picked.update(q.pk for q in rng.sample(rest, max(0, short)))
    return [q for q in questions if q.pk in picked]


def draw_problem(blueprint: str, count: int | None, tags: list[tuple[str, str]]) -> str:
    """Why questions with these (track, domain) tags can't fill a weighted draw, or ""."""
    if not count:
        return "Say how many questions each student gets, to spread them over the domains."
    missing = []
    for domain, n in domain_shares(blueprint, count).items():
        have = tags.count((blueprint, domain))
        if have < n:
            missing.append(f"{n} from “{domain_name(blueprint, domain)}” (the exam has {have})")
    if not missing:
        return ""
    return (f"{count} questions by the certification's weights need " + ", ".join(missing)
            + ". Add questions with that domain, or ask fewer.")


def _build_items(exam: Exam, attempt: ExamAttempt) -> list[AttemptItem]:
    rng = random.Random(attempt.seed)
    pool = list(exam.exam_questions.filter(excluded=False).select_related("version", "question"))
    if exam.blueprint and exam.draw_count:
        questions = draw_by_weight(pool, exam.blueprint, exam.draw_count, rng)
    else:
        questions = draw(pool, exam.draw_count, rng)
    if exam.shuffle_questions:
        rng.shuffle(questions)
    items = []
    for position, eq in enumerate(questions, start=1):
        order = [o["id"] for o in eq.version.options]
        kind = eq.version.kind
        if kind in (QuestionKind.ORDER, QuestionKind.MATCH):
            # Their own order is the answer, or close to it, whatever the settings say.
            while order == [o["id"] for o in eq.version.options]:
                rng.shuffle(order)
        elif (exam.shuffle_options and eq.version.shuffle
                and kind not in (QuestionKind.TRUE_FALSE, QuestionKind.AI_ANSWER)
                and kind not in kinds.TYPED_KINDS):
            rng.shuffle(order)
        items.append(AttemptItem(
            attempt=attempt, position=position, exam_question=eq, option_order=order,
            params=kinds.make_params(eq.version, rng)))
    return items


def _deadline(started_at: datetime, rules: Rules) -> datetime | None:
    ends = [rules.closes_at] if rules.closes_at else []
    if rules.minutes:
        ends.append(started_at + timedelta(minutes=rules.minutes))
    return min(ends) if ends else None


def extend_open_attempts(exam: Exam, student_id=None) -> None:
    """
    Give attempts under way any extra time the exam's rules or an allowance
    now give.  Nobody loses time they were promised when they started.
    """
    close_overdue(exam.attempts.all())
    open_attempts = exam.attempts.filter(
        status=AttemptStatus.IN_PROGRESS, deadline__isnull=False)
    if student_id is not None:
        open_attempts = open_attempts.filter(student_id=student_id)
    allowances = {a.student_id: a for a in exam.allowances.all()}
    with transaction.atomic():
        for attempt in open_attempts.select_for_update():
            deadline = _deadline(
                attempt.started_at, rules_for(exam, allowances.get(attempt.student_id)))
            if deadline is None or deadline > attempt.deadline:
                attempt.deadline = deadline
                attempt.save(update_fields=["deadline"])


def start_attempt(exam: Exam, student) -> tuple[ExamAttempt, bool]:
    """The student's open attempt, or a new one; True when it is new."""
    now = timezone.now()
    close_overdue(ExamAttempt.objects.filter(exam=exam, student=student), now)
    with transaction.atomic():
        # One start at a time per exam, so two clicks can't make two attempts.
        exam = Exam.objects.select_for_update().get(pk=exam.pk)
        attempts = list(exam.attempts.filter(student=student))
        for a in attempts:
            if a.status == AttemptStatus.IN_PROGRESS:
                return a, False

        rules = rules_for(exam, exam.allowances.filter(student=student).first())
        state = exam_state(exam, rules, now)
        if exam.status != ExamStatus.PUBLISHED or state == "upcoming":
            raise ValidationError({"detail": ["This exam isn't open yet."]})
        if state == "closed":
            raise ValidationError({"detail": ["This exam has closed."]})
        if rules.max_attempts is not None and len(attempts) >= rules.max_attempts:
            raise ValidationError({"detail": ["You have used all your attempts."]})

        attempt = ExamAttempt.objects.create(
            exam=exam, student=student, number=max((a.number for a in attempts), default=0) + 1,
            seed=secrets.token_hex(16), started_at=now, deadline=_deadline(now, rules))
        items = _build_items(exam, attempt)
        if not items:
            raise ValidationError({"detail": ["This exam has no questions."]})
        AttemptItem.objects.bulk_create(items)
    return attempt, True


# ── Answering ─────────────────────────────────────────────────────────────────

def clean_answer(version: QuestionVersion, answer) -> list[str]:
    """The chosen option ids, checked and in the question's own order."""
    if version.kind == QuestionKind.LAB:
        raise ValidationError({"answer": ["This question is answered in its lab."]})
    if version.kind in kinds.PAIR_KINDS:
        return kinds.clean_answer(version, answer)
    ids = [o["id"] for o in version.options]
    if not isinstance(answer, list) or any(a not in ids for a in answer):
        raise ValidationError({"answer": ["Choose from the question's options."]})
    chosen = [i for i in ids if i in answer]
    limit = len(version.answer) if version.kind == QuestionKind.MULTIPLE else 1
    if len(chosen) > limit:
        raise ValidationError({"answer": [f"Choose {limit}."]})
    return chosen


def credit_for(version: QuestionVersion, answer: list[str], partial: bool,
               params: dict | None = None) -> float:
    """
    0 to 1.  With ``partial``, a multiple-select question gives its share for
    each right option and takes one away for each wrong one, never below 0.
    """
    if version.kind in kinds.PAIR_KINDS:
        return kinds.credit(version, answer, partial, params or {})
    right, chosen = set(version.answer), set(answer)
    if chosen == right:
        return 1.0
    if not partial or version.kind != QuestionKind.MULTIPLE:
        return 0.0
    return max(0.0, (len(chosen & right) - len(chosen - right)) / len(right))


# ── Finishing and scoring ─────────────────────────────────────────────────────

def _score(attempt: ExamAttempt, items: list[AttemptItem]) -> None:
    """
    Set the totals from the items' credit; excluded questions don't count.
    There is no score while a lab that counts waits for its checks.
    """
    counted = [i for i in items if not i.exam_question.excluded]
    attempt.possible = sum(i.exam_question.points for i in counted)
    if any(i.credit is None for i in counted):
        attempt.earned = attempt.percent = None
        return
    earned = sum((i.credit or 0) * i.exam_question.points for i in counted)
    attempt.earned = round(earned, 2)
    attempt.percent = round(100 * earned / attempt.possible, 1) if attempt.possible else None


def score(attempt: ExamAttempt) -> None:
    """Total the attempt from its questions as they are in the database; saves nothing."""
    _score(attempt, list(attempt.items.select_related("exam_question")))


def score_attempt(attempt_id) -> None:
    """Score a submitted attempt again, once its labs are graded."""
    with transaction.atomic():
        attempt = ExamAttempt.objects.select_for_update().get(pk=attempt_id)
        score(attempt)
        attempt.save(update_fields=["earned", "possible", "percent"])


def finish(attempt: ExamAttempt, when: datetime, timed_out: bool = False) -> None:
    """Close the attempt and grade its questions, except labs: ``labs.grade_pending`` does those."""
    items = list(attempt.items.select_related("exam_question__version", "lab").defer("lab__topology"))
    for item in items:
        version = item.exam_question.version
        item.credit = (labs.settled_credit(item) if version.kind == QuestionKind.LAB else credit_for(
            version, item.answer, attempt.exam.partial_credit, item.params))
    AttemptItem.objects.bulk_update(items, ["credit"])
    _score(attempt, items)
    attempt.status = AttemptStatus.SUBMITTED
    attempt.submitted_at = when
    attempt.timed_out = timed_out
    attempt.save(update_fields=[
        "status", "submitted_at", "timed_out", "earned", "possible", "percent"])


#: What an exam's locks count, and the setting that says whether they do.
LOCKS = {"left": "lock_tabs", "copy": "lock_copy", "paste": "lock_copy"}
#: How many warnings are kept with their time; all of them are counted.
MAX_LOGGED = 100


def has_locks(exam: Exam) -> bool:
    return exam.lock_copy or exam.lock_tabs


def warn(attempt: ExamAttempt, what: str, now: datetime, key: str = "") -> bool:
    """
    The student left the exam page, or tried to copy or paste.  Counted as a
    warning if the exam locks that; at the exam's limit the attempt is handed
    in as it is, and True is returned.  ``attempt`` must be locked and running.
    A page that got no reply reports again with the same ``key``: counted once.
    """
    exam = attempt.exam
    if key and any(w.get("key") == key for w in attempt.warning_log):
        return False
    if what == "left":
        attempt.times_left += 1
        attempt.save(update_fields=["times_left"])
    if not getattr(exam, LOCKS[what]):
        return False
    attempt.warnings += 1
    if len(attempt.warning_log) < MAX_LOGGED:
        attempt.warning_log.append({"what": what, "at": now.isoformat(), "key": key})
    attempt.locked_out = exam.lock_limit is not None and attempt.warnings >= exam.lock_limit
    attempt.save(update_fields=["warnings", "warning_log", "locked_out"])
    if attempt.locked_out:
        finish(attempt, now)
    return attempt.locked_out


def close_overdue(attempts, now: datetime | None = None) -> None:
    """Close those of ``attempts`` (a queryset) whose time is up."""
    now = now or timezone.now()
    due = attempts.filter(status=AttemptStatus.IN_PROGRESS, deadline__lt=now - GRACE)
    if not due.exists():
        return
    with transaction.atomic():
        for attempt in due.select_for_update(of=("self",)).select_related("exam"):
            finish(attempt, attempt.deadline, timed_out=True)


def rescore(exam: Exam) -> int:
    """Total every submitted attempt again, after a question was excluded."""
    attempts = list(exam.attempts.filter(
        status=AttemptStatus.SUBMITTED).prefetch_related("items__exam_question"))
    for attempt in attempts:
        _score(attempt, list(attempt.items.all()))
    ExamAttempt.objects.bulk_update(attempts, ["earned", "possible", "percent"])
    return len(attempts)


def being_graded(attempt: ExamAttempt) -> bool:
    """Handed in, but a lab in it still waits for its checks, so there is no score yet."""
    return attempt.status == AttemptStatus.SUBMITTED and attempt.earned is None


def counting_attempt(exam: Exam, attempts: list[ExamAttempt]) -> ExamAttempt | None:
    """The attempt a student's result comes from."""
    done = [a for a in attempts
            if a.status == AttemptStatus.SUBMITTED and a.percent is not None]
    if not done:
        return None
    if exam.score_policy == ScorePolicy.LATEST:
        return max(done, key=lambda a: a.number)
    return max(done, key=lambda a: (a.percent, a.number))


def grade(exam: Exam, attempt: ExamAttempt | None) -> float | int | None:
    """The attempt's result out of the exam's points, to one decimal."""
    if attempt is None or attempt.percent is None:
        return None
    value = round(attempt.earned / attempt.possible * exam.points, 1)
    return int(value) if value == int(value) else value


# ── Broken down by topic ──────────────────────────────────────────────────────

def by_domain(blueprint: str, items) -> list[dict]:
    """The score for each domain of the blueprint, in its order, like a certification's score report."""
    if not blueprint:
        return []
    rows = []
    for domain in domain_weights(blueprint):
        mine = [i for i in items if i.credit is not None and not i.exam_question.excluded
                and (i.exam_question.question.track, i.exam_question.question.domain) == (blueprint, domain)]
        possible = sum(i.exam_question.points for i in mine)
        if possible:
            earned = sum(i.credit * i.exam_question.points for i in mine)
            rows.append({"topic": domain_name(blueprint, domain), "earned": round(earned, 2),
                         "possible": possible, "questions": len(mine),
                         "percent": round(100 * earned / possible, 1)})
    return rows


def topic_label(question) -> str:
    return question.topic or domain_name(question.track, question.domain) or "Other"


def by_topic(items) -> list[dict]:
    """Points earned per topic over these graded items, weakest first."""
    totals: dict[str, list] = defaultdict(lambda: [0.0, 0, 0])
    for item in items:
        eq = item.exam_question
        if eq.excluded or item.credit is None:
            continue
        row = totals[topic_label(eq.question)]
        row[0] += item.credit * eq.points
        row[1] += eq.points
        row[2] += 1
    rows = [
        {"topic": topic, "earned": round(earned, 2), "possible": possible, "questions": n,
         "percent": round(100 * earned / possible, 1)}
        for topic, (earned, possible, n) in totals.items() if possible
    ]
    return sorted(rows, key=lambda r: (r["percent"], r["topic"]))

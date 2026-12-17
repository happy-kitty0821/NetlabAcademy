"""
apps.exams.notices
~~~~~~~~~~~~~~~~~~
The notifications exams send.

    exam published                        → the course's students
    exam submitted by the student         → the course's teachers (grouped per exam)
    extra time, attempts or later closing → that student
    points changed by an instructor       → that student
    question sent for review              → the reviewer
    question approved or sent back        → its author
"""

from __future__ import annotations

from apps.notifications.models import NotificationKind
from apps.notifications.services import notify


def _link(exam) -> str:
    return f"/courses/{exam.course_id}/exams/{exam.pk}"


def exam_published(exam, actor) -> None:
    facts = [exam.course.name]
    if exam.time_limit:
        facts.append(f"{exam.time_limit} minutes")
    facts.append(f"{exam.points} points" if exam.graded else "practice")
    notify(
        exam.course.enrollments.values_list("student_id", flat=True),
        kind=NotificationKind.EXAM_PUBLISHED,
        title=f"New exam: {exam.title}",
        body=" · ".join(facts),
        link=_link(exam),
        actor=actor,
    )


def exam_submitted(attempt) -> None:
    exam, student = attempt.exam, attempt.student
    name = student.full_name or student.email

    def title(n: int) -> str:
        who = name if n <= 1 else f"{name} and {n - 1} {'other' if n == 2 else 'others'}"
        return f"{who} submitted {exam.title}"

    notify(
        exam.course.teacher_ids(),
        kind=NotificationKind.EXAM_SUBMITTED,
        title=title,
        body=exam.course.name,
        link=_link(exam),
        actor=student,
        group_key=f"exam:{exam.pk}",
    )


def allowance_given(exam, student_id, actor) -> None:
    notify(
        [student_id],
        kind=NotificationKind.EXAM_ALLOWANCE,
        title=f"Your limits for {exam.title} changed",
        body=f"You have extra time or attempts · {exam.course.name}",
        link=_link(exam),
        actor=actor,
    )


def points_changed(attempt, actor) -> None:
    """Several questions of one attempt are one piece of news."""
    exam = attempt.exam
    notify(
        [attempt.student_id],
        kind=NotificationKind.EXAM_POINTS,
        title=f"Your points for {exam.title} changed",
        body=exam.course.name,
        link=f"{_link(exam)}/attempts/{attempt.pk}",
        actor=actor,
        group_key=f"points:{attempt.pk}",
    )


def _question(question) -> dict:
    return {"body": " ".join(question.current.prompt.split())[:200],
            "link": f"/questions?question={question.pk}"}


def review_requested(question, actor) -> None:
    notify(
        [question.reviewer_id],
        kind=NotificationKind.QUESTION_REVIEW,
        title=f"{actor.full_name or actor.email} asks you to review a question",
        actor=actor,
        **_question(question),
    )


def question_reviewed(question, actor, *, approved: bool) -> None:
    name = actor.full_name or actor.email
    notify(
        [question.author_id],
        kind=NotificationKind.QUESTION_REVIEWED,
        title=f"{name} approved your question" if approved else f"{name} sent your question back with a comment",
        actor=actor,
        **_question(question),
    )

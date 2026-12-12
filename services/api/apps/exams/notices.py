"""
apps.exams.notices
~~~~~~~~~~~~~~~~~~
The notifications exams send.

    exam published                        → the course's students
    exam submitted by the student         → the course's teachers (grouped per exam)
    extra time, attempts or later closing → that student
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

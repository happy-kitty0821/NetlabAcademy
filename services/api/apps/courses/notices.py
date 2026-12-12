"""
apps.courses.notices
~~~~~~~~~~~~~~~~~~~~
The notifications courses and assignments send, in one place so the views
just say what happened.

    student added to a course (by email or in bulk)   → the student
    instructor added as a co-instructor               → that instructor
    student joined with the code                      → the course's teachers (grouped)
    assignment published                              → the course's students
    work turned in                                    → the course's teachers (grouped per assignment)
    work returned, or graded as missing               → the student
    due date extended for a student                   → that student
    announcement posted                               → the course's students
"""

from __future__ import annotations

from apps.notifications.models import NotificationKind
from apps.notifications.services import notify


def _name(user) -> str:
    return user.full_name or user.email


def _label(course) -> str:
    return course.code or course.name


def _and_others(name: str, n: int) -> str:
    if n <= 1:
        return name
    return f"{name} and {n - 1} {'other' if n == 2 else 'others'}"


def course_link(course) -> str:
    return f"/courses/{course.pk}"


def assignment_link(assignment) -> str:
    return f"/courses/{assignment.course_id}/assignments/{assignment.pk}"


def added_to_course(students, course, actor, moved_from=None) -> None:
    notify(
        students,
        kind=NotificationKind.COURSE_ADDED,
        title=f"You were moved to {course.name}" if moved_from else f"You were added to {course.name}",
        body=f"Moved from {moved_from.name} by {_name(actor)}" if moved_from else f"Added by {_name(actor)}",
        link=course_link(course),
        actor=actor,
    )


def co_instructor_added(teacher, course, actor) -> None:
    notify(
        [teacher],
        kind=NotificationKind.COURSE_ADDED,
        title=f"You were added to {course.name} as a co-instructor",
        body=f"Added by {_name(actor)}",
        link=course_link(course),
        actor=actor,
    )


def student_joined(course, student) -> None:
    notify(
        course.teacher_ids(),
        kind=NotificationKind.STUDENT_JOINED,
        title=lambda n: f"{_and_others(_name(student), n)} joined {_label(course)}",
        body=course.name,
        link=course_link(course),
        actor=student,
        group_key=f"joined:{course.pk}",
    )


def assignment_published(assignment, actor) -> None:
    course = assignment.course
    notify(
        course.enrollments.values_list("student_id", flat=True),
        kind=NotificationKind.ASSIGNMENT_PUBLISHED,
        title=f"New assignment: {assignment.title}",
        body=f"{course.name} · {assignment.points} points",
        link=assignment_link(assignment),
        actor=actor,
    )


def work_turned_in(submission) -> None:
    assignment = submission.assignment
    course = assignment.course
    notify(
        course.teacher_ids(),
        kind=NotificationKind.WORK_TURNED_IN,
        title=lambda n: f"{_and_others(_name(submission.student), n)} turned in {assignment.title}",
        body=f"{course.name}{' · late' if submission.late else ''}",
        link=assignment_link(assignment),
        actor=submission.student,
        group_key=f"turned_in:{assignment.pk}",
    )


def work_returned(submission, actor) -> None:
    assignment = submission.assignment
    grade = (f"Grade {submission.grade}/{assignment.points}"
             if submission.grade is not None else f"Feedback from {_name(actor)}")
    missing = submission.submitted_at is None
    notify(
        [submission.student_id],
        kind=NotificationKind.WORK_RETURNED,
        title=f"{assignment.title} was {'graded as missing' if missing else 'returned'}",
        body=f"{grade} · {assignment.course.name}",
        link=assignment_link(assignment),
        actor=actor,
    )


def lab_reset(submission, actor) -> None:
    """A teacher (or an administrator) reset a student's assignment lab."""
    assignment = submission.assignment
    notify(
        [submission.student_id],
        kind=NotificationKind.LAB_RESET,
        title=f"Your lab for {assignment.title} was reset",
        body=f"{_name(actor)} gave you a fresh copy of the starting lab; your old one is kept "
             f"as “(before reset)” · {assignment.course.name}",
        link=assignment_link(assignment),
        actor=actor,
    )


def extension_granted(assignment, student_id, actor) -> None:
    # The server runs in UTC, so the new date is left to the page, which
    # shows it in the student's own time zone.
    notify(
        [student_id],
        kind=NotificationKind.EXTENSION_GRANTED,
        title=f"More time for {assignment.title}",
        body=f"Your due date was extended · {assignment.course.name}",
        link=assignment_link(assignment),
        actor=actor,
    )


def announcement_posted(announcement, actor) -> None:
    course = announcement.course
    notify(
        course.enrollments.values_list("student_id", flat=True),
        kind=NotificationKind.ANNOUNCEMENT,
        title=f"{_label(course)}: {announcement.title}",
        body=announcement.body[:160],
        link=f"{course_link(course)}#announcements",
        actor=actor,
    )

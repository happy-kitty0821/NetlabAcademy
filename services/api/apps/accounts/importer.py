"""
apps.accounts.importer
~~~~~~~~~~~~~~~~~~~~~~
Create many accounts from a CSV file (administrators).

The file needs an ``email`` column; ``first_name``, ``last_name`` (or a
single ``name``) and ``role`` are optional, and other columns are ignored.
Common spellings are understood ("First name", "Surname", "E-mail"…), as
are commas, semicolons or tabs between values (Excel's "CSV" in many
countries uses semicolons).

``run(...)`` reads the whole file and says what would happen to each row.
With ``commit=True`` it then creates the new accounts as "invited" (they
set their own password from the emailed link), optionally sends the
invitations, and optionally enrols the students in a course.  Rows with
errors are left out; accounts that already exist are not changed (but can
still be enrolled).
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Optional

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models.functions import Lower

from . import tokens
from .models import AccountStatus, Role, User, UserProfile

MAX_BYTES = 1024 * 1024
MAX_ROWS = 500
NAME_MAX = 150

_HEADERS = {
    "email": "email", "emailaddress": "email", "mail": "email",
    "firstname": "first_name", "first": "first_name", "givenname": "first_name",
    "forename": "first_name",
    "lastname": "last_name", "last": "last_name", "surname": "last_name",
    "familyname": "last_name",
    "name": "name", "fullname": "name",
    "role": "role", "type": "role", "accounttype": "role",
}

_ROLES = {
    "student": Role.STUDENT, "students": Role.STUDENT, "learner": Role.STUDENT,
    "instructor": Role.INSTRUCTOR, "instructors": Role.INSTRUCTOR, "teacher": Role.INSTRUCTOR,
    "admin": Role.ADMIN, "administrator": Role.ADMIN,
}


class CSVImportError(Exception):
    """The file as a whole cannot be read (no rows are imported)."""


@dataclass
class Row:
    row: int                        # line in the file (the header is line 1)
    email: str
    first_name: str = ""
    last_name: str = ""
    role: str = Role.STUDENT
    result: str = "new"             # new | existing | error
    course: Optional[str] = None    # enrol | already | skip (only with a course)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    user: Optional[User] = None

    def as_dict(self) -> dict:
        return {
            "row": self.row, "email": self.email, "first_name": self.first_name,
            "last_name": self.last_name, "role": self.role, "result": self.result,
            "course": self.course, "errors": self.errors, "notes": self.notes,
        }


def _key(header: str) -> str:
    return re.sub(r"[\s_\-.]", "", header.strip().lower())


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise CSVImportError("The file is not text. Save it as CSV (UTF-8) and try again.")


def read(raw: bytes, default_role: str = Role.STUDENT) -> tuple[list[Row], list[str]]:
    """Parse the CSV; returns the rows and the ignored column names."""
    if len(raw) > MAX_BYTES:
        raise CSVImportError("The file is larger than 1 MB.")
    text = _decode(raw)
    if not text.strip():
        raise CSVImportError("The file is empty.")
    first_line = text.splitlines()[0]
    delimiter = max(",;\t", key=first_line.count)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    header = next(reader)
    columns: dict[str, int] = {}
    ignored: list[str] = []
    for index, name in enumerate(header):
        target = _HEADERS.get(_key(name))
        if target and target not in columns:
            columns[target] = index
        elif name.strip():
            ignored.append(name.strip())
    if "email" not in columns:
        raise CSVImportError("The first line must name the columns, with one called \"email\".")

    def cell(values: list[str], name: str) -> str:
        index = columns.get(name)
        return values[index].strip() if index is not None and index < len(values) else ""

    rows: list[Row] = []
    for line, values in enumerate(reader, start=2):
        if not any(v.strip() for v in values):
            continue
        if len(rows) == MAX_ROWS:
            raise CSVImportError(f"The file has more than {MAX_ROWS} people. Split it into smaller files.")
        first, last = cell(values, "first_name"), cell(values, "last_name")
        if not first and not last and cell(values, "name"):
            first, _, last = cell(values, "name").partition(" ")
            last = last.strip()
        row = Row(row=line, email=cell(values, "email"), first_name=first, last_name=last)
        role_text = cell(values, "role")
        if role_text:
            role = _ROLES.get(role_text.lower())
            if role is None:
                row.errors.append(f"Unknown role \"{role_text}\": use student, instructor or admin.")
            else:
                row.role = role
        else:
            row.role = default_role
        rows.append(row)
    if not rows:
        raise CSVImportError("The file has no people in it, only the column names.")
    return rows, ignored


def check(rows: list[Row], course=None) -> None:
    """Fill in each row's result, errors and notes (nothing is saved)."""
    seen: dict[str, int] = {}
    for row in rows:
        if not row.email:
            row.errors.append("Email is missing.")
        else:
            try:
                validate_email(row.email)
            except DjangoValidationError:
                row.errors.append("Not a valid email address.")
            else:
                row.email = User.objects.normalize_email(row.email)
                earlier = seen.setdefault(row.email.lower(), row.row)
                if earlier != row.row:
                    row.errors.append(f"Same email as line {earlier}.")
        if len(row.first_name) > NAME_MAX or len(row.last_name) > NAME_MAX:
            row.errors.append(f"Names can be at most {NAME_MAX} characters.")

    # Case-insensitive, as sign-in and password reset are.
    emails = [r.email.lower() for r in rows if not r.errors]
    existing = {u.email.lower(): u for u in
                User.objects.annotate(email_lower=Lower("email")).filter(email_lower__in=emails)}

    enrolled = set()
    if course is not None:
        enrolled = set(course.enrollments.filter(
            student__in=[u for u in existing.values()]).values_list("student_id", flat=True))

    for row in rows:
        if row.errors:
            row.result = "error"
            continue
        user = existing.get(row.email.lower())
        if user is not None:
            row.result, row.user = "existing", user
            row.notes.append(f"Already has an account ({user.get_role_display().lower()}, "
                             f"{user.get_status_display().lower()}); it is not changed.")
        if course is None:
            continue
        role = user.role if user else row.role
        if role != Role.STUDENT:
            row.course = "skip"
            row.notes.append("Not a student, so not enrolled.")
        elif user is not None and user.status not in (AccountStatus.ACTIVE, AccountStatus.INVITED):
            row.course = "skip"
            row.notes.append("Account is not active, so not enrolled.")
        elif user is not None and user.pk in enrolled:
            row.course = "already"
        else:
            row.course = "enrol"


def summary(rows: list[Row]) -> dict:
    return {
        "total": len(rows),
        "new": sum(r.result == "new" for r in rows),
        "existing": sum(r.result == "existing" for r in rows),
        "errors": sum(r.result == "error" for r in rows),
        "enrol": sum(r.course == "enrol" for r in rows),
    }


def save(rows: list[Row], *, by: User, course=None, send_invites: bool = True) -> dict:
    """Create the new accounts, enrol, and send the invitations."""
    from apps.courses.models import Enrollment

    invites = {"queued": 0, "sent": 0, "failed": 0}
    with transaction.atomic():
        for row in rows:
            if row.result != "new":
                continue
            user = User.objects.create_user(
                email=row.email, password=None, first_name=row.first_name,
                last_name=row.last_name, role=row.role, status=AccountStatus.INVITED)
            UserProfile.objects.get_or_create(user=user)
            row.user = user
        if course is not None:
            Enrollment.objects.bulk_create(
                [Enrollment(course=course, student=r.user, added_by=by)
                 for r in rows if r.course == "enrol"],
                ignore_conflicts=True)
        if send_invites:
            for row in rows:
                if row.result == "new":
                    invites[tokens.invite(row.user, invited_by=by).status] += 1
    return invites

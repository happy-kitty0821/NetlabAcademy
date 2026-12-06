"""
apps.accounts.tests.test_user_import
------------------------------------
CSV import of many accounts: the preview, the import itself, invitations
and enrolling the students in a course.
"""

from __future__ import annotations

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, Role, User
from apps.courses.models import Course, CourseStatus, Enrollment

PASSWORD = "Str0ng-Lab-Passw0rd!"
URL = "/api/v1/users/import/"


def csv_file(text: str, name: str = "people.csv", encoding: str = "utf-8") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, text.encode(encoding), content_type="text/csv")


@override_settings(FRONTEND_URL="https://lab.example.edu")
class UserImportTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(email="admin@example.edu", password=PASSWORD,
                                              role=Role.ADMIN, first_name="Ada", last_name="Admin")
        self.teacher = User.objects.create_user(email="teach@example.edu", password=PASSWORD,
                                                role=Role.INSTRUCTOR)
        self.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.teacher)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def post(self, text, **extra):
        return self.client.post(URL, {"file": csv_file(text), **extra}, format="multipart")

    def test_preview_changes_nothing(self):
        res = self.post("email,first_name,last_name\nnia@example.edu,Nia,New\nole@example.edu,Ole,Olsen\n")
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertFalse(body["committed"])
        self.assertEqual(body["summary"], {"total": 2, "new": 2, "existing": 0, "errors": 0, "enrol": 0})
        self.assertEqual(body["rows"][0], {
            "row": 2, "email": "nia@example.edu", "first_name": "Nia", "last_name": "New",
            "role": "student", "result": "new", "course": None, "errors": [], "notes": []})
        self.assertFalse(User.objects.filter(email="nia@example.edu").exists())
        self.assertEqual(mail.outbox, [])

    def test_import_creates_invited_accounts_and_emails_them(self):
        res = self.post("email,first_name,last_name,role\n"
                        "nia@example.edu,Nia,New,student\n"
                        "tom@example.edu,Tom,Teach,instructor\n", commit="true")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["committed"])
        self.assertEqual(res.json()["invites"], {"queued": 0, "sent": 2, "failed": 0})
        nia = User.objects.get(email="nia@example.edu")
        self.assertEqual((nia.status, nia.role, nia.first_name), (AccountStatus.INVITED, Role.STUDENT, "Nia"))
        self.assertFalse(nia.has_usable_password())
        self.assertEqual(User.objects.get(email="tom@example.edu").role, Role.INSTRUCTOR)
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["nia@example.edu", "tom@example.edu"])
        self.assertIn("https://lab.example.edu/accept-invite?token=", mail.outbox[0].body)

    def test_without_invites(self):
        res = self.post("email\nnia@example.edu\n", commit="true", send_invites="false")
        self.assertEqual(res.json()["invites"], {"queued": 0, "sent": 0, "failed": 0})
        self.assertEqual(User.objects.get(email="nia@example.edu").status, AccountStatus.INVITED)
        self.assertEqual(mail.outbox, [])

    def test_headers_semicolons_and_excel_encoding(self):
        text = "E-mail;First Name;Surname;Student number\nzoe@example.edu;Zoë;Ångström;123\n"
        res = self.client.post(URL, {"file": csv_file("﻿" + text, encoding="utf-8")}, format="multipart")
        self.assertEqual(res.json()["rows"][0]["first_name"], "Zoë")
        self.assertEqual(res.json()["ignored_columns"], ["Student number"])
        res = self.client.post(URL, {"file": csv_file(text, encoding="cp1252")}, format="multipart")
        self.assertEqual(res.json()["rows"][0]["last_name"], "Ångström")

    def test_full_name_column_and_default_role(self):
        res = self.post("Name,Email\nNia van New,nia@example.edu\n", default_role="instructor")
        row = res.json()["rows"][0]
        self.assertEqual((row["first_name"], row["last_name"], row["role"]), ("Nia", "van New", "instructor"))

    def test_row_errors_are_reported_and_left_out(self):
        res = self.post("email,role\n"
                        "good@example.edu,student\n"
                        ",student\n"
                        "not-an-email,student\n"
                        "GOOD@example.edu,student\n"
                        "x@example.edu,boss\n", commit="true")
        rows = res.json()["rows"]
        self.assertEqual([r["result"] for r in rows], ["new", "error", "error", "error", "error"])
        self.assertEqual(rows[1]["errors"], ["Email is missing."])
        self.assertEqual(rows[2]["errors"], ["Not a valid email address."])
        self.assertEqual(rows[3]["errors"], ["Same email as line 2."])
        self.assertIn("Unknown role", rows[4]["errors"][0])
        self.assertEqual(res.json()["summary"]["errors"], 4)
        self.assertEqual(list(User.objects.filter(email__iendswith="example.edu", status=AccountStatus.INVITED)
                              .values_list("email", flat=True)), ["good@example.edu"])

    def test_existing_accounts_are_not_changed(self):
        res = self.post("email,first_name,role\nTEACH@example.edu,Changed,student\n", commit="true")
        row = res.json()["rows"][0]
        self.assertEqual(row["result"], "existing")
        self.assertIn("Already has an account (instructor, active)", row["notes"][0])
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.role, self.teacher.first_name), (Role.INSTRUCTOR, ""))
        self.assertEqual(mail.outbox, [])

    def test_enrol_new_and_existing_students_in_a_course(self):
        old = User.objects.create_user(email="old@example.edu", password=PASSWORD)
        inside = User.objects.create_user(email="in@example.edu", password=PASSWORD)
        gone = User.objects.create_user(email="gone@example.edu", password=PASSWORD,
                                        status=AccountStatus.SUSPENDED)
        Enrollment.objects.create(course=self.course, student=inside)
        text = ("email,role\nnew@example.edu,student\nold@example.edu,\nin@example.edu,\n"
                "gone@example.edu,\nteach@example.edu,\nnewteach@example.edu,instructor\n")
        preview = self.post(text, course_id=str(self.course.pk)).json()
        self.assertEqual([r["course"] for r in preview["rows"]],
                         ["enrol", "enrol", "already", "skip", "skip", "skip"])
        self.assertEqual(preview["summary"]["enrol"], 2)
        self.assertEqual(preview["course"]["name"], "CCNA 1")
        self.post(text, course_id=str(self.course.pk), commit="true")
        members = set(self.course.enrollments.values_list("student__email", flat=True))
        self.assertEqual(members, {"new@example.edu", "old@example.edu", "in@example.edu"})
        self.assertEqual(Enrollment.objects.get(student=old).added_by, self.admin)
        self.assertFalse(self.course.enrollments.filter(student=gone).exists())

    def test_archived_or_unknown_course(self):
        self.course.status = CourseStatus.ARCHIVED
        self.course.save()
        res = self.post("email\na@example.edu\n", course_id=str(self.course.pk))
        self.assertEqual(res.status_code, 400)
        self.assertIn("course_id", res.json()["error"]["detail"])
        res = self.post("email\na@example.edu\n", course_id="00000000-0000-0000-0000-000000000000")
        self.assertEqual(res.status_code, 400)

    def test_files_that_cannot_be_read(self):
        cases = [
            ("", "empty"),
            ("first_name,last_name\nNia,New\n", "\"email\""),
            ("email\n", "no people"),
        ]
        for text, message in cases:
            res = self.post(text)
            self.assertEqual(res.status_code, 400, text)
            self.assertIn(message, res.json()["error"]["detail"]["file"][0])
        big = "email\n" + "".join(f"p{i}@example.edu\n" for i in range(501))
        res = self.post(big)
        self.assertIn("more than 500", res.json()["error"]["detail"]["file"][0])
        binary = SimpleUploadedFile("x.xlsx", b"PK\x03\x04\xff\xfe\x00\x81\x8d\x8f\x90\x9d")
        res = self.client.post(URL, {"file": binary}, format="multipart")
        self.assertEqual(res.status_code, 400)

    def test_admin_only(self):
        student = User.objects.create_user(email="s@example.edu", password=PASSWORD)
        client = APIClient()
        client.force_authenticate(user=student)
        res = client.post(URL, {"file": csv_file("email\na@example.edu\n")}, format="multipart")
        self.assertEqual(res.status_code, 403)

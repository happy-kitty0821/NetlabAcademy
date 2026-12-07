"""
apps.mailer.tests.test_server_and_send
--------------------------------------
The SMTP server saved on the Email page (used instead of .env while it is
on, its password encrypted) and emailing users.
"""

from __future__ import annotations

from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, Role, User
from apps.courses.models import Course, Enrollment
from apps.mailer import crypto, service
from apps.mailer.models import EmailKind, MailServer, OutgoingEmail

PASSWORD = "Str0ng-Lab-Passw0rd!"
SMTP_SECRET = "smtp-s3cret-value"
SERVER = {"host": "smtp.example.edu", "port": 465, "username": "mailer", "password": SMTP_SECRET,
          "security": "ssl", "from_email": "NetLab <noreply@example.edu>"}


class MailServerTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(email="admin@example.edu", password=PASSWORD, role=Role.ADMIN)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def save(self, **changes):
        return self.client.put("/api/v1/mail/server/", {**SERVER, **changes}, format="json")

    def test_env_until_a_server_is_saved(self):
        res = self.client.get("/api/v1/mail/")
        self.assertEqual(res.data["settings"]["source"], "env")
        self.assertIsNone(res.data["settings"]["saved"])
        self.assertIsNone(self.client.get("/api/v1/mail/server/").data)

    def test_saved_server_is_used_and_its_password_never_shown(self):
        res = self.save()
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["source"], "database")
        self.assertEqual(res.data["host"], "smtp.example.edu")
        self.assertTrue(res.data["use_ssl"])
        self.assertFalse(res.data["use_tls"])
        self.assertTrue(res.data["saved"]["has_password"])
        self.assertEqual(res.data["env"]["mode"], "memory")
        self.assertNotIn(SMTP_SECRET, str(res.data))
        self.assertNotIn(SMTP_SECRET, str(self.client.get("/api/v1/mail/").data))
        # Encrypted in the database.
        row = MailServer.saved()
        self.assertNotIn(SMTP_SECRET, row.password_encrypted)
        self.assertEqual(crypto.decrypt(row.password_encrypted), SMTP_SECRET)

    def test_password_kept_unless_given(self):
        self.save()
        self.save(password=None, username="other")
        self.assertEqual(crypto.decrypt(MailServer.saved().password_encrypted), SMTP_SECRET)
        body = {k: v for k, v in SERVER.items() if k != "password"}
        self.client.put("/api/v1/mail/server/", body, format="json")
        self.assertEqual(crypto.decrypt(MailServer.saved().password_encrypted), SMTP_SECRET)
        self.save(password="")
        self.assertFalse(self.client.get("/api/v1/mail/server/").data["has_password"])

    def test_other_secret_key_means_enter_the_password_again(self):
        self.save()
        with override_settings(SECRET_KEY="a-different-secret-key"):
            self.assertTrue(self.client.get("/api/v1/mail/server/").data["password_unreadable"])

    def test_turned_off_or_forgotten_falls_back_to_env(self):
        self.save(enabled=False)
        self.assertEqual(self.client.get("/api/v1/mail/").data["settings"]["source"], "env")
        self.save()
        res = self.client.delete("/api/v1/mail/server/")
        self.assertEqual(res.data["source"], "env")
        self.assertIsNone(MailServer.saved())

    def test_validation(self):
        for changes, field in [({"host": "smtp example"}, "host"), ({"port": 0}, "port"),
                               ({"security": "tls13"}, "security"), ({"from_email": "not an address"}, "from_email")]:
            with self.subTest(changes=changes):
                res = self.save(**changes)
                self.assertEqual(res.status_code, 400)
                self.assertIn(field, res.data["error"]["detail"])

    def test_admins_only(self):
        student = User.objects.create_user(email="s@example.edu", password=PASSWORD)
        client = APIClient()
        client.force_authenticate(user=student)
        self.assertEqual(client.get("/api/v1/mail/server/").status_code, 403)
        self.assertEqual(client.put("/api/v1/mail/server/", SERVER, format="json").status_code, 403)

    def test_emails_go_from_the_saved_address(self):
        self.save()
        self.client.post("/api/v1/mail/test/", {}, format="json")
        self.assertEqual(mail.outbox[0].from_email, "NetLab <noreply@example.edu>")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend", EMAIL_SEND_ASYNC=False)
    def test_connects_to_the_saved_server(self):
        self.save()
        with mock.patch("django.core.mail.backends.smtp.EmailBackend.send_messages", return_value=1) as send:
            row = service.send_email(EmailKind.TEST, "x@example.edu", "Hi", "test", {"sent_by": "QA"})
        self.assertEqual(row.status, "sent")
        connection = send.call_args.args[0][0].connection
        self.assertEqual((connection.host, connection.port, connection.username, connection.password),
                         ("smtp.example.edu", 465, "mailer", SMTP_SECRET))
        self.assertTrue(connection.use_ssl)
        self.assertFalse(connection.use_tls)
        self.assertEqual(connection.timeout, service.SMTP_TIMEOUT)


class SendToUsersTests(TestCase):
    def setUp(self):
        mk = User.objects.create_user
        self.admin = mk(email="admin@example.edu", password=PASSWORD, role=Role.ADMIN,
                        first_name="Ada", last_name="Admin")
        self.teacher = mk(email="t@example.edu", password=PASSWORD, role=Role.INSTRUCTOR)
        self.s1 = mk(email="s1@example.edu", password=PASSWORD, first_name="Sam")
        self.s2 = mk(email="s2@example.edu", password=PASSWORD)
        self.gone = mk(email="gone@example.edu", password=PASSWORD)
        self.gone.status = AccountStatus.SUSPENDED
        self.gone.save()
        self.course = Course.objects.create(name="CCNA 1", code="NET101", instructor=self.teacher)
        for s in (self.s1, self.gone):
            Enrollment.objects.create(course=self.course, student=s)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def send(self, **body):
        return self.client.post("/api/v1/mail/send/", {"subject": "Lab night", "message": "Hello <all>\n\nBring a laptop.",
                                                       **body}, format="json")

    def test_dry_run_counts_without_sending(self):
        res = self.send(audience="everyone", dry_run=True)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["recipients"], 4)
        self.assertEqual(res.data["left_out"], 1)
        self.assertEqual(mail.outbox, [])

    def test_course_students_only_active(self):
        res = self.send(audience="course", course_id=str(self.course.pk))
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual((res.data["recipients"], res.data["left_out"], res.data["sent"]), (1, 1, 1))
        message = mail.outbox[0]
        self.assertEqual(message.to, ["s1@example.edu"])
        self.assertEqual(message.reply_to, ["admin@example.edu"])
        self.assertEqual(message.subject, "Lab night")
        self.assertIn("Hello <all>\n\nBring a laptop.", message.body)
        self.assertIn("Sent by Ada Admin", message.body)
        html = message.alternatives[0][0]
        self.assertIn("Hello &lt;all&gt;", html)            # escaped
        row = OutgoingEmail.objects.get(to="s1@example.edu")
        self.assertEqual((row.kind, row.user_id), (EmailKind.MESSAGE, self.s1.pk))

    def test_by_role_and_chosen_people(self):
        res = self.send(audience="role", role="student")
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["s1@example.edu", "s2@example.edu"])
        mail.outbox.clear()
        res = self.send(audience="users", user_ids=[str(self.teacher.pk), str(self.gone.pk)])
        self.assertEqual((res.data["recipients"], res.data["left_out"]), (1, 1))
        self.assertEqual(mail.outbox[0].to, ["t@example.edu"])

    def test_validation(self):
        cases = [({"audience": "users"}, "user_ids"), ({"audience": "role"}, "role"),
                 ({"audience": "course", "course_id": "8d1c7a8e-0000-4000-8000-000000000000"}, "course_id"),
                 ({"audience": "everyone", "subject": "  "}, "subject"),
                 ({"audience": "everyone", "message": "\n \n"}, "message")]
        for body, field in cases:
            with self.subTest(body=body):
                res = self.send(**body)
                self.assertEqual(res.status_code, 400)
                self.assertIn(field, res.data["error"]["detail"])
        res = self.send(audience="users", user_ids=[str(self.gone.pk)])
        self.assertEqual(res.status_code, 400)
        self.assertIn("audience", res.data["error"]["detail"])

    def test_admins_only(self):
        client = APIClient()
        client.force_authenticate(user=self.teacher)
        res = client.post("/api/v1/mail/send/", {"subject": "x", "message": "y", "audience": "everyone"}, format="json")
        self.assertEqual(res.status_code, 403)

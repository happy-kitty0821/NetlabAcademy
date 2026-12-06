"""
apps.accounts.tests.test_email_links
------------------------------------
Invitations, password resets and the admin email page.

The test runner's in-memory mail backend collects what would be sent in
``django.core.mail.outbox``; the links are read from the email text.
"""

from __future__ import annotations

import re
from datetime import timedelta

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, AccountToken, Role, User
from apps.mailer.models import EmailKind, EmailStatus, OutgoingEmail

PASSWORD = "Str0ng-Lab-Passw0rd!"
NEW_PASSWORD = "An0ther-Good-Passw0rd"


def link_token(message) -> str:
    match = re.search(r"\?token=([\w-]+)", message.body)
    assert match, message.body
    return match.group(1)


@override_settings(FRONTEND_URL="https://lab.example.edu")
class EmailLinkTests(TestCase):
    def setUp(self):
        cache.clear()           # throttle counters
        self.admin = User.objects.create_user(email="admin@example.edu", password=PASSWORD,
                                              role=Role.ADMIN, first_name="Ada", last_name="Admin")
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.anon = APIClient()

    # -- invitations -------------------------------------------------------

    def invite(self, email="new@example.edu", **extra):
        res = self.client.post("/api/v1/users/", {
            "email": email, "first_name": "Nia", "last_name": "New", "role": Role.STUDENT,
            "invite": True, **extra}, format="json")
        return res

    def test_invite_creates_an_invited_account_and_emails_a_link(self):
        res = self.invite()
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()["status"], AccountStatus.INVITED)
        self.assertEqual(res.json()["invite_email_status"], EmailStatus.SENT)
        user = User.objects.get(email="new@example.edu")
        self.assertFalse(user.has_usable_password())
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["new@example.edu"])
        self.assertIn("https://lab.example.edu/accept-invite?token=", message.body)
        self.assertIn("Ada Admin has invited you", message.body)
        self.assertIn("Set your password", message.alternatives[0][0])
        # Only a hash is stored, never the token, and the log keeps no body.
        token = link_token(message)
        self.assertFalse(AccountToken.objects.filter(token_hash=token).exists())
        log = OutgoingEmail.objects.get()
        self.assertEqual((log.kind, log.status, log.user_id), (EmailKind.INVITE, EmailStatus.SENT, user.pk))

    def test_accepting_an_invite_sets_the_password_and_activates(self):
        self.invite()
        token = link_token(mail.outbox[0])
        info = self.anon.post("/api/v1/auth/account-link/", {"token": token}, format="json")
        self.assertEqual(info.json(), {"purpose": "invite", "email": "new@example.edu",
                                       "first_name": "Nia"})
        res = self.anon.post("/api/v1/auth/account-link/password/",
                             {"token": token, "password": NEW_PASSWORD}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(User.objects.get(email="new@example.edu").status, AccountStatus.ACTIVE)
        login = self.anon.post("/api/v1/auth/token/", {"email": "new@example.edu",
                                                      "password": NEW_PASSWORD}, format="json")
        self.assertEqual(login.status_code, 200)
        # The link works once.
        again = self.anon.post("/api/v1/auth/account-link/password/",
                               {"token": token, "password": NEW_PASSWORD}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertIn("already been used", str(again.content))

    def test_an_invited_account_cannot_sign_in(self):
        self.invite()
        res = self.anon.post("/api/v1/auth/token/", {"email": "new@example.edu", "password": ""},
                             format="json")
        self.assertNotEqual(res.status_code, 200)

    def test_weak_password_is_refused_and_the_link_still_works(self):
        self.invite()
        token = link_token(mail.outbox[0])
        res = self.anon.post("/api/v1/auth/account-link/password/",
                             {"token": token, "password": "password"}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("password", res.json()["error"]["detail"])
        ok = self.anon.post("/api/v1/auth/account-link/password/",
                            {"token": token, "password": NEW_PASSWORD}, format="json")
        self.assertEqual(ok.status_code, 200)

    def test_resending_an_invite_replaces_the_old_link(self):
        self.invite()
        old = link_token(mail.outbox[0])
        user = User.objects.get(email="new@example.edu")
        res = self.client.post(f"/api/v1/users/{user.pk}/invite/")
        self.assertEqual(res.status_code, 200, res.content)
        new = link_token(mail.outbox[1])
        self.assertNotEqual(old, new)
        self.assertEqual(self.anon.post("/api/v1/auth/account-link/", {"token": old},
                                        format="json").status_code, 400)
        self.assertEqual(self.anon.post("/api/v1/auth/account-link/", {"token": new},
                                        format="json").status_code, 200)

    def test_only_invited_accounts_can_be_reinvited(self):
        res = self.client.post(f"/api/v1/users/{self.admin.pk}/invite/")
        self.assertEqual(res.status_code, 400)

    def test_expired_invite(self):
        self.invite()
        token = link_token(mail.outbox[0])
        AccountToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        res = self.anon.post("/api/v1/auth/account-link/", {"token": token}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("expired", str(res.content))

    def test_invite_or_password_not_both(self):
        res = self.invite(password=PASSWORD)
        self.assertEqual(res.status_code, 400)
        res = self.client.post("/api/v1/users/", {"email": "x@example.edu", "role": Role.STUDENT},
                               format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("password", res.json()["error"]["detail"])

    def test_creating_with_a_password_still_works_and_sends_nothing(self):
        res = self.client.post("/api/v1/users/", {
            "email": "pw@example.edu", "role": Role.INSTRUCTOR, "password": PASSWORD}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()["status"], AccountStatus.ACTIVE)
        self.assertEqual(mail.outbox, [])

    def test_only_admins_invite(self):
        student = User.objects.create_user(email="s@example.edu", password=PASSWORD)
        client = APIClient()
        client.force_authenticate(user=student)
        self.assertEqual(client.post(f"/api/v1/users/{student.pk}/invite/").status_code, 403)

    # -- password reset ----------------------------------------------------

    def test_password_reset(self):
        user = User.objects.create_user(email="sam@example.edu", password=PASSWORD, first_name="Sam")
        res = self.anon.post("/api/v1/auth/password-reset/", {"email": "SAM@example.edu"},
                             format="json")
        self.assertEqual(res.status_code, 200)
        message = mail.outbox[0]
        self.assertIn("https://lab.example.edu/reset-password?token=", message.body)
        token = link_token(message)
        self.assertEqual(self.anon.post("/api/v1/auth/account-link/", {"token": token},
                                        format="json").json()["purpose"], "password_reset")
        res = self.anon.post("/api/v1/auth/account-link/password/",
                             {"token": token, "password": NEW_PASSWORD}, format="json")
        self.assertEqual(res.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password(NEW_PASSWORD))

    def test_reset_says_the_same_for_unknown_and_inactive_accounts(self):
        User.objects.create_user(email="gone@example.edu", password=PASSWORD,
                                 status=AccountStatus.SUSPENDED)
        known = self.anon.post("/api/v1/auth/password-reset/", {"email": "admin@example.edu"},
                               format="json")
        for email in ("nobody@example.edu", "gone@example.edu"):
            res = self.anon.post("/api/v1/auth/password-reset/", {"email": email}, format="json")
            self.assertEqual((res.status_code, res.json()), (known.status_code, known.json()))
        self.assertEqual([m.to for m in mail.outbox], [["admin@example.edu"]])

    def test_a_reset_link_dies_with_a_suspension(self):
        user = User.objects.create_user(email="sam@example.edu", password=PASSWORD)
        self.anon.post("/api/v1/auth/password-reset/", {"email": user.email}, format="json")
        token = link_token(mail.outbox[0])
        user.status = AccountStatus.SUSPENDED
        user.save()
        res = self.anon.post("/api/v1/auth/account-link/password/",
                             {"token": token, "password": NEW_PASSWORD}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_reset_requests_are_throttled(self):
        codes = [self.anon.post("/api/v1/auth/password-reset/", {"email": "x@example.edu"},
                                format="json").status_code for _ in range(6)]
        self.assertEqual(codes[:5], [200] * 5)
        self.assertEqual(codes[5], 429)

    # -- admin email page ----------------------------------------------------

    def test_mail_status_and_test_email(self):
        res = self.client.post("/api/v1/mail/test/", {}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(mail.outbox[0].to, ["admin@example.edu"])
        status = self.client.get("/api/v1/mail/").json()
        self.assertEqual(status["settings"]["frontend_url"], "https://lab.example.edu")
        self.assertNotIn("password", str(status["settings"]).lower())
        self.assertEqual(status["recent"][0]["kind"], "test")
        self.assertEqual(status["recent"][0]["status"], "sent")

    def test_a_failed_send_is_logged(self):
        with override_settings(EMAIL_BACKEND="apps.accounts.tests.test_email_links.FailingBackend"):
            # Not the in-memory backend: force a synchronous send for the test.
            with override_settings(EMAIL_SEND_ASYNC=False):
                res = self.client.post("/api/v1/mail/test/", {}, format="json")
        self.assertEqual(res.json()["status"], "failed")
        self.assertIn("ConnectionRefusedError", res.json()["error"])

    def test_mail_page_is_admin_only(self):
        student = User.objects.create_user(email="s@example.edu", password=PASSWORD)
        client = APIClient()
        client.force_authenticate(user=student)
        self.assertEqual(client.get("/api/v1/mail/").status_code, 403)
        self.assertEqual(client.post("/api/v1/mail/test/", {}).status_code, 403)


class FailingBackend:
    """A mail backend whose server refuses the connection."""

    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        raise ConnectionRefusedError("[Errno 111] Connection refused")

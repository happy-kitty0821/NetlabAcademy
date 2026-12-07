"""
apps.accounts.tests.test_credentials
------------------------------------
Administrators change another person's sign-in email or password, or
email them a reset link.
"""

from __future__ import annotations

from datetime import timedelta

from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AccountStatus, AccountToken, Role, TokenPurpose, User

PASSWORD = "Str0ng-Lab-Passw0rd!"
NEW_PASSWORD = "An0ther-Good-Passw0rd"


@override_settings(FRONTEND_URL="https://lab.example.edu")
class CredentialsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(email="admin@example.edu", password=PASSWORD, role=Role.ADMIN,
                                              first_name="Ada", last_name="Admin")
        self.user = User.objects.create_user(email="sam@example.edu", password=PASSWORD, first_name="Sam")
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.url = f"/api/v1/users/{self.user.pk}/credentials/"

    def post(self, **body):
        return self.client.post(self.url, body, format="json")

    def sign_in(self, email, password):
        return APIClient().post("/api/v1/auth/token/", {"email": email, "password": password}, format="json")

    def test_new_password_signs_out_and_notifies_without_the_password(self):
        token = self.sign_in("sam@example.edu", PASSWORD).data["access"]
        res = self.post(password=NEW_PASSWORD)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["notified"], ["sam@example.edu"])
        self.assertEqual(self.sign_in("sam@example.edu", NEW_PASSWORD).status_code, 200)
        self.assertEqual(self.sign_in("sam@example.edu", PASSWORD).status_code, 401)
        old = APIClient()
        old.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(old.get("/api/v1/auth/me/").status_code, 401)
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn(NEW_PASSWORD, mail.outbox[0].body)
        self.assertIn("https://lab.example.edu/forgot-password", mail.outbox[0].body)

    def test_new_email_tells_both_addresses(self):
        res = self.post(email="Sam.New@Example.edu")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["email"], "Sam.New@example.edu")
        self.assertEqual(self.sign_in("Sam.New@example.edu", PASSWORD).status_code, 200)
        self.assertEqual(self.sign_in("sam@example.edu", PASSWORD).status_code, 401)
        self.assertEqual([m.to for m in mail.outbox], [["Sam.New@example.edu"], ["sam@example.edu"]])
        self.assertIn("no longer signs in", mail.outbox[1].body)

    def test_no_email_when_asked_not_to(self):
        self.post(email="quiet@example.edu", notify=False)
        self.assertEqual(mail.outbox, [])

    def test_email_taken_weak_password_or_nothing(self):
        User.objects.create_user(email="taken@example.edu", password=PASSWORD)
        cases = [({"email": "TAKEN@example.edu"}, "email"), ({"password": "short"}, "password"),
                 ({"email": "not-an-email"}, "email")]
        for body, field in cases:
            with self.subTest(body=body):
                res = self.post(**body)
                self.assertEqual(res.status_code, 400)
                self.assertIn(field, res.data["error"]["detail"])
        res = self.post()
        self.assertEqual(res.status_code, 400)
        self.assertIn("new email or a new password", res.data["error"]["message"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "sam@example.edu")

    def test_password_activates_an_invited_account_and_voids_its_link(self):
        invited = User.objects.create_user(email="new@example.edu")
        invited.status = AccountStatus.INVITED
        invited.set_unusable_password()
        invited.save()
        AccountToken.objects.create(user=invited, purpose=TokenPurpose.INVITE, token_hash="x" * 64,
                                    expires_at=timezone.now() + timedelta(days=1))
        res = self.client.post(f"/api/v1/users/{invited.pk}/credentials/", {"password": NEW_PASSWORD},
                               format="json")
        self.assertEqual(res.data["status"], "active")
        self.assertFalse(AccountToken.objects.filter(user=invited, used_at__isnull=True).exists())

    def test_own_password_not_here_but_own_email_is_fine(self):
        url = f"/api/v1/users/{self.admin.pk}/credentials/"
        res = self.client.post(url, {"password": NEW_PASSWORD}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("password", res.data["error"]["detail"])
        res = self.client.post(url, {"email": "ada@example.edu", "notify": False}, format="json")
        self.assertEqual(res.status_code, 200)

    def test_reset_link(self):
        res = self.client.post(f"/api/v1/users/{self.user.pk}/reset-link/")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(mail.outbox[0].to, ["sam@example.edu"])
        self.assertIn("https://lab.example.edu/reset-password?token=", mail.outbox[0].body)
        self.user.status = AccountStatus.SUSPENDED
        self.user.save()
        self.assertEqual(self.client.post(f"/api/v1/users/{self.user.pk}/reset-link/").status_code, 400)

    def test_admins_only(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        self.assertEqual(client.post(self.url, {"password": NEW_PASSWORD}, format="json").status_code, 403)
        self.assertEqual(client.post(f"/api/v1/users/{self.user.pk}/reset-link/").status_code, 403)

"""
apps.accounts.tokens
~~~~~~~~~~~~~~~~~~~~
One-time email links: invitations and password resets.

* ``invite(user)``: an administrator created *user* as "invited"; email a
  link to set a password.  Accepting it sets the password and activates
  the account.
* ``request_reset(email)``: email an active account a link to choose a new
  password.  Says nothing about whether the account exists.
* ``send_reset(user)``: the same, sent by an administrator for *user*.
* ``check(token)`` / ``use(token, password)``: the link pages.
* ``void(user)``: every unused link of *user* stops working (its email or
  password was changed by an administrator).

A token is 32 random bytes; only its SHA-256 hash is stored.  It works
once, expires (invites after 7 days, resets after 1 hour), and a new link
of the same kind replaces the older ones.  Setting a password through a
link uses up every other link of that account and signs it out
everywhere (tokens carry a hash of the password).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Optional

from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.utils import timezone

from apps.mailer.models import EmailKind
from apps.mailer.service import frontend_link, send_email

from .models import AccountStatus, AccountToken, Role, TokenPurpose, User

INVITE_DAYS = 7
RESET_MINUTES = 60

_PATHS = {TokenPurpose.INVITE: "/accept-invite", TokenPurpose.PASSWORD_RESET: "/reset-password"}
# The account status each kind of link works for.
_STATUS = {TokenPurpose.INVITE: AccountStatus.INVITED,
           TokenPurpose.PASSWORD_RESET: AccountStatus.ACTIVE}


class TokenError(Exception):
    """The link is unknown, used, expired, or no longer fits the account."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _issue(user: User, purpose: str, lifetime: timedelta) -> str:
    """A new link token for *user*; older unused ones of that kind stop working."""
    now = timezone.now()
    AccountToken.objects.filter(user=user, purpose=purpose, used_at__isnull=True).update(used_at=now)
    token = secrets.token_urlsafe(32)
    AccountToken.objects.create(user=user, purpose=purpose, token_hash=_hash(token),
                                expires_at=now + lifetime)
    return token


def _link(purpose: str, token: str) -> str:
    return frontend_link(f"{_PATHS[purpose]}?token={token}")


def invite(user: User, invited_by: Optional[User] = None):
    """Email *user* (status invited) a link to set a password; returns the email log row."""
    token = _issue(user, TokenPurpose.INVITE, timedelta(days=INVITE_DAYS))
    role = {Role.ADMIN: "an administrator", Role.INSTRUCTOR: "an instructor"}.get(user.role, "a student")
    return send_email(
        EmailKind.INVITE, user.email, "You're invited to NetLab Academy", "invite",
        {"first_name": user.first_name, "email": user.email, "role": role,
         "invited_by": (invited_by.full_name or invited_by.email) if invited_by else "",
         "link": _link(TokenPurpose.INVITE, token), "valid_days": INVITE_DAYS},
        user=user,
    )


def request_reset(email: str) -> None:
    """Email a reset link if *email* belongs to an active account (silently nothing otherwise)."""
    user = User.objects.filter(email__iexact=email.strip(), status=AccountStatus.ACTIVE).first()
    if user is not None:
        send_reset(user)


def send_reset(user: User):
    """Email active *user* a password reset link; returns the email log row."""
    token = _issue(user, TokenPurpose.PASSWORD_RESET, timedelta(minutes=RESET_MINUTES))
    return send_email(
        EmailKind.PASSWORD_RESET, user.email, "Reset your NetLab Academy password",
        "password_reset",
        {"first_name": user.first_name, "email": user.email,
         "link": _link(TokenPurpose.PASSWORD_RESET, token), "valid_minutes": RESET_MINUTES},
        user=user,
    )


def check(token: str) -> AccountToken:
    """The link *token* opens, or TokenError."""
    row = (AccountToken.objects.select_related("user")
           .filter(token_hash=_hash(token or "")).first())
    if row is None or row.used_at is not None:
        raise TokenError("This link has already been used or is not valid.")
    if row.expires_at <= timezone.now():
        raise TokenError("This link has expired. Ask for a new one.")
    if row.user.status != _STATUS[row.purpose]:
        raise TokenError("This link no longer applies to the account.")
    return row


def use(token: str, password: str) -> User:
    """
    Set the account's password through link *token* (an invite also
    activates the account).  Raises TokenError, or Django's
    ValidationError for a weak password.
    """
    with transaction.atomic():
        row = check(token)
        user = User.objects.select_for_update().get(pk=row.user_id)
        validate_password(password, user)
        user.set_password(password)
        fields = ["password"]
        if row.purpose == TokenPurpose.INVITE:
            user.status = AccountStatus.ACTIVE
            fields.append("status")
        user.save(update_fields=fields)
        AccountToken.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
    return user


def void(user: User) -> None:
    """Every unused link of *user* stops working."""
    AccountToken.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())

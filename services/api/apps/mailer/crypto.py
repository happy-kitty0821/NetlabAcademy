"""
apps.mailer.crypto
~~~~~~~~~~~~~~~~~~
Encrypt the SMTP password saved in the database.

Fernet (AES-128-CBC + HMAC-SHA256) with a key derived from ``SECRET_KEY``:
a copy of the database alone does not reveal the password.  If
``SECRET_KEY`` changes, the saved password can no longer be read and has
to be entered again on the Email page.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet() -> Fernet:
    digest = hashlib.sha256(b"netlab-mail-password:" + settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode() if text else ""


def decrypt(token: str) -> Optional[str]:
    """The password, "" for none, or None when it can't be read (SECRET_KEY changed)."""
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return None

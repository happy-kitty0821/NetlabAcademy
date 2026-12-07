"""
apps.mailer.service
~~~~~~~~~~~~~~~~~~~
Send one templated email and log it.

``send_email`` renders ``mailer/<template>.txt`` and ``.html`` with the
context, records an :class:`OutgoingEmail` and hands the message to the
mail server: the one saved on the admin Email page (:class:`MailServer`)
when it is turned on, otherwise the ``EMAIL_*`` settings from ``.env``.  It sends from
one background thread, one email after another, so a slow mail server
never holds up the request and a bulk import does not open hundreds of
connections at once; the log row moves from queued to sent or failed.  With the test runner's
in-memory backend it sends straight away.
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import Optional

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import close_old_connections, transaction
from django.template.loader import render_to_string
from django.utils import timezone

from . import crypto
from .models import EmailStatus, MailServer, OutgoingEmail, SmtpSecurity

log = logging.getLogger(__name__)

SITE_NAME = "NetLab Academy"


# Seconds to wait for the saved SMTP server before giving up on an email.
SMTP_TIMEOUT = 20


def _env_status() -> dict:
    """The mail set-up in .env (no secrets)."""
    backend = settings.EMAIL_BACKEND
    smtp = backend.endswith("smtp.EmailBackend")
    if smtp:
        configured = bool(settings.EMAIL_HOST)
        mode = "smtp"
    elif backend.endswith("console.EmailBackend"):
        configured, mode = False, "console"
    elif backend.endswith("locmem.EmailBackend"):
        configured, mode = False, "memory"
    else:
        configured, mode = True, "other"
    return {
        "mode": mode,
        "configured": configured,
        "backend": backend.rsplit(".", 2)[-2] if "." in backend else backend,
        "host": settings.EMAIL_HOST if smtp else "",
        "port": settings.EMAIL_PORT if smtp else None,
        "username": settings.EMAIL_HOST_USER if smtp else "",
        "use_tls": bool(getattr(settings, "EMAIL_USE_TLS", False)) if smtp else False,
        "use_ssl": bool(getattr(settings, "EMAIL_USE_SSL", False)) if smtp else False,
        "from_email": settings.DEFAULT_FROM_EMAIL,
    }


def saved_status(server: Optional[MailServer]) -> Optional[dict]:
    """The server saved on the Email page (no password), or None."""
    if server is None:
        return None
    return {
        "enabled": server.enabled,
        "host": server.host,
        "port": server.port,
        "username": server.username,
        "has_password": bool(server.password_encrypted),
        # Saved with another SECRET_KEY: it has to be entered again.
        "password_unreadable": crypto.decrypt(server.password_encrypted) is None,
        "security": server.security,
        "from_email": server.from_email,
        "updated_at": server.updated_at.isoformat(),
        "updated_by": (server.updated_by.full_name or server.updated_by.email) if server.updated_by else "",
    }


def _active_server() -> Optional[MailServer]:
    server = MailServer.saved()
    return server if server is not None and server.enabled and server.host else None


def email_status() -> dict:
    """How email is set up, for the admin page (no secrets): what is used now, the saved server and .env."""
    env = _env_status()
    server = MailServer.saved()
    active = _active_server()
    if active is None:
        current = {**env, "source": "env"}
    else:
        current = {
            "mode": "smtp", "configured": True, "backend": "smtp", "source": "database",
            "host": active.host, "port": active.port, "username": active.username,
            "use_tls": active.security == SmtpSecurity.STARTTLS,
            "use_ssl": active.security == SmtpSecurity.SSL,
            "from_email": active.from_email or settings.DEFAULT_FROM_EMAIL,
        }
    return {**current, "frontend_url": settings.FRONTEND_URL,
            "saved": saved_status(server), "env": env}


def _delivery() -> tuple[object, str]:
    """(connection or None for the .env backend, from address) for a new email."""
    server = _active_server()
    if server is None:
        return None, settings.DEFAULT_FROM_EMAIL
    from_email = server.from_email or settings.DEFAULT_FROM_EMAIL
    if "locmem" in settings.EMAIL_BACKEND:
        return None, from_email     # the test runner: never reach a real server
    connection = get_connection(
        "django.core.mail.backends.smtp.EmailBackend",
        host=server.host, port=server.port,
        username=server.username, password=crypto.decrypt(server.password_encrypted) or "",
        use_tls=server.security == SmtpSecurity.STARTTLS,
        use_ssl=server.security == SmtpSecurity.SSL,
        timeout=SMTP_TIMEOUT, fail_silently=False,
    )
    return connection, from_email


def frontend_link(path: str) -> str:
    """An absolute link into the web app (``FRONTEND_URL`` + *path*)."""
    return settings.FRONTEND_URL.rstrip("/") + path


def send_email(kind: str, to: str, subject: str, template: str, context: dict,
               user=None, reply_to: Optional[list[str]] = None) -> OutgoingEmail:
    """Render and send one email; returns its log row (queued, sent or failed)."""
    context = {"site_name": SITE_NAME, **context}
    text = render_to_string(f"mailer/{template}.txt", context)
    html = render_to_string(f"mailer/{template}.html", context)
    row = OutgoingEmail.objects.create(kind=kind, to=to, subject=subject, user=user)
    connection, from_email = _delivery()
    message = EmailMultiAlternatives(subject=subject, body=text, from_email=from_email, to=[to],
                                     reply_to=reply_to, connection=connection)
    message.attach_alternative(html, "text/html")
    if _send_async():
        # After the commit, so the thread sees the log row it updates.
        transaction.on_commit(lambda: _enqueue(row.pk, message))
    else:
        _deliver(row.pk, message, False)
        row.refresh_from_db()
    return row


_outbox: "queue.Queue[tuple]" = queue.Queue()
_worker: Optional[threading.Thread] = None
_worker_lock = threading.Lock()


def _enqueue(row_id, message: EmailMultiAlternatives) -> None:
    """Queue *message* for the sending thread, starting it if needed."""
    global _worker
    _outbox.put((row_id, message))
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_send_queued, name="mailer", daemon=True)
            _worker.start()


def _send_queued() -> None:
    while True:
        row_id, message = _outbox.get()
        try:
            _deliver(row_id, message, True)
        except Exception:               # never let one email stop the rest
            log.exception("Email %s could not be recorded", row_id)
        finally:
            _outbox.task_done()


def _send_async() -> bool:
    if "locmem" in settings.EMAIL_BACKEND:
        return False        # the test runner: deliver now, so tests see it
    return bool(getattr(settings, "EMAIL_SEND_ASYNC", True))


def _deliver(row_id, message: EmailMultiAlternatives, background: bool) -> None:
    """Hand *message* to the mail backend and record what happened."""
    error: Optional[str] = None
    try:
        message.send(fail_silently=False)
    except Exception as exc:          # SMTP refused, unreachable, bad login…
        error = f"{type(exc).__name__}: {exc}"[:500]
        log.warning("Email %s to %s failed: %s", row_id, message.to, error)
    try:
        OutgoingEmail.objects.filter(pk=row_id).update(
            status=EmailStatus.FAILED if error else EmailStatus.SENT,
            error=error or "",
            sent_at=None if error else timezone.now(),
        )
    finally:
        if background:
            close_old_connections()     # this thread's own database connection

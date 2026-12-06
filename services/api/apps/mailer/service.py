"""
apps.mailer.service
~~~~~~~~~~~~~~~~~~~
Send one templated email and log it.

``send_email`` renders ``mailer/<template>.txt`` and ``.html`` with the
context, records an :class:`OutgoingEmail` and hands the message to the
configured backend (``EMAIL_*`` settings, from ``.env``).  It sends from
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
from django.core.mail import EmailMultiAlternatives
from django.db import close_old_connections, transaction
from django.template.loader import render_to_string
from django.utils import timezone

from .models import EmailStatus, OutgoingEmail

log = logging.getLogger(__name__)

SITE_NAME = "NetLab Academy"


def email_status() -> dict:
    """How email is set up, for the admin page (no secrets)."""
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
        "use_tls": bool(getattr(settings, "EMAIL_USE_TLS", False)) if smtp else False,
        "from_email": settings.DEFAULT_FROM_EMAIL,
        "frontend_url": settings.FRONTEND_URL,
    }


def frontend_link(path: str) -> str:
    """An absolute link into the web app (``FRONTEND_URL`` + *path*)."""
    return settings.FRONTEND_URL.rstrip("/") + path


def send_email(kind: str, to: str, subject: str, template: str, context: dict,
               user=None) -> OutgoingEmail:
    """Render and send one email; returns its log row (queued, sent or failed)."""
    context = {"site_name": SITE_NAME, **context}
    text = render_to_string(f"mailer/{template}.txt", context)
    html = render_to_string(f"mailer/{template}.html", context)
    row = OutgoingEmail.objects.create(kind=kind, to=to, subject=subject, user=user)
    message = EmailMultiAlternatives(subject=subject, body=text,
                                     from_email=settings.DEFAULT_FROM_EMAIL, to=[to])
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

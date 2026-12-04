"""
apps.notifications.services
~~~~~~~~~~~~~~~~~~~~~~~~~~~
``notify()`` is the one way to create notifications.

    notify(students, kind=NotificationKind.ASSIGNMENT_PUBLISHED,
           title=f"New assignment: {a.title}", link=..., actor=request.user)

The actor never gets a notification about their own action.  With
``group_key``, a recipient's existing *unread* notification with that key is
updated instead and moved to the top; ``count`` is the number of different
actors it covers (the same student turning in twice still counts once), and
``title`` may be a function of it: ``lambda n: f"{n} students turned in Lab 3"``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from django.db import transaction
from django.utils import timezone

from .models import Notification

Title = str | Callable[[int], str]


def _title(title: Title, count: int) -> str:
    return (title(count) if callable(title) else title)[:200]


def notify(recipients: Iterable, *, kind: str, title: Title, body: str = "", link: str = "",
           actor=None, group_key: str = "") -> int:
    """Notify each recipient (users or user ids); returns how many were notified."""
    ids = []
    for r in recipients:
        pk = getattr(r, "pk", r)
        if pk is not None and pk not in ids and (actor is None or pk != actor.pk):
            ids.append(pk)
    if not ids:
        return 0
    now = timezone.now()
    body, link = body[:500], link[:300]

    with transaction.atomic():
        grouped = {}
        if group_key:
            grouped = {
                n.recipient_id: n
                for n in Notification.objects.select_for_update().filter(
                    recipient_id__in=ids, group_key=group_key, read_at__isnull=True)
            }
            for n in grouped.values():  # locked above
                if actor is not None and str(actor.pk) not in n.actor_ids:
                    n.actor_ids = [*n.actor_ids, str(actor.pk)]
                n.count = max(len(n.actor_ids), 1)
                n.title = _title(title, n.count)
                n.body, n.link, n.actor, n.created_at = body, link, actor, now
                n.save(update_fields=[
                    "count", "actor_ids", "title", "body", "link", "actor", "created_at"])
        first_actors = [str(actor.pk)] if group_key and actor is not None else []
        Notification.objects.bulk_create([
            Notification(recipient_id=pk, kind=kind, title=_title(title, 1), body=body, link=link,
                         actor=actor, group_key=group_key, actor_ids=first_actors, created_at=now)
            for pk in ids if pk not in grouped
        ])
    return len(ids)

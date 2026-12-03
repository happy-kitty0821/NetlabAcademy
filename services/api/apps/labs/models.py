"""
apps.labs.models
~~~~~~~~~~~~~~~~~
Domain models for the labs app.

``Lab`` is the persisted snapshot of a user's React Flow workspace canvas.
The ``topology`` field stores the raw canvas document — ``{nodes, edges}`` —
exactly as drawn by the user (positions included). It is intentionally not
the lossy simulator ``TopologyDocument`` produced by
``convertFlowToTopology``: persistence keeps the full canvas so opening a
saved lab restores the editor pixel-for-pixel, and a simulation session is
reconstructed from the canvas at run time.
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class LabVisibility(models.TextChoices):
    """Who besides the owner can see a lab."""
    PRIVATE = "private", "Private"
    # Every signed-in user can open it and make their own copy.
    PUBLIC = "public", "Shared"


class LabQuerySet(models.QuerySet):
    def visible_to(self, user) -> "LabQuerySet":
        """Labs ``user`` may open: their own and every shared lab."""
        return self.filter(Q(owner=user) | Q(visibility=LabVisibility.PUBLIC))


class Lab(models.Model):
    """
    A saved lab.

    Only the owner can change or delete a lab. A lab is private to its owner
    until they share it (``visibility = public``); then every signed-in user
    can open it and copy it. Admins can also unshare or delete a shared lab.

    A copy is a new lab owned by whoever made it, with ``parent`` pointing at
    the lab it came from. The copy is independent: editing it never touches
    the parent, and later changes to the parent do not reach the copy.

    The ``topology`` JSON field holds the React Flow canvas document shaped
    as ``{"nodes": [...], "edges": [...]}`` (see the frontend ``convertFlowToTopology``
    helper for the relationship to the simulator topology document).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="labs",
    )
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    # React Flow canvas document: {"nodes": [...], "edges": [...]}
    topology = models.JSONField(default=dict)
    visibility = models.CharField(
        max_length=16,
        choices=LabVisibility.choices,
        default=LabVisibility.PRIVATE,
        db_index=True,
    )
    # The lab this one was copied from.  Deleting the parent keeps the copy.
    parent = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="copies",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = LabQuerySet.as_manager()

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.name

    @property
    def is_shared(self) -> bool:
        return self.visibility == LabVisibility.PUBLIC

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
        """
        Labs ``user`` may open: their own, every shared lab, and students'
        assignment labs in courses ``user`` teaches or co-teaches (every course
        for admins).
        """
        from apps.courses.models import taught_by  # local: labs.models stays free of a courses import
        visible = Q(owner=user) | Q(visibility=LabVisibility.PUBLIC)
        if getattr(user, "role", None) == "admin":
            visible |= Q(assignment_submission__isnull=False)
        else:
            visible |= taught_by(user, "assignment_submission__assignment__course__")
        return self.filter(visible)


# How deep folders may nest (a folder at the top is at depth 1).
MAX_FOLDER_DEPTH = 8


class LabFolder(models.Model):
    """
    A folder in a user's own labs, like a directory: it holds labs and other
    folders.  Folders are private to their owner and only organise the
    owner's view; sharing and copying ignore them (a copy starts at the top).

    Deleting a folder through the API moves what it holds up to its parent
    (see ``LabFolderDetailView``); it never deletes labs.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="lab_folders",
    )
    name = models.CharField(max_length=100)
    # None: at the top of "My labs".
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="children",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.name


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
    # Where the owner keeps it; None: at the top of "My labs".
    folder = models.ForeignKey(
        LabFolder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="labs",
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


class UsageSample(models.Model):
    """
    How busy the server was at one moment, saved by the
    main API every minute (services/system_usage.py) for the administrators' Live labs
    charts.  Rows older than USAGE_KEEP_DAYS are deleted as new ones come.
    """
    at = models.DateTimeField(db_index=True)
    labs = models.PositiveIntegerField(default=0)
    people = models.PositiveIntegerField(default=0)
    idle_labs = models.PositiveIntegerField(default=0)
    devices = models.PositiveIntegerField(default=0)
    # The whole machine: CPU percent of all cores, memory in use.
    cpu_percent = models.FloatField(default=0)
    memory_percent = models.FloatField(default=0)
    memory_used = models.BigIntegerField(default=0)
    memory_total = models.BigIntegerField(default=0)
    # The API's own processes together: CPU percent of one core, memory.
    api_cpu_percent = models.FloatField(default=0)
    api_memory = models.BigIntegerField(default=0)
    # Each process: [{role, index, up, labs, cpu_percent, memory}].
    processes = models.JSONField(default=list)

    class Meta:
        ordering = ["-at"]

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.at:%Y-%m-%d %H:%M} {self.labs} labs, CPU {self.cpu_percent}%"

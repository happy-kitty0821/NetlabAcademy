"""
apps.labs.serializers
~~~~~~~~~~~~~~~~~~~~~
DRF serializers for the labs / simulation API.
"""

from __future__ import annotations

from django.core.exceptions import ObjectDoesNotExist
from rest_framework import serializers
from simulator_core.startup import MAX_CONFIG_TEXT

from .models import MAX_FOLDER_DEPTH, Lab, LabFolder


class InterfaceSpecSerializer(serializers.Serializer):
    """One interface on a device in the topology document."""
    name = serializers.CharField(max_length=64)
    mac_seed = serializers.IntegerField(required=False)
    ip = serializers.CharField(required=False, allow_blank=True)
    gateway = serializers.CharField(required=False, allow_blank=True)
    # A PC's DNS server (the first interface of a host).
    dns = serializers.CharField(required=False, allow_blank=True)
    # Optional admin state.  Omitted: routers start shut down unless the
    # interface has an IP (IOS default); everything else starts enabled.
    shutdown = serializers.BooleanField(required=False)


class NodeSpecSerializer(serializers.Serializer):
    """One node (device) in the topology document."""
    id = serializers.CharField(max_length=64)
    model = serializers.ChoiceField(choices=["host", "switch", "router"])
    hostname = serializers.CharField(max_length=128, required=False)
    catalogId = serializers.CharField(max_length=64, required=False, allow_blank=True)
    interfaces = InterfaceSpecSerializer(many=True)
    # What the device kept from the last run (simulator_core.startup):
    # startup-config, VLAN database, configuration register, server services.
    config = serializers.JSONField(required=False)
    # A PC that got its address by DHCP asks for one again at start.
    dhcp = serializers.BooleanField(required=False)
    # A hub's size (generic-hub): 4, 8 or 16 ports.
    ports = serializers.ChoiceField(choices=[4, 8, 16], required=False)

    def validate_config(self, value):
        if value is None:
            return value
        if not isinstance(value, dict):
            raise serializers.ValidationError("Expected an object.")
        text = value.get("startup_config")
        if text is not None and (not isinstance(text, str) or len(text) > MAX_CONFIG_TEXT):
            raise serializers.ValidationError(
                f"startup_config must be text of at most {MAX_CONFIG_TEXT} characters.")
        return value


class LinkSpecSerializer(serializers.Serializer):
    """One link between two device interfaces."""
    id = serializers.CharField(max_length=64)
    device_a = serializers.CharField(max_length=64)
    interface_a = serializers.CharField(max_length=64)
    device_b = serializers.CharField(max_length=64)
    interface_b = serializers.CharField(max_length=64)


class TopologyDocumentSerializer(serializers.Serializer):
    """The full topology document submitted to create a simulation session."""
    nodes = NodeSpecSerializer(many=True, min_length=1)
    links = LinkSpecSerializer(many=True, required=False, default=list)


class PingRequestSerializer(serializers.Serializer):
    """Request body for issuing a ping from a device."""
    device_id = serializers.CharField(max_length=64)
    target_ip = serializers.CharField(max_length=45)
    count = serializers.IntegerField(min_value=1, max_value=100, default=4)


# ── Lab persistence ────────────────────────────────────────────────────────────


def _topology_dict(obj: Lab) -> dict:
    """Return the topology as a dict, tolerating a non-dict (e.g. list).

    ``JSONField(default=dict)`` normally yields a dict, but legacy or
    malformed rows could store another JSON type; guard those cases so a
    broken row never raises in the list view.
    """
    topology = obj.topology
    return topology if isinstance(topology, dict) else {}


def assignment_submission(lab: Lab):
    """The assignment submission ``lab`` is a student's work for, or ``None``."""
    try:
        return lab.assignment_submission
    except ObjectDoesNotExist:
        return None


class _LabMetaMixin(serializers.Serializer):
    """Owner, sharing and copy details shared by the lab serializers.

    ``is_owner`` and ``parent.available`` depend on the requesting user, so
    these serializers need ``request`` in their context (DRF generic views
    pass it).  ``copy_count`` is read from a ``copy_count`` annotation when
    the queryset has one, and counted otherwise.
    """

    owner_name = serializers.CharField(source="owner.full_name", read_only=True)
    owner_role = serializers.CharField(source="owner.role", read_only=True)
    is_owner = serializers.SerializerMethodField()
    # The owner's folder for the lab: writable on LabSerializer, read-only in
    # lists, and hidden (None) from anyone but the owner.
    folder = serializers.PrimaryKeyRelatedField(
        queryset=LabFolder.objects.none(), allow_null=True, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        user = self._user()
        if user is not None and user.is_authenticated and "folder" in self.fields                 and not self.fields["folder"].read_only:
            # Only your own folders can hold your labs.
            self.fields["folder"].queryset = LabFolder.objects.filter(owner=user)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if "folder" in data and not self.get_is_owner(instance):
            data["folder"] = None
        return data
    parent = serializers.SerializerMethodField()
    copy_count = serializers.SerializerMethodField()
    assignment = serializers.SerializerMethodField()

    def get_assignment(self, obj: Lab):
        """The assignment this lab is a student's work for, or ``None``.

        Shown to the student and to the course's managers; ``locked`` means
        it is turned in and can't be changed.
        """
        sub = assignment_submission(obj)
        if sub is None:
            return None
        user = self._user()
        course = sub.assignment.course
        manager = bool(user and (getattr(user, "role", None) == "admin" or course.is_taught_by(user)))
        if not (user and (obj.owner_id == user.pk or manager)):
            return None
        return {
            "id": str(sub.assignment_id),
            "title": sub.assignment.title,
            "course_id": str(course.id),
            "course_name": course.name,
            "status": sub.status,
            "locked": sub.locked,
        }

    def _user(self):
        request = self.context.get("request")
        return getattr(request, "user", None)

    def get_is_owner(self, obj: Lab) -> bool:
        user = self._user()
        return bool(user and obj.owner_id == user.pk)

    def get_parent(self, obj: Lab):
        """The lab this one was copied from, or ``None``.

        ``available`` says whether the requester can still open it (it is
        theirs, or still shared).
        """
        parent = obj.parent
        if parent is None:
            return None
        user = self._user()
        return {
            "id": str(parent.id),
            "name": parent.name,
            "owner_name": parent.owner.full_name,
            "available": bool(user and (parent.owner_id == user.pk or parent.is_shared)),
        }

    def get_copy_count(self, obj: Lab) -> int:
        annotated = getattr(obj, "copy_count", None)
        return annotated if annotated is not None else obj.copies.count()


class LabSerializer(_LabMetaMixin, serializers.ModelSerializer):
    """Full representation of a Lab, including the topology canvas.

    ``owner_name`` is read-only and sourced from the owner's ``full_name``
    property so the frontend can attribute a lab without a second request.
    The ``topology`` field stores the raw React Flow canvas document shaped
    as ``{"nodes": [...], "edges": [...]}``.

    ``parent_id`` (write-only, create only) records that the new lab was
    made from another one the caller can open, e.g. "Save a copy" after
    editing someone else's shared lab in the workspace.
    """

    parent_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)

    def get_assignment(self, obj: Lab):
        """As in lists, plus whether the student can turn it in (again) from the workspace."""
        data = super().get_assignment(obj)
        if data is not None:
            from apps.courses.models import turn_in_block  # apps.courses imports apps.labs

            sub = assignment_submission(obj)
            data["turn_in_block"] = turn_in_block(sub.assignment, sub)
            data["turn_ins_left"] = sub.turn_ins_left
            # The starting lab's devices (ids and names, which the student's
            # copy has anyway), so the workspace can warn before one is
            # deleted: automatic checks find devices by these ids.
            data["starter_devices"] = []
            if sub.assignment.checks:
                from apps.courses.checks import canvas_devices

                data["starter_devices"] = [
                    {"id": d["id"], "hostname": d["hostname"]}
                    for d in canvas_devices(sub.assignment.starter_topology)]
        return data

    class Meta:
        model = Lab
        fields = [
            "id",
            "name",
            "description",
            "topology",
            "visibility",
            "created_at",
            "updated_at",
            "owner_name",
            "owner_role",
            "is_owner",
            "parent",
            "parent_id",
            "copy_count",
            "folder",
            "assignment",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_parent_id(self, value):
        if self.instance is not None:
            raise serializers.ValidationError("A lab's origin can't be changed.")
        if value is None:
            return None
        user = self._user()
        parent = Lab.objects.visible_to(user).filter(pk=value).first() if user else None
        if parent is None:
            raise serializers.ValidationError("That lab doesn't exist or isn't shared.")
        return parent

    def create(self, validated_data):
        parent = validated_data.pop("parent_id", None)
        if parent is not None:
            validated_data["parent"] = parent
        return super().create(validated_data)


class LabListSerializer(_LabMetaMixin, serializers.ModelSerializer):
    """Compact lab list item: omit the topology payload, add counts.

    Keeps each entry small by excluding ``topology`` and exposing derived
    device and link counts pulled from the canvas document.
    """

    device_count = serializers.SerializerMethodField()
    link_count = serializers.SerializerMethodField()

    class Meta:
        model = Lab
        fields = [
            "id",
            "name",
            "description",
            "visibility",
            "created_at",
            "updated_at",
            "device_count",
            "link_count",
            "owner_name",
            "owner_role",
            "is_owner",
            "parent",
            "copy_count",
            "folder",
            "assignment",
        ]
        read_only_fields = fields

    def get_device_count(self, obj: Lab) -> int:
        nodes = _topology_dict(obj).get("nodes", [])
        return len(nodes) if isinstance(nodes, list) else 0

    def get_link_count(self, obj: Lab) -> int:
        edges = _topology_dict(obj).get("edges", [])
        return len(edges) if isinstance(edges, list) else 0


class LabCopySerializer(serializers.Serializer):
    """Body of ``POST .../labs/<id>/copy/``: an optional name for the copy."""

    name = serializers.CharField(max_length=200, required=False, allow_blank=True)


# ── Folders ────────────────────────────────────────────────────────────────────


class LabFolderSerializer(serializers.ModelSerializer):
    """One of the caller's folders.  ``parent`` is None at the top.

    Names are trimmed and must be unique (ignoring case) among the folders
    next to it.  A folder can't be moved inside itself or one of its own
    folders, and folders nest at most ``MAX_FOLDER_DEPTH`` deep.

    Needs ``request`` in the context: the owner is the requesting user.
    """

    parent = serializers.PrimaryKeyRelatedField(
        queryset=LabFolder.objects.none(), allow_null=True, required=False)

    class Meta:
        model = LabFolder
        fields = ["id", "name", "parent", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["parent"].queryset = LabFolder.objects.filter(owner=self._owner())

    def _owner(self):
        return self.context["request"].user

    def validate_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Give the folder a name.")
        return value

    def validate(self, attrs):
        instance = self.instance
        parent = attrs["parent"] if "parent" in attrs else (instance.parent if instance else None)
        name = attrs.get("name", instance.name if instance else "")

        # All of the owner's folders, to walk the tree in memory.
        parents = dict(LabFolder.objects.filter(owner=self._owner()).values_list("id", "parent_id"))

        if instance is not None and parent is not None:
            node = parent.id
            while node is not None:
                if node == instance.id:
                    raise serializers.ValidationError(
                        {"parent": "A folder can't go inside itself or one of its own folders."})
                node = parents.get(node)

        depth = 0                                   # depth of the new parent
        node = parent.id if parent else None
        while node is not None:
            depth += 1
            node = parents.get(node)
        height = self._height(instance.id, parents) if instance else 1
        if depth + height > MAX_FOLDER_DEPTH:
            raise serializers.ValidationError(
                {"parent": f"Folders can nest at most {MAX_FOLDER_DEPTH} deep."})

        siblings = LabFolder.objects.filter(owner=self._owner(), parent=parent, name__iexact=name)
        if instance is not None:
            siblings = siblings.exclude(pk=instance.pk)
        if siblings.exists():
            raise serializers.ValidationError({"name": "There's already a folder with that name here."})
        return attrs

    @staticmethod
    def _height(folder_id, parents: dict) -> int:
        """Levels in the subtree under (and including) ``folder_id``."""
        children: dict = {}
        for child, parent in parents.items():
            children.setdefault(parent, []).append(child)

        def walk(node) -> int:
            return 1 + max((walk(c) for c in children.get(node, [])), default=0)

        return walk(folder_id)

    def create(self, validated_data):
        return LabFolder.objects.create(owner=self._owner(), **validated_data)

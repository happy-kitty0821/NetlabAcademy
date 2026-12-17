"""
apps.exams.diagrams
~~~~~~~~~~~~~~~~~~~
A network diagram shown with a question.

The question form takes it from one of the author's labs, but a diagram is
only a picture: where each device is, its name and a short note under it, and
the cables with their port names.  Configurations, passwords and everything
else in the lab stay out, so a diagram never says more than what it shows.

    {"nodes": [{"id", "type", "label", "note", "x", "y"}],
     "links": [{"a", "b", "port_a", "port_b", "note"}],
     "ports": whether the port names are shown}

``x`` and ``y`` are the middle of a device's icon.
"""

from __future__ import annotations

from rest_framework import serializers

MAX_NODES, MAX_LINKS = 60, 150


def for_student(diagram: dict) -> dict | None:
    """The diagram as a student gets it: port names that aren't shown aren't sent either."""
    if not diagram or diagram["ports"]:
        return diagram or None
    return {**diagram, "links": [{**link, "port_a": "", "port_b": ""} for link in diagram["links"]]}


class NodeSerializer(serializers.Serializer):
    id = serializers.CharField(max_length=60)
    # What it is drawn as: a device of the workspace's palette ("cisco-2911").
    type = serializers.RegexField(r"^[a-z0-9-]{1,40}$")
    label = serializers.CharField(max_length=40, allow_blank=True)
    note = serializers.CharField(max_length=60, allow_blank=True, default="")
    x = serializers.IntegerField(min_value=-20000, max_value=20000)
    y = serializers.IntegerField(min_value=-20000, max_value=20000)


class LinkSerializer(serializers.Serializer):
    a = serializers.CharField(max_length=60)
    b = serializers.CharField(max_length=60)
    port_a = serializers.CharField(max_length=30, allow_blank=True, default="")
    port_b = serializers.CharField(max_length=30, allow_blank=True, default="")
    note = serializers.CharField(max_length=60, allow_blank=True, default="")


class DiagramSerializer(serializers.Serializer):
    nodes = NodeSerializer(many=True, max_length=MAX_NODES)
    links = LinkSerializer(many=True, max_length=MAX_LINKS)
    ports = serializers.BooleanField(default=True)

    def validate(self, data):
        ids = [n["id"] for n in data["nodes"]]
        if not ids:
            raise serializers.ValidationError("The diagram has no devices.")
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError("Two devices of the diagram have the same id.")
        if any(link[end] not in ids for link in data["links"] for end in ("a", "b")):
            raise serializers.ValidationError("A cable of the diagram goes to a device that isn't in it.")
        # Plain JSON, with the lab's device ids replaced: they mean nothing here.
        new = {old: f"n{i}" for i, old in enumerate(ids, start=1)}
        return {
            "nodes": [{**n, "id": new[n["id"]]} for n in data["nodes"]],
            "links": [{**link, "a": new[link["a"]], "b": new[link["b"]]} for link in data["links"]],
            "ports": data["ports"],
        }

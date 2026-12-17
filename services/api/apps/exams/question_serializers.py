"""
apps.exams.question_serializers
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Questions as instructors see and write them, answers included.  Students
never get anything from here; see ``attempt_views``.
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from apps.accounts.models import Role
from apps.courses.serializers import PersonSerializer

from . import kinds, labs
from .blueprints import TRACK_IDS, is_domain
from .models import Question, QuestionKind, QuestionStatus, QuestionVersion

MIN_OPTIONS, MAX_OPTIONS = 2, 10
CONTENT_FIELDS = ("kind", "prompt", "exhibit", "options", "answer", "config", "starting_lab",
                  "explanation", "shuffle")


def can_edit(user, question: Question) -> bool:
    return user.role == Role.ADMIN or question.author_id == user.pk


class OptionSerializer(serializers.Serializer):
    id = serializers.CharField(required=False, allow_blank=True, max_length=12)
    # Only a fill-in field can go without (kinds.py checks that).
    text = serializers.CharField(max_length=1000, allow_blank=True)
    correct = serializers.BooleanField(default=False)
    # Drag and drop: the number of the target it goes to, from 0; empty when it goes nowhere.
    target = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    # Fill in the blank.
    accept = serializers.ListField(
        child=serializers.CharField(max_length=kinds.MAX_TYPED, allow_blank=True), required=False, max_length=50)
    type = serializers.ChoiceField(choices=kinds.FIELD_TYPES, required=False)
    tolerance = serializers.FloatField(required=False, min_value=0, max_value=1e12)
    unit = serializers.CharField(required=False, allow_blank=True, max_length=20)


class TargetSerializer(serializers.Serializer):
    id = serializers.CharField(required=False, allow_blank=True, max_length=12)
    text = serializers.CharField(max_length=1000)


class SubnetSerializer(serializers.Serializer):
    ask = serializers.ListField(child=serializers.ChoiceField(choices=list(kinds.SUBNET_ASK)), max_length=10)
    min = serializers.IntegerField(min_value=kinds.SUBNET_MIN, max_value=kinds.SUBNET_MAX, default=24)
    max = serializers.IntegerField(min_value=kinds.SUBNET_MIN, max_value=kinds.SUBNET_MAX, default=30)


def clean_options(kind: str, options: list[dict], known: set[str]) -> tuple[list[dict], list[str]]:
    """
    Check the options against the kind of question; returns what a version
    stores: [{id, text}] and the correct ids.  An option keeps its id from the
    version before (``known``), so unchanged questions compare as equal.
    """
    options = [{**o, "correct": bool(o.get("correct"))} for o in options]
    if kind == QuestionKind.TRUE_FALSE:
        right = [o["text"].strip().lower() for o in options if o["correct"]]
        if right not in (["true"], ["false"]):
            raise serializers.ValidationError({"options": ["Say whether the statement is true or false."]})
        ids = {o["text"].strip().lower(): o.get("id") for o in options}
        options = [{"id": ids.get(t.lower()), "text": t, "correct": t.lower() in right}
                   for t in ("True", "False")]
    if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        raise serializers.ValidationError(
            {"options": [f"Give between {MIN_OPTIONS} and {MAX_OPTIONS} options."]})
    texts = [" ".join(o["text"].split()) for o in options]
    if not all(texts):
        raise serializers.ValidationError({"options": ["Every option needs text."]})
    if len(set(texts)) != len(texts):
        raise serializers.ValidationError({"options": ["Two options are the same."]})
    correct = sum(o["correct"] for o in options)
    if kind == QuestionKind.SINGLE and correct != 1:
        raise serializers.ValidationError({"options": ["Mark exactly one option as correct."]})
    if kind == QuestionKind.MULTIPLE:
        if correct < 2:
            raise serializers.ValidationError({"options": ["Mark at least two options as correct."]})
        if correct == len(options):
            raise serializers.ValidationError({"options": ["At least one option must be wrong."]})

    stored, answer, used = [], [], set()
    for o in options:
        oid = o.get("id")
        if not oid or oid not in known or oid in used:
            oid = kinds.new_id(known | used)
        used.add(oid)
        stored.append({"id": oid, "text": o["text"].strip()})
        if o["correct"]:
            answer.append(oid)
    return stored, answer


def version_data(version: QuestionVersion) -> dict:
    """A version with its answers marked (for instructors)."""
    extra = {"targets": [], "subnet": None, "sample": None, "lab": None, "checks": []}
    if version.kind in kinds.PAIR_KINDS:
        extra.update(kinds.author_data(version))
    elif version.kind == QuestionKind.LAB:
        extra.update(labs.author_data(version))
    return {
        "version": version.number,
        "kind": version.kind,
        "prompt": version.prompt,
        "exhibit": version.exhibit,
        "options": [{**o, "correct": o["id"] in version.answer} for o in version.options],
        "explanation": version.explanation,
        "shuffle": version.shuffle,
        **extra,
    }


class QuestionSerializer(serializers.ModelSerializer):
    """The bank entry and its current version as one object."""

    kind = serializers.ChoiceField(choices=QuestionKind.choices, write_only=True)
    prompt = serializers.CharField(max_length=5000, write_only=True)
    # Console output lines up on its spaces, so they're kept.
    exhibit = serializers.CharField(
        max_length=20000, allow_blank=True, required=False, trim_whitespace=False, write_only=True)
    options = OptionSerializer(many=True, write_only=True, required=False)
    targets = TargetSerializer(many=True, write_only=True, required=False)
    subnet = SubnetSerializer(write_only=True, required=False, allow_null=True)
    # Lab questions: the lab to start from (the question keeps a copy; sending
    # it again takes the lab as it is now) and the checks (courses.checks).
    lab_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    checks = serializers.JSONField(write_only=True, required=False)
    explanation = serializers.CharField(
        max_length=5000, allow_blank=True, required=False, write_only=True)
    shuffle = serializers.BooleanField(required=False, write_only=True)

    author = PersonSerializer(read_only=True)
    can_edit = serializers.SerializerMethodField()
    exam_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Question
        fields = [
            "id", "author", "status", "shared", "track", "domain", "topic", "difficulty",
            "kind", "prompt", "exhibit", "options", "targets", "subnet", "lab_id", "checks",
            "explanation", "shuffle", "can_edit", "exam_count", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_can_edit(self, question) -> bool:
        return can_edit(self.context["request"].user, question)

    def to_representation(self, question):
        return {**super().to_representation(question), **version_data(question.current)}

    def validate_track(self, track):
        if track and track not in TRACK_IDS:
            raise serializers.ValidationError("Choose one of the listed certifications.")
        return track

    def validate_checks(self, checks):
        if not isinstance(checks, list):
            raise serializers.ValidationError("Checks must be a list.")
        return checks

    def validate_topic(self, topic):
        return " ".join(topic.split())

    def validate(self, data):
        track = data.get("track", self.instance.track if self.instance else "")
        domain = data.get("domain", self.instance.domain if self.instance else "")
        if not track:
            data["domain"] = ""
        elif domain and not is_domain(track, domain):
            raise serializers.ValidationError({"domain": ["Choose one of the certification's domains."]})

        current = self.instance.current if self.instance else None
        targets, subnet = data.pop("targets", None), data.pop("subnet", None)
        lab_id, checks = data.pop("lab_id", None), data.pop("checks", None)
        if (current is None or any(v is not None for v in (targets, subnet, lab_id, checks))
                or any(f in data for f in CONTENT_FIELDS)):
            kind = data.get("kind") or current.kind
            options = data.pop("options", None)
            if options is None and current is None and kind not in (QuestionKind.SUBNET, QuestionKind.LAB):
                raise serializers.ValidationError({"options": ["This field is required."]})
            before = version_data(current) if current else {"options": [], "targets": [], "subnet": None}
            options = before["options"] if options is None else options
            known = {o["id"] for o in before["options"]}
            prompt = data.pop("prompt", current.prompt if current else "")
            config, start = {}, None
            if kind == QuestionKind.LAB:
                made = labs.content(
                    self.context["request"].user,
                    current if current and current.kind == QuestionKind.LAB else None, lab_id, checks)
                stored, answer, config, start = [], [], made["config"], made["starting_lab"]
            elif kind in kinds.PAIR_KINDS:
                made = kinds.content(
                    kind, prompt, options, before["targets"] if targets is None else targets,
                    subnet or before["subnet"] or {}, known, {t["id"] for t in before["targets"]})
                stored, answer, config = made["options"], made["answer"], made["config"]
            else:
                stored, answer = clean_options(kind, options, known)
            data["content"] = {
                "kind": kind,
                "prompt": prompt,
                "config": config,
                "starting_lab": start,
                "exhibit": data.pop("exhibit", current.exhibit if current else "").strip("\r\n").rstrip(),
                "options": stored,
                "answer": answer,
                "explanation": data.pop("explanation", current.explanation if current else ""),
                "shuffle": data.pop("shuffle", current.shuffle if current else True),
            }
            data.pop("kind", None)
        return data

    @transaction.atomic
    def create(self, data):
        content = data.pop("content")
        question = Question.objects.create(**data)
        save_version(question, content, question.author)
        return question

    @transaction.atomic
    def update(self, question, data):
        content = data.pop("content", None)
        # Two saves at once must not both become the same version number.
        Question.objects.select_for_update().get(pk=question.pk)
        for name, value in data.items():
            setattr(question, name, value)
        question.save()
        if content is not None:
            save_version(question, content, self.context["request"].user)
        return question


def save_version(question: Question, content: dict, user) -> None:
    """Add a version, unless nothing about it changed."""
    current = question.current
    if current is not None and all(getattr(current, f) == content[f] for f in CONTENT_FIELDS):
        return
    if content["starting_lab"] is not None and content["starting_lab"].pk is None:
        content["starting_lab"].save()
    last = question.versions.order_by("-number").values_list("number", flat=True).first() or 0
    question.current = QuestionVersion.objects.create(
        question=question, number=last + 1, created_by=user, **content)
    Question.objects.filter(pk=question.pk).update(
        current=question.current, updated_at=timezone.now())


def usable_questions(user):
    """Published questions ``user`` may put in an exam."""
    from django.db.models import Q

    qs = Question.objects.filter(status=QuestionStatus.PUBLISHED)
    return qs if user.role == Role.ADMIN else qs.filter(Q(author=user) | Q(shared=True))

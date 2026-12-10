"""
apps.exams.question_views
~~~~~~~~~~~~~~~~~~~~~~~~~
The question bank, for instructors and administrators only.

    GET    blueprints/                 certifications and their domains
    GET    questions/                  yours and the shared ones (admins: all)
    POST   questions/                  write one
    GET    questions/topics/           topics in use, with how many questions
    POST   questions/bulk/             publish, archive, share or delete several
    POST   questions/import/           add many from a CSV file
    GET    questions/<id>/             one question
    PATCH  questions/<id>/             change it (its author and admins)
    DELETE questions/<id>/             delete it, if no exam uses it
    POST   questions/<id>/duplicate/   your own draft copy
"""

from __future__ import annotations

from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from rest_framework import generics, serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.importer import CSVImportError
from apps.accounts.models import Role
from apps.accounts.permissions import IsInstructorOrAdmin

from . import importer
from .blueprints import BLUEPRINTS
from .models import Difficulty, Question, QuestionKind, QuestionStatus
from .question_serializers import CONTENT_FIELDS, QuestionSerializer, can_edit, save_version


def visible_questions(user):
    qs = Question.objects.filter(current__isnull=False)
    if user.role != Role.ADMIN:
        qs = qs.filter(Q(author=user) | Q(shared=True, status=QuestionStatus.PUBLISHED))
    return qs


def _with_details(qs):
    return qs.select_related("author", "current").annotate(
        exam_count=Count("exam_uses", distinct=True))


def filtered(qs, params, user):
    term = (params.get("search") or "").strip()
    if term:
        qs = qs.filter(
            Q(current__prompt__icontains=term) | Q(topic__icontains=term)
            | Q(current__exhibit__icontains=term))
    for name, allowed in (("status", QuestionStatus.values), ("difficulty", Difficulty.values)):
        if params.get(name) in allowed:
            qs = qs.filter(**{name: params[name]})
    if params.get("kind") in QuestionKind.values:
        qs = qs.filter(current__kind=params["kind"])
    for name in ("track", "domain"):
        if params.get(name):
            qs = qs.filter(**{name: params[name]})
    if params.get("topic"):
        qs = qs.filter(topic__iexact=params["topic"])
    if params.get("owner") == "mine":
        qs = qs.filter(author=user)
    elif params.get("owner") == "shared":
        qs = qs.filter(shared=True).exclude(author=user)
    if params.get("usable") == "1":
        qs = qs.filter(status=QuestionStatus.PUBLISHED)
    return qs


class BlueprintView(APIView):
    permission_classes = [IsInstructorOrAdmin]

    def get(self, request):
        return Response(BLUEPRINTS)


class QuestionPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200


class QuestionListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsInstructorOrAdmin]
    serializer_class = QuestionSerializer
    pagination_class = QuestionPagination

    def get_queryset(self):
        user = self.request.user
        qs = filtered(visible_questions(user), self.request.query_params, user)
        return _with_details(qs).order_by("-created_at", "-id")

    def perform_create(self, serializer):
        serializer.save(author=self.request.user)


class QuestionTopicsView(APIView):
    permission_classes = [IsInstructorOrAdmin]

    def get(self, request):
        rows = (visible_questions(request.user).exclude(topic="").exclude(status=QuestionStatus.ARCHIVED)
                .order_by().values("topic").annotate(questions=Count("id")).order_by("topic"))
        return Response(list(rows))


class QuestionDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsInstructorOrAdmin]
    serializer_class = QuestionSerializer
    http_method_names = ["get", "patch", "delete", "options"]
    lookup_url_kwarg = "question_id"

    def get_queryset(self):
        return _with_details(visible_questions(self.request.user))

    def _editable(self, question):
        if not can_edit(self.request.user, question):
            raise PermissionDenied("Only its author can change this question. Make a copy instead.")

    def perform_update(self, serializer):
        self._editable(serializer.instance)
        serializer.save()

    def perform_destroy(self, question):
        self._editable(question)
        if question.exam_count:
            raise ValidationError({"detail": [
                "An exam uses this question, so it can't be deleted. Archive it instead."]})
        question.delete()


class QuestionDuplicateView(APIView):
    permission_classes = [IsInstructorOrAdmin]

    def post(self, request, question_id):
        source = get_object_or_404(
            visible_questions(request.user).select_related("current"), pk=question_id)
        copy = Question.objects.create(
            author=request.user, track=source.track, domain=source.domain, topic=source.topic,
            difficulty=source.difficulty)
        save_version(copy, {f: getattr(source.current, f) for f in CONTENT_FIELDS}, request.user)
        return Response(QuestionSerializer(copy, context={"request": request}).data,
                        status=status.HTTP_201_CREATED)


class BulkSerializer(serializers.Serializer):
    ACTIONS = {
        "publish": {"status": QuestionStatus.PUBLISHED},
        "draft": {"status": QuestionStatus.DRAFT},
        "archive": {"status": QuestionStatus.ARCHIVED},
        "share": {"shared": True},
        "unshare": {"shared": False},
        "delete": None,
    }
    ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=500)
    action = serializers.ChoiceField(choices=list(ACTIONS))


class QuestionBulkView(APIView):
    """Questions that aren't the caller's to change, or (for delete) that an
    exam uses, are left alone and counted in ``skipped``."""

    permission_classes = [IsInstructorOrAdmin]

    def post(self, request):
        data = BulkSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        ids, action = set(data.validated_data["ids"]), data.validated_data["action"]
        qs = Question.objects.filter(pk__in=ids)
        if request.user.role != Role.ADMIN:
            qs = qs.filter(author=request.user)
        if action == "delete":
            chosen = list(qs.filter(exam_uses__isnull=True).values_list("pk", flat=True))
            Question.objects.filter(pk__in=chosen).delete()
            done = len(chosen)
        else:
            done = qs.update(**BulkSerializer.ACTIONS[action])
        return Response({"action": action, "updated": done, "skipped": len(ids) - done})


class ImportSerializer(serializers.Serializer):
    file = serializers.FileField()
    commit = serializers.BooleanField(default=False)
    publish = serializers.BooleanField(default=False)
    shared = serializers.BooleanField(default=False)


class QuestionImportView(APIView):
    permission_classes = [IsInstructorOrAdmin]
    parser_classes = [MultiPartParser]

    def post(self, request):
        data = ImportSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        options = data.validated_data
        if options["file"].size > importer.MAX_BYTES:
            raise ValidationError({"file": ["The file is too big (2 MB at most)."]})
        try:
            result = importer.run(
                options["file"].read(), request,
                status=QuestionStatus.PUBLISHED if options["publish"] else QuestionStatus.DRAFT,
                shared=options["shared"], commit=options["commit"])
        except CSVImportError as err:
            raise ValidationError({"file": [str(err)]}) from err
        return Response(result, status=status.HTTP_201_CREATED if options["commit"] else status.HTTP_200_OK)

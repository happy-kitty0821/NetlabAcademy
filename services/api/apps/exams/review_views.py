"""
apps.exams.review_views
~~~~~~~~~~~~~~~~~~~~~~~
A second pair of eyes on a question before it is published.

    GET   questions/reviewers/        people to ask: who reviewed for you, and who you teach with
    POST  questions/<id>/review/      {"action": ...}
              request    the author asks an instructor (``reviewer``, an email) to look at it
              withdraw   the author takes that back; the question is a draft again
              approve    the reviewer publishes it
              return     the reviewer sends it back as a draft, saying why (``comment``)

Asking is optional: an author may still publish without it.  The reviewer says
which version they read, so a question changed in the meantime isn't approved
unseen.  Every step is kept (``QuestionReview``).
"""

from __future__ import annotations

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AccountStatus, Role, User
from apps.accounts.permissions import IsInstructorOrAdmin
from apps.courses.models import CoInstructor, Course
from apps.courses.serializers import PersonSerializer

from . import notices
from .models import Question, QuestionReview, QuestionStatus, ReviewAction
from .question_serializers import QuestionSerializer, can_edit, can_review
from .question_views import visible_questions, with_details

TEACHERS = Q(role__in=(Role.INSTRUCTOR, Role.ADMIN), status=AccountStatus.ACTIVE)


class ReviewersView(APIView):
    permission_classes = [IsInstructorOrAdmin]

    def get(self, request):
        me = request.user
        courses = Course.objects.filter(Q(instructor=me) | Q(co_instructor_links__user=me))
        known = User.objects.filter(
            Q(pk__in=QuestionReview.objects.filter(
                question__author=me, action=ReviewAction.REQUESTED).values("reviewer"))
            | Q(pk__in=courses.values("instructor"))
            | Q(pk__in=CoInstructor.objects.filter(course__in=courses).values("user")))
        people = known.filter(TEACHERS).exclude(pk=me.pk).order_by("first_name", "last_name", "email")
        return Response(PersonSerializer(people[:50], many=True).data)


class ReviewInput(serializers.Serializer):
    action = serializers.ChoiceField(choices=["request", "withdraw", "approve", "return"])
    reviewer = serializers.EmailField(required=False)
    comment = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    # The version the reviewer read.
    version = serializers.IntegerField(required=False)


class QuestionReviewView(APIView):
    permission_classes = [IsInstructorOrAdmin]

    def post(self, request, question_id):
        data = ReviewInput(data=request.data)
        data.is_valid(raise_exception=True)
        given, user = data.validated_data, request.user
        get_object_or_404(visible_questions(user), pk=question_id)
        with transaction.atomic():
            # One step at a time, and not while the author saves another version.
            question = Question.objects.select_for_update().get(pk=question_id)
            step = getattr(self, f"_{given['action']}")(user, question, given)
            question.save(update_fields=["status", "reviewer", "updated_at"])
            QuestionReview.objects.create(
                question=question, version=question.current, by=user, comment=given["comment"].strip(), **step)
        if given["action"] == "request":
            notices.review_requested(question, user)
        elif given["action"] != "withdraw":
            notices.question_reviewed(question, user, approved=given["action"] == "approve")
        question = with_details(Question.objects.filter(pk=question.pk)).get()
        return Response(QuestionSerializer(question, context={"request": request}).data)

    def _request(self, user, question, given) -> dict:
        if not can_edit(user, question):
            raise PermissionDenied("Only its author can ask for a review of this question.")
        if question.status not in (QuestionStatus.DRAFT, QuestionStatus.REVIEW):
            raise ValidationError({"detail": ["Only a draft can be sent for review."]})
        if not given.get("reviewer"):
            raise ValidationError({"reviewer": ["Say who should review it."]})
        reviewer = User.objects.filter(TEACHERS, email__iexact=given["reviewer"]).first()
        if reviewer is None:
            raise ValidationError({"reviewer": ["No active instructor or administrator has this email address."]})
        if reviewer.pk in (question.author_id, user.pk):
            raise ValidationError({"reviewer": ["Someone else has to review it."]})
        question.status, question.reviewer = QuestionStatus.REVIEW, reviewer
        return {"action": ReviewAction.REQUESTED, "reviewer": reviewer}

    def _withdraw(self, user, question, given) -> dict:
        if not can_edit(user, question):
            raise PermissionDenied("Only its author can do that.")
        self._waiting(question)
        question.status, question.reviewer = QuestionStatus.DRAFT, None
        return {"action": ReviewAction.WITHDRAWN}

    def _approve(self, user, question, given) -> dict:
        self._reviewing(user, question, given)
        question.status, question.reviewer = QuestionStatus.PUBLISHED, None
        return {"action": ReviewAction.APPROVED}

    def _return(self, user, question, given) -> dict:
        self._reviewing(user, question, given)
        if not given["comment"].strip():
            raise ValidationError({"comment": ["Say what should change."]})
        question.status, question.reviewer = QuestionStatus.DRAFT, None
        return {"action": ReviewAction.RETURNED}

    def _waiting(self, question) -> None:
        if question.status != QuestionStatus.REVIEW:
            raise ValidationError({"detail": ["This question isn't waiting for a review any more."]})

    def _reviewing(self, user, question, given) -> None:
        self._waiting(question)
        if not can_review(user, question):
            raise PermissionDenied("Someone else was asked to review this question.")
        if given.get("version") != question.current.number:
            raise ValidationError({"version": [
                "The question has changed since you opened it. Read it again first."]})

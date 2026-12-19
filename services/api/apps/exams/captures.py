"""
apps.exams.captures
~~~~~~~~~~~~~~~~~~~
Packet captures shown with questions.

    POST   /api/v1/labs/simulations/<session>/capture/save/   keep packets of a running lab
    GET    captures/                                          the instructor's saved captures
    GET    captures/<id>/                                     one with its packets
    DELETE captures/<id>/                                     take it off the list
    GET    attempts/<id>/items/<position>/capture/            the packets, for the student

An instructor runs a lab, narrows its packet capture to what the question is
about and saves it.  The browser only says which packets: the server decodes
them itself, as the capture view does (``simulator_core.capture``), so no
password or key is ever in one, and nobody can make up a packet.

A saved capture never changes.  Questions point at it, and one a question
uses stays when its owner deletes it from the list.

Students aren't told a capture's name, which may give the answer away
("wrong VLAN on the trunk").
"""

from __future__ import annotations

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Role
from apps.accounts.permissions import IsInstructorOrAdmin
from apps.courses.serializers import can_manage

from . import engine
from .models import AttemptStatus, Exam, ExamAttempt, PacketCapture

#: A student has to find their way in it, and it is stored with every layer decoded.
MAX_PACKETS = 200
#: How many captures an instructor can keep on their list.
MAX_SAVED = 200


def summary(capture: PacketCapture | None) -> dict | None:
    """What instructors see of a capture before they open it."""
    return capture and {"id": str(capture.pk), "name": capture.name, "packets": capture.packet_count}


def saved_by(user):
    """The captures on ``user``'s list, without their packets."""
    return PacketCapture.objects.filter(owner=user, listed=True).defer("packets")


def for_question(user, capture_id, current: PacketCapture | None) -> PacketCapture | None:
    """The capture chosen for a question: the one it has, or one of the user's own."""
    if capture_id is None:
        return None
    if current is not None and current.pk == capture_id:
        return current
    capture = saved_by(user).filter(pk=capture_id).first()
    if capture is None:
        raise ValidationError({"capture_id": ["Choose one of your saved captures."]})
    return capture


def drop_unused() -> None:
    """Delete captures that are on nobody's list and in no question."""
    PacketCapture.objects.filter(
        Q(listed=False) | Q(owner__isnull=True), versions__isnull=True).delete()


# ── Instructors ───────────────────────────────────────────────────────────────

class SaveInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    # The packets to keep, by their number in the lab's trace, in order.
    seqs = serializers.ListField(
        child=serializers.IntegerField(min_value=0), min_length=1, max_length=MAX_PACKETS,
        error_messages={
            "min_length": "There are no packets to save.",
            "max_length": f"Save at most {MAX_PACKETS} packets: narrow them with a filter or a capture on one link.",
        })


class CaptureSaveView(APIView):
    """Under the lab simulations path, so it reaches the lab worker that runs the lab."""

    permission_classes = [IsInstructorOrAdmin]

    def post(self, request, session_id):
        from apps.labs.services import simulation_adapter as adapter
        from apps.labs.views import _session_or_404
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        data = SaveInput(data=request.data)
        data.is_valid(raise_exception=True)
        if saved_by(request.user).count() >= MAX_SAVED:
            raise ValidationError({"detail": [f"You have {MAX_SAVED} saved captures. Delete some first."]})
        seqs = list(dict.fromkeys(data.validated_data["seqs"]))
        packets = adapter.capture_copy(session, seqs)
        if not packets:
            raise ValidationError({"detail": [
                "These packets are no longer in the lab's capture buffer. Send the traffic again and save it."]})
        capture = PacketCapture.objects.create(
            owner=request.user, name=data.validated_data["name"], packets=packets, packet_count=len(packets))
        # ``missing``: packets that had already left the lab's buffer.
        return Response({**summary(capture), "missing": len(seqs) - len(packets)},
                        status=status.HTTP_201_CREATED)


class CaptureListView(APIView):
    permission_classes = [IsInstructorOrAdmin]

    def get(self, request):
        return Response([{**summary(c), "created_at": c.created_at} for c in saved_by(request.user)])


def _may_open(user, capture: PacketCapture) -> bool:
    """Its owner, whoever sees a question that shows it, and who teaches a course with such an exam."""
    from .question_views import visible_questions
    return (capture.owner_id == user.pk or user.role == Role.ADMIN
            or visible_questions(user).filter(current__capture=capture).exists()
            or any(can_manage(user, exam.course) for exam in Exam.objects.filter(
                exam_questions__version__capture=capture).select_related("course").distinct()))


class CaptureDetailView(APIView):
    permission_classes = [IsInstructorOrAdmin]

    def get(self, request, capture_id):
        capture = get_object_or_404(PacketCapture, pk=capture_id)
        if not _may_open(request.user, capture):
            raise NotFound("Capture not found.")
        return Response({"packets": capture.packets})

    def delete(self, request, capture_id):
        capture = get_object_or_404(saved_by(request.user), pk=capture_id)
        # Questions that show it keep it.
        PacketCapture.objects.filter(pk=capture.pk).update(listed=False)
        drop_unused()
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Students ──────────────────────────────────────────────────────────────────

class AttemptCaptureView(APIView):
    """
    The capture of one question of an attempt, for whoever may see that
    question now: while the attempt runs only its student (and in a one-way
    exam only for the question they are at), afterwards whoever may see the
    attempt's answers.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, attempt_id, position):
        from .attempt_views import open_item, readable_attempt
        attempt = readable_attempt(request.user, attempt_id)
        if attempt.status == AttemptStatus.IN_PROGRESS:
            engine.close_overdue(ExamAttempt.objects.filter(pk=attempt.pk))
            attempt = readable_attempt(request.user, attempt_id)
        if attempt.status == AttemptStatus.IN_PROGRESS:
            if attempt.student_id != request.user.pk:
                raise ValidationError({"detail": ["The student is still taking this exam."]})
            open_item(attempt, position)
        elif not (can_manage(request.user, attempt.exam.course)
                  or engine.answers_released(attempt.exam, timezone.now())):
            raise PermissionDenied("This exam doesn't show its questions afterwards.")
        capture = get_object_or_404(
            PacketCapture, versions__exam_uses__attempt_items__attempt=attempt,
            versions__exam_uses__attempt_items__position=position)
        return Response({"packets": capture.packets})

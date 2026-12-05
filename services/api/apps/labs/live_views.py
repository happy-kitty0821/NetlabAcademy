"""
apps.labs.live_views
~~~~~~~~~~~~~~~~~~~~
Administrators' view of the labs running on this server.

    GET    /api/v1/labs/live-simulations/        every running lab: who
           started it, which saved lab (and assignment) it is, when it
           started, how long it has been idle, how big it is
    DELETE /api/v1/labs/live-simulations/<id>/   end one; its owner's
           workspace then says an administrator stopped it

Labs live in this API process's memory, so the list is what this process
runs.  Listing also ends labs that have been idle too long.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsPlatformAdmin
from apps.courses.serializers import PersonSerializer

from .models import Lab
from .services import simulation_adapter as adapter


def _labs_by_id(lab_ids) -> dict[str, Lab]:
    labs = (Lab.objects.filter(id__in=lab_ids)
            .select_related("assignment_submission__assignment__course")
            .only("id", "name",
                  "assignment_submission__id",
                  "assignment_submission__assignment__id",
                  "assignment_submission__assignment__title",
                  "assignment_submission__assignment__course__id",
                  "assignment_submission__assignment__course__code",
                  "assignment_submission__assignment__course__name"))
    return {str(lab.id): lab for lab in labs}


def _assignment(lab: Lab | None):
    submission = getattr(lab, "assignment_submission", None) if lab else None
    if submission is None:
        return None
    assignment = submission.assignment
    course = assignment.course
    return {
        "id": str(assignment.id),
        "title": assignment.title,
        "course_id": str(course.id),
        "course": course.code or course.name,
    }


class LiveSimulationListView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def get(self, request):
        sessions = adapter.running_sessions()
        users = {
            u.pk: u for u in get_user_model().objects.filter(
                pk__in={s.owner_id for s in sessions if s.owner_id is not None})
        }
        labs = _labs_by_id({s.lab_id for s in sessions if s.lab_id})
        results = []
        for s in sessions:
            owner = users.get(s.owner_id)
            lab = labs.get(s.lab_id) if s.lab_id else None
            topology = s.simulation.topology
            results.append({
                "id": s.id,
                "owner": PersonSerializer(owner).data if owner else None,
                "lab": {"id": str(lab.id), "name": lab.name} if lab else None,
                "assignment": _assignment(lab),
                "started_at": s.started_at.isoformat(),
                "idle_seconds": round(adapter.idle_seconds(s)),
                "device_count": len(topology.devices),
                "link_count": len(topology.links),
                "consoles_open": len(s.cli_sessions),
            })
        return Response({
            "results": results,
            "idle_limit_minutes": adapter.IDLE_LIMIT_SECONDS // 60,
            "per_user_limit": adapter.MAX_LABS_PER_USER,
        })


class LiveSimulationDetailView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def delete(self, request, session_id: str):
        if not adapter.end_session(session_id, adapter.ENDED_BY_ADMIN):
            return Response(
                {"error": {"code": "not_found", "message": "That lab isn't running any more."}},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)

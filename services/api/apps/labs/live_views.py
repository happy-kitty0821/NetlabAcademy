"""
apps.labs.live_views
~~~~~~~~~~~~~~~~~~~~
Administrators' view of the labs running on this server.

    GET    /api/v1/labs/live-simulations/        every running lab: who
           started it, which saved lab (and assignment) it is, when it
           started, how long it has been idle, how big it is
    DELETE /api/v1/labs/live-simulations/<id>/   end one; its owner's
           workspace then says an administrator stopped it
    GET    /api/v1/labs/live-simulations/usage/  the server right now: CPU,
           memory, each API process (main and lab workers), labs and people
    GET    /api/v1/labs/live-simulations/usage/history/?range=1h|24h|7d|30d|90d
           the saved samples over that range, in buckets, for the charts

Labs live in memory: in this API process, or spread over lab worker
processes (see services/lab_workers.py), which the list then gathers.
Listing also ends labs that have been idle too long.

Internal, for the main API to call on lab workers (shared key, no user):

    GET    /api/v1/labs/internal/labs/[?owner=<id>]   this worker's labs
    DELETE /api/v1/labs/internal/labs/<id>/?reason=   end one
    GET    /api/v1/labs/internal/usage/?key=           this worker's CPU and memory
"""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsPlatformAdmin
from apps.courses.serializers import PersonSerializer

from .models import Lab
from .services import lab_workers
from .services import simulation_adapter as adapter
from .services import system_usage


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


_running = system_usage.running_labs


class LiveSimulationListView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def get(self, request):
        running, down = _running()
        running.sort(key=lambda s: s["started_at"], reverse=True)
        users = {
            str(u.pk): u for u in get_user_model().objects.filter(
                pk__in={s["owner_id"] for s in running if s["owner_id"]})
        }
        labs = _labs_by_id({s["lab_id"] for s in running if s["lab_id"]})
        results = []
        for s in running:
            owner = users.get(s["owner_id"]) if s["owner_id"] else None
            lab = labs.get(s["lab_id"]) if s["lab_id"] else None
            results.append({
                "id": s["id"],
                "owner": PersonSerializer(owner).data if owner else None,
                "lab": {"id": str(lab.id), "name": lab.name} if lab else None,
                "assignment": _assignment(lab),
                "started_at": s["started_at"],
                "idle_seconds": s["idle_seconds"],
                "device_count": s["device_count"],
                "link_count": s["link_count"],
                "consoles_open": s["consoles_open"],
            })
        return Response({
            "results": results,
            "idle_limit_minutes": adapter.IDLE_LIMIT_SECONDS // 60,
            "per_user_limit": adapter.MAX_LABS_PER_USER,
            # Lab worker processes, and those that didn't answer (their
            # labs are missing from the list).
            "workers": settings.LAB_WORKERS if lab_workers.routes() else 0,
            "workers_down": down,
        })


class LiveSimulationDetailView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def delete(self, request, session_id: str):
        if lab_workers.routes() and lab_workers.worker_of(session_id) is not None:
            ended = lab_workers.end(session_id, adapter.ENDED_BY_ADMIN)
            if ended is None:
                return Response(
                    {"error": {"code": "lab_worker_unavailable",
                               "message": "The server running that lab isn't responding."}},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
        else:
            ended = adapter.end_session(session_id, adapter.ENDED_BY_ADMIN)
        if not ended:
            return Response(
                {"error": {"code": "not_found", "message": "That lab isn't running any more."}},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class LabUsageView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def get(self, request):
        return Response(system_usage.snapshot("live"))


class LabUsageHistoryView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def get(self, request):
        range_key = request.query_params.get("range", "24h")
        if range_key not in system_usage.RANGES:
            return Response(
                {"error": {"code": "invalid",
                           "message": f"range must be one of {', '.join(system_usage.RANGES)}."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(system_usage.history(range_key))


# ── Internal: the main API calling a lab worker ───────────────────────────────

class FromMainAPI(BasePermission):
    """The request carries the lab workers' shared key."""

    def has_permission(self, request, view) -> bool:
        return lab_workers.valid_key(request.headers.get(lab_workers.KEY_HEADER))


_ENDED_REASONS = {adapter.ENDED_BY_ADMIN, adapter.ENDED_REPLACED, adapter.ENDED_IDLE,
                  adapter.ENDED_RESET}


class InternalLabListView(APIView):
    authentication_classes = []
    permission_classes = [FromMainAPI]

    def get(self, request):
        owner = request.query_params.get("owner")
        labs = [adapter.summary(s) for s in adapter.running_sessions()
                if s.id.startswith(adapter.SESSION_ID_PREFIX)]
        if owner:
            labs = [s for s in labs if s["owner_id"] == owner]
        return Response(labs)


class InternalUsageView(APIView):
    authentication_classes = []
    permission_classes = [FromMainAPI]

    def get(self, request):
        # The caller's meter ("live" or "sample"), so each measures its own span.
        key = request.query_params.get("key") if request.query_params.get("key") in ("live", "sample") else "live"
        me = system_usage.this_process(key)
        return Response({"pid": me["pid"], "cpu_percent": me["cpu_percent"], "memory": me["memory"]})


class InternalLabDetailView(APIView):
    authentication_classes = []
    permission_classes = [FromMainAPI]

    def delete(self, request, session_id: str):
        reason = request.query_params.get("reason")
        if reason not in _ENDED_REASONS:
            reason = adapter.ENDED_BY_ADMIN
        if not adapter.end_session(session_id, reason):
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)

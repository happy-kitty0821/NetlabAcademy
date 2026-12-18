"""
apps.labs.views
~~~~~~~~~~~~~~
API views for simulation sessions and device CLI.
"""

from __future__ import annotations

import copy as copy_module
import json
import time

from django.core.exceptions import ValidationError
from django.db import connection as db_connection, transaction
from django.db.models import Count, Q
from django.http import HttpResponse, StreamingHttpResponse
from django.utils import timezone
from django.shortcuts import get_object_or_404
from rest_framework import generics
from rest_framework import serializers as drf_serializers
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from simulator_core import ConfigurationError, TopologyError

from apps.accounts.models import Role

from .models import Lab, LabFolder, LabVisibility
from .serializers import assignment_submission
from .serializers import (
    LinkSpecSerializer,
    NodeSpecSerializer,
    LabCopySerializer,
    LabFolderSerializer,
    LabListSerializer,
    LabSerializer,
    PingRequestSerializer,
    TopologyDocumentSerializer,
)
from .services import lab_workers
from .services import simulation_adapter as adapter


# ── Simulation lifecycle ──────────────────────────────────────────────────────

class SimulationListCreateView(APIView):
    """POST /api/v1/labs/simulations/ — create a new simulation session."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = TopologyDocumentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if lab_workers.routes():
            return _start_on_worker(request)

        try:
            session = adapter.create_session(
                serializer.validated_data,
                seed=request.data.get("seed", 42),
                owner_id=request.user.pk,
                lab_id=_lab_id(request),
            )
        except (ConfigurationError, TopologyError) as exc:
            return Response(
                {"error": {"code": "topology_error", "message": str(exc)}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {
                "id": session.id,
                "seed": session.seed,
                "clock": session.simulation.clock,
                "device_count": len(session.simulation.topology.devices),
                "link_count": len(session.simulation.topology.links),
                # Saved configuration lines that did not load, by device.
                "config_errors": session.config_errors,
            },
            status=status.HTTP_201_CREATED,
        )


_NO_WORKER = Response(
    {"error": {"code": "lab_worker_unavailable",
               "message": "The lab servers aren't responding. Try again in a moment."}},
    status=status.HTTP_503_SERVICE_UNAVAILABLE,
)


def _start_on_worker(request) -> Response:
    """
    Main API with lab workers: start the lab on the worker running the
    fewest.  The per-person limit counts every worker's labs: starting one
    too many ends the person's least recently used lab, wherever it runs.
    """
    labs, down = lab_workers.all_labs()
    owner = str(request.user.pk)
    mine = sorted((lab for lab in labs if lab["owner_id"] == owner),
                  key=lambda lab: lab["idle_seconds"], reverse=True)
    for old in mine[:max(0, len(mine) - adapter.MAX_LABS_PER_USER + 1)]:
        lab_workers.end(old["id"], adapter.ENDED_REPLACED)
        labs.remove(old)
    worker = lab_workers.least_busy(labs, down)
    if worker is None:
        return Response(_NO_WORKER.data, status=_NO_WORKER.status_code)
    status_code, body = lab_workers.call(
        worker, "POST", "/api/v1/labs/simulations/", data=request.data,
        headers={"Authorization": request.headers.get("Authorization", "")})
    if status_code is None:
        return Response(_NO_WORKER.data, status=_NO_WORKER.status_code)
    return Response(body, status=status_code)


def _lab_id(request) -> str | None:
    """The saved lab being started (optional ``lab_id``), if the caller may open it."""
    lab_id = request.data.get("lab_id")
    if not lab_id:
        return None
    try:
        lab = Lab.objects.visible_to(request.user).filter(id=lab_id).only("id").first()
    except (ValueError, ValidationError):
        return None
    return str(lab.id) if lab else None


class SimulationDetailView(APIView):
    """GET / DELETE /api/v1/labs/simulations/<id>/"""

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        return Response({
            "id": session.id,
            "seed": session.seed,
            "clock": session.simulation.clock,
            "device_count": len(session.simulation.topology.devices),
            "link_count": len(session.simulation.topology.links),
            "trace_length": len(session.simulation.trace),
        })

    def delete(self, request, session_id: str):
        adapter.delete_session(session_id, request.user.pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


class SimulationPingView(APIView):
    """POST /api/v1/labs/simulations/<id>/ping/ — issue a ping."""

    permission_classes = [IsAuthenticated]

    def post(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error

        serializer = PingRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            result = adapter.run_ping(
                session,
                device_id=data["device_id"],
                target_ip=data["target_ip"],
                count=data["count"],
            )
        except ConfigurationError as exc:
            return Response(
                {"error": {"code": "configuration_error", "message": str(exc)}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except KeyError as exc:
            return Response(
                {"error": {"code": "not_found", "message": str(exc)}},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(result)


class SimulationTraceView(APIView):
    """
    GET /api/v1/labs/simulations/<id>/trace/ — the event trace.

    ``?since=<n>`` returns only the events from event number n on, with
    ``next`` (the number to ask for next time) and ``start`` (higher than n
    when older events were dropped): the packet trace pane polls this.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        since = request.query_params.get("since")
        if since is None:
            return Response({"trace": adapter.get_trace(session)})
        try:
            since_n = int(since)
        except ValueError:
            return Response(
                {"error": {"code": "invalid", "message": "since must be a number."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(adapter.get_trace_since(session, since_n))


class SimulationCapturePacketView(APIView):
    """
    GET /api/v1/labs/simulations/<id>/capture/<seq>/ — one packet of the
    trace decoded layer by layer (Ethernet, IP, TCP, the application), for
    the packet capture view.  No password or key is ever in it.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id: str, seq: int):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        packet = adapter.capture_packet(session, seq)
        if packet is None:
            return Response(
                {"error": {"code": "not_found",
                           "message": "This packet is no longer in the lab's capture buffer."}},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(packet)


class SimulationCaptureExportView(APIView):
    """
    POST /api/v1/labs/simulations/<id>/capture/export/ — the packets the
    capture view shows, as a plain text file (Wireshark's "Export Packet
    Dissections -> As Plain Text").  Body: ``{"title": "...", "packets":
    [{"seq": n, "no": n, "time": seconds}, ...]}``, at most
    MAX_CAPTURE_EXPORT packets.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        packets = request.data.get("packets") if isinstance(request.data, dict) else None
        title = request.data.get("title", "") if isinstance(request.data, dict) else ""
        problem = None
        if not isinstance(packets, list) or not packets:
            problem = "packets must be a list of packets."
        elif len(packets) > adapter.MAX_CAPTURE_EXPORT:
            problem = f"Export at most {adapter.MAX_CAPTURE_EXPORT:,} packets at a time."
        elif not all(isinstance(p, dict) and isinstance(p.get("seq"), int) and isinstance(p.get("no"), int)
                     and isinstance(p.get("time"), (int, float)) and not isinstance(p.get("time"), bool)
                     for p in packets):
            problem = "Each packet needs a seq, a number and a time."
        elif not isinstance(title, str):
            problem = "title must be text."
        if problem:
            return Response({"error": {"code": "invalid", "message": problem}},
                            status=status.HTTP_400_BAD_REQUEST)
        text = adapter.capture_export(session, packets, title=title[:200])
        response = HttpResponse(text, content_type="text/plain; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="capture.txt"'
        return response


class SimulationDevicesView(APIView):
    """
    POST /api/v1/labs/simulations/<id>/devices/ — power a new device up in the
    running lab (body: a topology-document node).  It starts unconfigured
    (or with the node's "config") and has no cables yet.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        serializer = NodeSpecSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = adapter.add_live_device(session, serializer.validated_data)
        except (ConfigurationError, TopologyError) as exc:
            return Response({"error": {"code": "topology_error", "message": str(exc)}},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_201_CREATED)


class SimulationDeviceStateView(APIView):
    """
    GET    /api/v1/labs/simulations/<id>/devices/<device_id>/ — device state.
    PATCH  same URL, body {"hostname": ..., "addressing": {"mode": "static" |
           "dhcp", "ip", "gateway", "dns"}} — apply the Edit dialog to the
           running device (addressing: PCs and servers); 400 names a bad value.
    DELETE same URL — take the device out of the running lab (its cables are
           unplugged first).
    """

    permission_classes = [IsAuthenticated]

    def patch(self, request, session_id: str, device_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        if not isinstance(request.data, dict):
            return Response({"error": {"code": "invalid", "message": "Expected a JSON object."}},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            return Response(adapter.update_live_device(session, device_id, request.data))
        except KeyError as exc:
            return Response(
                {"error": {"code": "not_found", "message": str(exc.args[0] if exc.args else exc)}},
                status=status.HTTP_404_NOT_FOUND,
            )
        except ValueError as exc:
            return Response({"error": {"code": "invalid", "message": str(exc)}},
                            status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, session_id: str, device_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        if not adapter.remove_live_device(session, device_id):
            return Response({"error": {"code": "not_found", "message": f"No device {device_id!r}."}},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def get(self, request, session_id: str, device_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        try:
            state = adapter.get_device_state(session, device_id)
        except KeyError as exc:
            return Response(
                {"error": {"code": "not_found", "message": str(exc)}},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(state)


class SimulationServerServicesView(APIView):
    """
    The Server appliance's DHCP, DNS, syslog, AAA (TACACS+ / RADIUS), file
    (TFTP / FTP), SNMP manager and web (HTTP / HTTPS) services.

      GET  /api/v1/labs/simulations/<id>/devices/<device_id>/services/
           configuration and state (pools and leases, DNS records, syslog,
           AAA clients, users and log, files and transfers; never a password)
      PUT  same URL, body { "dhcp": {...}, "dns": {...}, "syslog": {...},
           "aaa": {...}, "files": {...} } replaces the configuration ("aaa",
           "files" left out: kept; the files themselves are kept); 400 names
           a bad field
      POST same URL, body { "action": "clear_syslog" | "clear_aaa_log" |
           "clear_file_log" | "clear_dns_log" | "clear_dns_cache" } or
           { "action": "delete_file" | "read_file",
           "name": "<file>" } (read_file answers { "name", "text" }), or
           { "action": "clear_snmp_log" }, or an SNMP poll
           { "action": "snmp_get" | "snmp_walk" | "snmp_set", "target",
             "version", "community" | "user", "level", "auth",
             "auth_password", "priv", "priv_password", "oids" | "subtree" |
             "oid" + "value" } answering { "ok", "error", "varbinds" }
           (the passwords are never kept or returned), or a web page
           { "action": "read_page" | "save_page" | "delete_page" |
             "restore_page", "name", "text" } (read_page answers
           { "name", "text" }) or { "action": "clear_web_log" }
    """

    permission_classes = [IsAuthenticated]

    def _run(self, session_id: str, device_id: str, op):
        session, error = _session_or_404(self.request, session_id)
        if error:
            return error
        try:
            return Response(op(session))
        except KeyError as exc:
            return Response(
                {"error": {"code": "not_found", "message": str(exc.args[0] if exc.args else exc)}},
                status=status.HTTP_404_NOT_FOUND,
            )
        except ValueError as exc:
            return Response(
                {"error": {"code": "invalid", "message": str(exc)}},
                status=status.HTTP_400_BAD_REQUEST,
            )

    def get(self, request, session_id: str, device_id: str):
        return self._run(session_id, device_id,
                         lambda s: adapter.get_server_services(s, device_id))

    def put(self, request, session_id: str, device_id: str):
        if not isinstance(request.data, dict):
            return Response(
                {"error": {"code": "invalid", "message": "Expected a JSON object."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return self._run(session_id, device_id,
                         lambda s: adapter.configure_server_services(s, device_id, request.data))

    def post(self, request, session_id: str, device_id: str):
        action = request.data.get("action") if isinstance(request.data, dict) else None
        if action in adapter.SNMP_ACTIONS:
            return self._run(session_id, device_id, lambda s: adapter.snmp_poll(s, device_id, request.data))
        if action in adapter.WEB_PAGE_ACTIONS:
            return self._run(session_id, device_id,
                             lambda s: adapter.web_page_action(s, device_id, request.data))
        if action in ("delete_file", "read_file"):
            name = request.data.get("name")
            if not isinstance(name, str) or not name:
                return Response(
                    {"error": {"code": "invalid", "message": "Name the file."}},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            op = adapter.delete_server_file if action == "delete_file" else adapter.read_server_file
            return self._run(session_id, device_id, lambda s: op(s, device_id, name))
        clear = {"clear_syslog": adapter.clear_server_syslog,
                 "clear_aaa_log": adapter.clear_server_aaa_log,
                 "clear_file_log": adapter.clear_server_file_log,
                 "clear_dns_log": adapter.clear_server_dns_log,
                 "clear_dns_cache": adapter.clear_server_dns_cache,
                 "clear_web_log": adapter.clear_server_web_log,
                 "clear_snmp_log": adapter.clear_server_snmp_log}.get(action)
        if clear is None:
            return Response(
                {"error": {"code": "invalid", "message": "Unknown action."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return self._run(session_id, device_id, lambda s: clear(s, device_id))


class SimulationBrowseView(SimulationServerServicesView):
    """
    POST /api/v1/labs/simulations/<id>/devices/<device_id>/browse/
         body { "url": "http://www.lab.local/" }
         — open a page in the browser of a PC or server, through the lab's
         network.  Answers { "url", "error", "status", "reason",
         "content_type", "text", "styles", "certificate", ... }; a page that
         can't be reached is a normal answer with "error" set.
    """

    http_method_names = ["post", "options"]

    def post(self, request, session_id: str, device_id: str):
        url = request.data.get("url") if isinstance(request.data, dict) else None
        return self._run(session_id, device_id, lambda s: adapter.browse(s, device_id, url))


class SimulationCucmView(SimulationServerServicesView):
    """
    The CUCM appliance's CUCM Administration panel.

      GET  /api/v1/labs/simulations/<id>/devices/<device_id>/cucm/
           configuration (auto-registration, directory numbers, phones,
           SIP trunks), registrations and calls in progress
      PUT  same URL, body as GET's configuration: replaces it; 400 names a bad field
      POST same URL, body {"action": "reset"} (every phone) or
           {"action": "reset", "mac": "SEP..."}: the phones register again
    """

    def get(self, request, session_id: str, device_id: str):
        return self._run(session_id, device_id, lambda s: adapter.get_cucm(s, device_id))

    def put(self, request, session_id: str, device_id: str):
        if not isinstance(request.data, dict):
            return Response(
                {"error": {"code": "invalid", "message": "Expected a JSON object."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return self._run(session_id, device_id,
                         lambda s: adapter.configure_cucm(s, device_id, request.data))

    def post(self, request, session_id: str, device_id: str):
        if not isinstance(request.data, dict):
            return Response(
                {"error": {"code": "invalid", "message": "Expected a JSON object."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return self._run(session_id, device_id,
                         lambda s: adapter.cucm_action(s, device_id, request.data))


class SimulationCloudView(SimulationServerServicesView):
    """
    The Internet cloud's panel.

      GET  /api/v1/labs/simulations/<id>/devices/<device_id>/cloud/
           {"ports": [{"port", "address"}], "hosts": [{"address", "name", "dns"}]}
      PUT  same URL and body: replaces it; 400 names a bad field
    """

    http_method_names = ["get", "put", "head", "options"]

    def get(self, request, session_id: str, device_id: str):
        return self._run(session_id, device_id, lambda s: adapter.get_cloud(s, device_id))

    def put(self, request, session_id: str, device_id: str):
        if not isinstance(request.data, dict):
            return Response(
                {"error": {"code": "invalid", "message": "Expected a JSON object."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return self._run(session_id, device_id,
                         lambda s: adapter.configure_cloud(s, device_id, request.data))


class SimulationGenericView(SimulationServerServicesView):
    """
    A generic switch's or router's panel, and the hub's status.

      GET  /api/v1/labs/simulations/<id>/devices/<device_id>/generic/
           {"kind": "switch" | "router" | "hub", "ports": [...], "settings": {...} | null,
            "status": {...}}
      PUT  same URL, body: the settings (simulator_core.generic); the device
           restarts with them.  400 names a bad field.
    """

    http_method_names = ["get", "put", "head", "options"]

    def get(self, request, session_id: str, device_id: str):
        return self._run(session_id, device_id, lambda s: adapter.get_generic(s, device_id))

    def put(self, request, session_id: str, device_id: str):
        if not isinstance(request.data, dict):
            return Response(
                {"error": {"code": "invalid", "message": "Expected a JSON object."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return self._run(session_id, device_id,
                         lambda s: adapter.configure_generic(s, device_id, request.data))


class SimulationPhoneView(APIView):
    """
    POST /api/v1/labs/simulations/<id>/devices/<device_id>/phone/
         body {"action": "offhook" | "onhook" | "answer" | "redial"},
         {"action": "press", "key": "5"} or {"action": "dial", "number": "1002"}
         — press a key on an IP phone; returns {"phone": <its screen>}.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, session_id: str, device_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        if not isinstance(request.data, dict):
            return Response({"error": {"code": "invalid", "message": "Expected a JSON object."}},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            return Response(adapter.phone_action(session, device_id, request.data))
        except KeyError as exc:
            return Response(
                {"error": {"code": "not_found", "message": str(exc.args[0] if exc.args else exc)}},
                status=status.HTTP_404_NOT_FOUND,
            )
        except ValueError as exc:
            return Response({"error": {"code": "invalid", "message": str(exc)}},
                            status=status.HTTP_400_BAD_REQUEST)


class SimulationLiveStateView(APIView):
    """
    GET /api/v1/labs/simulations/<id>/live/ — what the canvas shows while
    the lab runs: device hostnames, host addresses, devices booting, and
    each link's state at both ends (up, down, admin-down, err-disabled,
    blocking, learning).
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        return Response(adapter.get_live_state(session))


class SimulationUpdatesView(APIView):
    """
    GET /api/v1/labs/simulations/<id>/updates/?syslog_since=<seq>&trace_since=<n>

    Everything the open workspace refreshes, in one request: the live state
    (as /live/), lab log entries after ``syslog_since`` (as /syslog/) and
    packet-trace events from ``trace_since`` on (as /trace/?since=).  One
    request instead of three keeps the server's load per student down.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        try:
            syslog_since = max(0, int(request.query_params.get("syslog_since", 0)))
            trace_since = int(request.query_params.get("trace_since", 0))
        except ValueError:
            return Response(
                {"error": {"code": "invalid", "message": "syslog_since and trace_since must be numbers."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({
            "live": adapter.get_live_state(session),
            "syslog": adapter.get_syslog(session, syslog_since),
            "trace": adapter.get_trace_since(session, trace_since),
        })


class SimulationStreamView(APIView):
    """
    GET /api/v1/labs/simulations/<id>/stream/?syslog_since=<seq>&trace_since=<n>

    Server-sent events: what /updates/ returns, pushed while the workspace
    keeps the connection open, instead of being asked for every 1.5 s.

      event: update     {"live", "syslog", "trace"} as /updates/; sent at
                        once, then whenever something changed (checked
                        every STREAM_TICK seconds)
      event: ended      {"ended", "message"}: the lab stopped (idle, ended
                        by an administrator, replaced, or gone)
      event: reconnect  after STREAM_SECONDS: reconnect with the cursors
                        (so a connection never outlives its access token
                        by long, and server threads are recycled)
      : ping            comment every STREAM_PING seconds when quiet

    Reading the lab counts as using it, as polling does: an open
    workspace keeps its lab from being ended as idle.
    """

    permission_classes = [IsAuthenticated]
    STREAM_TICK = 1.0
    STREAM_PING = 15.0
    STREAM_SECONDS = 300.0

    def perform_content_negotiation(self, request, force=False):
        # The workspace asks for text/event-stream, which no DRF renderer
        # offers: answer errors (401, 404 ...) in JSON rather than 406.
        return super().perform_content_negotiation(request, force=True)

    def get(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        try:
            syslog_since = max(0, int(request.query_params.get("syslog_since", 0)))
            trace_since = int(request.query_params.get("trace_since", 0))
        except ValueError:
            return Response(
                {"error": {"code": "invalid", "message": "syslog_since and trace_since must be numbers."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        response = StreamingHttpResponse(
            self._events(session_id, request.user.pk, syslog_since, trace_since),
            content_type="text/event-stream",
        )
        # No caching, compressing or buffering on the way (Next.js, nginx).
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        return response

    def _events(self, session_id, user_id, syslog_since, trace_since):
        def event(name, data):
            return f"event: {name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"

        # The stream needs no database after the sign-in check: don't hold a
        # connection for minutes per open workspace.
        db_connection.close()
        yield "retry: 2000\n\n"
        started = last_sent = time.monotonic()
        last_live = None
        while True:
            try:
                session = adapter.get_session(session_id, user_id)
            except adapter.SessionNotFound as exc:
                yield event("ended", {
                    "ended": exc.ended,
                    "message": _ENDED_MESSAGES.get(exc.ended, _GONE_MESSAGE),
                })
                return
            live = adapter.get_live_state(session)
            syslog = adapter.get_syslog(session, syslog_since)
            trace = adapter.get_trace_since(session, trace_since)
            now = time.monotonic()
            if live != last_live or syslog["entries"] or trace["trace"]:
                yield event("update", {"live": live, "syslog": syslog, "trace": trace})
                last_live, last_sent = live, now
                syslog_since, trace_since = syslog["last_seq"], trace["next"]
            elif now - last_sent >= self.STREAM_PING:
                yield ": ping\n\n"
                last_sent = now
            if now - started >= self.STREAM_SECONDS:
                yield event("reconnect", {})
                return
            time.sleep(self.STREAM_TICK)


class SimulationConfigsView(APIView):
    """
    GET /api/v1/labs/simulations/<id>/configs/ — what each device keeps when
    the lab stops: a router's or switch's startup-config (what "write
    memory" saved), a switch's VLANs, a router's configuration register, a
    server's services, a PC's address or that it uses DHCP.  The workspace
    reads it on Stop and Save and sends it back (node "config") on Start.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        return Response(adapter.get_lab_configs(session))


class SimulationResetView(APIView):
    """POST /api/v1/labs/simulations/<id>/reset/ — reset the simulation."""

    permission_classes = [IsAuthenticated]

    def post(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        result = adapter.reset_session(session)
        return Response(result)


# ── CLI ───────────────────────────────────────────────────────────────────────

class CLICommandSerializer(drf_serializers.Serializer):
    """Request body for a CLI command."""
    device_id = drf_serializers.CharField(max_length=64)
    command   = drf_serializers.CharField(max_length=1024, allow_blank=True)
    action    = drf_serializers.ChoiceField(
        choices=["execute", "complete", "help", "break", "power_cycle"],
        default="execute",
    )


class SimulationCLIView(APIView):
    """
    POST /api/v1/labs/simulations/<id>/cli/

    Execute, tab-complete, or get help for a CLI command on a device.

    Actions:
      execute  — run the command, return output + prompt + mode
      complete — tab-complete the partial input, return completed string
      help     — return context-sensitive ? help for the partial input
      break        — send Break (router) / press the Mode button (switch);
                     while the device boots it stops in ROMMON / switch:
      power_cycle  — turn the device off and on (unsaved changes are lost)
      Both return the same body as execute; "command" is ignored.

    Request:  { "device_id": "host-a", "command": "sh ip int b", "action": "complete" }
    Response (execute):  { "output": "...", "prompt": "PC-A>", "mode": "user_exec",
                           "awaiting_input": false, "input_hidden": false }
      awaiting_input — the device is reading the next line itself (Password:,
                       Username:, Destination filename?, Press RETURN); the
                       terminal must send it even when empty.
      input_hidden   — do not echo the next line (password prompts).
      boot_window    — the device is booting: Break / the Mode button would
                       stop it in the boot loader; otherwise the terminal
                       sends an empty line to let the boot continue.
    Response (complete): { "completed": "show ip interface brief", "word_done": true, "prompt": "PC-A>" }
    Response (help):      { "help": "...", "prompt": "PC-A>" }
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error

        serializer = CLICommandSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        device_id = serializer.validated_data["device_id"]
        command   = serializer.validated_data["command"]
        action    = serializer.validated_data["action"]

        try:
            cli_session = adapter.get_or_create_cli_session(session, device_id)
        except KeyError as exc:
            return Response(
                {"error": {"code": "not_found", "message": str(exc)}},
                status=status.HTTP_404_NOT_FOUND,
            )

        if action == "complete":
            completed, word_done = cli_session.complete_line(command)
            return Response({
                "completed": completed,
                # False after an interface type ("GigabitEthernet"): the
                # number follows with no space.
                "word_done": word_done,
                "prompt": cli_session.prompt(),
            })

        if action == "help":
            # The ? help is handled by execute() when the input ends with ?
            help_text = cli_session.execute(command + "?") if not command.endswith("?") else cli_session.execute(command)
            return Response({
                "help": help_text,
                "prompt": cli_session.prompt(),
            })

        if action == "break":
            output = cli_session.send_break()
        elif action == "power_cycle":
            output = cli_session.power_cycle()
        else:
            output = cli_session.execute(command)
        # With a Telnet / SSH session open, the terminal talks to the remote
        # device: its mode and prompts (cli/remote.py).
        active = cli_session.active()
        return Response({
            "output": output,
            # Syslog messages the console prints after the command (e.g.
            # %LINK-3-UPDOWN after "no shutdown").
            "console": cli_session.drain_console(),
            "prompt": cli_session.prompt(),
            "mode":   active.mode.name.lower(),
            "awaiting_input": active.pending_input is not None,
            "input_hidden":   cli_session.input_hidden,
            "boot_window":    cli_session.boot_window,
        })


_LOST = "Changes since you last saved or stopped it are lost."
_GONE_MESSAGE = ("This lab isn't running on the server any more (the server may have restarted). "
                 "Start it again to carry on.")
_ENDED_MESSAGES = {
    adapter.ENDED_IDLE:
        f"This lab was stopped after {adapter.IDLE_LIMIT_SECONDS // 60} minutes without use. {_LOST}",
    adapter.ENDED_BY_ADMIN: f"An administrator stopped this lab. {_LOST}",
    adapter.ENDED_REPLACED:
        f"This lab was stopped because you started another one (you can run "
        f"{adapter.MAX_LABS_PER_USER} at a time). {_LOST}",
    adapter.ENDED_RESET:
        "This assignment's lab was reset to the starting lab, so this copy was stopped. "
        "It's kept in your labs, named “(before reset)”. Open the assignment to work in the fresh copy.",
}


def _session_or_404(request, session_id: str):
    """The caller's running lab, or a 404 that says why it stopped, if known.

    Someone else's lab is a 404 too.  ``detail.ended`` is idle, admin or
    replaced when the lab was ended on purpose (the workspace then stops).
    """
    try:
        return adapter.get_session(session_id, request.user.pk), None
    except adapter.SessionNotFound as exc:
        return None, Response(
            {"error": {
                "code": "not_found",
                "message": _ENDED_MESSAGES.get(exc.ended, "Simulation session not found."),
                "detail": {"ended": exc.ended},
            }},
            status=status.HTTP_404_NOT_FOUND,
        )


class SimulationConsoleView(APIView):
    """
    GET /api/v1/labs/simulations/<id>/console/<device_id>/

    New console messages for one device since the console last read them
    (link changes caused by other devices, cables plugged in, ...).  The web
    terminal polls this while it is open.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id: str, device_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        try:
            cli_session = adapter.get_or_create_cli_session(session, device_id)
        except KeyError as exc:
            return Response({"error": {"code": "not_found", "message": str(exc)}},
                            status=status.HTTP_404_NOT_FOUND)
        return Response({"console": cli_session.drain_console(), "prompt": cli_session.prompt()})


class SimulationSyslogView(APIView):
    """GET /api/v1/labs/simulations/<id>/syslog/?since=<seq> — lab-wide log."""

    permission_classes = [IsAuthenticated]

    def get(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        try:
            since = max(0, int(request.query_params.get("since", 0)))
        except ValueError:
            since = 0
        return Response(adapter.get_syslog(session, since))


class SimulationLinksView(APIView):
    """POST /api/v1/labs/simulations/<id>/links/ — cable two devices live."""

    permission_classes = [IsAuthenticated]

    def post(self, request, session_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        serializer = LinkSpecSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            adapter.add_live_link(session, serializer.validated_data)
        except (TopologyError, ConfigurationError) as exc:
            return Response({"error": {"code": "invalid_link", "message": str(exc)}},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.validated_data, status=status.HTTP_201_CREATED)


class SimulationLinkDetailView(APIView):
    """DELETE /api/v1/labs/simulations/<id>/links/<link_id>/ — unplug a cable."""

    permission_classes = [IsAuthenticated]

    def delete(self, request, session_id: str, link_id: str):
        session, error = _session_or_404(request, session_id)
        if error:
            return error
        if not adapter.remove_live_link(session, link_id):
            return Response({"error": {"code": "not_found", "message": "Link not found."}},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Lab persistence (CRUD) ─────────────────────────────────────────────────────


def _lab_queryset():
    """Labs with what the serializers read joined in and copies counted."""
    return (
        Lab.objects.select_related(
            "owner", "parent__owner", "assignment_submission__assignment__course")
        .annotate(copy_count=Count("copies"))
        # Grouping drops Meta.ordering, so order here (id breaks ties for paging).
        .order_by("-updated_at", "-id")
    )


class LabListCreateView(generics.ListCreateAPIView):
    """GET / POST /api/v1/labs/labs/

    Lists the caller's own labs as a plain array (pagination disabled) and
    creates a new lab owned by the caller. The list endpoint uses the
    compact ``LabListSerializer`` (no topology payload, with device/link
    counts); writes use the full ``LabSerializer``.
    """

    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return _lab_queryset().filter(owner=self.request.user)

    def get_serializer_class(self):
        if self.request.method == "GET":
            return LabListSerializer
        return LabSerializer

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user)


class SharedLabListView(generics.ListAPIView):
    """GET /api/v1/labs/labs/shared/ — every shared lab, newest change first.

    Paginated (``?page=``).  ``?q=`` matches the name, description or the
    owner's name; ``?role=instructor|student|admin`` keeps labs shared by
    users with that role; ``?mine=0`` leaves out the caller's own labs.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = LabListSerializer

    def get_queryset(self):
        qs = _lab_queryset().filter(visibility=LabVisibility.PUBLIC)
        params = self.request.query_params
        q = params.get("q", "").strip()
        if q:
            qs = qs.filter(
                Q(name__icontains=q)
                | Q(description__icontains=q)
                | Q(owner__first_name__icontains=q)
                | Q(owner__last_name__icontains=q)
            )
        role = params.get("role", "").strip()
        if role in Role.values:
            qs = qs.filter(owner__role=role)
        if params.get("mine") == "0":
            qs = qs.exclude(owner=self.request.user)
        return qs


class LabDetailView(generics.RetrieveUpdateDestroyAPIView):
    """GET / PATCH / DELETE /api/v1/labs/labs/<lab_id>/

    Anyone signed in can open their own labs and shared ones; another user's
    private lab is a 404.  Only the owner can change or delete a lab, except
    that an admin may unshare (``{"visibility": "private"}``) or delete a
    shared lab.  Everyone else gets a 403 and should make a copy instead.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = LabSerializer
    lookup_url_kwarg = "lab_id"
    lookup_field = "id"

    def get_queryset(self):
        return _lab_queryset().visible_to(self.request.user)

    def _is_admin(self) -> bool:
        return getattr(self.request.user, "role", None) == Role.ADMIN

    def get_object(self):
        lab = super().get_object()
        # Refuse a non-owner's change before validating what they sent.
        if self.request.method not in SAFE_METHODS and lab.owner_id != self.request.user.pk:
            if not self._is_admin():
                verb = "delete" if self.request.method == "DELETE" else "change"
                raise PermissionDenied(
                    f"Only the owner can {verb} this lab. Make a copy to edit it.")
        return lab

    def perform_update(self, serializer):
        lab = serializer.instance
        if lab.owner_id != self.request.user.pk:
            unshare_only = (
                set(serializer.validated_data) == {"visibility"}
                and serializer.validated_data["visibility"] == LabVisibility.PRIVATE
            )
            if not unshare_only:
                raise PermissionDenied("An admin can only unshare another user's lab.")
        if set(serializer.validated_data) != {"folder"}:
            _refuse_if_turned_in(lab, "changed")
        if set(serializer.validated_data) == {"folder"}:
            # Moving a lab between folders doesn't change the lab itself, so
            # it keeps its "modified" time.
            Lab.objects.filter(pk=lab.pk).update(folder=serializer.validated_data["folder"])
            lab.folder = serializer.validated_data["folder"]
            return
        serializer.save()


    def perform_destroy(self, instance):
        _refuse_if_turned_in(instance, "deleted")
        instance.delete()


def _refuse_if_turned_in(lab: Lab, verb: str) -> None:
    """A lab turned in for an assignment stays as it was handed in."""
    submission = assignment_submission(lab)
    if submission is not None and submission.locked:
        raise PermissionDenied(
            f"This lab is turned in for “{submission.assignment.title}”, so it can't be {verb}. "
            "Unsubmit it on the assignment page to keep working, or save a copy.")


class LabCopyView(APIView):
    """POST /api/v1/labs/labs/<lab_id>/copy/ — copy a lab into your own labs.

    Works on your own labs and on shared ones.  The copy is private, owned by
    the caller, and records the source as its ``parent``; it is independent
    of the source from then on.  Body: optional ``{"name": ...}`` (default
    "<name> (copy)").
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, lab_id):
        source = get_object_or_404(Lab.objects.visible_to(request.user), id=lab_id)
        body = LabCopySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        name = (body.validated_data.get("name") or "").strip()
        if not name:
            name = f"{source.name} (copy)"[:200]
        copy = Lab.objects.create(
            owner=request.user,
            name=name,
            description=source.description,
            topology=copy_module.deepcopy(source.topology),
            parent=source,
        )
        copy = _lab_queryset().get(pk=copy.pk)
        return Response(
            LabSerializer(copy, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


# ── Folders ────────────────────────────────────────────────────────────────────


class LabFolderListCreateView(generics.ListCreateAPIView):
    """GET / POST /api/v1/labs/folders/ — the caller's folders.

    The list is every folder as a plain array (``parent`` links them into a
    tree); the client shows one level at a time.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = LabFolderSerializer
    pagination_class = None

    def get_queryset(self):
        return LabFolder.objects.filter(owner=self.request.user)


class LabFolderDetailView(generics.RetrieveUpdateDestroyAPIView):
    """GET / PATCH / DELETE /api/v1/labs/folders/<folder_id>/

    PATCH renames (``name``) or moves (``parent``) a folder.  DELETE removes
    the folder but keeps what it holds: its labs and folders move up to its
    parent.  Another user's folder is a 404.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = LabFolderSerializer
    lookup_url_kwarg = "folder_id"
    lookup_field = "id"

    def get_queryset(self):
        return LabFolder.objects.filter(owner=self.request.user)

    @transaction.atomic
    def perform_destroy(self, instance):
        Lab.objects.filter(folder=instance).update(folder=instance.parent)
        LabFolder.objects.filter(parent=instance).update(
            parent=instance.parent, updated_at=timezone.now())
        instance.delete()

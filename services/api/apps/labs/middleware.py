"""
apps.labs.middleware
~~~~~~~~~~~~~~~~~~~~
LabWorkerProxyMiddleware: in the main API, when labs run in lab workers,
pass a request for a worker's lab (``/api/v1/labs/simulations/w<i>-…``) on
to that worker and return its answer.

The web server's proxy normally sends these requests to the worker itself
(see next.config.ts); this covers clients that talk to the main API
directly.
"""

from __future__ import annotations

import re

from django.http import HttpResponse, JsonResponse, StreamingHttpResponse

from .services import lab_workers

_PATH = re.compile(r"^/api/v1/labs/simulations/(w\d+-[^/]+)/")
# Request headers passed on to the worker.
_PASS = ("HTTP_AUTHORIZATION", "CONTENT_TYPE", "HTTP_ACCEPT")


class LabWorkerProxyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        m = _PATH.match(request.path)
        if not m or not lab_workers.routes():
            return self.get_response(request)
        i = lab_workers.worker_of(m.group(1))
        if i is None:
            return self.get_response(request)
        headers = {}
        for key in _PASS:
            if request.META.get(key):
                name = key.removeprefix("HTTP_").replace("_", "-").title()
                headers[name] = request.META[key]
        path = request.get_full_path()
        if request.path.endswith("/stream/"):
            return self._stream(i, request, path, headers)
        status, content_type, body = lab_workers.forward(
            i, request.method, path, headers, request.body or None)
        if status is None:
            return JsonResponse(
                {"error": {"code": "lab_worker_unavailable",
                           "message": "The server running this lab isn't responding. Start the lab again."}},
                status=503)
        return HttpResponse(body, status=status, content_type=content_type or None)

    @staticmethod
    def _stream(i, request, path, headers):
        res = lab_workers.open_stream(i, path, headers)
        if res is None:
            return JsonResponse(
                {"error": {"code": "lab_worker_unavailable",
                           "message": "The server running this lab isn't responding. Start the lab again."}},
                status=503)
        if res.status != 200:
            return HttpResponse(res.read(), status=res.status,
                                content_type=res.headers.get("Content-Type") or None)

        def chunks():
            try:
                while chunk := res.read1(4096):
                    yield chunk
            finally:
                res.close()

        response = StreamingHttpResponse(chunks(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        return response


class UsageSamplerMiddleware:
    """Starts the server-usage sampler (services/system_usage.py) when this
    process begins serving requests, so management commands don't."""

    def __init__(self, get_response):
        self.get_response = get_response
        from .services import system_usage
        system_usage.start_sampler()

    def __call__(self, request):
        return self.get_response(request)

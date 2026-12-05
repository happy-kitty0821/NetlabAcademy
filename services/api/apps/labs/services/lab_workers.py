"""
apps.labs.services.lab_workers
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Running labs spread over several lab worker processes.

A running lab lives in the memory of one Python process, and one process
uses one CPU core.  With ``LAB_WORKERS = N`` (N > 0) the API runs as a main
process plus N lab workers: copies of the same API on ports
``LAB_WORKER_PORT_BASE + i``, each started with ``LAB_WORKER_INDEX = i``.

  * A worker's labs have ids starting ``w<i>-``.  The web server's proxy
    (next.config.ts) sends every request for such a lab straight to worker
    i; ``LabWorkerProxyMiddleware`` does the same for requests that reach
    the main API instead.
  * The main API starts labs on the worker with the fewest, applies the
    per-person limit across workers, and gathers every worker's labs for
    the administrators' Live labs page.
  * Workers answer the main API's internal calls when they carry the
    shared key (derived from SECRET_KEY).

With ``LAB_WORKERS = 0`` (the default, and in tests) labs run in the API
process itself, as before.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import urllib.error
import urllib.request
from typing import Any, Optional

from django.conf import settings

KEY_HEADER = "X-Lab-Worker-Key"
_ID = re.compile(r"^w(\d+)-")
INTERNAL_LIST = "/api/v1/labs/internal/labs/"


def routes() -> bool:
    """True in the main API when labs run in workers."""
    return settings.LAB_WORKERS > 0 and settings.LAB_WORKER_INDEX is None


def worker_of(session_id: str) -> Optional[int]:
    """The worker holding a lab, from its id; None for a lab of this process."""
    m = _ID.match(session_id or "")
    if not m:
        return None
    i = int(m.group(1))
    return i if i < settings.LAB_WORKERS else None


def internal_key() -> str:
    return hmac.new(settings.SECRET_KEY.encode(), b"netlab-lab-worker", hashlib.sha256).hexdigest()


def valid_key(value: Optional[str]) -> bool:
    return bool(value) and hmac.compare_digest(value, internal_key())


def forward(i: int, method: str, path: str, headers: dict[str, str],
            body: Optional[bytes] = None, timeout: float = 30
            ) -> tuple[Optional[int], str, bytes]:
    """
    Send one HTTP request to worker *i*.  Returns (status, content type,
    body); status None when the worker can't be reached.
    """
    url = f"http://{settings.LAB_WORKER_HOST}:{settings.LAB_WORKER_PORT_BASE + i}{path}"
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.status, res.headers.get("Content-Type", ""), res.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()
    except (urllib.error.URLError, OSError):
        return None, "", b""


def open_stream(i: int, path: str, headers: dict[str, str]):
    """Open a server-sent event stream on worker *i*: the response (read
    it as it comes), or None when the worker can't be reached."""
    url = f"http://{settings.LAB_WORKER_HOST}:{settings.LAB_WORKER_PORT_BASE + i}{path}"
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)
    except urllib.error.HTTPError as exc:
        return exc
    except (urllib.error.URLError, OSError):
        return None


def call(i: int, method: str, path: str, *, data: Any = None,
         headers: Optional[dict[str, str]] = None, internal: bool = False
         ) -> tuple[Optional[int], Any]:
    """JSON request to worker *i*: (status, decoded body or None)."""
    sent = {"Content-Type": "application/json", **(headers or {})}
    if internal:
        sent[KEY_HEADER] = internal_key()
    status, _, raw = forward(i, method, path, sent,
                             None if data is None else json.dumps(data).encode())
    try:
        return status, (json.loads(raw) if raw else None)
    except ValueError:
        return status, None


def all_labs() -> tuple[list[dict[str, Any]], list[int]]:
    """Every worker's running labs (adapter.summary dicts, plus "worker"),
    and the workers that didn't answer."""
    labs, down = [], []
    for i in range(settings.LAB_WORKERS):
        status, body = call(i, "GET", INTERNAL_LIST, internal=True)
        if status != 200 or not isinstance(body, list):
            down.append(i)
            continue
        labs.extend({**lab, "worker": i} for lab in body)
    return labs, down


def end(session_id: str, reason: str) -> Optional[bool]:
    """End a lab on its worker: True, False if it wasn't running, None if
    the worker can't be reached."""
    i = worker_of(session_id)
    if i is None:
        return False
    status, _ = call(i, "DELETE", f"{INTERNAL_LIST}{session_id}/?reason={reason}", internal=True)
    if status is None:
        return None
    return status == 204


def least_busy(labs: list[dict[str, Any]], down: list[int]) -> Optional[int]:
    """The answering worker with the fewest running labs."""
    counts = {i: 0 for i in range(settings.LAB_WORKERS) if i not in down}
    for lab in labs:
        if lab["worker"] in counts:
            counts[lab["worker"]] += 1
    return min(counts, key=lambda i: (counts[i], i)) if counts else None

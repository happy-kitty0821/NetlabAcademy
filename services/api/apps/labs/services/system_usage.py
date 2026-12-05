"""
apps.labs.services.system_usage
-------------------------------
How busy the server is, for the administrators' Live labs page: the
machine's CPU and memory, each API process's share (the main API and every
lab worker), and the labs running.  psutil reads the numbers on Windows,
Linux and macOS alike.

``snapshot()`` is the reading right now.  In the main API process a sampler
thread saves one every USAGE_SAMPLE_SECONDS as a UsageSample row, so the
page can chart the last hour up to the last USAGE_KEEP_DAYS days, and old
rows are deleted as new ones come in.

CPU percentages are measured between two readings.  Each caller (the page,
the sampler) keeps its own previous reading, so the sampler's numbers
average its whole interval however often the page asks.
"""

from __future__ import annotations

import logging
import os
import platform
import threading
import time
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any, Optional

import psutil
from django.conf import settings
from django.db import connection
from django.utils import timezone

from . import lab_workers
from . import simulation_adapter as adapter

log = logging.getLogger(__name__)

INTERNAL_USAGE = "/api/v1/labs/internal/usage/"
# A lab unused this long counts as idle (as on the Live labs page).
IDLE_SECONDS = 5 * 60
# The first reading of a meter waits this long to have something to measure.
_PRIME_SECONDS = 0.25


class _Meter:
    """CPU use since this meter's previous reading: the machine (percent of
    all cores) and this process (percent of one core)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._last: Optional[tuple[float, float, float, float]] = None
        self._proc = psutil.Process(os.getpid())

    def _now(self) -> tuple[float, float, float, float]:
        t = psutil.cpu_times()
        total = sum(t)
        idle = t.idle + getattr(t, "iowait", 0.0)
        p = self._proc.cpu_times()
        return time.monotonic(), p.user + p.system, total - idle, total

    def read(self) -> tuple[float, float]:
        with self._lock:
            if self._last is None:
                self._last = self._now()
                time.sleep(_PRIME_SECONDS)
            now = self._now()
            wall, proc, busy, total = (a - b for a, b in zip(now, self._last))
            self._last = now
        machine = 100.0 * busy / total if total > 0 else 0.0
        process = 100.0 * proc / wall if wall > 0 else 0.0
        return round(max(0.0, min(100.0, machine)), 1), round(max(0.0, process), 1)


_meters: dict[str, _Meter] = {}
_meters_lock = threading.Lock()


def _meter(key: str) -> _Meter:
    with _meters_lock:
        if key not in _meters:
            _meters[key] = _Meter()
        return _meters[key]


def this_process(key: str = "live") -> dict[str, Any]:
    """This process: pid, CPU (percent of one core), memory in use (bytes),
    and the machine's CPU over the same span."""
    machine_cpu, cpu = _meter(key).read()
    return {
        "pid": os.getpid(),
        "cpu_percent": cpu,
        "memory": psutil.Process(os.getpid()).memory_info().rss,
        "machine_cpu_percent": machine_cpu,
    }


def running_labs() -> tuple[list[dict], list[int]]:
    """Every running lab as adapter.summary dicts, and unreachable workers."""
    if lab_workers.routes():
        return lab_workers.all_labs()
    return [adapter.summary(s) for s in adapter.running_sessions()], []


def snapshot(key: str = "live") -> dict[str, Any]:
    """The server right now (see the module docstring)."""
    me = this_process(key)
    mem = psutil.virtual_memory()
    labs, down = running_labs()

    processes = [{"role": "api", "index": None, "up": True, "labs": None,
                  "pid": me["pid"], "cpu_percent": me["cpu_percent"], "memory": me["memory"]}]
    if lab_workers.routes():
        per_worker: dict[int, int] = {}
        for lab in labs:
            per_worker[lab["worker"]] = per_worker.get(lab["worker"], 0) + 1
        for i in range(settings.LAB_WORKERS):
            status, body = (None, None) if i in down else lab_workers.call(
                i, "GET", f"{INTERNAL_USAGE}?key={key}", internal=True)
            up = status == 200 and isinstance(body, dict)
            processes.append({
                "role": "worker", "index": i, "up": up, "labs": per_worker.get(i, 0),
                "pid": body.get("pid") if up else None,
                "cpu_percent": body.get("cpu_percent") if up else None,
                "memory": body.get("memory") if up else None,
            })
    else:
        processes[0]["labs"] = len(labs)

    return {
        "at": timezone.now().isoformat(),
        "labs": len(labs),
        "people": len({s["owner_id"] for s in labs if s.get("owner_id")}),
        "idle_labs": sum(1 for s in labs if s["idle_seconds"] >= IDLE_SECONDS),
        "devices": sum(s["device_count"] for s in labs),
        "server": {
            "cpu_percent": me["machine_cpu_percent"],
            "cpu_count": psutil.cpu_count() or 1,
            "memory_used": mem.total - mem.available,
            "memory_total": mem.total,
            "memory_percent": round(mem.percent, 1),
            "platform": f"{platform.system()} {platform.release()}".strip(),
        },
        "processes": processes,
        "workers_down": down,
    }


# ── Saving samples ────────────────────────────────────────────────────────────

def record() -> Optional[Any]:
    """Save one UsageSample of the server now (and delete those past
    USAGE_KEEP_DAYS).  Skipped, returning None, when another process saved
    one less than most of an interval ago (several API processes running)."""
    from ..models import UsageSample

    every = settings.USAGE_SAMPLE_SECONDS
    now = timezone.now()
    if UsageSample.objects.filter(at__gt=now - timedelta(seconds=every * 0.8)).exists():
        return None
    snap = snapshot("sample")
    ours = [p for p in snap["processes"] if p["up"]]
    sample = UsageSample.objects.create(
        at=now,
        labs=snap["labs"],
        people=snap["people"],
        idle_labs=snap["idle_labs"],
        devices=snap["devices"],
        cpu_percent=snap["server"]["cpu_percent"],
        memory_percent=snap["server"]["memory_percent"],
        memory_used=snap["server"]["memory_used"],
        memory_total=snap["server"]["memory_total"],
        api_cpu_percent=round(sum(p["cpu_percent"] or 0 for p in ours), 1),
        api_memory=sum(p["memory"] or 0 for p in ours),
        processes=[{k: p[k] for k in ("role", "index", "up", "labs", "cpu_percent", "memory")}
                   for p in snap["processes"]],
    )
    UsageSample.objects.filter(at__lt=now - timedelta(days=settings.USAGE_KEEP_DAYS)).delete()
    return sample


_sampler_started = False
_sampler_lock = threading.Lock()


def start_sampler() -> None:
    """Save a sample every USAGE_SAMPLE_SECONDS in the background (once per
    process; not in lab workers, whose numbers the main API gathers)."""
    global _sampler_started
    every = settings.USAGE_SAMPLE_SECONDS
    if every <= 0 or settings.LAB_WORKER_INDEX is not None:
        return
    with _sampler_lock:
        if _sampler_started:
            return
        _sampler_started = True

    def loop():
        _meter("sample").read()         # start measuring from now
        while True:
            time.sleep(every)
            try:
                record()
            except Exception:           # never let the sampler die
                log.exception("Saving a usage sample failed")
            finally:
                connection.close()

    threading.Thread(target=loop, name="usage-sampler", daemon=True).start()


# ── Reading them back ─────────────────────────────────────────────────────────

# Range -> (span, bucket): about 60-180 points per chart.
RANGES: dict[str, tuple[timedelta, timedelta]] = {
    "1h": (timedelta(hours=1), timedelta(minutes=1)),
    "24h": (timedelta(hours=24), timedelta(minutes=10)),
    "7d": (timedelta(days=7), timedelta(hours=1)),
    "30d": (timedelta(days=30), timedelta(hours=6)),
    "90d": (timedelta(days=90), timedelta(hours=12)),
}


def history(range_key: str) -> dict[str, Any]:
    """Saved samples over a range, in buckets: the peak labs and people,
    the average and peak CPU, the average memory.  A bucket with no sample
    (the server was off) is null, so charts show the gap."""
    from ..models import UsageSample

    span, bucket = RANGES[range_key]
    end = timezone.now()
    start = end - span
    step = bucket.total_seconds()
    # Buckets aligned to the step, so the same minute always lands in the same one.
    first = int(start.timestamp() // step * step)
    count = int((end.timestamp() - first) // step) + 1
    acc: list[Optional[dict[str, float]]] = [None] * count

    rows = (UsageSample.objects.filter(at__gte=start).order_by("at")
            .values_list("at", "labs", "people", "cpu_percent", "memory_percent", "api_cpu_percent"))
    peak = None
    for at, labs, people, cpu, mem, api_cpu in rows.iterator():
        i = int((at.timestamp() - first) // step)
        if not 0 <= i < count:
            continue
        b = acc[i]
        if b is None:
            b = acc[i] = {"n": 0, "labs": 0, "people": 0, "cpu": 0.0, "cpu_max": 0.0, "mem": 0.0, "api": 0.0}
        b["n"] += 1
        b["labs"] = max(b["labs"], labs)
        b["people"] = max(b["people"], people)
        b["cpu"] += cpu
        b["cpu_max"] = max(b["cpu_max"], cpu)
        b["mem"] += mem
        b["api"] += api_cpu
        if peak is None or labs > peak[0]:
            peak = (labs, people, at)

    points = []
    for i, b in enumerate(acc):
        at = datetime.fromtimestamp(first + i * step, tz=dt_timezone.utc).isoformat()
        if b is None:
            points.append({"at": at, "labs": None, "people": None, "cpu_percent": None,
                           "cpu_max": None, "memory_percent": None, "api_cpu_percent": None})
        else:
            n = b["n"]
            points.append({"at": at, "labs": b["labs"], "people": b["people"],
                           "cpu_percent": round(b["cpu"] / n, 1), "cpu_max": round(b["cpu_max"], 1),
                           "memory_percent": round(b["mem"] / n, 1),
                           "api_cpu_percent": round(b["api"] / n, 1)})
    return {
        "range": range_key,
        "bucket_seconds": int(step),
        "points": points,
        "peak": {"labs": peak[0], "people": peak[1], "at": peak[2].isoformat()} if peak else None,
        "sample_every_seconds": settings.USAGE_SAMPLE_SECONDS,
        "keep_days": settings.USAGE_KEEP_DAYS,
    }

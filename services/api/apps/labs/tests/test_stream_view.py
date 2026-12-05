"""
apps.labs.tests.test_stream_view
--------------------------------
/stream/: what /updates/ returns, pushed as server-sent events while the
workspace keeps the connection open.
"""

from __future__ import annotations

import json
from unittest import mock

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.labs.services import lab_workers
from apps.labs.services import simulation_adapter as adapter
from apps.labs.tests.test_updates_view import TOPOLOGY
from apps.labs.views import SimulationStreamView


def parse(chunk) -> tuple[str, object]:
    """One SSE block: (event name, data), ("ping", None) or ("retry", ms)."""
    text = chunk.decode() if isinstance(chunk, bytes) else chunk
    assert text.endswith("\n\n"), text
    name, data = "message", None
    for line in text.strip("\n").split("\n"):
        if line.startswith(":"):
            return "ping", None
        if line.startswith("retry:"):
            return "retry", int(line[6:])
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data = json.loads(line[5:])
    return name, data


# No waiting between checks in tests.
@mock.patch.object(SimulationStreamView, "STREAM_TICK", 0)
class StreamViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="sam@example.com", password="x")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        res = self.client.post("/api/v1/labs/simulations/", TOPOLOGY, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.sid = res.json()["id"]
        self.base = f"/api/v1/labs/simulations/{self.sid}"

    def tearDown(self):
        adapter.delete_session(self.sid)

    def open(self, query="syslog_since=0&trace_since=0", client=None):
        # As the workspace asks for it.
        res = (client or self.client).get(f"{self.base}/stream/?{query}", HTTP_ACCEPT="text/event-stream")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Content-Type"], "text/event-stream")
        self.assertEqual(res["Cache-Control"], "no-cache, no-transform")
        self.assertEqual(res["X-Accel-Buffering"], "no")
        events = iter(res.streaming_content)
        self.assertEqual(parse(next(events)), ("retry", 2000))
        self.addCleanup(res.close)
        return events

    def test_first_event_is_the_full_update(self):
        events = self.open()
        name, data = parse(next(events))
        self.assertEqual(name, "update")
        self.assertEqual(set(data), {"live", "syslog", "trace"})
        self.assertEqual(data["live"]["devices"]["sw1"]["hostname"], "SW1")
        updates = self.client.get(f"{self.base}/updates/?syslog_since=0&trace_since=0").json()
        self.assertEqual(data["live"], updates["live"])

    def test_pushes_changes_and_reads_on_from_them(self):
        events = self.open()
        _, first = parse(next(events))
        res = self.client.post(f"{self.base}/cli/", {"device_id": "pc1", "command": "ping 10.0.0.2"},
                               format="json")
        self.assertEqual(res.status_code, 200, res.content)
        name, data = parse(next(events))
        self.assertEqual(name, "update")
        self.assertTrue(data["trace"]["trace"], "the ping's frames")
        self.assertEqual(data["trace"]["start"], first["trace"]["next"])

    @mock.patch.object(SimulationStreamView, "STREAM_PING", 0)
    def test_pings_while_nothing_changes(self):
        events = self.open()
        self.assertEqual(parse(next(events))[0], "update")
        self.assertEqual(parse(next(events)), ("ping", None))

    @mock.patch.object(SimulationStreamView, "STREAM_SECONDS", 0)
    def test_asks_for_a_reconnect_after_a_while(self):
        events = self.open()
        self.assertEqual(parse(next(events))[0], "update")
        self.assertEqual(parse(next(events)), ("reconnect", {}))
        self.assertRaises(StopIteration, next, events)

    def test_says_when_an_administrator_ends_the_lab(self):
        events = self.open()
        self.assertEqual(parse(next(events))[0], "update")
        adapter.end_session(self.sid, adapter.ENDED_BY_ADMIN)
        name, data = parse(next(events))
        self.assertEqual(name, "ended")
        self.assertEqual(data["ended"], adapter.ENDED_BY_ADMIN)
        self.assertIn("administrator", data["message"])
        self.assertRaises(StopIteration, next, events)

    def test_someone_elses_or_a_missing_lab_is_not_found(self):
        other = APIClient()
        other.force_authenticate(user=User.objects.create_user(email="kim@example.com", password="x"))
        self.assertEqual(other.get(f"{self.base}/stream/").status_code, 404)
        # Errors come back as JSON even when the client asked for a stream.
        res = other.get(f"{self.base}/stream/", HTTP_ACCEPT="text/event-stream")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json()["error"]["code"], "not_found")
        self.assertEqual(self.client.get("/api/v1/labs/simulations/nope/stream/").status_code, 404)

    def test_needs_a_login_and_number_cursors(self):
        self.assertEqual(APIClient().get(f"{self.base}/stream/").status_code, 401)
        res = self.client.get(f"{self.base}/stream/?trace_since=abc")
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["error"]["code"], "invalid")


class FakeStream:
    """What lab_workers.open_stream returns: an HTTP response read as it comes."""

    def __init__(self, status=200, chunks=(), body=b"", ctype="text/event-stream"):
        self.status, self.headers, self._body = status, {"Content-Type": ctype}, body
        self._chunks = list(chunks)
        self.closed = False

    def read1(self, n):
        return self._chunks.pop(0) if self._chunks else b""

    def read(self):
        return self._body

    def close(self):
        self.closed = True


@override_settings(LAB_WORKERS=2, LAB_WORKER_INDEX=None)
class StreamProxyTests(TestCase):
    """A stream request for a worker's lab reaching the main API is passed through."""

    URL = "/api/v1/labs/simulations/w1-abc/stream/?syslog_since=0&trace_since=0"

    def test_passes_the_workers_events_through_as_they_come(self):
        fake = FakeStream(chunks=[b"retry: 2000\n\n", b"event: update\ndata: {}\n\n"])
        with mock.patch.object(lab_workers, "open_stream", return_value=fake) as opened:
            res = APIClient().get(self.URL, HTTP_AUTHORIZATION="Bearer t", HTTP_ACCEPT="text/event-stream")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res["Content-Type"], "text/event-stream")
            self.assertEqual(res["X-Accel-Buffering"], "no")
            self.assertEqual(list(res.streaming_content),
                             [b"retry: 2000\n\n", b"event: update\ndata: {}\n\n"])
        i, path, headers = opened.call_args.args
        self.assertEqual((i, path), (1, self.URL))
        self.assertEqual(headers["Authorization"], "Bearer t")
        self.assertTrue(fake.closed)

    def test_passes_the_workers_errors_on(self):
        fake = FakeStream(status=404, body=b'{"error":{"code":"not_found"}}', ctype="application/json")
        with mock.patch.object(lab_workers, "open_stream", return_value=fake):
            res = APIClient().get(self.URL)
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json()["error"]["code"], "not_found")

    def test_a_worker_that_is_down(self):
        with mock.patch.object(lab_workers, "open_stream", return_value=None):
            res = APIClient().get(self.URL)
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json()["error"]["code"], "lab_worker_unavailable")

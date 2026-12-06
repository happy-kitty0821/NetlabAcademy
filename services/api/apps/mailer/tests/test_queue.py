"""
apps.mailer.tests.test_queue
----------------------------
Outside the test runner, emails go out from one background thread, one
after another, once the request's transaction has committed.
"""

from __future__ import annotations

import threading
from unittest import mock

from django.test import TestCase, override_settings

from apps.mailer import service
from apps.mailer.models import EmailKind


@override_settings(EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend", EMAIL_SEND_ASYNC=True)
class QueueTests(TestCase):
    def test_sent_in_order_from_one_thread_after_commit(self):
        sent: list[tuple[str, str]] = []

        def deliver(row_id, message, background):
            # Stands in for the real one, which also updates the log row (a
            # separate connection the test database would refuse).
            sent.append((message.to[0], threading.current_thread().name, background))

        with mock.patch.object(service, "_deliver", side_effect=deliver):
            with self.captureOnCommitCallbacks(execute=True):
                for n in range(3):
                    service.send_email(EmailKind.TEST, f"p{n}@example.edu", "Hi", "test", {"sent_by": "QA"})
                self.assertEqual(sent, [])          # nothing before the commit
            service._outbox.join()
        self.assertEqual(sent, [(f"p{n}@example.edu", "mailer", True) for n in range(3)])

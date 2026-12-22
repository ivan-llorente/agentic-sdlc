"""One observation per phase, independent of the content of a local review."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from inspect import signature
from io import StringIO
import json
import subprocess
from threading import Barrier, Lock
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from review_attempt_application import run_observed
from review_attempt_domain import ReviewAttempt
from review_observation import bind_observed_review
from review_tool import bind_review
import test_review as fixtures
from test_review_consumer import assignment


class Attempts(unittest.TestCase):
    def test_only_known_status_strings_leave_the_attempt(self):
        attempt = ReviewAttempt("binding", "attempt")
        start = attempt.started("start", "then")
        start.clear()
        for value in ("private detail", ["planned"], None, dict(secret=True), True):
            self.assertEqual(attempt.finished("end", "now", 12, value),
                             dict(schema=1, binding_id="binding", attempt_id="attempt", event_id="end",
                                  phase="finished", at="now", duration_ns=12, outcome="failed"))

    def test_duration_uses_a_separate_clock_and_a_failure_is_not_retried(self):
        events = []
        review = Mock(side_effect=RuntimeError("private diagnostic"))
        with self.assertRaises(RuntimeError):
            run_observed(review=review, binding_id="binding", observe=events.append,
                         mark_degraded=self.fail, new_id=iter(("one", "two", "three")).__next__,
                         now=iter(("12:00", "11:00")).__next__, monotonic_ns=iter((0, 7)).__next__)
        review.assert_called_once_with()
        self.assertEqual(events[1]["duration_ns"], 7)
        self.assertEqual(events[1]["outcome"], "failed")
        self.assertNotIn("private", repr(events))


class ObservedTool(unittest.TestCase):
    def setUp(self):
        lab = self.lab = fixtures.LocalReview()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        lab.integrate(lab.head)
        self.job = assignment(lab.policy, lab.head) | dict(profile_path=lab.path, data=lab.client)
        self.events = []
        self.host = bind_observed_review(observe=self.events.append, **self.job)

    def check_events(self, host, outcomes):
        self.assertFalse(host.degraded)
        self.assertEqual(len(self.events), 2 * len(outcomes))
        # Deduplication of redelivered events must preserve every original phase.
        by_id = {e["event_id"]: e for e in self.events + self.events}
        self.assertEqual(len(by_id), len(self.events))
        attempts = {}
        for e in self.events:
            fields = {"schema", "binding_id", "attempt_id", "event_id", "phase", "at"}
            if e["phase"] == "finished":
                fields.update(("duration_ns", "outcome"))
                self.assertIs(type(e["duration_ns"]), int)
                self.assertGreaterEqual(e["duration_ns"], 0)
            self.assertEqual(set(e), fields)
            self.assertEqual(e["schema"], 1)
            self.assertEqual(e["binding_id"], host.binding_id)
            self.assertEqual(datetime.fromisoformat(e["at"]).utcoffset(), timedelta())
            for key in ("binding_id", "attempt_id", "event_id"):
                self.assertEqual(UUID(hex=e[key]).version, 4)
            attempts.setdefault(e["attempt_id"], []).append(e)
        self.assertEqual(len(attempts), len(outcomes))
        for pair, outcome in zip(attempts.values(), outcomes, strict=True):
            self.assertEqual([e["phase"] for e in pair], ["started", "finished"])
            self.assertEqual(pair[1]["outcome"], outcome)

    def test_same_result_withdrawal_and_failure_after_success(self):
        lab = self.lab
        review = self.host.review_commit
        first = review()
        self.assertEqual(first["status"], "planned")
        self.assertIn(lab.link_id, repr(first))
        self.assertEqual(review(), first)
        lab.post("review", version=3, request_id="withdraw-link", id=lab.link_id, revision=2, state="withdrawn")
        fresh = review()
        self.assertEqual([c["action"] for c in fresh["checks"]], ["request_support"] * 2)
        self.assertNotIn(lab.link_id, repr(fresh))
        lab.configure(lab.t.cfg | dict(token="x"*43))
        self.assertEqual(review(), {"status": "denied"})
        lab.configure(lab.t.cfg)
        self.assertEqual(review(), fresh)
        lab.t.stop()
        self.assertEqual(review(), {"status": "unverified"})
        self.check_events(self.host, ["planned"] * 3 + ["denied", "planned", "unverified"])
        for marker in (lab.t.cfg["token"], "x"*43, lab.head, lab.link_id, lab.t.key, str(lab.path),
                       str(lab.client), self.job["profile_sha256"], "org/web", "W-81", "/preferences",
                       "Verify retries", "Recover latest", "Keep last copy", "Publish secrets"):
            self.assertNotIn(marker, json.dumps(self.events))

    def test_overlapping_invocations_remain_paired(self):
        barrier = Barrier(2, timeout=10)
        lock = Lock()

        def collect(event):
            with lock:
                self.events.append(event)
            if event["phase"] == "started":
                barrier.wait()

        host = bind_observed_review(observe=collect, **self.job)
        self.assertNotEqual(host.binding_id, self.host.binding_id)
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(host.review_commit) for _ in range(2)]
            first, second = (f.result(timeout=45) for f in calls)
        self.assertEqual(first["status"], "planned")
        self.assertEqual(first, second)
        self.assertEqual([e["phase"] for e in self.events[:2]], ["started", "started"])
        self.check_events(host, ["planned", "planned"])

    def test_observer_failure_never_changes_or_repeats_a_read(self):
        expected = bind_review(**self.job)()
        self.assertEqual(expected["status"], "planned")
        self.assertEqual(self.events, [])
        for phase in ("started", "finished"):
            def fail_once(event):
                self.events.append(event.copy())
                event.clear()
                if len(self.events) <= 2 and self.events[-1]["phase"] == phase:
                    raise RuntimeError("private diagnostic")

            self.events.clear()
            host = bind_observed_review(observe=fail_once, **self.job)
            output = StringIO()
            with patch("review_tool.subprocess.run", wraps=subprocess.run) as run, \
                    redirect_stderr(output), redirect_stdout(output):
                self.assertEqual(host.review_commit(), expected)
                self.assertTrue(host.degraded)
                self.assertEqual(host.review_commit(), expected)
                self.assertTrue(host.degraded)
                self.assertEqual(run.call_count, 2)
            self.assertEqual([e["phase"] for e in self.events], ["started", "finished"] * 2)
            self.assertEqual(output.getvalue(), "")
            self.assertNotIn("private diagnostic", repr(self.events))
            self.assertFalse(self.host.degraded)

    def test_only_zero_argument_tool_and_no_diagnostics(self):
        review = self.host.review_commit
        self.assertEqual(review.__name__, "review_commit")
        self.assertFalse(signature(review).parameters)
        with self.assertRaises(TypeError):
            review(b"previous")
        for field in (*self.job, "observe", "binding_id", "attempt_id", "stdout", "executable"):
            with self.assertRaises(TypeError):
                review(**{field: "other"})
        self.assertFalse(self.events)
        with patch("review_tool.subprocess.run", side_effect=OSError("private diagnostic")):
            self.assertEqual(review(), {"status": "unverified"})
        self.lab.path.write_bytes(self.job["profile"] + b"\n")
        self.assertEqual(review(), {"status": "profile_mismatch"})
        self.check_events(self.host, ["unverified", "profile_mismatch"])
        self.assertNotIn("private diagnostic", repr(self.events))

    def test_incomplete_observation_cannot_hide_invalid_input(self):
        async def unsupported(event):
            self.events.append(event)

        invalid = self.job | dict(task=bytearray(b"secret"))
        with patch("review_tool.subprocess.run") as run:
            host = bind_observed_review(observe=unsupported, **invalid)
            self.assertEqual(host.review_commit(), {"status": "invalid_input"})
            self.assertTrue(host.degraded)
            self.assertFalse(self.events)
            host = bind_observed_review(observe=self.events.append, **invalid)
            with patch("review_observation.monotonic_ns", side_effect=OSError("private clock")):
                self.assertEqual(host.review_commit(), {"status": "invalid_input"})
            self.assertTrue(host.degraded)
            self.assertEqual([e["phase"] for e in self.events], ["started"])
            self.assertEqual(host.review_commit(), {"status": "invalid_input"})
            self.assertTrue(host.degraded)
            self.assertEqual(self.events[-1]["outcome"], "invalid_input")
            self.assertNotIn("secret", repr(self.events))
            self.assertNotIn("private clock", repr(self.events))
            run.assert_not_called()

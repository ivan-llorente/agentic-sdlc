"""Fresh Git repositories and a real loopback service with independent test grants."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
from http.client import HTTPConnection
import json
import secrets
import unittest
from unittest.mock import patch

import contract_sync
from contract_sync import Mainline
from sync_application import run
from sync_domain import Mark, Reading, State
import test_contract_producer as fixtures
from test_contract_producer import encode, profile, spec


class Plans(unittest.TestCase):
    def test_equal_commits_are_not_order_and_an_unverified_predecessor_blocks_writes(self):
        old, commit = "f"*40, "a"*40
        reading = Reading(old, 3, "id", 1, "b"*64)
        state = State(Mark(commit, 8), reading)
        self.assertTrue(state.difference)
        self.assertEqual(state.plan(commit, record=False), "prepare")
        self.assertIsNone(State(None, reading).difference)

        class Divergent:
            def tip(self): return commit
            def state(self): return state
            def descends_from(self, new, previous): return False

        self.assertEqual(run(Divergent(), Divergent(), commit, publish=True).status, "reconcile_history")

    def test_tip_moved_after_publication_never_reports_current(self):
        commit = "a"*40
        mark = Mark(commit, 1)
        read = Reading(commit, 1, "id", 1, "b"*64)

        class Moved:
            current = None
            def tip(self): return "c"*40 if self.current else commit
            def state(self): return State(mark, self.current)
            def prepare(self, commit, before): return object()
            def publish(self, candidate):
                self.current = read
                return read

        port = Moved()
        result = run(port, port, commit, publish=True)
        self.assertEqual(result.status, "recheck")
        self.assertEqual(result.state.reading, read)


class Delivery(fixtures.GitFixture, unittest.TestCase):
    start_brain = fixtures.Consumption.start_brain
    post = fixtures.Consumption.post
    command = fixtures.Consumption.command

    def setUp(self):
        super().setUp()
        self.git("branch", "-M", "main")
        self.start_brain()
        self.job = Mainline(self.t.data, "test", self.root, "main", "org/web", "contracts", "route",
                            encode(profile() | dict(sources=["public.json"])))

    def record(self, revision):
        return self.job.record(revision, reviewer=self.t.review_key, source="verified fixture")

    def grant(self, candidate):
        # Only the test's operator can issue an exact, private permission.
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(candidate.snapshot).hexdigest()
        self.assertEqual(json.loads(candidate.report)["snapshot_sha256"], digest)
        rule = dict(token_sha256=hashlib.sha256(token.encode()).hexdigest(), digest=digest,
                    repository="org/web", producer="contracts", type="route")
        (self.t.data/"derived.json").write_bytes(encode(dict(project="test", grants=[rule])))
        return token

    def first(self):
        self.assertEqual(self.record(self.head).status, "integrated")
        result = self.job.sync(self.head)
        self.assertEqual(result.status, "authorize_snapshot")
        self.assertIsNone(result.state.reading)
        self.assertIsNone(result.state.difference)
        return result.candidate

    def publish_first(self):
        first = self.first()
        sent = self.job.sync(self.head, producer_token=self.grant(first))
        self.assertEqual(sent.status, "published")
        self.assertEqual(sent.state.reading.count, 1)
        return first

    def next_commit(self):
        doc = spec()
        doc["paths"]["/drafts"].update(spec("post")["paths"]["/drafts"])
        return self.commit(doc, spec())

    def methods(self):
        data = self.command("find", "--stdin", data=encode(dict(types=["route"], repositories=["org/web"])))
        self.assertFalse(data["more"])
        return sorted(row["values"]["method"] for row in data["items"])

    def test_partial_run_restart_repeat_and_late_delivery(self):
        missing = self.job.sync(self.head)
        self.assertEqual(missing.status, "record_integration")
        self.assertIsNone(missing.state.integration)
        first = self.publish_first()
        b = self.next_commit()
        self.git("checkout", "-q", "--detach", self.head)
        self.assertEqual(self.record(b).status, "integrated")
        self.assertEqual(self.record(b).state.integration.generation, 2)
        failed = self.job.sync(b, previous_report=first.report, producer_token=self.t.review_key)
        self.assertEqual(failed.status, "check_access")
        self.assertTrue(failed.state.difference)
        self.assertEqual((failed.state.integration.source_revision, failed.state.reading.source_revision),
                         (b, self.head))
        self.assertEqual(self.methods(), ["GET"])
        pending = self.job.sync(b, previous_report=first.report)
        self.assertEqual(pending.status, "authorize_snapshot")
        self.assertEqual(json.loads(pending.candidate.report)["count"], 2)
        self.assertNotIn("/drafts", repr(pending))
        self.assertNotIn(self.t.review_key, repr(failed))
        self.assertNotIn("org/web", repr(pending))
        token = self.grant(pending.candidate)
        self.t.stop()
        self.t.start()
        self.job = replace(self.job)
        sent = self.job.sync(b, previous_report=first.report, producer_token=token)
        self.assertEqual(sent.status, "published")
        self.assertEqual(sent.candidate, pending.candidate)
        self.assertFalse(sent.state.difference)
        self.assertEqual(sent.state.reading.generation, 2)
        self.assertEqual(self.methods(), ["GET", "POST"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.head)
        for result in (self.record(self.head), self.job.sync(self.head, producer_token=token)):
            self.assertEqual(result.status, "verify_main")
            self.assertEqual(result.state, sent.state)
        repeat = self.job.sync(b, previous_report=first.report, producer_token=token)
        self.assertEqual((repeat.status, repeat.state), ("same_revision", sent.state))
        self.git("branch", "-f", "main", self.head)
        self.assertEqual(self.record(self.head).status, "reconcile_history")
        self.assertEqual(self.methods(), ["GET", "POST"])

    def test_interruption_bad_report_and_empty_source_do_not_clear_the_set(self):
        first = self.publish_first()
        b = self.commit(b"{private invalid material", spec())
        self.record(b)
        failed = self.job.sync(b, previous_report=first.report)
        self.assertEqual(failed.status, "review_inventory")
        self.assertNotIn("private invalid", repr(failed))
        self.assertTrue(failed.state.difference)
        c = self.commit(spec() | dict(paths={}), spec())
        self.record(c)
        for previous, allow in [(first.report, False), (None, True),
                                (encode(json.loads(first.report) | dict(snapshot_sha256="b"*64)), True)]:
            self.assertEqual(self.job.sync(c, previous_report=previous, allow_empty=allow).status, "review_inventory")
        pending = self.job.sync(c, previous_report=first.report, allow_empty=True)
        self.assertEqual(pending.status, "authorize_snapshot")
        self.assertEqual(self.methods(), ["GET"])
        sent = self.job.sync(c, previous_report=first.report, allow_empty=True,
                             producer_token=self.grant(pending.candidate))
        self.assertEqual(sent.state.reading.count, 0)
        self.assertEqual(self.methods(), [])

    def test_operator_config_local_ref_and_roles_are_distinct(self):
        for changed in [dict(project="other"), dict(repository="other"), dict(producer="other"), dict(kind="other")]:
            self.assertEqual(replace(self.job, **changed).sync(self.head).status, "verify_configuration")
        self.git("tag", "stable")
        self.git("symbolic-ref", "refs/heads/alias", "refs/heads/main")
        for branch in ("HEAD", "missing", "stable", "alias", "main~"):
            self.assertEqual(replace(self.job, branch=branch).sync(self.head).status, "verify_main")
        for value in (self.head[:7], "HEAD", self.head+"~", None):
            self.assertEqual(self.record(value).status, "verify_main")
        result = self.job.record(self.head, reviewer=self.t.cfg["token"], source="invalid")
        self.assertEqual(result.status, "check_access")
        self.assertIsNone(result.state.integration)
        pending = self.first()
        self.assertEqual(self.job.sync(self.head, producer_token=self.t.cfg["token"]).status, "check_access")
        self.assertIsNone(self.job.sync(self.head).state.reading)
        self.assertEqual(json.loads(pending.snapshot)["snapshot"]["integration_generation"], 1)

    def test_moving_the_local_ref_during_preparation_stops_the_send(self):
        first = self.first()
        token = self.grant(first)
        prepare = contract_sync._Local.prepare
        def move(adapter, commit, before):
            candidate = prepare(adapter, commit, before)
            self.next_commit()
            return candidate
        with patch.object(contract_sync._Local, "prepare", move):
            result = self.job.sync(self.head, producer_token=token)
        self.assertEqual(result.status, "recheck")
        self.assertEqual(result.state.integration.source_revision, self.head)
        self.assertIsNone(result.state.reading)

    def test_a_winning_integration_blocks_an_authorized_older_reading_at_commit(self):
        first = self.first()
        token = self.grant(first)
        send = contract_sync._Local.publish
        def interleave(adapter, candidate):
            self.assertEqual(self.record(self.next_commit()).status, "integrated")
            return send(adapter, candidate)
        with patch.object(contract_sync._Local, "publish", interleave):
            result = self.job.sync(self.head, producer_token=token)
        self.assertEqual(result.status, "recheck")
        self.assertEqual(result.state.integration.generation, 2)
        self.assertIsNone(result.state.reading)

    def test_loss_of_reply_and_parallel_retries(self):
        first = self.first()
        token = self.grant(first)
        send = contract_sync._Local.publish
        def lost(adapter, candidate):
            send(adapter, candidate)
            raise ValueError()
        with patch.object(contract_sync._Local, "publish", lost):
            self.assertEqual(self.job.sync(self.head, producer_token=token).status, "recheck")
        self.assertEqual(self.job.sync(self.head).status, "same_revision")
        b = self.next_commit()
        self.record(b)
        token = self.grant(self.job.sync(b, previous_report=first.report).candidate)
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _: self.job.sync(b, previous_report=first.report, producer_token=token),
                                     range(2)))
        self.assertIn("published", {r.status for r in outcomes})
        self.assertEqual(self.job.sync(b).state.reading.generation, 2)
        self.assertEqual(self.methods(), ["GET", "POST"])

    def test_older_service_without_marks_fails_before_writes(self):
        original = HTTPConnection.request
        calls = []
        def unsupported(conn, method, path, *args, **kwargs):
            calls.append(method)
            return original(conn, method, "/v2/unknown", *args, **kwargs)
        with patch.object(HTTPConnection, "request", unsupported):
            self.assertEqual(self.record(self.head).status, "verify_service")
            self.assertEqual(self.job.sync(self.head).status, "verify_service")
        self.assertEqual(calls, ["GET", "GET"])

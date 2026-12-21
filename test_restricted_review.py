"""One private host, project checks and a separate, revocable context grant."""
from copy import deepcopy
from dataclasses import replace
from http.server import ThreadingHTTPServer
from inspect import signature
import sys
from threading import Thread
import unittest
from unittest.mock import patch

from handoff_reader import ProjectReader, RestrictedContext
from review_observation import bind_observed_restricted_review
from review_tool import bind_restricted_review, bind_review
from sync_domain import Mark, Reading, State
from test_flow import SERVER
import test_review as fixtures
from test_review_consumer import assignment


class CurrentInventory(unittest.TestCase):
    def test_require_both_histories_for_this_commit(self):
        target = "a" * 40
        mark = Mark(target, 4)
        reading = Reading(target, 2, "sample", 1, "b" * 64)
        State(mark, reading).require_current(target)
        stale = "c" * 40
        for state in (State(None, reading), State(mark, None), State(mark, replace(reading, count=0)),
                      State(replace(mark, source_revision=stale), reading),
                      State(mark, replace(reading, source_revision=stale))):
            with self.assertRaises(ValueError):
                state.require_current(target)


def pin(key):
    return dict(id=key, revision=2)


class RestrictedReview(unittest.TestCase):
    def setUp(self):
        lab = self.lab = fixtures.LocalReview()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        lab.integrate(lab.head)
        self.job = assignment(lab.policy, lab.head) | dict(profile_path=lab.path, data=lab.client)
        self.ordinary = bind_review(**self.job)
        self.expected = self.ordinary()
        self.assertEqual(self.expected["status"], "planned")
        self.hidden = lab.t.cli("propose", "--kind", "MD", "--title", "Private",
                                "--body", "Withheld note", "--source", "Private minutes")["id"]
        lab.t.key, original = self.hidden, lab.t.key
        self.assertEqual(lab.t.review(lab.t.review_key, 1, "confirmed"), 200)
        lab.t.key = original
        self.edge = lab.link(lab.route, self.hidden, "other")
        # Reopen the real store with the server's optional in-memory grants enabled.
        lab.t.stop()
        with patch.object(sys, "path", [str(SERVER.parent), *sys.path]):
            import server

        self.responses = responses = []

        class Trace(server.Handler):
            def reply(self, status, data, *args):
                restricted = self.headers["Authorization"].startswith("Bearer ctx.")
                responses.append((self.path.split("?")[0], restricted, status, data))
                super().reply(status, data, *args)

        http = self.http = ThreadingHTTPServer(("127.0.0.1", 0), Trace)
        self.addCleanup(http.server_close)
        http.memory = server.Memory(lab.t.data / "memory.sqlite3", "test")
        http.knowledge = server.Knowledge(http.memory)
        http.context_grants = server.ContextGrants(http.memory)
        http.client, http.reviewer = lab.t.cfg["token"], lab.t.review_key
        lab.t.cfg["port"] = http.server_port
        lab.configure(lab.t.cfg)
        thread = Thread(target=http.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        self.token = self.issue()
        self.review = bind_restricted_review(**self.job, context_token=self.token)

    def issue(self, repo="org/web"):
        selector = dict(type="route", values=dict(repo=repo, method="PUT", path="/preferences"))
        return self.http.context_grants.issue(selector, pin(self.lab.route), links=[pin(self.lab.link_id)],
                                              neighbors=[pin(self.lab.t.key)])

    def test_only_the_grant_sees_context_and_only_the_host_sees_marks(self):
        control = self.ordinary()
        self.responses.clear()
        with patch("subprocess.run", side_effect=AssertionError):
            plan = self.review()
        self.assertEqual(plan, self.expected)
        self.assertEqual([c["action"] for c in plan["checks"]], ["review_with_evidence", "request_support"])
        for secret in ("Withheld note", "Private minutes", self.hidden, self.edge):
            self.assertIn(secret, repr(control))
            self.assertNotIn(secret, repr(self.responses))
        for private in (self.token, self.http.client, "generation", "snapshot", "integration"):
            self.assertNotIn(private, repr(plan))
        checks = [("/v2/catalog", False, 200), ("/v2/sync", False, 200)]
        context = [("/v2/context", True, 200)]
        self.assertEqual([r[:3] for r in self.responses], checks + context * 2 + checks + context)
        first, packet, last = (r[3] for r in self.responses if r[1])
        self.assertEqual(first, last)
        self.assertEqual(first["snapshot"], packet["snapshot"])

    def test_no_rebinding_or_fallback(self):
        self.assertFalse(signature(self.review).parameters)
        for key in (*self.job, "context_token", "stdout"):
            with self.assertRaises(TypeError):
                self.review(**{key: "other"})
        self.assertEqual(bind_restricted_review(**self.job, context_token=self.http.client)(),
                         {"status": "unverified"})
        with self.assertRaises(PermissionError):
            ProjectReader(self.lab.t.cfg, "test")._request("context", b"{}")
        with self.assertRaises(PermissionError):
            RestrictedContext("test", self.http.server_port, self.token)._request("catalog")
        self.assertFalse(self.responses)
        other = self.issue(repo="org/other")
        self.assertEqual(bind_restricted_review(**self.job, context_token=other)(), {"status": "denied"})
        self.assertEqual(self.responses[-1][:3], ("/v2/context", True, 401))
        self.assertEqual(self.review(), self.expected)
        self.http.shutdown()
        self.http.server_close()
        self.assertEqual(self.review(), {"status": "unverified"})

    def test_optional_observation_keeps_the_grant_and_reports_only_attempts(self):
        events = []
        with patch("review_observation.bind_review", side_effect=AssertionError):
            with self.assertRaises(TypeError):
                bind_observed_restricted_review(**self.job, observe=events.append)
            host = bind_observed_restricted_review(**self.job, context_token=self.token, observe=events.append)
            self.assertFalse(signature(host.review_commit).parameters)
            self.assertEqual(host.review_commit(), self.expected)
            self.http.context_grants.revoke(self.token)
            self.assertEqual(host.review_commit(), {"status": "denied"})
        self.assertFalse(host.degraded)
        self.assertEqual([e["phase"] for e in events], ["started", "finished"] * 2)
        self.assertEqual([e["outcome"] for e in events[1::2]], ["planned", "denied"])
        for event in events:
            fields = {"binding_id", "schema", "phase", "event_id", "attempt_id", "at"}
            if event["phase"] == "finished":
                fields.update(("duration_ns", "outcome"))
            self.assertEqual(set(event), fields)
        for marker in (self.token, self.http.client, self.lab.head, self.lab.link_id, self.lab.t.key,
                       self.hidden, self.edge, "Withheld note", "Keep last copy", "org/web", "generation"):
            self.assertNotIn(marker, repr(events))

    def test_check_full_result_and_block_credentials_even_in_evidence(self):
        for secret in (self.token, self.http.client):
            packet = deepcopy(self.expected)
            packet["checks"][0]["untrusted_evidence"][0]["body"] = "Attached " + secret
            with patch("review_tool.render_plan", return_value=packet):
                self.assertEqual(self.review(), {"status": "unverified"})
        for change in (dict(repository="org/other"), dict(checks=self.expected["checks"][:1])):
            with patch("review_tool.render_plan", return_value=self.expected | change):
                self.assertEqual(self.review(), {"status": "unverified"})

    def test_integration_away_and_back_during_the_read(self):
        read = RestrictedContext.read

        def move(*args):
            result = read(*args)
            self.lab.integrate("b" * 40, 1)
            self.lab.integrate(self.lab.head, 2)
            return result

        with patch.object(RestrictedContext, "read", move):
            self.assertEqual(self.review(), {"status": "unverified"})
        self.assertEqual(self.review(), self.expected)

    def test_missing_and_inconsistent_marks_and_changed_catalog(self):
        original = ProjectReader.marks
        for fault in (dict(integration=None), dict(reading=None)):
            with patch.object(ProjectReader, "marks", lambda *a: replace(original(*a), **fault)):
                self.assertEqual(self.review(), {"status": "unverified"})
        self.assertFalse(any(r[1] for r in self.responses))

        def other_inventory(*args):
            marks = original(*args)
            return replace(marks, reading=replace(marks.reading, id=self.hidden))

        with patch.object(ProjectReader, "marks", other_inventory):
            self.assertEqual(self.review(), {"status": "unverified"})
        with patch.object(ProjectReader, "catalog", side_effect=[3, 4]):
            self.assertEqual(self.review(), {"status": "unverified"})

    def test_profile_and_context_changes_before_delivery(self):
        confirm = RestrictedContext.confirm

        def change(*args):
            confirm(*args)
            self.lab.path.write_bytes(self.job["profile"] + b"\n")

        with patch.object(RestrictedContext, "confirm", change):
            self.assertEqual(self.review(), {"status": "profile_mismatch"})
        self.assertEqual(self.review(), {"status": "profile_mismatch"})
        self.lab.path.write_bytes(self.job["profile"])

        def withdraw(*args):
            self.lab.post("review", version=3, request_id="withdraw", id=self.lab.link_id,
                          revision=2, state="withdrawn")
            confirm(*args)

        with patch.object(RestrictedContext, "confirm", withdraw):
            self.assertEqual(self.review(), {"status": "unverified"})
        fresh = self.review()
        self.assertEqual([c["action"] for c in fresh["checks"]], ["request_support"] * 2)
        self.assertNotIn(self.lab.link_id, repr(fresh))

    def test_revocation_between_steps_and_after_successful_read(self):
        send = RestrictedContext._request
        for at_delivery in (False, True):
            token = self.issue()
            review = bind_restricted_review(**self.job, context_token=token)
            self.assertEqual(review(), self.expected)

            def revoke(reader, path, body, snapshot=None):
                response = send(reader, path, body, snapshot)
                if bool(snapshot) == at_delivery:
                    self.http.context_grants.revoke(token)
                return response

            with patch.object(RestrictedContext, "_request", revoke):
                self.assertEqual(review(), {"status": "denied"})
            self.assertEqual(review(), {"status": "denied"})

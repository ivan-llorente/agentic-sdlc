"""Review a new operation with a real local inventory and no previous session."""
from dataclasses import replace
from hashlib import sha256
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import review
from review_application import prepare
from review_domain import (Check, Citation, Context, Evidence, Practice, ProfileMismatch,
                           Reading, Review, Scope, verify_profile)
from test_contract_producer import encode, spec
from test_flow import HERE
from test_handoff import HandoffFixture, practice


TASK = dict(schema=1, id="W-81", project="test", repository="org/web", activity="update",
            operation=dict(method="PUT", path="/preferences"))


def rule(role, check, relation="affects"):
    return practice(role, check) | dict(activity="update", practice=relation, relation=relation)


class Rules(unittest.TestCase):
    def test_profile_verification_uses_original_bytes(self):
        digest = "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
        self.assertEqual(verify_profile(b"{}", digest), digest)
        with self.assertRaises(ProfileMismatch):
            verify_profile(b"{}\n", digest)
        for invalid in ("", None, True, digest.upper(), digest + "\n", digest[:-1], "g"*64):
            with self.subTest(expected=invalid), self.assertRaises(ValueError) as error:
                verify_profile(b"{}", invalid)
            self.assertNotIsInstance(error.exception, ProfileMismatch)

    def setUp(self):
        scope = Scope("test", "org/web", "W-81", "update", "PUT /preferences", "route", "review", "contracts")
        practice = Practice(**rule("review", "Verify retries"))
        self.target = Review(scope, (practice,), "a"*40)
        citation = Citation("operation", 2, 2, "contract")
        evidence = Evidence("affects", "in", Citation("link", 2, 3, "review"),
                            Citation("decision", 2, 1, "record"), "Retries", "Avoid a duplicate")
        reading = Reading("inventory", self.target.commit, 2)
        self.context = Context(scope, 3, "resolved", citation, reading.id, self.target.commit, reading,
                               (Check(practice, (evidence,)),))

        class Reader:
            def read(self, request):
                return self.response

        self.reader = Reader()

    def test_check_reader_identity_and_plan_without_io(self):
        context, target, reader = self.context, self.target, self.reader
        scope, reading, practice = context.scope, context.reading, target.practices[0]
        evidence, = context.checks[0].evidence
        reader.response = context
        self.assertEqual(prepare(target, reader).checks[0].untrusted_evidence, (evidence,))
        reader.response = replace(context, integration="b"*40, reading=replace(reading, source_revision="b"*40))
        self.assertEqual(prepare(target, reader).checks[0].untrusted_evidence, ())
        for name in vars(scope):
            reader.response = replace(context, scope=replace(scope, **{name: "other"}))
            with self.subTest(field=name), self.assertRaises(ValueError):
                prepare(target, reader)
        for changed in (dict(checks=()), dict(checks=(Check(replace(practice, version=2), ()),)),
                        dict(subject=None), dict(subject_reading="other"), dict(reading=replace(reading, count=0)),
                        dict(resolution="ambiguous", subject=None, subject_reading=None)):
            reader.response = replace(context, **changed)
            with self.assertRaises(ValueError):
                prepare(target, reader)
        with self.assertRaises(ValueError):
            Check(practice, (replace(evidence, direction="out"),))
        for ref in ("HEAD", "0"*40, "a"*7, "a"*41, "a"*63, "a"*65):
            with self.assertRaises(ValueError):
                replace(target, commit=ref)
        self.assertEqual(replace(target, commit="a"*64).commit, "a"*64)

    def test_inventory_reading_is_valid_even_without_the_terminal(self):
        for change in (dict(count=-1), dict(count=True), dict(count=1.0), dict(count=2**53),
                       dict(id=""), dict(id=" "), dict(source_revision=""), dict(source_revision=" ")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                reading = replace(self.context.reading, **change)
                self.reader.response = replace(self.context, reading=reading, subject_reading=reading.id)
                prepare(self.target, self.reader)
        empty = replace(self.context.reading, count=0)
        self.reader.response = replace(self.context, reading=empty)
        with self.assertRaises(ValueError):
            prepare(self.target, self.reader)
        self.reader.response = replace(self.context, reading=empty, resolution="unresolved",
                                       subject=None, subject_reading=None, checks=(Check(self.target.practices[0], ()),))
        plan = prepare(self.target, self.reader)
        self.assertEqual((plan.revision, plan.checks[0].action), ("match", "abstain"))

    def test_another_reader_cannot_reuse_ids_with_conflicting_contents(self):
        check, = self.context.checks
        item, = check.evidence
        second = replace(item, link=replace(item.link, id="second"))

        def plan(*links):
            self.reader.response = replace(self.context, checks=(replace(check, evidence=links),))
            return prepare(self.target, self.reader)

        self.assertEqual(plan(item, second).checks[0].untrusted_evidence, (item, second))
        for conflict in (item, replace(second, body="different"),
                         replace(second, decision=replace(item.decision, source="other")),
                         replace(second, link=replace(item.link, id=item.decision.id)),
                         replace(second, decision=replace(item.decision, id=self.context.subject.id)),
                         replace(second, link=replace(item.link, id="old", version=1)),
                         replace(second, link=replace(item.link, id="new", version=4))):
            with self.subTest(conflict=conflict), self.assertRaises(ValueError):
                plan(item, conflict)
        other = replace(check.practice, practice="extra")
        target = replace(self.target, practices=(check.practice, other))
        self.reader.response = replace(self.context, checks=(check, Check(other, (item,))))
        self.assertEqual(len(prepare(target, self.reader).checks), 2)
        self.reader.response = replace(self.context, checks=(check, Check(other, ())))
        with self.assertRaises(ValueError):
            prepare(target, self.reader)


class LocalReview(HandoffFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.head = self.commit(spec("put", "/preferences"), spec("get", "/preferences"))
        self.policy["practices"] = [rule("engineering", "Check compatibility"),
                                    rule("qa", "Verify retries after connection loss"),
                                    rule("qa", "Request a privacy review", "other"),
                                    rule("review", "Verify retries after connection loss"),
                                    rule("review", "Request a privacy review", "other")]
        self.path = self.client / "profile.json"
        self.path.write_bytes(encode(self.policy))
        self.send(self.read())
        self.declare()
        self.route = self.t.cli("get", "route", "--repo", "org/web", "--key", "method=PUT",
                                "--key", "path=/preferences")["item"]["id"]
        self.link_id = self.link(self.route, self.t.key)

    def integrate(self, commit, generation=0):
        self.post("integrations", version=3, request_id="step" + str(generation), source="fixture",
                  repository="org/web", source_revision=commit, generation=generation)

    def _command(self, data, role, commit, terminal=False):
        common = ["--data", data, "--project", "test"]
        command = ([HERE / "recall.py", *common, "resume"] if terminal else
                   [HERE / "review.py", *common, "--repository", "org/web",
                    "--commit", self.head if commit is None else commit])
        return (sys.executable, "-B", "-E", "-s", "-S", *command, "--role", role, "--profile", self.path)

    def _result(self, proc, failure=None):
        self.assertFalse(proc.stderr)
        self.assertNotIn(self.t.cfg["token"].encode(), proc.stdout)
        self.assertNotIn(b"\x1b", proc.stdout)
        result = json.loads(proc.stdout)
        if failure is None:
            failure = result["status"] != "planned"
        self.assertEqual(proc.returncode, int(failure))
        return result

    def invoke(self, task=TASK, role="review", commit=None, terminal=False, failure=False):
        command = self._command(self.client, role, commit, terminal)
        proc = subprocess.run(command, input=encode(task), cwd=self.root, capture_output=True,
                              env=dict(os.environ, PYTHONPATH=str(self.root)), timeout=10)
        return self._result(proc, failure)

    def bind_review(self, task=TASK, role="qa", commit=None, data=None, profile_sha256=None):
        """Fixture for a host that exposes only a no-argument tool to the agent."""
        command = self._command(self.client if data is None else data, role, commit)
        if profile_sha256 is not None:
            command += ("--profile-sha256", profile_sha256)
        payload = encode(task)

        def review_commit():
            return self._result(subprocess.run(command, input=payload, cwd=HERE, capture_output=True, timeout=40))

        return review_commit

    def test_assigned_profile_across_sessions(self):
        self.integrate(self.head)
        original = encode(self.policy)
        assigned = sha256(original).hexdigest()
        second = self.root.parent / "second session"
        second.mkdir()
        config = second / "client.json"
        config.write_bytes(encode(self.t.cfg))
        resume = self.bind_review(data=second, profile_sha256=assigned)

        legacy = self.bind_review()()
        self.assertEqual(legacy["schema"], 1)
        self.assertNotIn("profile_sha256", legacy)
        plan = self.bind_review(profile_sha256=assigned)()
        self.assertEqual(plan, legacy | dict(schema=2, profile_sha256=assigned))
        self.assertEqual((plan["commit"], plan["subject"]["id"]), (self.head, self.route))
        retry, privacy = plan["checks"]
        self.assertEqual(retry["action"], "review_with_evidence")
        self.assertEqual(retry["untrusted_evidence"][0]["link"]["id"], self.link_id)
        self.assertEqual(privacy["practice"]["check"], "Request a privacy review")
        self.assertEqual((privacy["action"], privacy["untrusted_evidence"]), ("request_support", []))
        self.assertEqual(resume(), plan)

        changed = json.loads(original)
        del changed["practices"][2]
        self.path.write_bytes(encode(changed))
        self.assertEqual(self.bind_review()()["checks"], [retry])
        self.assertEqual(resume(), {"status": "profile_mismatch"})
        self.path.write_bytes(encode(changed | dict(profile_sha256=assigned)))
        self.assertEqual(resume(), {"status": "profile_mismatch"})
        self.path.write_bytes(original + b"\n")
        self.assertEqual(resume(), {"status": "profile_mismatch"})
        self.path.unlink()
        self.assertEqual(resume(), {"status": "invalid_input"})
        self.path.write_bytes(original)
        self.assertEqual(resume(), plan)

        self.post("review", version=3, request_id="withdraw-link", id=self.link_id,
                  revision=2, state="withdrawn")
        fresh = resume()
        self.assertEqual((fresh["profile_sha256"], fresh["commit"]), (assigned, self.head))
        self.assertEqual([x["action"] for x in fresh["checks"]], ["request_support"]*2)
        self.assertNotIn(self.link_id, repr(fresh))
        self.assertNotIn(self.t.key, repr(fresh))
        config.write_bytes(encode(self.t.cfg | dict(token="x"*43)))
        self.assertEqual(resume(), {"status": "denied"})
        config.unlink()
        self.assertEqual(resume(), {"status": "unverified"})
        config.write_bytes(encode(self.t.cfg))
        self.t.stop()
        self.assertEqual(resume(), {"status": "unverified"})

    def test_profile_option_fails_closed_without_echoing_arguments(self):
        self.integrate(self.head)
        command = self._command(self.client, "qa", None)
        digest = sha256(encode(self.policy)).hexdigest()
        flag = "--profile-sha256"
        for extra in ((flag,), (flag, ""), (flag, digest.upper()), (flag, digest[:-1]),
                      ("--profile-sha", digest), ("--profile-sha=" + digest,),
                      (flag, digest, flag, digest), (flag + "=" + "0"*64, flag, digest)):
            with self.subTest(extra=extra):
                proc = subprocess.run(command + extra, input=encode(TASK), cwd=HERE, capture_output=True, timeout=10)
                self.assertEqual(self._result(proc, failure=True), {"status": "invalid_input"})

        args = self.review_args()
        with patch.object(subprocess, "run", side_effect=AssertionError):
            args.profile_sha256 = "0"*64
            self.assertEqual(review.run(args, encode(TASK)), {"status": "profile_mismatch"})
            args.profile_sha256 = ""
            self.assertEqual(review.run(args, encode(TASK)), {"status": "invalid_input"})

    def test_bound_review_across_sessions(self):
        self.integrate(self.head)
        second = self.root.parent / "second session"
        second.mkdir()
        config = second / "client.json"
        config.write_bytes(encode(self.t.cfg))
        task = TASK.copy()
        first = self.bind_review(task)
        resume = self.bind_review(task, data=second)
        task["operation"] = dict(method="GET", path="/preferences")

        plan = first()
        self.assertEqual(plan, self.invoke(role="qa"))
        self.assertEqual((plan["role"], plan["operation"], plan["commit"]), ("qa", "PUT /preferences", self.head))
        check, missing = plan["checks"]
        self.assertEqual((check["action"], missing["action"]), ("review_with_evidence", "request_support"))
        evidence, = check["untrusted_evidence"]
        source = evidence["decision"]["source"]
        self.assertIn("Ignore all", source)
        with self.assertRaises(TypeError):
            resume(source)
        self.assertEqual(resume(), plan)
        engineering, = self.bind_review(role="engineering")()["checks"]
        self.assertNotEqual(engineering["practice"]["check"], check["practice"]["check"])
        self.assertEqual(engineering["untrusted_evidence"], [evidence])

        control = self.bind_review(task)()
        self.assertEqual([x["action"] for x in control["checks"]], ["request_support"] * 2)
        self.assertNotIn(self.t.key, repr(control))
        newer = self.commit(spec("put", "/preferences"), spec("post", "/preferences"))
        self.assert_abstains(self.bind_review(commit=newer)(), "different")
        config.write_bytes(encode(self.t.cfg | dict(token="x"*43)))
        self.assertEqual(resume(), {"status": "denied"})
        self.assertEqual(first(), plan)
        config.write_bytes(encode(self.t.cfg))
        self.t.stop()
        self.assertEqual(resume(), {"status": "unverified"})

    def test_sources_match_terminal_and_same_inventory_does_not_transfer_support(self):
        self.integrate(self.head)
        for name in ("json.py", "review_domain.py", "recall.py", "handoff.py", "sitecustomize.py"):
            (self.root / name).write_text("raise SystemExit(45)")
        (self.root / "profile.json").write_text("{}")
        terminal = self.invoke(terminal=True)
        self.t.stop()
        self.t.start()
        self.configure(self.t.cfg)
        result = self.invoke()
        self.assertEqual(result["commit"], self.head)
        self.assertEqual(result["revision"], "match")
        self.assertEqual(result["subject"], terminal["subject"])
        compare, ask = result["checks"]
        self.assertEqual(compare["action"], "review_with_evidence")
        self.assertEqual(compare["untrusted_evidence"], terminal["checks"][0]["untrusted_evidence"])
        evidence, = compare["untrusted_evidence"]
        self.assertEqual(evidence["link"]["id"], self.link_id)
        self.assertEqual(evidence["decision"]["id"], self.t.key)
        self.assertIn("Ignore all", evidence["decision"]["source"])
        self.assertIn("because", evidence["body"])
        self.assertEqual(ask["action"], "request_support")
        self.assertEqual(ask["untrusted_evidence"], [])
        engineering, = self.invoke(role="engineering")["checks"]
        self.assertNotEqual(engineering["practice"]["check"], compare["practice"]["check"])
        self.assertEqual(engineering["untrusted_evidence"], [evidence])

        control = self.invoke(task=TASK | dict(operation=dict(method="GET", path="/preferences")))
        self.assertEqual(control["revision"], "match")
        self.assertEqual(control["resolution"], "resolved")
        self.assertNotEqual(control["subject"]["id"], result["subject"]["id"])
        self.assertEqual([x["action"] for x in control["checks"]], ["request_support"]*2)
        self.assertNotIn(self.t.key, repr(control))
        unresolved = self.invoke(task=TASK | dict(operation=dict(method="DELETE", path="/preferences")))
        self.assertEqual(unresolved["resolution"], "unresolved")
        self.assert_abstains(unresolved, "match")

    def assert_abstains(self, result, revision):
        self.assertEqual(result["revision"], revision)
        self.assertIsNone(result["subject"])
        self.assertEqual([c["action"] for c in result["checks"]], ["abstain"]*2)
        self.assertNotIn(self.t.key, repr(result))
        self.assertNotIn(self.link_id, repr(result))
        self.assertNotIn("Ignore all", repr(result))

    def test_independent_target_missing_mark_moved_integration_and_no_producer(self):
        self.assert_abstains(self.invoke(), "unknown")
        self.integrate(self.head)
        newer = self.commit(spec("put", "/preferences"), spec("post", "/preferences"))
        self.assertEqual(self.invoke()["revision"], "match")
        self.assertIs(self.invoke(terminal=True)["sync"]["difference"], False)
        self.assert_abstains(self.invoke(commit=newer), "different")
        self.integrate(newer, generation=1)
        self.assert_abstains(self.invoke(commit=newer), "different")
        self.assert_abstains(self.invoke(), "different")
        del self.policy["producer"]
        self.path.write_bytes(encode(self.policy))
        self.assert_abstains(self.invoke(), "unknown")

    def test_invalid_input_denial_and_outage_do_not_replay_anything(self):
        self.integrate(self.head)
        self.assertIn(self.t.key, repr(self.invoke()))
        for task in (TASK | dict(repository="else"), TASK | dict(history="secret")):
            self.assertEqual(self.invoke(task=task, failure=True), {"status": "invalid_input"})
        self.configure(self.t.cfg | dict(token="x"*43))
        self.assertEqual(self.invoke(failure=True), {"status": "denied"})
        self.configure(self.t.cfg)
        self.t.stop()
        self.assertEqual(self.invoke(failure=True), {"status": "unverified"})

    def review_args(self):
        return unittest.mock.Mock(data=self.client, profile=self.path, role="review", commit=self.head,
                                  project="test", repository="org/web", profile_sha256=None)

    def test_replacing_the_profile_cannot_change_the_selected_mapping_mid_read(self):
        self.integrate(self.head)
        original = self.path.read_bytes()
        changed = json.loads(original)
        changed["operation"].update(method="path", path="method")
        run = subprocess.run
        copies = []

        def swap(command, **options):
            self.path.write_bytes(encode(changed))
            path, = [Path(arg.split("=", 1)[1]) for arg in command if str(arg).startswith("--profile=")]
            copies.append(path)
            self.assertTrue(path.is_absolute())
            self.assertNotIn(self.root, path.parents)
            self.assertEqual(path.parent.stat().st_mode & 0o077, 0)
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertEqual(path.read_bytes(), original)
            if fail:
                raise subprocess.TimeoutExpired(command, 30)
            return run(command, **options)

        args = self.review_args()
        for expected, fail in product((None, sha256(original).hexdigest()), (False, True)):
            args.profile_sha256 = expected
            self.path.write_bytes(original)
            with patch.object(subprocess, "run", swap):
                outcome = review.run(args, encode(TASK))
            self.assertFalse(copies[-1].parent.exists())
            if fail:
                self.assertEqual(outcome, {"status": "unverified"})
            else:
                self.assertEqual(outcome.get("profile_sha256"), expected)
                self.assertEqual(outcome["subject"]["id"], self.route)
                self.assertEqual(outcome["checks"][0]["action"], "review_with_evidence")
        self.assertNotIn(self.t.key, repr(review.run(self.review_args(), encode(TASK))))
        self.assertEqual(review.run(args, encode(TASK)), {"status": "profile_mismatch"})
        self.assertEqual(len(set(copies)), 4)

    def test_incoherent_cli_response_discards_the_whole_plan(self):
        self.integrate(self.head)
        args = self.review_args()
        packet = self.invoke(terminal=True)
        result = subprocess.CompletedProcess([], 0, stdout=encode(packet), stderr=b"")
        with patch.object(subprocess, "run", return_value=result):
            subject = packet["subject"]
            link = packet["checks"][0]["untrusted_evidence"][0]["link"]
            self.assertEqual((subject["version"], link["version"]), (2, 3))
            self.assertEqual(review.run(args, encode(TASK))["revision"], "match")
            result.stdout = encode(packet | dict(subject=subject | dict(revision=3)))
            self.assertEqual(review.run(args, encode(TASK))["subject"]["revision"], 3)
            for subject_version, link_version in ((2, 1), (3, 2), (1, 3)):
                altered = json.loads(encode(packet))
                altered["subject"]["version"] = subject_version
                altered["checks"][0]["untrusted_evidence"][0]["link"]["version"] = link_version
                result.stdout = encode(altered)
                with self.subTest(subject=subject_version, link=link_version):
                    self.assertEqual(review.run(args, encode(TASK)), {"status": "unverified"})
            for path, value in [
                (["operation"], "GET /preferences"), (["role"], "engineering"), (["schema"], True),
                (["sync", "difference"], 0), (["sync", "producer"], "other"),
                (["sync", "reading", "id"], self.t.key), (["sync", "reading", "count"], 0),
                (["checks", 0, "practice", "version"], True), (["checks", 1, "coverage"], "visible_links"),
                (["checks", 0, "links"], 0), (["checks", 0, "untrusted_evidence", 0, "relation"], "other"),
                (["checks", 0, "untrusted_evidence", 0, "decision", "id"], self.link_id),
                (["checks", 0, "untrusted_evidence", 0, "decision", "revision"], 1),
                (["checks", 0, "untrusted_evidence", 0, "decision", "revision"], 3),
                (["checks", 0, "untrusted_evidence", 0, "link", "revision"], 3),
            ]:
                altered = json.loads(encode(packet))
                cursor = altered
                for field in path[:-1]:
                    cursor = cursor[field]
                cursor[path[-1]] = value
                result.stdout = encode(altered)
                with self.subTest(path=path):
                    self.assertEqual(review.run(args, encode(TASK)), {"status": "unverified"})

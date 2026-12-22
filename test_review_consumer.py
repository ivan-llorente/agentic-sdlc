"""One executor-controlled assignment, one raw response, no fallback to another session."""
from hashlib import sha256
import io
from contextlib import redirect_stderr, redirect_stdout
import subprocess
import unittest

import test_review as fixtures
from review_consumer import consume
from test_contract_producer import encode
from test_flow import HERE
from test_handoff import profile
from test_review import TASK, rule


def assignment(policy, commit):
    raw = encode(policy)
    return dict(task=encode(TASK), profile=raw, profile_sha256=sha256(raw).hexdigest(),
                project="test", repository="org/web", commit=commit, role="qa")


class Consumer(unittest.TestCase):
    def setUp(self):
        retry = rule("qa", "Verify retries")
        privacy = rule("qa", "Check privacy", "other")
        self.policy = profile() | dict(practices=[retry, rule("engineering", "Other"), privacy])
        self.job = assignment(self.policy, "a"*40)
        self.packet = dict(schema=2, status="planned", project="test", repository="org/web", task_id="W-81",
                           activity="update", operation="PUT /preferences", role="qa", commit="a"*40,
                           type="route", producer="contracts", profile_sha256=self.job["profile_sha256"],
                           coverage="visible_confirmed_decision_links_one_hop", deployment="unverified",
                           revision="match", resolution="resolved", catalog=3,
                           subject=dict(id="09228f93-5e76-470a-a498-91de11942d3c", revision=2,
                                        version=2, source="private"),
                           checks=[dict(practice=p, action="request_support", untrusted_evidence=[])
                                   for p in (retry, privacy)])

    def deliver(self, **changes):
        args = self.job | dict(stdout=encode(self.packet), returncode=0, stderr=b"") | changes
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            result = consume(**args)
        self.assertEqual(output.getvalue(), "")
        return result

    def test_require_the_independent_assignment_and_each_obligation(self):
        self.assertEqual(self.deliver(), self.packet)
        for key in ("project", "repository", "task_id", "activity", "operation", "role", "commit",
                    "type", "producer", "deployment", "coverage", "status", "resolution", "revision"):
            with self.subTest(key=key):
                altered = self.packet | {key: "b"*40}
                self.assertEqual(self.deliver(stdout=encode(altered)), {"status": "unverified"})
        retry, privacy = self.packet["checks"]
        for checks in ([retry], [retry, retry], [privacy, retry], [retry, privacy, privacy],
                       [retry, privacy | dict(action="review_with_evidence")],
                       [retry, privacy | dict(untrusted_evidence={})],
                       [retry, privacy | dict(practice=privacy["practice"] | dict(version=True))],
                       [retry, privacy | dict(practice=privacy["practice"] | dict(check="skip"))]):
            with self.subTest(checks=checks):
                self.assertEqual(self.deliver(stdout=encode(self.packet | dict(checks=checks))),
                                 {"status": "unverified"})

    def test_no_downgrade_and_no_echo_of_a_discrepancy(self):
        raw = encode(self.packet)
        for data in (raw[:-1], raw + raw, raw + b"\xff", b'{"schema": 2,' + raw[1:],
                     raw.replace(b'"version": 1', b'"version": 1, "version": 1'),
                     raw.replace(b"private", b"\\ud800"), b"["*5000, b" "*4194304 + raw):
            self.assertEqual(self.deliver(stdout=data), {"status": "unverified"})
        for key in self.packet:
            partial = self.packet.copy()
            del partial[key]
            self.assertEqual(self.deliver(stdout=encode(partial)), {"status": "unverified"})
        for change in (dict(schema=1), dict(schema=2.0), dict(profile_sha256="bad"), dict(subject=None),
                       dict(catalog=True), dict(secret="private"), dict(revision="different")):
            self.assertEqual(self.deliver(stdout=encode(self.packet | change)), {"status": "unverified"})
        self.assertEqual(self.deliver(stdout=encode(self.packet | dict(profile_sha256="0"*64))),
                         {"status": "profile_mismatch"})
        self.assertEqual(self.deliver(profile=self.job["profile"] + b" "), {"status": "profile_mismatch"})
        for change in (dict(profile_sha256=None), dict(profile_sha256=""), dict(task=b"{}"),
                       dict(role="owner"), dict(repository="elsewhere"), dict(commit="HEAD"),
                       assignment(self.policy | dict(practices=self.policy["practices"]*2), "a"*40)):
            self.assertEqual(self.deliver(**change), {"status": "invalid_input"})

    def test_only_exact_errors_with_the_proper_exit_status_survive(self):
        for status in ("invalid_input", "profile_mismatch", "unverified", "denied"):
            error = dict(status=status)
            self.assertEqual(self.deliver(stdout=encode(error), returncode=1), error)
            self.assertEqual(self.deliver(stdout=encode(error)), {"status": "unverified"})
            self.assertEqual(self.deliver(stdout=encode(error | dict(secret="private")), returncode=1),
                             {"status": "unverified"})
        for change in (dict(returncode=1), dict(returncode=False), dict(returncode=-9),
                       dict(stderr=b"private"), dict(stderr=None), dict(stdout=b""),
                       dict(returncode=1, stdout=b'{"status": "private"}')):
            self.assertEqual(self.deliver(**change), {"status": "unverified"})

    def test_abstention_does_not_invent_inventory_marks(self):
        abstain = [c | dict(action="abstain") for c in self.packet["checks"]]
        for revision, resolution in (("different", "resolved"), ("unknown", "resolved"),
                                     ("match", "ambiguous"), ("match", "unresolved")):
            packet = self.packet | dict(subject=None, checks=abstain, revision=revision, resolution=resolution)
            self.assertEqual(self.deliver(stdout=encode(packet)), packet)
        del self.policy["producer"]
        self.job = assignment(self.policy, "a"*40)
        packet = self.packet | dict(producer=None, profile_sha256=self.job["profile_sha256"])
        self.assertEqual(self.deliver(stdout=encode(packet)), {"status": "unverified"})
        packet.update(subject=None, checks=abstain, revision="unknown")
        self.assertEqual(self.deliver(stdout=encode(packet)), packet)


class LocalDelivery(unittest.TestCase):
    def test_only_deliver_the_current_result(self):
        lab = fixtures.LocalReview()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        lab.integrate(lab.head)
        job = assignment(lab.policy, lab.head)
        command = lab._command(lab.client, "qa", lab.head) + ("--profile-sha256", job["profile_sha256"])

        def review_commit():
            p = subprocess.run(command, input=job["task"], cwd=HERE, capture_output=True, timeout=40)
            return consume(**job, stdout=p.stdout, stderr=p.stderr, returncode=p.returncode)

        first = review_commit()
        retry, privacy = first["checks"]
        self.assertEqual([retry["action"], privacy["action"]], ["review_with_evidence", "request_support"])
        evidence, = retry["untrusted_evidence"]
        self.assertEqual((evidence["decision"]["id"], evidence["link"]["id"]), (lab.t.key, lab.link_id))
        self.assertIn("Ignore all", evidence["decision"]["source"])
        for items in ([], [evidence, evidence], [evidence | dict(direction="out")],
                      [evidence | dict(decision=evidence["decision"] | dict(id=lab.route))],
                      [evidence | dict(link=evidence["link"] | dict(revision=3))]):
            forged = first | dict(checks=[retry | dict(untrusted_evidence=items), privacy])
            self.assertEqual(consume(**job, stdout=encode(forged), stderr=b"", returncode=0),
                             {"status": "unverified"})

        lab.post("review", version=3, request_id="withdraw-link", id=lab.link_id, revision=2, state="withdrawn")
        fresh = review_commit()
        self.assertEqual(fresh["subject"], first["subject"])
        self.assertEqual(fresh["checks"], [retry | dict(action="request_support", untrusted_evidence=[]), privacy])
        self.assertNotIn(lab.link_id, repr(fresh))
        self.assertNotIn(lab.t.key, repr(fresh))
        lab.configure(lab.t.cfg | dict(token="x"*43))
        self.assertEqual(review_commit(), {"status": "denied"})
        lab.t.stop()
        self.assertEqual(review_commit(), {"status": "unverified"})

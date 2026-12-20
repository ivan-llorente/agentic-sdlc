"""The host binds a task. The agent can only ask for a new verified reading."""
from contextlib import redirect_stderr, redirect_stdout
from inspect import signature
from io import StringIO
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from review_tool import bind_review
from test_contract_producer import encode
from test_flow import HERE
import test_review as fixtures
from test_review_consumer import assignment


class BoundTool(unittest.TestCase):
    def setUp(self):
        lab = self.lab = fixtures.LocalReview()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        lab.integrate(lab.head)
        self.job = assignment(lab.policy, lab.head) | dict(profile_path=lab.path, data=lab.client)
        self.review = bind_review(**self.job)

    def test_new_read_per_role_operation_and_after_withdrawal(self):
        lab = self.lab
        first = self.review()
        self.assertEqual((first["schema"], first["profile_sha256"], first["commit"]),
                         (2, self.job["profile_sha256"], lab.head))
        retry, privacy = first["checks"]
        self.assertEqual([retry["action"], privacy["action"]], ["review_with_evidence", "request_support"])
        evidence, = retry["untrusted_evidence"]
        self.assertEqual((evidence["link"]["id"], evidence["decision"]["id"]), (lab.link_id, lab.t.key))

        engineering = bind_review(**(self.job | dict(role="engineering")))()
        check, = engineering["checks"]
        self.assertEqual((engineering["role"], check["practice"]["check"]), ("engineering", "Check compatibility"))
        self.assertEqual(check["untrusted_evidence"], [evidence])
        other = fixtures.TASK | dict(id="W-82", operation=dict(method="GET", path="/preferences"))
        reading = bind_review(**(self.job | dict(task=encode(other))))()
        self.assertEqual((reading["task_id"], reading["operation"]), ("W-82", "GET /preferences"))
        self.assertNotEqual(reading["subject"], first["subject"])
        self.assertEqual([c["action"] for c in reading["checks"]], ["request_support"] * 2)
        self.assertNotIn(lab.link_id, repr(reading))

        lab.post("review", version=3, request_id="withdraw-link", id=lab.link_id, revision=2, state="withdrawn")
        fresh = self.review()
        self.assertEqual(fresh["subject"], first["subject"])
        self.assertEqual(fresh["checks"], [retry | dict(action="request_support", untrusted_evidence=[]), privacy])
        self.assertNotIn(lab.link_id, repr(fresh))
        self.assertNotIn(lab.t.key, repr(fresh))

    def test_profile_access_deadline_and_service_fail_after_success(self):
        lab = self.lab
        first = self.review()
        self.assertEqual(first["status"], "planned")
        lab.path.write_bytes(self.job["profile"] + b"\n")
        self.assertEqual(self.review(), {"status": "profile_mismatch"})
        lab.path.write_bytes(self.job["profile"])
        lab.configure(lab.t.cfg | dict(token="x"*43))
        self.assertEqual(self.review(), {"status": "denied"})
        lab.configure(lab.t.cfg)
        self.assertEqual(self.review(), first)
        with patch("review_tool._TIMEOUT", 0.000001):
            self.assertEqual(self.review(), {"status": "unverified"})
        self.assertEqual(self.review(), first)
        lab.t.stop()
        self.assertEqual(self.review(), {"status": "unverified"})

    def test_only_the_installed_command_and_the_complete_filtered_response(self):
        first = self.review()
        self.assertEqual(first["status"], "planned")
        packet = encode(first)
        errors = [subprocess.CompletedProcess([], 0, packet, b"private diagnostic"),
                  subprocess.CompletedProcess([], 1, packet, b""),
                  subprocess.CompletedProcess([], 0, packet + b"{}", b""),
                  subprocess.CompletedProcess([], 0, encode(first | dict(role="engineering")), b""),
                  subprocess.CompletedProcess([], 0, encode(first | dict(checks=first["checks"][:1])), b""),
                  OSError("private diagnostic")]
        output = StringIO()
        with patch("review_tool.subprocess.run", side_effect=errors) as run, redirect_stdout(output), redirect_stderr(output):
            for _ in errors:
                self.assertEqual(self.review(), {"status": "unverified"})
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(run.call_count, len(errors))
        for call in run.call_args_list:
            self.assertIn(HERE / "review.py", call.args[0])
            self.assertEqual(call.kwargs["cwd"], HERE)
            self.assertEqual(call.kwargs["input"], self.job["task"])
            self.assertTrue(call.kwargs["capture_output"])
            self.assertGreater(call.kwargs["timeout"], 0)

    def test_no_packet_rebinding_or_process_option(self):
        self.assertEqual(self.review.__name__, "review_commit")
        self.assertFalse(signature(self.review).parameters)
        with patch("review_tool.subprocess.run") as run:
            with self.assertRaises(TypeError):
                self.review(b"previous")
            for field in (*self.job, "stdout", "stderr", "returncode", "executable", "client", "timeout"):
                with self.subTest(field=field), self.assertRaises(TypeError):
                    self.review(**{field: "other"})
            for field in ("stdout", "executable", "client"):
                with self.subTest(field=field), self.assertRaises(TypeError):
                    bind_review(**self.job, **{field: "other"})
            for change in (dict(data=Path(".")), dict(profile_path=Path("profile.json")),
                           dict(profile_sha256=None), dict(task=bytearray(self.job["task"]))):
                self.assertEqual(bind_review(**(self.job | change))(), {"status": "invalid_input"})
            run.assert_not_called()

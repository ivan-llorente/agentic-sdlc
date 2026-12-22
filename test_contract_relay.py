"""Fresh trusted hosts, a disposable Git ref and the sibling service. No agent runs here."""
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from contract_coverage import IntegrationTarget, Scope, assess_use
from contract_producer import Prepared
from find_command import exact
from openapi_reader import decode
import test_contract_coverage as coverage
import test_contract_producer as fixtures
from test_contract_producer import encode, profile, spec


BRANCH = "refs/heads/relay"
SYNC = "/v2/sync?repository=org%2Fweb&producer=contracts&type=route"


def fetch(job, path, body=None):
    connection = HTTPConnection("127.0.0.1", job["port"], timeout=5)
    try:
        connection.request("GET" if body is None else "POST", path, body,
                           {"Authorization": "Bearer " + job["token"], "Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status in (401, 403):
            raise PermissionError()
        if response.status != 200:
            raise ValueError()
        return response.read(4 * 1024 * 1024 + 1)
    finally:
        connection.close()


def consume(job):
    """Test host. The private pipe carries the assignment and producer archive, never a prior verdict."""
    def git(*args):
        return subprocess.check_output(["git", "-C", job["root"], *args],
                                       stderr=subprocess.DEVNULL, timeout=5)

    # This fixture creates a dedicated ref with one entry per event and never expires its log.
    def target():
        events = git("reflog", "show", "--format=%H", BRANCH).decode().splitlines()
        return IntegrationTarget("org/web", events[0], len(events)) if events else None

    history = job["purpose"] == "history"
    requested = None if history else target()
    scope = Scope("test", "org/web", "contracts", "interfaces", "route", job["revision"])
    manifest = tuple((name, sha256(git("show", scope.revision + ":" + name)).hexdigest())
                     for name in ("public.json", "other.json"))
    prepared = Prepared(*(job[key].encode() for key in ("report", "snapshot", "query")))
    query = dict(types=["route"], repositories=["org/web"], limit=5)
    if not exact(decode(prepared.query, 65536), query):
        return "stop"
    page = fetch(job, "/v2/find", prepared.query)
    state = fetch(job, SYNC)
    decision = assess_use(scope, expected=manifest, profile=job["profile"].encode(),
                          prepared=prepared, receipt=job["receipt"].encode(), sync=state,
                          result=page, target=requested)
    if history:
        return "history" if decision.for_history else "stop"
    if job["purpose"] == "integration" and decision.for_integration and target() == requested:
        return "integration"
    return "stop"


def run_host():
    try:
        result = consume(json.load(sys.stdin))
    except PermissionError:
        result = "denied"
    except (KeyError, ValueError, OSError, HTTPException, subprocess.SubprocessError):
        result = "stop"
    print(result)


class Relay(fixtures.GitFixture, unittest.TestCase):
    start_brain = fixtures.Consumption.start_brain
    post = fixtures.Consumption.post
    command = fixtures.Consumption.command
    submit = coverage.CoverageAtCommit.submit
    integrate = coverage.CoverageAtCommit.integrate

    def setUp(self):
        super().setUp()
        self.start_brain()
        self.git("update-ref", "--create-reflog", BRANCH, self.head)
        self.integrate(IntegrationTarget("org/web", self.head, 1))
        self.config = encode(dict(profile(), reads=dict(type="route", limit=5)))
        self.initial = self.read(profile=self.config, integration_generation=1)
        self.archive = self.publish(self.initial)

    def publish(self, prepared):
        receipt = self.submit(prepared)
        return dict(profile=self.config.decode(), receipt=receipt.decode(),
                    report=prepared.report.decode(), snapshot=prepared.snapshot.decode(),
                    query=prepared.query.decode())

    def restart(self):
        previous = self.t.cfg["token"]
        self.t.stop()
        self.t.start()
        self.assertTrue(previous != self.t.cfg["token"])
        return previous

    def check_host(self, archive, expected, *, purpose="integration", token=None):
        job = dict(root=str(self.root), revision=self.head, purpose=purpose, port=self.t.cfg["port"],
                   token=self.t.cfg["token"] if token is None else token, **archive)
        bootstrap = ("import sys; sys.path.insert(0, sys.argv[1]); "
                     "from test_contract_relay import run_host; run_host()")
        with tempfile.TemporaryDirectory() as work:
            result = subprocess.run([sys.executable, "-IB", "-c", bootstrap, Path(__file__).resolve().parent],
                                    input=encode(job), cwd=work, env={"PATH": os.defpath},
                                    capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0)
        self.assertFalse(result.stderr)
        self.assertTrue(result.stdout == (expected + "\n").encode(), "unexpected host output")

    def test_product_to_engineering_across_advance_return_and_refresh(self):
        self.check_host(self.archive, "integration")  # Product
        self.restart()  # Engineering gets its own project credential.
        b = self.commit(spec(), spec("put"))
        self.git("update-ref", BRANCH, b)
        self.check_host(self.archive, "stop")  # Only Git moved. All service evidence still agrees on A.
        self.integrate(IntegrationTarget("org/web", b, 2))
        self.check_host(self.archive, "stop")
        self.check_host(self.archive, "history", purpose="history")

        self.git("update-ref", BRANCH, self.head)
        self.integrate(IntegrationTarget("org/web", self.head, 3))
        self.check_host(self.archive, "stop")
        self.check_host(self.archive, "history", purpose="history")
        refreshed = self.read(profile=self.config, request_id="refresh", generation=1,
                              previous_report=self.initial.report, integration_generation=3)
        fresh = self.publish(refreshed)
        self.check_host(fresh, "integration")
        self.check_host(self.archive, "stop", purpose="history")

    def test_return_before_service_catches_up_and_missing_reference(self):
        self.check_host(self.archive, "integration")
        self.restart()
        self.git("update-ref", BRANCH, self.commit(spec(), spec("put")))
        self.git("update-ref", BRANCH, self.head)
        # Same commit, same service evidence. Only the independent generation differs.
        self.check_host(self.archive, "stop")
        self.git("branch", "-m", "relay", "offline")
        self.check_host(self.archive, "stop")
        self.check_host(self.archive, "history", purpose="history")

    def test_new_authorization_and_complete_evidence_required_per_use(self):
        self.check_host(self.archive, "integration")
        self.restart()
        self.check_host(self.archive, "integration")
        revoked = self.restart()
        for purpose in ("integration", "history"):
            self.check_host(self.archive, "denied", purpose=purpose, token=revoked)
            for missing in ("receipt", "report", "snapshot", "profile", "query"):
                with self.subTest(purpose=purpose, missing=missing):
                    incomplete = self.archive.copy()
                    del incomplete[missing]
                    self.check_host(incomplete, "stop", purpose=purpose)
        self.check_host(self.archive, "integration")

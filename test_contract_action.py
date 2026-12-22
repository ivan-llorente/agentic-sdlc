"""A test destination owns both the integration state and the effect. No external actions."""
from dataclasses import dataclass, replace
from threading import Lock
import unittest

from contract_coverage import IntegrationTarget, Scope, assess_use
from contract_producer import Prepared
import test_contract_coverage as coverage
import test_contract_producer as fixtures


@dataclass(frozen=True, repr=False)
class Assignment:
    task: str
    actor: str
    scope: Scope
    expected: tuple[tuple[str, str], ...]
    profile: bytes


@dataclass(frozen=True, repr=False)
class Evidence:
    prepared: Prepared
    receipt: bytes
    sync: bytes
    result: bytes


@dataclass(frozen=True, repr=False)
class State:
    assignment: Assignment
    target: IntegrationTarget
    permitted: bool
    evidence: Evidence | None

    def permits(self, request):
        return (type(request) is Assignment and request == self.assignment
                and all(type(value) is str and value.strip() for value in (request.task, request.actor))
                and self.permitted is True and type(self.evidence) is Evidence)


def eligible(request, state):
    """Pure check on immutable local inputs. A history-only result cannot initiate an action."""
    if not state.permits(request):
        return False
    proof = state.evidence
    return assess_use(request.scope, expected=request.expected, profile=request.profile,
                      prepared=proof.prepared, receipt=proof.receipt, sync=proof.sync,
                      result=proof.result, target=state.target).for_integration


class MemoryDestination:
    def __init__(self, assignment, target, permitted, evidence):
        self._lock = Lock()
        self._state = State(assignment, target, permitted, evidence)
        self._accepted = None

    def observe(self):
        with self._lock:
            return self._state

    @property
    def accepted(self):
        with self._lock:
            return self._accepted

    def move(self, repository, revision):
        with self._lock:
            target = IntegrationTarget(repository, revision, self._state.target.generation + 1)
            self._state = replace(self._state, target=target)

    def authorize(self, assignment, permitted, evidence):
        with self._lock:
            self._state = replace(self._state, assignment=assignment, permitted=permitted, evidence=evidence)

    def accept_if_current(self, request, observed):
        with self._lock:
            # Every transition replaces the snapshot, including revoke followed by regrant.
            if observed is not self._state or not eligible(request, self._state):
                return False
            self._accepted = (request, self._state.target)
            return True


def act(request, observed, destination):
    """The trusted host only binds a conditional operation. Never fall back to a plain write."""
    accept = getattr(destination, "accept_if_current", None)
    return callable(accept) and accept(request, observed)


class Permission(unittest.TestCase):
    def test_exact_grant_and_evidence_required(self):
        scope = Scope("test", "org/web", "contracts", "interfaces", "route", "a" * 40)
        job = Assignment("review", "engineering", scope, (("api", "a" * 64),), b"profile")
        proof = Evidence(Prepared(b"report", b"snapshot", b"query"), b"receipt", b"sync", b"result")
        state = State(job, IntegrationTarget(scope.repository, scope.revision, 1), True, proof)
        self.assertTrue(state.permits(job))
        for granted in (None, False, 1):
            self.assertFalse(replace(state, permitted=granted).permits(job))
        self.assertFalse(replace(state, evidence=None).permits(job))
        self.assertFalse(state.permits(replace(job, scope=replace(scope, project="other"))))
        self.assertFalse(state.permits(replace(job, profile=b"other")))


class ActionFixture(fixtures.GitFixture):
    start_brain = fixtures.Consumption.start_brain
    post = fixtures.Consumption.post
    command = fixtures.Consumption.command
    submit = coverage.CoverageAtCommit.submit
    integrate = coverage.CoverageAtCommit.integrate
    sync = coverage.CoverageAtCommit.sync
    inputs = coverage.CoverageAtCommit.inputs

    def setUp(self):
        super().setUp()
        self.start_brain()
        self.scope = Scope("test", "org/web", "contracts", "interfaces", "route", self.head)
        self.expected = coverage.CoverageAtCommit.manifest(self)
        self.target = IntegrationTarget(self.scope.repository, self.head, 1)
        self.integrate(self.target)
        self.args = self.inputs(integration_generation=1)
        self.job = Assignment("review", "engineering", self.scope, self.expected, self.args["profile"])
        self.proof = Evidence(*(self.args[name] for name in ("prepared", "receipt", "sync", "result")))
        self.destination = MemoryDestination(self.job, self.target, True, self.proof)
        self.checked = self.destination.observe()
        self.assertTrue(eligible(self.job, self.checked))


class Action(ActionFixture, unittest.TestCase):
    def blocked(self, observed, request=None):
        self.assertFalse(act(self.job if request is None else request, observed, self.destination))
        self.assertIsNone(self.destination.accepted)

    def test_exact_assignment_and_destination_required(self):
        self.blocked(None)
        self.blocked(self.checked, replace(self.job, actor="product"))
        self.blocked(self.checked, replace(self.job, task="deploy"))
        self.blocked(self.checked, replace(self.job, expected=self.expected[:1]))
        other = MemoryDestination(self.job, self.target, True, self.proof)
        self.blocked(other.observe())
        self.assertTrue(act(self.job, self.checked, self.destination))
        self.assertEqual(self.destination.accepted, (self.job, self.target))

    def test_repository_changes_after_check(self):
        self.destination.move("org/other", self.head)
        self.blocked(self.checked)
        self.blocked(self.destination.observe())

    def test_advance_and_return_leave_only_historical_evidence(self):
        self.destination.move(self.scope.repository, self.commit(fixtures.spec(), fixtures.spec("put")))
        self.blocked(self.checked)
        self.blocked(self.destination.observe())
        self.destination.move(self.scope.repository, self.head)
        current = self.destination.observe()
        self.assertEqual(current.target, replace(self.target, generation=3))
        self.blocked(self.checked)
        self.blocked(current)
        historical = assess_use(**self.args)
        self.assertTrue(historical.for_history)
        self.assertFalse(historical.for_integration)
        self.blocked(historical)

    def test_change_of_assignment(self):
        self.destination.authorize(replace(self.job, task="deploy"), True, self.proof)
        self.blocked(self.checked)
        self.blocked(self.destination.observe())

    def test_revocation_and_regrant(self):
        self.destination.authorize(self.job, False, self.proof)
        self.blocked(self.checked)
        self.blocked(self.destination.observe())
        self.destination.authorize(self.job, True, self.proof)
        self.blocked(self.checked)
        fresh = self.destination.observe()
        self.assertTrue(eligible(self.job, fresh))
        self.assertTrue(act(self.job, fresh, self.destination))

    def test_missing_or_incomplete_proof(self):
        for evidence in (None, replace(self.proof, receipt=b""), replace(self.proof, sync=b""),
                         replace(self.proof, result=b""), replace(self.proof, prepared=None)):
            self.destination.authorize(self.job, True, evidence)
            self.blocked(self.checked)
            self.blocked(self.destination.observe())

    def test_no_unconditional_fallback(self):
        class PlainDestination:
            accepted = None

            def accept(self, request):
                self.accepted = request

        plain = PlainDestination()
        self.assertFalse(act(self.job, self.checked, plain))
        self.assertIsNone(plain.accepted)

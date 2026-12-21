"""One trusted local destination, a fresh reply pipe per attempt, no external effects."""
from dataclasses import dataclass, replace
import multiprocessing
from secrets import token_hex
import unittest

import test_contract_action as action


@dataclass(frozen=True, repr=False)
class Operation:
    key: str
    assignment: action.Assignment
    target: action.IntegrationTarget
    observation: str


class Journal:
    """One writer. Binding a key is distinct from recording the requested effect."""

    def __init__(self):
        self._bound = {}
        self.effects = []

    def inspect(self, operation, observation, state):
        if (type(operation) is not Operation or type(operation.key) is not str
                or not operation.key.strip() or type(operation.observation) is not str
                or operation.observation != observation
                or type(operation.target) is not action.IntegrationTarget
                or not operation.target.valid() or operation.target != state.target
                or not state.permits(operation.assignment)):
            return "blocked"
        original = self._bound.get(operation.key)
        if original is None:
            return "absent"
        if original != operation:
            return "blocked"
        return "confirmed" if original in self.effects else "pending"

    def reserve(self, operation, observation, state):
        status = self.inspect(operation, observation, state)
        if status == "absent":
            self._bound[operation.key] = operation
            return "pending"
        return status

    def execute(self, operation, observation, state, eligible):
        status = self.reserve(operation, observation, state)
        if status != "pending":
            return status
        if not eligible(operation.assignment, state):
            return "blocked"
        # This append IS the effect and its record. No subsequent write to a second system.
        self.effects.append(operation)
        return "confirmed"


def serve(inbox, state):
    """The test harness alone controls transitions. No command interleaves with execution."""
    journal = Journal()
    observation = token_hex()
    with inbox:
        while True:
            try:
                reply, command, value = inbox.recv()
            except EOFError:
                return
            with reply:
                if command == "observe":
                    reply.send(observation)
                elif command == "count":
                    reply.send(len(journal.effects))
                elif command == "authorize":
                    assignment, permitted = value
                    state = replace(state, assignment=assignment, permitted=permitted)
                    observation = token_hex()
                    reply.send(observation)
                elif command == "move":
                    target = replace(state.target, revision=value, generation=state.target.generation + 1)
                    state = replace(state, target=target)
                    observation = token_hex()
                    reply.send(observation)
                elif command == "lookup":
                    reply.send(journal.inspect(value, observation, state))
                elif command == "drop_before":
                    journal.reserve(value, observation, state)
                    # Close the pipe before execution, keeping the key bound for recovery.
                elif command in ("execute", "drop_after"):
                    result = journal.execute(value, observation, state, action.eligible)
                    if command == "execute":
                        reply.send(result)
                else:
                    raise ValueError("unexpected test command")


class LocalProcess:
    def __init__(self, state):
        self.context = multiprocessing.get_context("spawn")
        inbox, self.outbox = self.context.Pipe(duplex=False)
        self.worker = self.context.Process(target=serve, args=(inbox, state))
        self.worker.start()
        inbox.close()

    def call(self, command, value=None):
        incoming, outgoing = self.context.Pipe(duplex=False)
        try:
            with incoming:
                with outgoing:
                    self.outbox.send((outgoing, command, value))
                return incoming.recv() if incoming.poll(5) else "unknown"
        except (EOFError, OSError):
            return "unknown"

    def close(self):
        self.outbox.close()
        self.worker.join(5)
        if self.worker.is_alive():
            self.worker.terminate()
            self.worker.join()
        if self.worker.exitcode != 0:
            raise AssertionError("test destination failed")


class Binding(unittest.TestCase):
    def test_exact_key_assignment_and_observation_without_io(self):
        scope = action.Scope("test", "org/web", "contracts", "interfaces", "route", "a" * 40)
        job = action.Assignment("review", "engineering", scope, (("api", "a" * 64),), b"profile")
        target = action.IntegrationTarget(scope.repository, scope.revision, 1)
        state = action.State(job, target, True, action.Evidence(None, b"", b"", b""))
        operation = Operation("one", job, target, "first")
        journal = Journal()
        for key in ("", " ", True, None):
            self.assertEqual(journal.reserve(replace(operation, key=key), "first", state), "blocked")
        self.assertEqual(journal.reserve(operation, "first", state), "pending")
        other = replace(job, task="deploy")
        self.assertEqual(journal.reserve(replace(operation, assignment=other, observation="second"),
                                         "second", replace(state, assignment=other)), "blocked")
        self.assertEqual(journal.execute(operation, "first", state, lambda *_: False), "blocked")
        self.assertEqual(journal.effects, [])


class Recovery(action.ActionFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.remote = LocalProcess(self.checked)
        self.addCleanup(self.remote.close)
        self.call = self.remote.call
        observation = self.call("observe")
        self.assertNotEqual(observation, "unknown")
        self.operation = Operation("one", self.job, self.target, observation)

    def test_loss_before_execution_allows_a_conditional_retry(self):
        self.assertEqual(self.call("drop_before", self.operation), "unknown")
        self.assertEqual(self.call("lookup", self.operation), "pending")
        self.assertEqual(self.call("count"), 0)
        self.assertEqual(self.call("execute", self.operation), "confirmed")
        self.assertEqual(self.call("lookup", self.operation), "confirmed")
        self.assertEqual(self.call("count"), 1)

    def test_loss_after_execution_and_duplicate_delivery(self):
        self.assertEqual(self.call("drop_after", self.operation), "unknown")
        self.assertEqual(self.call("lookup", self.operation), "confirmed")
        self.assertEqual(self.call("count"), 1)
        self.assertEqual(self.call("execute", self.operation), "confirmed")
        self.assertEqual(self.call("count"), 1)

    def test_new_process_cannot_confirm_or_replay_the_old_operation(self):
        self.assertEqual(self.call("drop_after", self.operation), "unknown")
        other = LocalProcess(self.checked)
        self.addCleanup(other.close)
        self.assertEqual(other.call("lookup", self.operation), "blocked")
        self.assertEqual(other.call("execute", self.operation), "blocked")
        self.assertEqual(other.call("count"), 0)
        self.assertEqual(self.call("lookup", self.operation), "confirmed")

    def test_previous_success_cannot_answer_for_another_attempt(self):
        self.assertEqual(self.call("execute", self.operation), "confirmed")
        other = replace(self.operation, key="two")
        self.assertEqual(self.call("lookup", other), "absent")
        self.assertEqual(self.call("drop_before", other), "unknown")
        self.assertEqual(self.call("lookup", other), "pending")
        self.assertEqual(self.call("count"), 1)

    def test_reuse_rejected_even_when_the_new_assignment_is_authorized(self):
        self.assertEqual(self.call("drop_after", self.operation), "unknown")
        other = replace(self.job, task="deploy")
        observation = self.call("authorize", (other, True))
        changed = replace(self.operation, assignment=other, observation=observation)
        self.assertEqual(self.call("lookup", changed), "blocked")
        self.assertEqual(self.call("execute", changed), "blocked")
        self.assertEqual(self.call("count"), 1)
        self.assertEqual(self.call("execute", replace(changed, key="two")), "confirmed")
        self.assertEqual(self.call("count"), 2)

    def test_revocation_blocks_lookup_and_retry_even_after_regrant(self):
        self.assertEqual(self.call("drop_after", self.operation), "unknown")
        pending = replace(self.operation, key="two")
        self.assertEqual(self.call("drop_before", pending), "unknown")
        for permitted in (False, True):
            observation = self.call("authorize", (self.job, permitted))
            if not permitted:
                fresh = replace(self.operation, key="three", observation=observation)
                self.assertEqual(self.call("execute", fresh), "blocked")
            for operation in (self.operation, pending):
                self.assertEqual(self.call("lookup", operation), "blocked")
                self.assertEqual(self.call("execute", operation), "blocked")
                self.assertEqual(self.call("execute", replace(operation, observation=observation)), "blocked")
        self.assertEqual(self.call("count"), 1)

    def test_advance_and_return_after_check_never_replay_a_pending_effect(self):
        self.assertEqual(self.call("drop_before", self.operation), "unknown")
        for generation, revision in enumerate(("b" * 40, self.head), 2):
            observation = self.call("move", revision)
            self.assertEqual(self.call("execute", self.operation), "blocked")
            target = replace(self.target, revision=revision, generation=generation)
            fresh = Operation("new-" + str(generation), self.job, target, observation)
            self.assertEqual(self.call("execute", fresh), "blocked")
        self.assertEqual(self.call("count"), 0)

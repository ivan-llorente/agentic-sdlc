"""One pre-reserved operation at a trusted, disposable local destination."""
from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
import json
import multiprocessing
import os
from secrets import token_hex
import sqlite3
import unittest

from test_contract_ack import Operation
import test_contract_action as action


def reconcile(identity, receipt, effects):
    """Only consistent positive evidence permits confirmation or a conditional retry."""
    if receipt is None:
        return "unknown"
    bound, status = receipt
    if bound != identity:
        return "blocked"
    if status == "pending" and effects == []:
        return "pending"
    if status == "confirmed" and effects == [identity]:
        return "confirmed"
    return "unknown"


def recover(operation, state, destination, *, execute):
    """The destination holds the same transaction through the check and the effect."""
    grant = destination.grant()
    if grant is None:
        return "unknown"
    observation, permitted = grant
    if (permitted is not True or type(operation) is not Operation
            or type(operation.key) is not str or not operation.key.strip()
            or type(operation.observation) is not str or operation.observation != observation
            or type(operation.target) is not action.IntegrationTarget or not operation.target.valid()
            or operation.target != state.target
            or not action.eligible(operation.assignment, state)):
        return "blocked"
    identity = destination.identity(operation)
    status = reconcile(identity, destination.receipt(), destination.effects())
    if status == "pending" and execute:
        destination.apply(identity)
        return "confirmed"
    return status


class LocalTransaction:
    """A single synthetic effect is an append, counted independently of the receipt."""

    def __init__(self, connection):
        self.db = connection

    @staticmethod
    def identity(operation):
        # The only byte field in this fixture is the assignment's profile.
        canonical = json.dumps(asdict(operation), sort_keys=True, default=bytes.hex)
        return sha256(canonical.encode()).digest()

    def reserve(self, operation):
        # Test setup only. Recovery never creates a database, grant or reservation.
        self.db.execute("CREATE TABLE authority (observation TEXT NOT NULL, permitted INTEGER NOT NULL)")
        self.db.execute("CREATE TABLE receipt (identity BLOB NOT NULL, status TEXT NOT NULL)")
        self.db.execute("CREATE TABLE effects (identity BLOB NOT NULL)")
        self.db.execute("INSERT INTO authority VALUES (?, 1)", (operation.observation,))
        self.db.execute("INSERT INTO receipt VALUES (?, 'pending')", (self.identity(operation),))

    def grant(self):
        rows = self.db.execute("SELECT observation, permitted FROM authority").fetchall()
        if len(rows) == 1:
            observation, permitted = rows[0]
            return observation, permitted == 1

    def receipt(self):
        rows = self.db.execute("SELECT identity, status FROM receipt").fetchall()
        return rows[0] if len(rows) == 1 else None

    def effects(self):
        return [row[0] for row in self.db.execute("SELECT identity FROM effects")]

    def apply(self, identity):
        self.db.execute("INSERT INTO effects VALUES (?)", (identity,))
        self.db.execute("UPDATE receipt SET status = 'confirmed' WHERE identity = ?", (identity,))


def attempt(path, operation, state, execute, crash, reply):
    """One request per spawned process. Deliberately skip Python cleanup on a crash."""
    with reply:
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db:
                db.execute("BEGIN IMMEDIATE")
                result = recover(operation, state, LocalTransaction(db), execute=execute)
                if crash == "before" and result == "confirmed":
                    os._exit(71)
                db.commit()
                if crash == "after" and result == "confirmed":
                    os._exit(72)
            reply.send(result)
        except sqlite3.Error:
            reply.send("unknown")


class Consistency(unittest.TestCase):
    def test_only_exact_evidence_can_resolve_the_operation_without_io(self):
        pending = (b"a", "pending")
        confirmed = (b"a", "confirmed")
        self.assertEqual(reconcile(b"a", pending, []), "pending")
        self.assertEqual(reconcile(b"a", confirmed, [b"a"]), "confirmed")
        self.assertEqual(reconcile(b"b", confirmed, [b"a"]), "blocked")
        for receipt, effects in ((None, []), (None, [b"a"]), (pending, None), (pending, [b"a"]),
                                 (confirmed, []), (confirmed, [b"b"]), (confirmed, [b"a", b"a"])):
            self.assertEqual(reconcile(b"a", receipt, effects), "unknown")


class RestartFixture(action.ActionFixture):
    original = object()
    worker = staticmethod(attempt)
    exit_codes = {None: 0, "before": 71, "after": 72}

    def setUp(self):
        super().setUp()
        self.path = self.root.parent / "destination.sqlite"
        self.operation = Operation("one", self.job, self.target, token_hex())
        with closing(sqlite3.connect(self.path)) as db, db:
            LocalTransaction(db).reserve(self.operation)

    def call(self, operation=original, *, state=None, execute=False, crash=None):
        if operation is self.original:
            operation = self.operation
        if state is None:
            state = self.checked
        context = multiprocessing.get_context("spawn")
        incoming, outgoing = context.Pipe(duplex=False)
        with incoming, outgoing:
            worker = context.Process(target=self.worker, args=(
                self.path, operation, state, execute, crash, outgoing))
            worker.start()
            outgoing.close()
            worker.join(10)
            if worker.is_alive():
                worker.kill()
                worker.join()
                self.fail("test destination timed out")
            self.assertEqual(worker.exitcode, self.exit_codes[crash])
            try:
                return incoming.recv()
            except EOFError:
                return "unknown"

    def count(self):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as db:
            return len(LocalTransaction(db).effects())


class Restart(RestartFixture, unittest.TestCase):
    def test_crash_before_commit_rolls_back_both_writes(self):
        self.assertEqual(self.call(execute=True, crash="before"), "unknown")
        self.assertEqual(self.call(), "pending")
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.call(execute=True), "confirmed")
        self.assertEqual(self.call(), "confirmed")
        self.assertEqual(self.count(), 1)

    def test_crash_after_commit_and_duplicate_delivery(self):
        self.assertEqual(self.call(execute=True, crash="after"), "unknown")
        self.assertEqual(self.call(), "confirmed")
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.call(execute=True), "confirmed")
        self.assertEqual(self.count(), 1)

    def test_identity_change_cannot_claim_a_previous_result(self):
        self.assertEqual(self.call(execute=True, crash="after"), "unknown")
        other = replace(self.job, task="deploy")
        for execute in (False, True):
            self.assertEqual(self.call(None, execute=execute), "blocked")
            self.assertEqual(self.call(replace(self.operation, key="two"), execute=execute), "blocked")
            self.assertEqual(self.call(replace(self.operation, assignment=other),
                                       state=replace(self.checked, assignment=other), execute=execute), "blocked")
        self.assertEqual(self.count(), 1)

    def test_revocation_and_regrant_survive_restart(self):
        self.assertEqual(self.call(execute=True, crash="after"), "unknown")
        # A revoked grant alone must block the original operation, even before token rotation.
        for permitted in (False, True):
            observation = token_hex() if permitted else self.operation.observation
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("UPDATE authority SET observation = ?, permitted = ?", (observation, permitted))
            for execute in (False, True):
                self.assertEqual(self.call(execute=execute), "blocked")
                if permitted:
                    self.assertEqual(self.call(replace(self.operation, observation=observation),
                                               execute=execute), "blocked")
        self.assertEqual(self.count(), 1)

    def test_stale_integration_or_incomplete_evidence_stops_recovery(self):
        self.assertEqual(self.call(execute=True, crash="before"), "unknown")
        for state in (replace(self.checked, target=replace(self.target, generation=3)),
                      replace(self.checked, evidence=replace(self.proof, receipt=b"")),
                      replace(self.checked, permitted=False)):
            self.assertEqual(self.call(state=state), "blocked")
            self.assertEqual(self.call(state=state, execute=True), "blocked")
        self.assertEqual(self.count(), 0)

    def test_missing_receipt_neither_confirms_nor_repeats_a_visible_effect(self):
        self.assertEqual(self.call(execute=True, crash="after"), "unknown")
        self.assertEqual(self.call(state=replace(self.checked, evidence=None)), "blocked")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM receipt")
        self.assertEqual(self.call(), "unknown")
        self.assertEqual(self.call(execute=True), "unknown")
        self.assertEqual(self.count(), 1)

    def test_receipt_without_the_effect_cannot_confirm_or_replay(self):
        self.assertEqual(self.call(execute=True, crash="after"), "unknown")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM effects")
        self.assertEqual(self.call(), "unknown")
        self.assertEqual(self.call(execute=True), "unknown")
        self.assertEqual(self.count(), 0)

    def test_lost_database_is_not_recreated(self):
        self.assertEqual(self.call(execute=True, crash="after"), "unknown")
        self.path.unlink()
        self.assertEqual(self.call(), "unknown")
        self.assertEqual(self.call(execute=True), "unknown")
        self.assertFalse(self.path.exists())

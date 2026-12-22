"""One trusted destination. Restore one local file while the other survives."""
from contextlib import closing
from dataclasses import replace
import os
from secrets import token_hex
import shutil
import sqlite3
import unittest

import test_contract_restart as restart


def corroborate(status, identity, record):
    """Only matching, complete evidence can authorize reuse of a reservation."""
    if record is None:
        return "unknown"
    bound, permitted, phase = record
    if permitted is not True or bound != identity:
        return "blocked"
    if status in ("pending", "confirmed") and phase == status:
        return status
    return "unknown"


def recover(operation, state, destination, witness, *, execute):
    """Keep the destination locked from the initial check through the local effect."""
    local = restart.recover(operation, state, destination, execute=False)
    if local not in ("pending", "confirmed"):
        return local
    identity = destination.identity(operation)
    status = corroborate(local, identity, witness.lock_and_read())
    if status != "pending" or execute is not True:
        return status
    return execute_pending(identity, destination, witness)


def execute_pending(identity, destination, witness):
    # Only this invocation can proceed past a durable claim. A restart cannot resume it.
    witness.claim()
    if witness.lock_and_read() != (identity, True, "in_flight"):
        return "unknown"
    destination.apply(identity)
    destination.commit_effect(identity)
    witness.confirm()
    return "confirmed"


class Witness:
    """One separately provisioned reservation. No fallback to the destination file."""

    def __init__(self, db, crash):
        self.db = db
        self.crash = crash

    def lock_and_read(self):
        self.db.execute("BEGIN IMMEDIATE")
        records = self.db.execute("SELECT identity, permitted, phase FROM witness").fetchall()
        if len(records) == 1:
            bound, granted, phase = records[0]
            return bound, granted == 1, phase

    def claim(self):
        self.db.execute("UPDATE witness SET phase = 'in_flight'")
        self.db.commit()
        if self.crash == "claimed":
            os._exit(73)

    def confirm(self):
        self.db.execute("UPDATE witness SET phase = 'confirmed'")
        self.db.commit()
        if self.crash == "confirmed":
            os._exit(75)


class ObservedDestination(restart.LocalTransaction):
    def __init__(self, connection, observer, crash):
        super().__init__(connection)
        self.observer = observer
        self.crash = crash

    def commit_effect(self, identity):
        self.db.commit()
        # Test oracle only. Recovery never reads this file or uses it for deduplication.
        with self.observer.open("ab") as log:
            log.write(identity)
        if self.crash == "applied":
            os._exit(74)


def attempt(path, operation, state, execute, crash, reply):
    def existing(file):
        return closing(sqlite3.connect(file.as_uri() + "?mode=rw", uri=True))

    with reply:
        try:
            with existing(path) as db, existing(path.with_name("witness.sqlite")) as other:
                db.execute("BEGIN IMMEDIATE")
                destination = ObservedDestination(db, path.with_name("observed"), crash)
                result = recover(operation, state, destination, Witness(other, crash), execute=execute)
            reply.send(result)
        except (sqlite3.Error, OSError):
            reply.send("unknown")


class Agreement(unittest.TestCase):
    def test_only_exact_agreement_resolves_without_io(self):
        for status in ("pending", "confirmed"):
            self.assertEqual(corroborate(status, b"a", (b"a", True, status)), status)
            for record in (None, (b"a", True, "in_flight"), (b"a", True, "unrecognized")):
                self.assertEqual(corroborate(status, b"a", record), "unknown")
            for record in ((b"b", True, status), (b"a", False, status), (b"a", 1, status)):
                self.assertEqual(corroborate(status, b"a", record), "blocked")
        self.assertEqual(corroborate("pending", b"a", (b"a", True, "confirmed")), "unknown")
        self.assertEqual(corroborate("confirmed", b"a", (b"a", True, "pending")), "unknown")


class RestoreFixture(restart.RestartFixture):
    worker = staticmethod(attempt)
    exit_codes = {None: 0, "claimed": 73, "applied": 74, "confirmed": 75}

    def setUp(self):
        super().setUp()
        self.witness = self.path.with_name("witness.sqlite")
        self.observer = self.path.with_name("observed")
        self.observer.touch()
        self.identity = restart.LocalTransaction.identity(self.operation)
        with closing(sqlite3.connect(self.witness)) as db, db:
            db.execute("CREATE TABLE witness (identity BLOB NOT NULL, permitted INTEGER NOT NULL,"
                       " phase TEXT NOT NULL)")
            db.execute("INSERT INTO witness VALUES (?, 1, 'pending')", (self.identity,))
        # All files are closed, in the default rollback journal mode, between requests.
        self.backup = shutil.copyfile(self.path, self.path.with_suffix(".backup"))
        self.earlier = shutil.copyfile(self.witness, self.witness.with_suffix(".backup"))

    def assert_stopped(self, expected, effects):
        self.assertEqual(self.call(), expected)
        self.assertEqual(self.call(execute=True), expected)
        self.assertEqual(self.observer.read_bytes(), self.identity * effects)


class Restore(RestoreFixture, unittest.TestCase):
    def test_consistent_restart_and_lost_final_ack(self):
        self.assertEqual(self.call(), "pending")
        self.assertEqual(self.call(execute=True, crash="confirmed"), "unknown")
        self.assertEqual(self.call(), "confirmed")
        self.assertEqual(self.call(execute=True), "confirmed")
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.observer.read_bytes(), self.identity)

    def test_restoring_a_pending_reservation_cannot_repeat_a_committed_effect(self):
        self.assertEqual(self.call(execute=True), "confirmed")
        shutil.copyfile(self.backup, self.path)
        self.assertEqual(self.count(), 0)
        self.assert_stopped("unknown", 1)
        self.assertEqual(self.count(), 0)

    def test_older_witness_cannot_confirm_or_repeat(self):
        self.assertEqual(self.call(execute=True), "confirmed")
        shutil.copyfile(self.earlier, self.witness)
        self.assert_stopped("unknown", 1)
        self.assertEqual(self.count(), 1)

    def test_missing_witness_does_not_get_recreated(self):
        self.witness.unlink()
        self.assert_stopped("unknown", 0)
        self.assertFalse(self.witness.exists())
        self.assertEqual(self.count(), 0)

    def test_foreign_or_ambiguous_witness_cannot_authorize(self):
        other = replace(self.operation, observation=token_hex())
        with closing(sqlite3.connect(self.witness)) as db, db:
            db.execute("UPDATE witness SET identity = ?", (restart.LocalTransaction.identity(other),))
        self.assert_stopped("blocked", 0)
        with closing(sqlite3.connect(self.witness)) as db, db:
            db.execute("INSERT INTO witness VALUES (?, 1, 'pending')", (self.identity,))
        self.assert_stopped("unknown", 0)

    def test_revocation_survives_restoring_the_destination(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE authority SET permitted = 0")
        with closing(sqlite3.connect(self.witness)) as db, db:
            db.execute("UPDATE witness SET permitted = 0")
        shutil.copyfile(self.backup, self.path)
        self.assert_stopped("blocked", 0)
        self.assertEqual(self.count(), 0)

    def test_revocation_between_claim_and_effect_stops_the_original_worker(self):
        path = self.witness

        class RevokedAfterClaim(Witness):
            def claim(self):
                super().claim()
                with closing(sqlite3.connect(path)) as writer, writer:
                    writer.execute("UPDATE witness SET permitted = 0")

        with closing(sqlite3.connect(self.path)) as db, closing(sqlite3.connect(path)) as other:
            db.execute("BEGIN IMMEDIATE")
            destination = ObservedDestination(db, self.observer, None)
            result = recover(self.operation, self.checked, destination,
                             RevokedAfterClaim(other, None), execute=True)
            self.assertEqual(result, "unknown")
        self.assert_stopped("blocked", 0)
        self.assertEqual(self.count(), 0)

    def test_revoked_authority_blocks_even_a_matching_confirmation(self):
        self.assertEqual(self.call(execute=True), "confirmed")
        with closing(sqlite3.connect(self.witness)) as db, db:
            db.execute("UPDATE witness SET permitted = 0")
        self.assert_stopped("blocked", 1)

    def test_crash_after_claim_never_infers_permission_to_retry(self):
        self.assertEqual(self.call(execute=True, crash="claimed"), "unknown")
        self.assert_stopped("unknown", 0)
        self.assertEqual(self.count(), 0)

    def test_crash_after_effect_never_infers_confirmation(self):
        self.assertEqual(self.call(execute=True, crash="applied"), "unknown")
        self.assert_stopped("unknown", 1)
        self.assertEqual(self.count(), 1)
        shutil.copyfile(self.backup, self.path)
        self.assert_stopped("unknown", 1)
        self.assertEqual(self.count(), 0)

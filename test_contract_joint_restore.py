"""One trusted local authority survives a rollback of both destination and witness."""
from contextlib import closing
from dataclasses import replace
import os
import shutil
import sqlite3
import unittest

import test_contract_restart as restart
import test_contract_restore as restore


def reconcile(local, identity, grant, report):
    """Only explicit absence at the current revision can support a pending reservation."""
    if grant is None:
        return "unknown"
    bound, permitted, revision = grant
    if permitted is not True or bound != identity:
        return "blocked"
    if report is None or type(revision) is not int or revision < 1:
        return "unknown"
    subject, observed, phase = report
    if subject != identity:
        return "blocked"
    if type(observed) is not int or observed != revision:
        return "unknown"
    if (local, phase) in (("pending", "absent"), ("confirmed", "applied")):
        return local
    return "unknown"


def recover(operation, state, destination, witness, authority, *, execute):
    local = restore.recover(operation, state, destination, witness, execute=False)
    if local not in ("pending", "confirmed"):
        return local
    identity = destination.identity(operation)
    grant, report = authority.lock_and_read()
    status = reconcile(local, identity, grant, report)
    if status != "pending" or execute is not True:
        return status

    # Commit uncertainty outside both backups before allowing any effect.
    authority.advance("in_flight")
    current, claim = authority.lock_and_read()
    revision = grant[2] + 1
    if current != (identity, True, revision) or claim != (identity, revision, "in_flight"):
        return "unknown"
    # The authority remains locked through both local commits.
    result = restore.execute_pending(identity, destination, witness)
    if result == "confirmed":
        authority.advance("applied")
    return result


class Authority:
    """Single writer protocol. The head and the report advance in one transaction."""

    def __init__(self, db, crash):
        self.db = db
        self.crash = crash

    def lock_and_read(self):
        self.db.execute("BEGIN IMMEDIATE")
        heads = self.db.execute("SELECT identity, permitted, revision FROM head").fetchall()
        reports = self.db.execute("SELECT identity, revision, phase FROM report").fetchall()
        grant = None
        if len(heads) == 1:
            bound, allowed, revision = heads[0]
            grant = bound, allowed == 1, revision
        return grant, reports[0] if len(reports) == 1 else None

    def advance(self, phase):
        self.db.execute("UPDATE head SET revision = revision + 1")
        self.db.execute("UPDATE report SET revision = revision + 1, phase = ?", (phase,))
        self.db.commit()
        if (self.crash, phase) in (("in_flight", "in_flight"), ("applied_ack", "applied")):
            os._exit(76 if phase == "in_flight" else 77)


def attempt(path, operation, state, execute, crash, reply):
    def existing(file):
        return closing(sqlite3.connect(file.as_uri() + "?mode=rw", uri=True))

    with reply:
        try:
            with (existing(path) as db, existing(path.with_name("witness.sqlite")) as witness,
                  existing(path.with_name("authority.sqlite")) as authority):
                db.execute("BEGIN IMMEDIATE")
                destination = restore.ObservedDestination(db, path.with_name("observed"), crash)
                result = recover(operation, state, destination, restore.Witness(witness, crash),
                                 Authority(authority, crash), execute=execute)
            reply.send(result)
        except (sqlite3.Error, OSError):
            reply.send("unknown")


class Evidence(unittest.TestCase):
    def test_explicit_absence_and_application_require_matching_current_evidence(self):
        grant = (b"a", True, 2)
        for status, phase in (("pending", "absent"), ("confirmed", "applied")):
            report = (b"a", 2, phase)
            self.assertEqual(reconcile(status, b"a", grant, report), status)
            for other in (None, (b"a", 1, phase), (b"a", 3, phase), (b"a", 2, "in_flight"),
                          (b"a", 2, "unknown"), (b"a", 2, "applied" if phase == "absent" else "absent")):
                self.assertEqual(reconcile(status, b"a", grant, other), "unknown")
            self.assertEqual(reconcile(status, b"a", None, report), "unknown")
            self.assertEqual(reconcile(status, b"a", grant, (b"b", 2, phase)), "blocked")
            for other in ((b"a", False, 2), (b"a", 1, 2), (b"b", True, 2)):
                self.assertEqual(reconcile(status, b"a", other, report), "blocked")


class JointRestore(restore.RestoreFixture, unittest.TestCase):
    worker = staticmethod(attempt)
    exit_codes = {**restore.RestoreFixture.exit_codes, "in_flight": 76, "applied_ack": 77}

    def setUp(self):
        super().setUp()
        self.authority = self.path.with_name("authority.sqlite")
        with closing(sqlite3.connect(self.authority)) as db, db:
            db.execute("CREATE TABLE head (identity BLOB, permitted INTEGER, revision INTEGER)")
            db.execute("CREATE TABLE report (identity BLOB, revision INTEGER, phase TEXT)")
            db.execute("INSERT INTO head VALUES (?, 1, 1)", (self.identity,))
            db.execute("INSERT INTO report VALUES (?, 1, 'absent')", (self.identity,))

    def change(self, statement, *params):
        with closing(sqlite3.connect(self.authority)) as db, db:
            db.execute(statement, params)

    def rollback_pair(self):
        shutil.copyfile(self.backup, self.path)
        shutil.copyfile(self.earlier, self.witness)
        self.assertEqual(self.count(), 0)

    def test_explicit_absence_allows_execution_then_a_lost_ack_is_recovered(self):
        self.rollback_pair()
        self.assertEqual(self.call(), "pending")
        self.assertEqual(self.call(execute=True, crash="applied_ack"), "unknown")
        self.assert_stopped("confirmed", 1)
        self.assertEqual(self.count(), 1)

    def test_lost_ack_and_joint_rollback_hide_the_effect_from_both_local_files(self):
        self.assertEqual(self.call(execute=True, crash="applied_ack"), "unknown")
        self.rollback_pair()
        # Query the old protocol without executing. Its answer matches an unused reservation.
        self.worker = restore.attempt
        self.assertEqual(self.call(), "pending")
        self.worker = attempt
        self.assert_stopped("unknown", 1)
        self.assertEqual(self.count(), 0)

    def test_crash_before_effect_then_rollback_is_not_evidence_of_absence(self):
        self.assertEqual(self.call(execute=True, crash="in_flight"), "unknown")
        self.rollback_pair()
        self.assert_stopped("unknown", 0)

    def test_crash_after_effect_before_local_ack_then_rollback(self):
        self.assertEqual(self.call(execute=True, crash="applied"), "unknown")
        self.rollback_pair()
        self.assert_stopped("unknown", 1)

    def test_local_confirmations_without_external_completion_are_inconclusive(self):
        self.assertEqual(self.call(execute=True, crash="confirmed"), "unknown")
        self.assert_stopped("unknown", 1)

    def test_missing_or_unavailable_reference_never_authorizes_a_retry(self):
        self.change("DELETE FROM report")
        self.assert_stopped("unknown", 0)
        self.authority.unlink()
        self.assert_stopped("unknown", 0)
        self.assertFalse(self.authority.exists())

    def test_stale_absence_after_joint_rollback_cannot_authorize_repetition(self):
        self.assertEqual(self.call(execute=True), "confirmed")
        self.rollback_pair()
        self.change("UPDATE report SET revision = 1, phase = 'absent'")
        self.assert_stopped("unknown", 1)

    def test_foreign_or_multiple_reports_do_not_establish_absence(self):
        other = replace(self.operation, key="two")
        self.change("UPDATE report SET identity = ?", restart.LocalTransaction.identity(other))
        self.assert_stopped("blocked", 0)
        self.change("INSERT INTO report VALUES (?, 1, 'absent')", self.identity)
        self.assert_stopped("unknown", 0)

    def test_revocation_survives_joint_rollback(self):
        self.change("UPDATE head SET permitted = 0")
        self.rollback_pair()
        self.assert_stopped("blocked", 0)

    def test_revocation_in_the_claim_window_prevents_the_effect(self):
        revoke = self.change

        class RevokedAfterClaim(Authority):
            def advance(self, phase):
                super().advance(phase)
                revoke("UPDATE head SET permitted = 0")

        with (closing(sqlite3.connect(self.path)) as db, closing(sqlite3.connect(self.witness)) as witness,
              closing(sqlite3.connect(self.authority)) as authority):
            db.execute("BEGIN IMMEDIATE")
            destination = restore.ObservedDestination(db, self.observer, None)
            result = recover(self.operation, self.checked, destination, restore.Witness(witness, None),
                             RevokedAfterClaim(authority, None), execute=True)
            self.assertEqual(result, "unknown")
        self.assert_stopped("blocked", 0)
        self.assertEqual(self.count(), 0)

    def test_revocation_also_blocks_retrieving_a_completed_result(self):
        self.assertEqual(self.call(execute=True), "confirmed")
        self.change("UPDATE head SET permitted = 0")
        self.assert_stopped("blocked", 1)

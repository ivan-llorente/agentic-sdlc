"""Reconcile a restored outbox against the surviving owner of the effect."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
import json
import shutil
import sqlite3
from threading import Barrier
import unittest

import test_contract_action as action
from test_contract_ack import Operation
import test_contract_restart as restart


def reconcile(operation, destination=None, *, retry=False):
    """The host binds a current destination independently of the restored outbox."""
    if destination is None:
        return "unknown"
    status = destination(operation, execute=False)
    if status == "pending" and retry is True:
        # The query does not grant permission. The conditional call checks again.
        return destination(operation, execute=True)
    return status


class RetryPolicy(unittest.TestCase):
    def test_only_proven_absence_allows_a_conditional_retry(self):
        self.assertEqual(reconcile(None, retry=True), "unknown")
        for status in ("blocked", "unknown", "confirmed", "pending"):
            calls = []

            def destination(operation, *, execute):
                calls.append((operation, execute))
                return "blocked" if execute else status

            result = reconcile("original", destination, retry=True)
            if status == "pending":
                self.assertEqual(calls, [("original", False), ("original", True)])
                self.assertEqual(result, "blocked")
            else:
                self.assertEqual(calls, [("original", False)])
                self.assertEqual(result, status)


def read_outbox(file):
    """Decode the single synthetic request. Its local delivery status has no authority."""
    request = json.loads(file.read_text())["request"]
    job = request["assignment"]
    job["scope"] = action.Scope(**job["scope"])
    job["expected"] = tuple(tuple(item) for item in job["expected"])
    job["profile"] = bytes.fromhex(job["profile"])
    request["assignment"] = action.Assignment(**job)
    request["target"] = action.IntegrationTarget(**request["target"])
    return Operation(**request)


class ClientRestore(restart.RestartFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.outbox = self.root / "outbox.json"
        self.backup = self.root.parent / "backup.json"
        self.save(self.operation, "unsent")
        shutil.copyfile(self.outbox, self.backup)

    def save(self, request, status):
        self.outbox.write_text(json.dumps(dict(request=asdict(request), status=status), default=bytes.hex))

    def lose_reply_and_restore(self, crash):
        self.save(self.operation, "sending")
        self.assertEqual(self.call(read_outbox(self.outbox), execute=True, crash=crash), "unknown")
        self.save(self.operation, "unknown")
        shutil.copyfile(self.backup, self.outbox)
        self.assertEqual(json.loads(self.outbox.read_text())["status"], "unsent")
        self.assertEqual(read_outbox(self.outbox), self.operation)

    def change(self, statement):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as db, db:
            db.execute(statement)

    def test_lost_confirmation_overrules_restored_unsent_status(self):
        self.lose_reply_and_restore("after")
        request = read_outbox(self.outbox)
        self.assertEqual(reconcile(request, self.call), "confirmed")
        self.assertEqual(reconcile(request, self.call, retry=True), "confirmed")
        self.assertEqual(self.call(request, execute=True), "confirmed")
        self.assertEqual(self.count(), 1)

    def test_two_retries_after_proven_absence_share_one_effect(self):
        self.lose_reply_and_restore("before")
        request = read_outbox(self.outbox)
        self.assertEqual(reconcile(request, self.call), "pending")
        self.assertEqual(self.count(), 0)
        both_checked = Barrier(2, timeout=15)

        def destination(operation, *, execute):
            if execute:
                both_checked.wait()
            return self.call(operation, execute=execute)

        with ThreadPoolExecutor(max_workers=2) as pool:
            retries = [pool.submit(reconcile, request, destination, retry=True) for _ in range(2)]
            self.assertEqual([attempt.result() for attempt in retries], ["confirmed", "confirmed"])
        self.assertEqual(self.count(), 1)

    def test_revocation_between_query_and_retry(self):
        self.lose_reply_and_restore("before")

        def revoke(operation, *, execute):
            if execute:
                self.change("UPDATE authority SET permitted = 0")
            return self.call(operation, execute=execute)

        self.assertEqual(reconcile(read_outbox(self.outbox), revoke, retry=True), "blocked")
        self.assertEqual(self.count(), 0)

    def test_unavailable_then_recovered_and_revoked_destination(self):
        self.lose_reply_and_restore("after")
        request = read_outbox(self.outbox)
        offline = self.path.with_suffix(".offline")
        self.path.rename(offline)
        self.assertEqual(reconcile(request, self.call, retry=True), "unknown")
        self.assertFalse(self.path.exists())
        offline.rename(self.path)
        self.assertEqual(reconcile(request, self.call), "confirmed")
        self.change("UPDATE authority SET permitted = 0")
        self.assertEqual(reconcile(request, self.call, retry=True), "blocked")
        self.assertEqual(self.count(), 1)

    def test_new_generation_or_contradictory_receipt_blocks_recovery(self):
        self.lose_reply_and_restore("after")
        request = read_outbox(self.outbox)
        advanced = replace(self.checked, target=replace(self.target, generation=3))

        def moved(operation, *, execute):
            return self.call(operation, state=advanced, execute=execute)

        self.assertEqual(reconcile(request, moved, retry=True), "blocked")
        self.change("UPDATE receipt SET status = 'pending'")
        self.assertEqual(reconcile(request, self.call, retry=True), "unknown")
        self.assertEqual(self.count(), 1)

    def test_restoring_the_destination_requires_withdrawing_the_binding(self):
        earlier = self.path.read_bytes()
        self.lose_reply_and_restore("after")
        self.assertEqual(self.count(), 1)
        self.path.write_bytes(earlier)
        request = read_outbox(self.outbox)
        # Counterexample only. The restored owner would falsely justify another delivery.
        self.assertEqual(self.call(request), "pending")
        self.assertEqual(reconcile(request, retry=True), "unknown")

    def test_wrong_identity_content_or_revision_cannot_resolve_either_history(self):
        for crash, effects in (("before", 0), ("after", 1)):
            self.lose_reply_and_restore(crash)
            original = read_outbox(self.outbox)
            for changed in (replace(original, key="other"),
                            replace(original, assignment=replace(self.job, task="deploy")),
                            replace(original, target=replace(self.target, revision="a" * 40)),
                            replace(original, target=replace(self.target, generation=3))):
                self.save(changed, "confirmed")
                self.assertEqual(reconcile(read_outbox(self.outbox), self.call, retry=True), "blocked")
            self.assertEqual(self.count(), effects)

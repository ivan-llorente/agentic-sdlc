"""Two trusted local processes, one delivery at a time. Synthetic data only."""
from contextlib import contextmanager
from dataclasses import replace
from multiprocessing import get_context
import os
from pathlib import Path
import re
from secrets import token_hex
from tempfile import NamedTemporaryFile, TemporaryDirectory
import unittest

from exploration.application import reopen
from exploration.decisions import AccessDecision, RetainedDecision, VerifiedRecord
from exploration.domain import DeliveryRevision
from exploration.example import GUIDE_ONLY, PLATFORM, SUPPORT, provider


UNAVAILABLE = {"estado": "no_disponible"}


class _DecisionFile:
    """One private directory per experiment. The catalog never changes."""
    GRANT = b"exploration/example/7/granted\n"
    WITHDRAWAL = b"exploration/example/7/withdrawn\n"

    def __init__(self, path):
        self.path = path

    def active(self):
        if self.path.is_symlink() or not self.path.is_file():
            return False
        with self.path.open("rb") as stream:
            return stream.read(len(self.GRANT) + 1) == self.GRANT

    def save(self, active):
        _replace(self.path, self.GRANT if active else self.WITHDRAWAL)


def _replace(path, content):
    pending = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with pending:
            pending.write(content)
            pending.flush()
            os.fsync(pending.fileno())
        os.replace(pending.name, path)
    except OSError:
        Path(pending.name).unlink(missing_ok=True)
        raise


class _RevisionFile:
    """Two private directories, each with a distinct record format."""

    def __init__(self, path, role):
        self.path = path
        self.prefix = b"exploration/example/7/" + role + b"/"

    def read(self):
        if self.path.is_symlink() or not self.path.is_file():
            raise OSError("Missing revision")
        with self.path.open("rb") as stream:
            data = stream.read(96)
        match = re.fullmatch(self.prefix + rb"([1-9][0-9]{0,17})/(granted|withdrawn)\n", data)
        if not match:
            raise OSError("Invalid revision")
        return DeliveryRevision(int(match[1]), match[2] == b"granted")

    def replace(self, revision):
        if revision.number >= 10**18:
            raise OSError("Revision limit")
        state = b"granted" if revision.granted else b"withdrawn"
        _replace(self.path, self.prefix + str(revision.number).encode() + b"/" + state + b"\n")


def _next_command(channel, host):
    """Serialize access changes with all other commands on this channel."""
    while True:
        command = channel.recv()
        try:
            if command == ("withdraw",):
                host.withdraw()
            elif command == ("restore",):
                host.restore()
            else:
                return command
        except OSError:
            channel.send(UNAVAILABLE)
        else:
            channel.send(None)


class _PausedDelivery:
    """One opening. The authority's only writer also owns the sending end."""

    def __init__(self, host, channel):
        self.host = host
        self.channel = channel
        self.pending = token_hex(16)
        self.checked = None

    def open(self, request):
        return self.host.open(request)

    def _authorized(self, command, request, token):
        return (len(command) == 3 and type(command[1]) is str and command[1] == self.pending
                and self.host.current(command[2], token) is True and command[2] == request)

    def current(self, request, token):
        # Neither the token nor the report leaves the authority at this point.
        self.channel.send(self.pending)
        command = _next_command(self.channel, self.host)
        if not self._authorized(command, request, token) or command[0] not in ("check", "deliver"):
            return False
        self.checked = command, token
        return True

    def send(self, request):
        report = reopen(request, self)
        if self.checked is None:
            self.channel.send(UNAVAILABLE)
            return
        command, token = self.checked
        self.checked = None
        if command[0] == "check":
            # Only acknowledge the completed check. The report stays local.
            self.channel.send(None)
            command = _next_command(self.channel, self.host)
        # No other writer or command dispatch between validation and send.
        if self._authorized(command, request, token) and command[0] == "deliver":
            self.channel.send(report)
        else:
            self.channel.send(UNAVAILABLE)


def _authority(channel, record):
    example = provider()
    decision = AccessDecision(7, example.questions, example.grants)
    host = RetainedDecision(example.readings, decision, record)
    with channel:
        try:
            while True:
                command = _next_command(channel, host)
                if command[0] == "open":
                    _PausedDelivery(host, channel).send(command[1])
                else:
                    # No delivery without an outstanding opening.
                    channel.send(UNAVAILABLE)
        except (EOFError, OSError):
            return


def _exchange(channel, *command):
    """The entire reply is observable by the receiving process."""
    try:
        channel.send(command)
        if not channel.poll(10):
            # A stalled test must fail, never count as a successful denial.
            raise AssertionError("Authority did not respond")
        return channel.recv()
    except (EOFError, OSError):
        channel.close()
        return UNAVAILABLE


@contextmanager
def _session(record):
    ctx = get_context("spawn")
    receiver, sender = ctx.Pipe()
    worker = ctx.Process(target=_authority, args=(sender, record))
    worker.start()
    sender.close()
    try:
        yield receiver, worker
    finally:
        receiver.close()
        worker.join(timeout=5)
        if worker.is_alive():
            worker.kill()
            worker.join()
            raise AssertionError("Authority did not stop")


class _DeliveryChecks(unittest.TestCase):
    def begin(self, channel, request=SUPPORT):
        handle = _exchange(channel, "open", request)
        self.assertIs(type(handle), str)
        self.assertRegex(handle, r"^[0-9a-f]{32}\Z")
        return handle

    def check_fresh_delivery(self, channel, request=SUPPORT):
        handle = self.begin(channel, request)
        report = _exchange(channel, "deliver", handle, request)
        self.assertEqual(report["estado"], "preliminar")
        self.assertTrue(report["fuentes"])
        self.assertTrue(report["preguntas"])
        self.assertEqual(report, reopen(request, provider()))
        self.assertEqual(_exchange(channel, "deliver", handle, request), UNAVAILABLE)

    def checked_opening(self, channel):
        handle = self.begin(channel)
        self.assertIsNone(_exchange(channel, "check", handle, SUPPORT))
        return handle


class Handoff(_DeliveryChecks):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.record = _DecisionFile(Path(directory) / "decision")
        # Initial authorization belongs to the test owner, never to startup.
        self.record.save(True)

    def test_control_old_single_file_reactivates_delivery(self):
        backup = self.record.path.read_bytes()
        with _session(self.record) as (channel, _):
            self.assertIsNone(_exchange(channel, "withdraw"))
        self.record.path.write_bytes(backup)
        with _session(self.record) as (channel, _):
            self.check_fresh_delivery(channel)

    def test_confirmed_withdrawal_survives_kill_and_restart_until_explicit_renewal(self):
        with _session(self.record) as (channel, worker):
            old = self.checked_opening(channel)
            self.assertIsNone(_exchange(channel, "withdraw"))
            worker.terminate()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
        self.assertEqual(self.record.path.read_bytes(), self.record.WITHDRAWAL)
        with _session(self.record) as (channel, _):
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertIsNone(_exchange(channel, "restore"))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)
        with _session(self.record) as (channel, _):
            self.check_fresh_delivery(channel)

    def test_missing_or_damaged_record_does_not_grant_on_startup(self):
        for data in (None, b"", self.record.GRANT[:-1], self.record.GRANT + b"x"):
            with self.subTest(data=data):
                if data is None:
                    self.record.path.unlink()
                else:
                    self.record.path.write_bytes(data)
                with _session(self.record) as (channel, _):
                    self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
                    if data is None:
                        self.assertFalse(self.record.path.exists())
                    else:
                        self.assertEqual(self.record.path.read_bytes(), data)
                    self.assertIsNone(_exchange(channel, "restore"))
                    self.check_fresh_delivery(channel)

    def test_lost_or_damaged_record_after_check_blocks_release(self):
        with _session(self.record) as (channel, _):
            for data in (None, b"damaged"):
                with self.subTest(data=data):
                    handle = self.checked_opening(channel)
                    if data is None:
                        self.record.path.unlink()
                    else:
                        self.record.path.write_bytes(data)
                    self.assertEqual(_exchange(channel, "deliver", handle, SUPPORT), UNAVAILABLE)
                    self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
                    self.assertIsNone(_exchange(channel, "restore"))
                    self.assertEqual(_exchange(channel, "deliver", handle, SUPPORT), UNAVAILABLE)
                    self.check_fresh_delivery(channel)

    def test_failed_write_does_not_confirm_a_change_or_release_a_report(self):
        with _session(self.record) as (channel, _):
            handle = self.checked_opening(channel)
            self.record.path.unlink()
            self.record.path.mkdir()
            self.assertEqual(_exchange(channel, "withdraw"), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "restore"), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "deliver", handle, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.record.path.rmdir()
            self.assertIsNone(_exchange(channel, "restore"))
            self.check_fresh_delivery(channel)

    def test_checked_report_can_be_released_only_once(self):
        with _session(self.record) as (channel, _):
            handle = self.checked_opening(channel)
            report = _exchange(channel, "deliver", handle, SUPPORT)
            self.assertTrue(report["fuentes"])
            self.assertEqual(report, reopen(SUPPORT, provider()))
            self.assertEqual(_exchange(channel, "deliver", handle, SUPPORT), UNAVAILABLE)

    def test_withdrawal_after_check_prevents_release(self):
        with _session(self.record) as (channel, _):
            handle = self.checked_opening(channel)
            self.assertIsNone(_exchange(channel, "withdraw"))
            self.assertEqual(_exchange(channel, "deliver", handle, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertIsNone(_exchange(channel, "restore"))
            self.assertEqual(_exchange(channel, "deliver", handle, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)

    def test_restoration_after_check_cannot_release_an_old_report(self):
        with _session(self.record) as (channel, _):
            handle = self.checked_opening(channel)
            self.assertIsNone(_exchange(channel, "withdraw"))
            self.assertIsNone(_exchange(channel, "restore"))
            self.assertEqual(_exchange(channel, "deliver", handle, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)

    def test_withdrawal_after_release_cannot_recall_the_copy(self):
        with _session(self.record) as (channel, _):
            handle = self.checked_opening(channel)
            delivered = _exchange(channel, "deliver", handle, SUPPORT)
            self.assertIsNone(_exchange(channel, "withdraw"))
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "deliver", handle, SUPPORT), UNAVAILABLE)
            self.assertEqual(delivered, reopen(SUPPORT, provider()))

    def test_changed_handle_or_assignment_consumes_the_checked_opening(self):
        with _session(self.record) as (channel, _):
            for other in (GUIDE_ONLY, PLATFORM, replace(SUPPORT, organization="Otra"), SUPPORT):
                with self.subTest(other=other):
                    handle = self.checked_opening(channel)
                    supplied = "expired" if other == SUPPORT else handle
                    self.assertEqual(_exchange(channel, "deliver", supplied, other), UNAVAILABLE)
                    self.assertEqual(_exchange(channel, "deliver", handle, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)

    def test_authority_loss_after_check_requires_a_new_opening(self):
        with _session(self.record) as (channel, worker):
            old = self.checked_opening(channel)
            worker.terminate()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertTrue(channel.closed)
        with _session(self.record) as (channel, _):
            new = self.checked_opening(channel)
            self.assertNotEqual(new, old)
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "deliver", new, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)

    def test_only_the_current_report_crosses_once(self):
        with _session(self.record) as (channel, _):
            self.check_fresh_delivery(channel)

    def test_withdrawal_blocks_delivery_and_opening_until_restored(self):
        with _session(self.record) as (channel, _):
            old = self.begin(channel)
            self.assertIsNone(_exchange(channel, "withdraw"))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertIsNone(_exchange(channel, "restore"))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)

    def test_withdraw_and_restore_identical_data_before_delivery(self):
        with _session(self.record) as (channel, _):
            old = self.begin(channel)
            self.assertIsNone(_exchange(channel, "withdraw"))
            self.assertIsNone(_exchange(channel, "restore"))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)

    def test_another_authorized_assignment_needs_its_own_opening(self):
        with _session(self.record) as (channel, _):
            for other in (GUIDE_ONLY, PLATFORM):
                with self.subTest(other=other):
                    old = self.begin(channel)
                    self.assertEqual(_exchange(channel, "deliver", old, other), UNAVAILABLE)
                    self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
                    self.check_fresh_delivery(channel, other)

    def test_changing_only_the_organization_also_discards_the_view(self):
        with _session(self.record) as (channel, _):
            old = self.begin(channel)
            other = replace(SUPPORT, organization="Otra")
            self.assertEqual(_exchange(channel, "deliver", old, other), UNAVAILABLE)
            self.check_fresh_delivery(channel)

    def test_authority_loss_and_restart_at_the_same_revision(self):
        with _session(self.record) as (channel, worker):
            old = self.begin(channel)
            worker.terminate()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertTrue(channel.closed)
        with _session(self.record) as (channel, _):
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            replacement = self.begin(channel)
            self.assertNotEqual(replacement, old)
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "deliver", replacement, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)


class Recovery(_DeliveryChecks):
    def setUp(self):
        local = Path(self.enterContext(TemporaryDirectory()))
        outside = Path(self.enterContext(TemporaryDirectory()))
        self.local = _RevisionFile(local / "decision", b"copy")
        self.authority = _RevisionFile(outside / "decision", b"authority")
        self.record = VerifiedRecord(self.local, self.authority)
        for store in (self.local, self.authority):
            store.replace(DeliveryRevision(1, True))

    def test_local_rollback_after_confirmed_withdrawal_and_after_renewal(self):
        backup = self.local.path.read_bytes()
        with _session(self.record) as (channel, worker):
            self.check_fresh_delivery(channel)
            old = self.checked_opening(channel)
            self.assertIsNone(_exchange(channel, "withdraw"))
            worker.terminate()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
        self.assertEqual(self.authority.read(), DeliveryRevision(2, False))
        self.local.path.write_bytes(backup)
        with _session(self.record) as (channel, _):
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertEqual(self.local.path.read_bytes(), backup)
            self.assertIsNone(_exchange(channel, "restore"))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)
        self.assertEqual(self.authority.read(), DeliveryRevision(3, True))
        with _session(self.record) as (channel, _):
            self.check_fresh_delivery(channel)
            pending = self.checked_opening(channel)
            self.local.path.write_bytes(backup)
            self.assertEqual(_exchange(channel, "deliver", pending, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertFalse(channel.closed)

    def test_unavailable_authority_cannot_be_rebuilt_from_copy(self):
        for invalid in (None, b"", self.local.path.read_bytes(), self.authority.path.read_bytes() + b"x"):
            with self.subTest(invalid=invalid):
                if invalid is None:
                    self.authority.path.unlink()
                else:
                    self.authority.path.write_bytes(invalid)
                with _session(self.record) as (channel, _):
                    self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
                    self.assertEqual(_exchange(channel, "withdraw"), UNAVAILABLE)
                    self.assertEqual(_exchange(channel, "restore"), UNAVAILABLE)
                    self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
                    self.assertFalse(channel.closed)
                self.assertEqual(self.local.read(), DeliveryRevision(1, True))
                if invalid is None:
                    self.assertFalse(self.authority.path.exists())
                else:
                    self.assertEqual(self.authority.path.read_bytes(), invalid)

    def test_authority_alone_changes_after_check(self):
        with _session(self.record) as (channel, _):
            old = self.checked_opening(channel)
            self.authority.replace(DeliveryRevision(2, False))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertIsNone(_exchange(channel, "restore"))
            pending = self.checked_opening(channel)
            self.authority.path.unlink()
            self.assertEqual(_exchange(channel, "deliver", pending, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertFalse(channel.closed)

    def test_control_joint_rollback_is_undetectable_at_restart(self):
        backups = [(store.path, store.path.read_bytes()) for store in (self.local, self.authority)]
        with _session(self.record) as (channel, _):
            self.assertIsNone(_exchange(channel, "withdraw"))
        for path, data in backups:
            path.write_bytes(data)
        with _session(self.record) as (channel, _):
            self.check_fresh_delivery(channel)


_ENTRY = "exploration/example/7"


def _serve_revisions(channel, store, entry):
    """Only this process receives the authority's file. One trusted writer."""
    with channel:
        while True:
            try:
                identifier, request, change = channel.recv()
                try:
                    current = store.read()
                    if change is not None:
                        if identifier != entry or change.number != current.number + 1:
                            raise OSError("Stale change")
                        store.replace(change)
                        current = store.read()
                except OSError:
                    current = None
                channel.send((entry, request, current))
            except (EOFError, OSError):
                return


class _ProcessStore:
    """RevisionStore adapter over a private pipe between trusted fixtures."""

    def __init__(self, channel):
        self.channel = channel

    def _query(self, change):
        request = token_hex(16)
        try:
            self.channel.send((_ENTRY, request, change))
            if not self.channel.poll(3):
                raise OSError("Revision timed out")
            entry, reply, revision = self.channel.recv()
            if (entry == _ENTRY and reply == request and type(revision) is DeliveryRevision
                    and (change is None or revision == change)):
                return revision
        except (EOFError, OSError, TypeError, ValueError):
            self.channel.close()
        raise OSError("Unconfirmed revision")

    def read(self):
        return self._query(None)

    def replace(self, revision):
        self._query(revision)


@contextmanager
def _independent(store, entry=_ENTRY):
    ctx = get_context("spawn")
    client, server = ctx.Pipe()
    worker = ctx.Process(target=_serve_revisions, args=(server, store, entry))
    worker.start()
    server.close()
    try:
        yield _ProcessStore(client), worker
    finally:
        client.close()
        worker.join(timeout=5)
        if worker.is_alive():
            worker.kill()
            worker.join()
            raise AssertionError("Revision process did not stop")


class IndependentRecovery(Recovery):
    """Repeat the direct-file controls, including rollback, via a third process."""

    def setUp(self):
        super().setUp()
        self.remote, self.worker = self.enterContext(_independent(self.authority))
        self.record = VerifiedRecord(self.local, self.remote)

    def test_confirmed_withdrawal_between_check_and_release(self):
        with _session(self.record) as (channel, _):
            old = self.checked_opening(channel)
            self.assertIsNone(_exchange(channel, "withdraw"))
            self.assertEqual(self.authority.read(), DeliveryRevision(2, False))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertIsNone(_exchange(channel, "restore"))
            self.check_fresh_delivery(channel)

    def test_loss_after_check_blocks_delivery_until_recovery(self):
        with _session(self.record) as (channel, writer):
            self.assertNotEqual(writer.pid, self.worker.pid)
            delivered = self.begin(channel)
            copy = _exchange(channel, "deliver", delivered, SUPPORT)
            old = self.checked_opening(channel)
            self.worker.terminate()
            self.worker.join(timeout=5)
            self.assertFalse(self.worker.is_alive())
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "restore"), UNAVAILABLE)
            self.assertFalse(channel.closed)
        self.assertEqual(copy, reopen(SUPPORT, provider()))
        with _independent(self.authority) as (remote, _):
            with _session(VerifiedRecord(self.local, remote)) as (channel, _):
                self.assertIsNone(_exchange(channel, "restore"))
                self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
                self.check_fresh_delivery(channel)

    def test_other_entry_even_at_same_revision_cannot_confirm_access(self):
        with _independent(self.authority, "exploration/other/7") as (remote, _):
            with _session(VerifiedRecord(self.local, remote)) as (channel, _):
                self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
                self.assertEqual(_exchange(channel, "restore"), UNAVAILABLE)
                self.assertFalse(channel.closed)
        self.assertEqual(self.authority.read(), DeliveryRevision(1, True))

    def test_different_granted_revision_at_release_denies_and_requires_new_opening(self):
        with _session(self.record) as (channel, _):
            old = self.checked_opening(channel)
            self.authority.replace(DeliveryRevision(2, True))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertIsNone(_exchange(channel, "restore"))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)

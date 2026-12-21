"""Two trusted local processes, one delivery at a time. Synthetic data only."""
from contextlib import contextmanager
from dataclasses import replace
from multiprocessing import get_context
from secrets import token_hex
import unittest

from exploration.application import reopen
from exploration.decisions import AccessDecision, DecisionHost
from exploration.example import GUIDE_ONLY, PLATFORM, SUPPORT, provider


UNAVAILABLE = {"estado": "no_disponible"}


def _restore(host):
    issued = host.issue(host.revision, "example")
    host.renew(host.revision, issued)


class _PausedDelivery:
    """Let the test host interleave changes at reopen's final access check."""

    def __init__(self, host, channel):
        self.host = host
        self.channel = channel

    def open(self, request):
        return self.host.open(request)

    def current(self, request, token):
        # The report, view and actual token all stay with the authority.
        # A fresh correlation value prevents replay even after process restart.
        pending = token_hex(16)
        self.channel.send(pending)
        while True:
            command = self.channel.recv()
            if command == ("withdraw",):
                self.host.withdraw(self.host.revision)
            elif command == ("restore",):
                _restore(self.host)
            else:
                # Any delivery attempt ends this opening, including a mismatch.
                return (len(command) == 3 and command[0] == "deliver"
                        and type(command[1]) is str and command[1] == pending
                        and self.host.current(command[2], token)
                        and command[2] == request)
            self.channel.send(None)


def _authority(channel):
    example = provider()
    decision = AccessDecision(7, example.questions, example.grants)
    host = DecisionHost(example.readings, {"example": decision})
    _restore(host)
    boundary = _PausedDelivery(host, channel)
    with channel:
        try:
            while True:
                command = channel.recv()
                if command[0] == "open":
                    result = reopen(command[1], boundary)
                elif command == ("restore",):
                    _restore(host)
                    result = None
                else:
                    # No delivery without an outstanding opening.
                    result = UNAVAILABLE
                channel.send(result)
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
def _session():
    ctx = get_context("spawn")
    receiver, sender = ctx.Pipe()
    worker = ctx.Process(target=_authority, args=(sender,))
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


class Handoff(unittest.TestCase):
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

    def test_only_the_current_report_crosses_once(self):
        with _session() as (channel, _):
            self.check_fresh_delivery(channel)

    def test_withdrawal_blocks_delivery_and_opening_until_restored(self):
        with _session() as (channel, _):
            old = self.begin(channel)
            self.assertIsNone(_exchange(channel, "withdraw"))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "open", SUPPORT), UNAVAILABLE)
            self.assertIsNone(_exchange(channel, "restore"))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)

    def test_withdraw_and_restore_identical_data_before_delivery(self):
        with _session() as (channel, _):
            old = self.begin(channel)
            self.assertIsNone(_exchange(channel, "withdraw"))
            self.assertIsNone(_exchange(channel, "restore"))
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)

    def test_another_authorized_assignment_needs_its_own_opening(self):
        with _session() as (channel, _):
            for other in (GUIDE_ONLY, PLATFORM):
                with self.subTest(other=other):
                    old = self.begin(channel)
                    self.assertEqual(_exchange(channel, "deliver", old, other), UNAVAILABLE)
                    self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
                    self.check_fresh_delivery(channel, other)

    def test_changing_only_the_organization_also_discards_the_view(self):
        with _session() as (channel, _):
            old = self.begin(channel)
            other = replace(SUPPORT, organization="Otra")
            self.assertEqual(_exchange(channel, "deliver", old, other), UNAVAILABLE)
            self.check_fresh_delivery(channel)

    def test_authority_loss_and_restart_at_the_same_revision(self):
        with _session() as (channel, worker):
            old = self.begin(channel)
            worker.terminate()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertTrue(channel.closed)
        with _session() as (channel, _):
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            replacement = self.begin(channel)
            self.assertNotEqual(replacement, old)
            self.assertEqual(_exchange(channel, "deliver", old, SUPPORT), UNAVAILABLE)
            self.assertEqual(_exchange(channel, "deliver", replacement, SUPPORT), UNAVAILABLE)
            self.check_fresh_delivery(channel)

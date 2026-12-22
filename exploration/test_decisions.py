from concurrent.futures import ThreadPoolExecutor
from copy import copy
from dataclasses import replace
import unittest
from unittest.mock import ANY, Mock

from exploration.application import reopen
from exploration.decisions import AccessDecision, DecisionHost, RetainedDecision, VerifiedRecord
from exploration.domain import DeliveryRevision
from exploration.example import DRAFT, EDITOR, GUIDE, PLATFORM, SUPPORT
from exploration.synthetic import Grant, Mandate, Synthetic


def decision(row, question):
    grant = Grant(SUPPORT, row.source, row.scope, row.revision, row.cut, True, True)
    return AccessDecision(7, (Mandate(SUPPORT, question),), (grant,))


GUIDANCE = decision(GUIDE, DRAFT)
LOCAL = decision(EDITOR, replace(DRAFT, text="¿Qué conserva el editor?"))
CATALOG = {"guide": GUIDANCE, "local": LOCAL}
HISTORY = (GUIDE, EDITOR)
UNAVAILABLE = {"estado": "no_disponible"}


def activate(host, key):
    issued = host.issue(host.revision, key)
    host.renew(host.revision, issued)
    return issued


class RecoveryRules(unittest.TestCase):
    def test_only_the_same_granted_revision_confirms_delivery(self):
        granted = DeliveryRevision(1, True)
        withdrawn = DeliveryRevision(2, False)
        renewed = DeliveryRevision(3, True)
        self.assertTrue(granted.confirms(DeliveryRevision(1, True), None))
        self.assertFalse(withdrawn.confirms(withdrawn, None))
        self.assertFalse(renewed.confirms(granted, None))
        self.assertFalse(renewed.confirms(renewed, granted))
        self.assertFalse(granted.confirms(None, granted))
        for invalid in ((True, True), (0, True), (1, 1)):
            with self.assertRaises(ValueError):
                DeliveryRevision(*invalid)

    def test_replacing_both_grants_does_not_transfer_an_opening(self):
        local, authority = Mock(), Mock()
        local.read.return_value = authority.read.return_value = DeliveryRevision(1, True)
        host = RetainedDecision(HISTORY, GUIDANCE, VerifiedRecord(local, authority))
        view = host.open(SUPPORT)
        local.read.return_value = authority.read.return_value = DeliveryRevision(3, True)
        self.assertFalse(host.current(SUPPORT, view.token))
        self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)

    def test_partial_writes_never_confirm_or_reactivate_access(self):
        local, authority = Mock(), Mock()
        local.read.return_value = authority.read.return_value = DeliveryRevision(1, True)
        host = RetainedDecision(HISTORY, GUIDANCE, VerifiedRecord(local, authority))
        opened = host.open(SUPPORT)
        authority.replace.side_effect = lambda value: setattr(authority.read, "return_value", value)
        local.replace.side_effect = OSError("copy offline")
        with self.assertRaises(OSError):
            host.withdraw()
        self.assertEqual(authority.read(), DeliveryRevision(2, False))
        self.assertFalse(host.current(SUPPORT, opened.token))
        local.replace.side_effect = lambda value: setattr(local.read, "return_value", value)
        authority.replace.side_effect = OSError("authority offline")
        with self.assertRaises(OSError):
            host.restore()
        self.assertEqual(local.read(), DeliveryRevision(3, True))
        self.assertEqual(authority.read(), DeliveryRevision(2, False))
        restarted = RetainedDecision(HISTORY, GUIDANCE, VerifiedRecord(local, authority))
        self.assertEqual(reopen(SUPPORT, restarted), UNAVAILABLE)


class Decisions(unittest.TestCase):
    def test_record_failure_invalidates_the_issue_even_if_the_grant_reappears(self):
        record = Mock()
        record.active.return_value = True
        host = RetainedDecision(HISTORY, GUIDANCE, record)
        record.save.assert_not_called()
        view = host.open(SUPPORT)
        record.active.side_effect = OSError("unreadable")
        self.assertFalse(host.current(SUPPORT, view.token))
        record.active.side_effect = None
        self.assertFalse(host.current(SUPPORT, view.token))
        self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)
        host.restore()
        self.assertFalse(host.current(SUPPORT, view.token))
        fresh = host.open(SUPPORT)
        record.save.side_effect = OSError("read only")
        with self.assertRaises(OSError):
            host.withdraw()
        self.assertFalse(host.current(SUPPORT, fresh.token))
        self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)

    def test_only_the_selected_pair_reaches_support(self):
        catalog = CATALOG.copy()
        host = DecisionHost(HISTORY, catalog)
        catalog["guide"] = LOCAL
        self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)
        for key, row in (("guide", GUIDE), ("local", EDITOR)):
            expected = CATALOG[key]
            issued = host.issue(host.revision, key)
            self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)
            base = host.revision
            self.assertEqual(host.renew(base, issued), base + 1)
            view = host.open(SUPPORT)
            self.assertEqual(view.readings, (row,))
            self.assertEqual(view.questions, (expected.questions[0].question,))
            self.assertFalse(host.current(PLATFORM, view.token))
            clean = Synthetic((row,), expected.questions, expected.grants)
            self.assertEqual(reopen(SUPPORT, host), reopen(SUPPORT, clean))
            self.assertEqual(reopen(SUPPORT, host)["estado"], "preliminar")
        with self.assertRaises(TypeError):
            copy(host)

    def test_same_version_splice_suspends_even_with_the_current_revision(self):
        for field in ("grants", "questions"):
            with self.subTest(field=field):
                host = DecisionHost(HISTORY, CATALOG)
                first = activate(host, "guide")
                current = activate(host, "local")
                self.assertEqual(first.version, current.version)
                mixed = replace(current, **{field: getattr(first, field)})
                # Both fragments are well formed. Neither approved pair
                # would produce this combination of source and question.
                for approved in (first, current):
                    self.assertNotEqual((mixed.questions, mixed.grants),
                                        (approved.questions, approved.grants))
                previous = host.open(SUPPORT)
                base = host.revision
                with self.assertRaisesRegex(ValueError, "^Invalid access decision$"):
                    host.renew(base, mixed)
                self.assertEqual(host.revision, base + 1)
                self.assertFalse(host.current(SUPPORT, previous.token))
                self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)
                with self.assertRaises(ValueError):
                    host.renew(host.revision, current)
                activate(host, "guide")
                self.assertEqual(host.open(SUPPORT).readings, (GUIDE,))
                self.assertFalse(host.current(SUPPORT, previous.token))

    def test_equal_or_foreign_decision_cannot_speak_for_the_source(self):
        foreign = DecisionHost(HISTORY, CATALOG)
        other = activate(foreign, "guide")
        for candidate in (other, GUIDANCE, None, ANY):
            host = DecisionHost(HISTORY, CATALOG)
            activate(host, "guide")
            view = host.open(SUPPORT)
            self.assertFalse(host.current(SUPPORT, foreign.open(SUPPORT).token))
            with self.assertRaises(ValueError):
                host.renew(host.revision, candidate)
            self.assertFalse(host.current(SUPPORT, view.token))
            self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)

    def test_copy_of_live_issue_is_not_an_authority(self):
        host = DecisionHost(HISTORY, CATALOG)
        issued = activate(host, "local")
        with self.assertRaises(ValueError):
            host.renew(host.revision, copy(issued))
        self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)

    def test_superseded_withdrawn_and_restored_decisions_do_not_replay(self):
        for change in ("replace", "withdraw", "return", "reissue"):
            with self.subTest(change=change):
                host = DecisionHost(HISTORY, CATALOG)
                old = activate(host, "guide")
                token = host.open(SUPPORT).token
                if change == "withdraw":
                    host.withdraw(host.revision)
                elif change != "reissue":
                    host.issue(host.revision, "local")
                if change in ("return", "reissue"):
                    again = activate(host, "guide")
                    self.assertIsNot(again, old)
                    self.assertEqual(again.version, old.version)
                    self.assertEqual(host.open(SUPPORT).readings, (GUIDE,))
                else:
                    self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)
                self.assertFalse(host.current(SUPPORT, token))
                with self.assertRaises(ValueError):
                    host.renew(host.revision, old)
                self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)

    def test_change_in_another_thread_before_delivery_discards_the_report(self):
        host = DecisionHost(HISTORY, CATALOG)
        activate(host, "guide")
        before = reopen(SUPPORT, host)

        def cycle():
            host.withdraw(host.revision)
            activate(host, "guide")

        class Boundary:
            def open(self, request):
                return host.open(request)

            def current(self, request, token):
                self.update = pool.submit(cycle)
                self.update.result(timeout=5)
                return host.current(request, token)

        boundary = Boundary()
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.assertEqual(reopen(SUPPORT, boundary), UNAVAILABLE)
            boundary.update.result(timeout=5)
        self.assertEqual(reopen(SUPPORT, host), before)

    def test_failed_selection_invalidates_previous_views_until_fresh_issue(self):
        host = DecisionHost(HISTORY, CATALOG)
        old = activate(host, "guide")
        token = host.open(SUPPORT).token
        with self.assertRaisesRegex(ValueError, "^Unknown decision$") as caught:
            host.issue(host.revision, "restricted fixture detail")
        self.assertIsNone(caught.exception.__context__)
        self.assertFalse(host.current(SUPPORT, token))
        with self.assertRaises(ValueError):
            host.renew(host.revision, old)
        self.assertEqual(reopen(SUPPORT, host), UNAVAILABLE)
        activate(host, "local")
        self.assertEqual(host.open(SUPPORT).readings, (EDITOR,))

    def test_stale_writers_cannot_withdraw_or_replace_the_winner(self):
        host = DecisionHost(HISTORY, CATALOG)
        old = activate(host, "guide")
        base = host.revision
        activate(host, "local")
        winner = host.open(SUPPORT)
        for stale in (base, True, 4.0, ANY):
            with self.assertRaises(RuntimeError):
                host.issue(stale, "guide")
            with self.assertRaises(RuntimeError):
                host.withdraw(stale)
            with self.assertRaises(RuntimeError):
                host.renew(stale, old)
        self.assertEqual(host.revision, 4)
        self.assertTrue(host.current(SUPPORT, winner.token))

    def test_invalid_or_mutable_catalog_cannot_be_installed(self):
        for invalid in (replace(LOCAL, version=True), replace(LOCAL, grants=list(LOCAL.grants)),
                        replace(LOCAL, grants=(replace(LOCAL.grants[0], read=1),)),
                        replace(LOCAL, questions=(Mandate(PLATFORM, None),))):
            with self.assertRaises(ValueError):
                DecisionHost(HISTORY, {**CATALOG, "other": invalid})

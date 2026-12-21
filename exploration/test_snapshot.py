import contextlib
from copy import copy
from dataclasses import FrozenInstanceError, replace
import io
import unittest
from unittest.mock import ANY

from exploration.application import reopen
from exploration.conformance import verify
from exploration.example import DRAFT, EDITOR, GUIDE, GUIDE_ONLY, PLATFORM, SETTINGS, SUPPORT
from exploration.snapshot import SnapshotProvider
from exploration.synthetic import Grant, Mandate


def allow(*rows, request=SUPPORT):
    return tuple(Grant(request, r.source, r.scope, r.revision, r.cut, True, True)
                 for r in rows)


ROWS = (GUIDE, EDITOR)
MANDATES = (Mandate(SUPPORT, DRAFT),)
GRANTS = allow(*ROWS)


class UpdatesAtDelivery:
    def __init__(self, provider, change):
        self.provider = provider
        self.change = change
        self.checked = False

    def open(self, request):
        self.view = self.provider.open(request)
        return self.view

    def current(self, request, token):
        self.change(self.provider)
        self.checked = True
        return self.provider.current(request, token)


class Snapshots(unittest.TestCase):
    def test_existing_bank_including_reversed_input(self):
        self.assertEqual(verify(SnapshotProvider), ())
        self.assertEqual(verify(lambda rows, questions, grants: SnapshotProvider(
            rows[::-1], questions[::-1], grants[::-1])), ())

    def test_restoring_values_before_delivery_does_not_restore_authority(self):
        for field in ("grants", "questions"):
            with self.subTest(field=field):
                provider = SnapshotProvider(ROWS, MANDATES, GRANTS)
                initial = reopen(SUPPORT, provider)
                self.assertEqual(len(initial["fuentes"]), 2)
                self.assertEqual(len(initial["preguntas"]), 1)

                def restore(host):
                    before = getattr(host, field)
                    setattr(host, field, ())
                    self.intermediate = host.open(SUPPORT)
                    setattr(host, field, before)

                boundary = UpdatesAtDelivery(provider, restore)
                self.assertEqual(reopen(SUPPORT, boundary), {"estado": "no_disponible"})
                self.assertTrue(boundary.checked)
                self.assertFalse(provider.current(SUPPORT, boundary.view.token))
                self.assertFalse(provider.current(SUPPORT, self.intermediate.token))
                self.assertEqual(reopen(SUPPORT, provider), initial)

    def test_unrelated_update_still_invalidates_identical_visible_view(self):
        host = SnapshotProvider(ROWS, MANDATES, GRANTS)
        first = host.open(SUPPORT)
        host.grants += allow(EDITOR, request=PLATFORM)
        second = host.open(SUPPORT)
        self.assertEqual(first.readings, second.readings)
        self.assertFalse(host.current(SUPPORT, first.token))
        self.assertTrue(host.current(SUPPORT, second.token))

    def test_tokens_are_reserved_even_for_identical_views(self):
        requests = (SUPPORT, PLATFORM, GUIDE_ONLY, replace(SUPPORT, organization="Otra"))
        grants = tuple(g for req in requests for g in allow(GUIDE, request=req))
        host = SnapshotProvider((GUIDE,), (), grants)
        token = host.open(SUPPORT).token
        for other in (SnapshotProvider((GUIDE,), (), grants), copy(host)):
            self.assertFalse(other.current(SUPPORT, token))
            self.assertFalse(host.current(SUPPORT, other.open(SUPPORT).token))
        for req in requests[1:]:
            view = host.open(req)
            self.assertEqual(view.readings, (GUIDE,))
            self.assertFalse(host.current(req, token))
            self.assertFalse(host.current(SUPPORT, view.token))
        for invalid in (None, object(), copy(token), (SUPPORT, 0), []):
            self.assertFalse(host.current(SUPPORT, invalid))
        self.assertFalse(host.current(replace(SUPPORT, organization=ANY), token))
        self.assertTrue(host.current(replace(SUPPORT), token))

    def test_snapshots_do_not_follow_mutable_host_collections(self):
        rows, mandates, grants = map(list, (ROWS, MANDATES, GRANTS))
        provider = SnapshotProvider(rows, mandates, grants)
        rows.clear()
        mandates.clear()
        provider.grants = grants
        grants.clear()
        view = provider.open(SUPPORT)
        self.assertEqual(view.readings, ROWS)
        self.assertEqual(view.questions, (DRAFT,))
        with self.assertRaises(FrozenInstanceError):
            view.readings[0].cut = 7
        with self.assertRaises(ValueError):
            provider.questions = (Mandate(SUPPORT, replace(DRAFT, links=list(DRAFT.links))),)
        provider.grants = ()
        provider.questions = ()
        self.assertEqual(view.readings, ROWS)
        self.assertEqual(view.questions, (DRAFT,))
        self.assertFalse(provider.current(SUPPORT, view.token))
        self.assertEqual(provider.open(SUPPORT).readings, ())
        self.assertEqual(provider.open(SUPPORT).questions, ())

    def test_reopen_after_revocation_or_conflict_preserves_only_independent_source(self):
        expected = reopen(SUPPORT, SnapshotProvider((GUIDE,), MANDATES, allow(GUIDE)))
        for flag in ("enumerate", "read"):
            grant = GRANTS[1]
            denial = replace(grant, **{flag: False})
            for conflict in ((), (denial, grant), (grant, denial)):
                with self.subTest(flag=flag, count=len(conflict)):
                    updated = allow(GUIDE) + conflict
                    provider = SnapshotProvider(ROWS, MANDATES, GRANTS)
                    boundary = UpdatesAtDelivery(provider, lambda host: setattr(host, "grants", updated))
                    self.assertEqual(reopen(SUPPORT, boundary), {"estado": "no_disponible"})
                    self.assertTrue(boundary.checked)
                    self.assertEqual(reopen(SUPPORT, provider), expected)
                    self.assertEqual(provider.open(SUPPORT).readings, (GUIDE,))
                    loaded = SnapshotProvider(ROWS, MANDATES, updated)
                    self.assertEqual(loaded.open(SUPPORT).readings, (GUIDE,))

    def test_hidden_clear_before_failure_never_restores_superseded_evidence(self):
        clear = replace(EDITOR, revision="vaciado", cut=3, items=())
        failure = replace(clear, revision="fallo", cut=4, coverage="fallida")
        rows = (failure, SETTINGS, clear, EDITOR, GUIDE)
        remaining = (failure, SETTINGS, GUIDE)
        host = SnapshotProvider(rows, MANDATES, allow(*rows))
        original = host.open(SUPPORT)
        host.grants = allow(*remaining, EDITOR)
        self.assertFalse(host.current(SUPPORT, original.token))
        self.assertEqual(host.open(SUPPORT).readings, remaining)
        clean = SnapshotProvider(remaining, MANDATES, allow(*remaining))
        self.assertEqual(reopen(SUPPORT, host), reopen(SUPPORT, clean))

    def test_uncertain_replacement_fails_without_emitting_details(self):
        hidden = replace(EDITOR, revision="oculta", cut=3, items=())
        for invalid in (replace(hidden, cut=True), replace(hidden, coverage="sin acreditar")):
            provider = SnapshotProvider(ROWS + (invalid,), MANDATES, GRANTS)
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                result = reopen(SUPPORT, provider)
            self.assertEqual(result, {"estado": "no_disponible"})
            self.assertEqual(output.getvalue(), "")

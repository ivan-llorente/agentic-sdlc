import contextlib
from dataclasses import replace
import io
import unittest

from exploration.conformance import verify
from exploration.example import API, PLATFORM, SUPPORT
from exploration.synthetic import Synthetic


class Conformance(unittest.TestCase):
    def test_reference_and_factory(self):
        self.assertEqual(verify(Synthetic), ())

        def reordered(rows, mandates, grants):
            return Synthetic(rows[::-1], mandates[::-1], grants[::-1])

        self.assertEqual(verify(reordered), ())

    def test_hiding_all_content_cannot_pass(self):
        class Empty(Synthetic):
            def open(self, request):
                return replace(super().open(request), readings=(), questions=())

        self.assertIn("control", verify(Empty))

    def test_cross_audience_reuse_even_with_the_right_request_label(self):
        class Shared(Synthetic):
            def open(self, request):
                if request == SUPPORT and any(g.request == PLATFORM for g in self.grants):
                    return replace(super().open(PLATFORM), request=request)
                return super().open(request)

        self.assertEqual(verify(Shared), ("encargo",))

    def test_each_permission_is_required(self):
        for field, code in (("read", "lectura"), ("enumerate", "enumeracion")):
            class Ignored(Synthetic):
                def open(self, request):
                    grants = tuple(replace(g, **{field: True}) for g in self.grants)
                    return Synthetic(self.readings, self.questions, grants).open(request)

            self.assertEqual(verify(Ignored), (code, f"{code}_deniega_antes",
                                               f"{code}_deniega_despues"))

    def test_discarding_denials_fails_in_both_orders_and_on_initial_load(self):
        class Permissive(Synthetic):
            def open(self, request):
                grants = tuple(g for g in self.grants if g.read and g.enumerate)
                return Synthetic(self.readings, self.questions, grants).open(request)

        def drops_on_load(rows, mandates, grants):
            return Synthetic(rows, mandates, tuple(g for g in grants if g.read and g.enumerate))

        failures = ("lectura_deniega_antes", "lectura_deniega_despues",
                    "enumeracion_deniega_antes", "enumeracion_deniega_despues")
        self.assertEqual(verify(Permissive), failures)
        self.assertEqual(verify(drops_on_load), failures)

    def test_neither_first_nor_last_grant_wins_by_position(self):
        for keep_first, order in ((True, "despues"), (False, "antes")):
            class Positional(Synthetic):
                def open(self, request):
                    selected = {}
                    for g in self.grants:
                        key = g.request, g.source, g.scope, g.revision, g.cut
                        if not keep_first or key not in selected:
                            selected[key] = g
                    grants = tuple(selected.values())
                    return Synthetic(self.readings, self.questions, grants).open(request)

            self.assertEqual(verify(Positional), (f"lectura_deniega_{order}",
                                                  f"enumeracion_deniega_{order}"))

    def test_detached_question_leaks_although_the_evidence_is_gone(self):
        class Detached(Synthetic):
            def open(self, request):
                view = super().open(request)
                if API not in view.readings:
                    return replace(view, questions=tuple(replace(q, requires=())
                                                         for q in view.questions))
                return view

        failures = verify(Detached)
        self.assertNotIn("control", failures)
        self.assertIn("retirada", failures)

    def test_report_must_match_even_if_only_a_locator_changes(self):
        class WrongCitation(Synthetic):
            def open(self, request):
                view = super().open(request)
                if API in self.readings and API not in view.readings:
                    first, *rest = view.readings
                    item = replace(first.items[0], locator="detalle interno")
                    return replace(view, readings=(replace(first, items=(item,)), *rest))
                return view

        self.assertIn("retirada", verify(WrongCitation))

    def test_filtering_before_replacement_restores_old_content(self):
        class Resurrected(Synthetic):
            def _applicable(self, allowed):
                return tuple(r for r in self.readings
                             if (r.source, r.scope, r.revision, r.cut) in allowed)

        self.assertEqual(verify(Resurrected), ("vaciado", "vaciado_fallo", "vaciado_parcial"))

    def test_only_the_later_failure_triggers_a_stale_fallback(self):
        class BadFallback(Synthetic):
            def _applicable(self, allowed):
                rows = super()._applicable(allowed)
                if any(r.coverage == "fallida" for r in rows):
                    return tuple(r for r in self.readings
                                 if (r.source, r.scope, r.revision, r.cut) in allowed)
                return rows

        self.assertEqual(verify(BadFallback), ("vaciado_fallo", "vaciado_parcial"))

    def test_erasing_all_history_on_failure_is_also_wrong(self):
        class Purged(Synthetic):
            def _applicable(self, allowed):
                rows = super()._applicable(allowed)
                failed = {(r.source, r.scope) for r in rows if r.coverage == "fallida"}
                return tuple(r for r in rows if (r.source, r.scope) not in failed
                             or r.coverage == "fallida")

        self.assertIn("solo_fallo", verify(Purged))

    def test_confirmation_must_cover_permissions_and_mandates(self):
        class Stale(Synthetic):
            def current(self, request, token):
                return True

        class EvidenceOnly(Synthetic):
            def current(self, request, token):
                return self.open(request).readings == token[1]

        self.assertEqual(verify(Stale), ("vigencia_permiso", "vigencia_mandato"))
        self.assertEqual(verify(EvidenceOnly), ("vigencia_mandato",))

    def test_diagnostics_are_bounded_even_for_setup_and_provider_errors(self):
        def broken(*args):
            raise RuntimeError("detalle interno")

        class Offline(Synthetic):
            def open(self, request):
                raise OSError("detalle interno")

        expected = ("control", "encargo", "retirada", "lectura", "enumeracion",
                    "lectura_deniega_antes", "lectura_deniega_despues",
                    "enumeracion_deniega_antes", "enumeracion_deniega_despues",
                    "vaciado", "vaciado_fallo", "vaciado_parcial", "solo_fallo",
                    "vigencia_permiso", "vigencia_mandato")
        for factory in (broken, Offline):
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                self.assertEqual(verify(factory), expected)
            self.assertEqual(output.getvalue(), "")

import unittest
from dataclasses import replace
from itertools import permutations

from exploration.domain import Item, Link, Question, Reading, Ref, sources, synthesize


ITEM = Item("clave", "Guardar", "Muestra", "p. 10", "uno")
BASE = Reading("archivo", "cuenta", "A", 1, "2026-03-01", "completa", (ITEM,))
NEXT = Reading("archivo", "cuenta", "B", 2, "2026-03-02", "completa", ())
FAILED = Reading("archivo", "cuenta", "C", 3, "2026-03-03", "fallida", ())
REF = Ref("archivo", "cuenta", "A", "clave")
QUESTION = Question("servicio", "q", "¿Se envió?", "Envío", "Repetir", "Operaciones",
                    (Link((REF,), "Envío", "ensayo", "positivo", True),))


class History(unittest.TestCase):
    def test_only_complete_clears_and_only_its_scope(self):
        for state in ("fallida", "formato_desconocido", "recortada", "completa"):
            attempt = replace(NEXT, coverage=state)
            (report,) = sources((BASE, attempt))
            self.assertEqual(report.latest, (attempt,))
            if state == "completa":
                self.assertEqual(report.evidence, ())
            else:
                (evidence,) = report.evidence
                self.assertTrue(evidence.previous)
                self.assertEqual(evidence.date, BASE.date)
            other = replace(attempt, scope="otra")
            self.assertEqual(sources((BASE, other))[0].evidence[0].ref, REF)

    def test_empty_set_is_a_barrier_through_failures_and_retries(self):
        partial = replace(FAILED, revision="D", cut=4, coverage="recortada")
        for history in permutations((BASE, NEXT, FAILED, partial)):
            (report,) = sources(history + (BASE,))
            self.assertEqual(report.evidence, ())
            self.assertEqual(report.latest, (partial,))

    def test_partial_witness_does_not_replace_other_items(self):
        item = replace(ITEM, key="nueva")
        partial = replace(NEXT, coverage="recortada", items=(item, item))
        (report,) = sources((BASE, partial))
        self.assertEqual([(e.item.key, e.previous) for e in report.evidence],
                         [("nueva", False), ("clave", True)])
        self.assertEqual(report.latest[0].coverage, "recortada")

    def test_conflict_blocks_older_fallback_across_cuts(self):
        newer = replace(NEXT, coverage="recortada", items=(ITEM,))
        changed = replace(newer, items=(replace(ITEM, text="otro"),))
        for conflict in (changed, replace(changed, cut=3), NEXT):
            for history in permutations((BASE, newer, conflict)):
                (report,) = sources(history)
                self.assertEqual(report.evidence, ())
                self.assertEqual(report.conflicts, (replace(REF, revision="B"),))

    def test_sibling_conflict_does_not_erase_independent_witness(self):
        independent = replace(ITEM, key="otra")
        rows = (ITEM, replace(ITEM, text="otro"), independent)
        for items in permutations(rows):
            (report,) = sources((replace(BASE, items=items),))
            self.assertEqual(report.conflicts, (REF,))
            self.assertEqual([e.item for e in report.evidence], [independent])

    def test_incompatible_retries_keep_agreeing_items(self):
        independent = replace(ITEM, key="otra")
        first = replace(BASE, items=(independent, ITEM))
        second = replace(BASE, items=(replace(ITEM, text="otro"), independent))
        for order in permutations((first, second)):
            (report,) = sources(order)
            self.assertEqual(report.conflicts, (REF,))
            self.assertEqual([e.item for e in report.evidence], [independent])

    def test_reject_incomplete_readings(self):
        for changes in (dict(date="ayer"), dict(items=""), dict(scope=""), dict(cut=True), dict(coverage=""),
                        dict(coverage="fallida"), dict(items=(replace(ITEM, key=""),))):
            with self.assertRaises(ValueError):
                sources((replace(BASE, **changes),))


class Answers(unittest.TestCase):
    def status(self, link, *readings):
        question = replace(QUESTION, links=(link,))
        return synthesize(sources((BASE, *readings)), (question,))[0].status

    def test_only_current_relevant_observed_result_decides(self):
        (trial,) = QUESTION.links
        self.assertEqual(self.status(trial), "respaldado")
        self.assertEqual(self.status(replace(trial, outcome="negativo")), "contraejemplo")
        self.assertEqual(self.status(trial, FAILED), "pendiente")
        for changes in (dict(outcome=None), dict(outcome="unknown"), dict(kind="contrato"),
                        dict(for_goal=False), dict(for_goal=1)):
            self.assertEqual(self.status(replace(trial, **changes)), "pendiente")

    def test_opposite_observations(self):
        other = replace(BASE, source="otra")
        failure = Link((replace(REF, source="otra"),), "Envío", "ensayo", "negativo", True)
        question = replace(QUESTION, links=QUESTION.links + (failure,))
        (result,) = synthesize(sources((BASE, other)), (question,))
        self.assertEqual(result.status, "conflicto")
        self.assertEqual(len(result.findings), 2)

    def test_ambiguous_interpretation_does_not_depend_on_order(self):
        for other in (replace(QUESTION, owner="Otro"), replace(QUESTION, scope="otro"),
                      replace(QUESTION, links=(Link((REF,), "Lectura", "observado"),))):
            for order in permutations((QUESTION, other)):
                results = synthesize(sources((BASE,)), order)
                self.assertEqual({r.status for r in results}, {"asignacion_ambigua"})
                self.assertFalse(any(r.question for r in results))

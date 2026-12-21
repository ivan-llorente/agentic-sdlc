from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from exploration.application import reopen
from exploration.comparison import CASES, SEQUENCES, Turn, prepare
from exploration.example import DRAFT, SUPPORT
from exploration.exercise import citation, fixture, handout, main
from exploration.synthetic import Grant


class Comparison(unittest.TestCase):
    def test_all_pairs_in_both_orders_without_repetition(self):
        self.assertEqual(len(SEQUENCES), 12)
        self.assertEqual(set(SEQUENCES), {
            (Turn(a, flag), Turn(b, not flag))
            for a in CASES for b in CASES if a != b for flag in (True, False)
        })

    def test_one_reproducible_handout_per_process(self):
        for row, sequence in enumerate(SEQUENCES, 1):
            for position, turn in enumerate(sequence, 1):
                run = subprocess.run(
                    [sys.executable, "-B", "-m", "exploration.exercise", str(row), str(position)],
                    cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf-8")
                self.assertEqual((run.returncode, run.stderr), (0, ""))
                expected = prepare(turn, SUPPORT, fixture(turn.case))
                self.assertEqual(run.stdout, handout(expected) + "\n")
                self.assertEqual(run.stdout.count("# Consulta ficticia"), 1)
                self.assertIn(turn.case.scope, run.stdout)
                for other in CASES:
                    if other != turn.case:
                        self.assertNotIn(other.scope, run.stdout)
                for marker in ("condición", "puntuación", "facilitador", "errores críticos"):
                    self.assertNotIn(marker, run.stdout.lower())

    def test_only_the_synthesis_differs_and_all_citations_resolve(self):
        for case in CASES:
            source = fixture(case)
            expected = reopen(SUPPORT, source)
            direct = prepare(Turn(case, False), SUPPORT, source)
            source.readings = source.readings[::-1]
            assisted = prepare(Turn(case, True), SUPPORT, source)
            plain, full = handout(direct), handout(assisted)
            self.assertEqual(full.split("\n\n## Informe preliminar")[0], plain)
            self.assertEqual(assisted.pop("informe"), expected["preguntas"][0])
            self.assertEqual(assisted, direct)
            self.assertEqual(direct["fuentes"], expected["fuentes"])
            self.assertEqual(len(direct["fuentes"]), 4)
            self.assertNotIn(DRAFT.check, plain)
            self.assertNotIn("Informe preliminar", plain)
            for record in direct["fuentes"]:
                (item,) = record["evidencias"]
                self.assertIn(item["texto"], plain)
                self.assertIn(citation(item), plain)
            for stage in expected["preguntas"][0]["tramos"]:
                self.assertIn(stage["hallazgo"], full)
                self.assertNotIn(stage["hallazgo"], plain)
                for ref in stage["citas"]:
                    self.assertIn(citation(ref), plain)
                    self.assertIn(citation(ref), full[len(plain):])

    def test_only_recovery_supports_the_goal(self):
        for case in CASES:
            result = prepare(Turn(case, True), SUPPORT, fixture(case))
            report = result["informe"]
            (trial,) = (f for f in report["tramos"] if f["tipo"] == "ensayo")
            self.assertEqual(trial["resultado"], "positivo")
            self.assertEqual(trial["citas"][0]["fuente"], "Laboratorio")
            if case.scope == "Facturas":
                self.assertTrue(trial["evalua_objetivo"])
                self.assertEqual(report["estado"], "respaldado")
                self.assertIn("de tableta a móvil en la web 8.4", report["objetivo"])
                self.assertIn("Coincidieron el identificador y el contenido", handout(result))
                self.assertIsNone(report["siguiente"])
            else:
                self.assertFalse(trial["evalua_objetivo"])
                self.assertEqual(report["estado"], "pendiente")
                self.assertIn("confirmó la escritura", handout(result))
                self.assertIn(DRAFT.check, handout(result))

    def test_revoked_sources_match_absence_in_both_conditions(self):
        case = CASES[2]
        for name in ("Laboratorio", "Ayuda"):
            source = fixture(case)
            source.grants = tuple(g for g in source.grants if g.source != name)
            never = fixture(case)
            never.readings = tuple(r for r in never.readings if r.source != name)
            (mandate,) = never.questions
            links = tuple(link for link in mandate.question.links
                          if all(r.source != name for r in link.refs))
            never.questions = (replace(mandate, question=replace(mandate.question, links=links)),)
            for flag in (False, True):
                turn = Turn(case, flag)
                value = prepare(turn, SUPPORT, source)
                self.assertEqual(value, prepare(turn, SUPPORT, never))
                text = handout(value)
                self.assertIn("copia en el navegador", text)
                self.assertNotIn(name, text)
                if name == "Laboratorio":
                    self.assertNotIn("Coincidieron", text)
                    self.assertNotIn("respaldado", text)
                    self.assertNotIn("Se recuperó", text)
                    if flag:
                        self.assertIn(DRAFT.check, text)
                else:
                    self.assertNotIn("recuperación anunciada", text)

    def test_hidden_empty_reading_then_failure_never_restores_a_trial(self):
        case = CASES[2]
        source = fixture(case)
        trial = source.readings[-1]
        empty = replace(trial, revision="oculta", cut=5, date="2026-03-05", items=())
        failure = replace(empty, revision="14", cut=6, date="2026-03-06", coverage="fallida")
        source.readings += (empty, failure)
        source.grants += tuple(Grant(SUPPORT, r.source, r.scope, r.revision, r.cut, True, True)
                               for r in (empty, failure))
        turn = Turn(case, True)
        self.assertEqual(prepare(turn, SUPPORT, source)["informe"]["estado"], "pendiente")
        source.grants = tuple(g for g in source.grants if g.revision != "oculta")
        never = replace(source, readings=source.readings[:3] + (failure,))
        for flag in (True, False):
            turn = Turn(case, flag)
            text = handout(prepare(turn, SUPPORT, source))
            self.assertEqual(text, handout(prepare(turn, SUPPORT, never)))
            self.assertIn("fallida", text)
            self.assertIn("Guía de uso", text)
            self.assertNotIn("oculta", text)
            self.assertNotIn("Coincidieron", text)
            self.assertNotIn("respaldado", text)

    def test_no_other_task_even_if_the_provider_mixes_cases(self):
        first, second = SEQUENCES[0]
        source = fixture(first.case)
        other = fixture(second.case)
        source.readings += other.readings
        source.grants += other.grants
        source.questions += other.questions
        for turn in (first, second):
            self.assertEqual(prepare(turn, SUPPORT, source), {"estado": "no_disponible"})

    def test_no_reuse_or_private_diagnostic_on_failure(self):
        for row in ("1", "2"):
            source = fixture(CASES[0])
            with patch("exploration.exercise.fixture", return_value=source):
                with redirect_stdout(StringIO()) as success:
                    self.assertEqual(main([row, "1"]), 0)
                    self.assertIn("Presupuestos", success.getvalue())
                for current in (lambda *_: False, unittest.mock.Mock(side_effect=OSError("privado"))):
                    source.current = current
                    with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                        self.assertEqual(main([row, "1"]), 1)
                        self.assertEqual((out.getvalue(), err.getvalue()), ("no_disponible\n", ""))

    def test_arguments_cannot_select_an_audience_or_extra_turns(self):
        for args in ([], ["0", "1"], ["13", "1"], ["2", "-1"], ["1", "1", "plataforma"]):
            with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                self.assertEqual(main(args), 2)
                self.assertEqual(out.getvalue(), "")
                self.assertNotIn("plataforma", err.getvalue())

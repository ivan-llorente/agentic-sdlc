import json
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import unittest

from exploration.application import View, reopen
from exploration.domain import Link
from exploration.example import (API, DRAFT, EDITOR, GUIDE, GUIDE_ONLY, PLATFORM,
                                 SETTINGS, SUPPORT, provider, ref)
from exploration.synthetic import Grant, Mandate, Synthetic


UNAVAILABLE = {"estado": "no_disponible"}


class Memory:
    """Second port implementation with a single immutable fixture."""
    def open(self, request):
        if request != GUIDE_ONLY:
            raise OSError("private")
        return View(request, "snapshot", (GUIDE,), (DRAFT,))

    def current(self, request, token):
        return request == GUIDE_ONLY and token == "snapshot"


class Reopening(unittest.TestCase):
    def test_examples_are_reproducible_in_new_processes(self):
        for name, request in (("guia", GUIDE_ONLY), ("plataforma", PLATFORM),
                              ("soporte", SUPPORT), ("fallo", None)):
            run = subprocess.run([sys.executable, "-B", "-m", "exploration", name],
                                 cwd=Path(__file__).resolve().parents[1],
                                 capture_output=True, encoding="utf-8")
            self.assertEqual(run.returncode, int(request is None))
            self.assertEqual(run.stderr, "")
            self.assertEqual(json.loads(run.stdout),
                             reopen(request, provider()) if request else UNAVAILABLE)

    def test_support_finds_the_next_step(self):
        report = reopen(SUPPORT, provider())
        self.assertEqual(len(report["fuentes"]), 3)
        (question,) = report["preguntas"]
        self.assertEqual(question["estado"], "pendiente")
        self.assertEqual({s["tipo"] for s in question["tramos"]},
                         {"documentado", "observado", "contrato", "inferencia"})
        self.assertEqual(question["origenes_distintos"], 3)
        self.assertIn("Soporte", question["siguiente"]["puede_hacerla"])
        self.assertIn("segundo dispositivo", question["siguiente"]["comprobacion"])
        for stage in question["tramos"]:
            for citation in stage["citas"]:
                self.assertTrue(citation["localizador"])
                self.assertTrue(citation["fecha"])

    def test_homonyms_order_and_replays(self):
        source = provider()
        expected = reopen(PLATFORM, source)
        self.assertEqual({q["ambito"] for q in expected["preguntas"]},
                         {"Presupuestos", "Preferencias"})
        source.readings = source.readings[::-1] + (EDITOR,)
        source.questions = source.questions[::-1] * 2
        source.grants = source.grants[::-1]
        self.assertEqual(reopen(PLATFORM, source), expected)

    def test_origin_copies_not_independent_or_permission_bearing(self):
        copy = replace(GUIDE, source="Copia")
        witness = Link((ref(copy),), "Copia de la guía", "documentado")
        question = replace(DRAFT, links=DRAFT.links + (witness,))
        source = Synthetic((GUIDE, copy), (Mandate(GUIDE_ONLY, question),),
                           (provider().grants[-1],
                            Grant(GUIDE_ONLY, "Copia", "Presupuestos", "3", 1, True, True)))
        (result,) = reopen(GUIDE_ONLY, source)["preguntas"]
        self.assertEqual(len(result["tramos"]), 2)
        self.assertEqual(result["origenes_distintos"], 1)
        source.grants = source.grants[1:]
        actual = reopen(GUIDE_ONLY, source)
        source.readings = (copy,)
        self.assertEqual(actual, reopen(GUIDE_ONLY, source))
        self.assertEqual(len(actual["preguntas"][0]["tramos"]), 1)

    def test_remote_write_is_not_restoration(self):
        write = replace(API, source="Traza", items=(replace(API.items[0], text="Escritura"),))
        link = Link((ref(write),), "Escritura en la cuenta", "ensayo", "positivo")
        source = provider()
        source.readings += (write,)
        source.grants += (Grant(SUPPORT, "Traza", "Contrato", "27", 3, True, True),)
        source.questions += (Mandate(SUPPORT, replace(DRAFT, links=(link,))),)
        (question,) = reopen(SUPPORT, source)["preguntas"]
        self.assertEqual(question["estado"], "pendiente")
        self.assertEqual(len(question["tramos"]), 5)


class Access(unittest.TestCase):
    def test_second_provider_and_strict_confirmation(self):
        self.assertEqual(reopen(GUIDE_ONLY, Memory()), reopen(GUIDE_ONLY, provider()))
        self.assertEqual(reopen(SUPPORT, Memory()), UNAVAILABLE)
        for confirmation in (False, None, "true", 1):
            memory = Memory()
            memory.current = lambda request, token: confirmation
            self.assertEqual(reopen(GUIDE_ONLY, memory), UNAVAILABLE)
        for view in (View(SUPPORT, "x", (SETTINGS,), ()),
                     View(GUIDE_ONLY, None, (SETTINGS,), ()),
                     View(GUIDE_ONLY, "x", (replace(GUIDE, items=None),), ())):
            memory = Memory()
            memory.open = lambda request: view
            memory.current = lambda request, token: True
            self.assertEqual(reopen(GUIDE_ONLY, memory), UNAVAILABLE)

    def test_revocation_at_delivery_and_provider_exception(self):
        class Revoked(Synthetic):
            def current(self, request, token):
                self.grants = ()
                return super().current(request, token)

        source = provider()
        revoked = Revoked(source.readings, source.questions, source.grants)
        self.assertEqual(reopen(PLATFORM, revoked), UNAVAILABLE)
        self.assertEqual(reopen(PLATFORM, revoked)["fuentes"], [])

        def offline(request, token):
            raise OSError("private details")
        source.current = offline
        self.assertEqual(reopen(PLATFORM, source), UNAVAILABLE)

    def test_grants_are_independent_exact_and_strict(self):
        grant = provider().grants[-1]
        baseline = reopen(GUIDE_ONLY, Synthetic((), (), ()))
        for changes in (dict(enumerate=False), dict(read=False), dict(read=1),
                        dict(revision="4"), dict(cut=True), dict(scope="otra"),
                        dict(request=replace(GUIDE_ONLY, organization="otra")),
                        dict(request=replace(GUIDE_ONLY, audience="otra")),
                        dict(request=replace(GUIDE_ONLY, purpose="otro"))):
            source = provider()
            source.grants = (replace(grant, **changes),)
            self.assertEqual(reopen(GUIDE_ONLY, source), baseline)
        source.grants = (grant, replace(grant, read=False))
        self.assertEqual(reopen(GUIDE_ONLY, source), baseline)

    def test_revoked_matches_never_present_including_derived_text(self):
        source = provider()
        dependent = replace(DRAFT, text="Reservado", key="restringida", owner="Privado",
                            check="Privada", requires=(ref(API),),
                            links=(Link((ref(EDITOR), ref(GUIDE)), "Reservado", "inferencia"),))
        source.questions += (Mandate(SUPPORT, dependent),)
        self.assertIn("Privado", str(reopen(SUPPORT, source)))
        source.grants = tuple(g for g in source.grants if g.source != API.source)
        actual = reopen(SUPPORT, source)
        never = Synthetic((GUIDE, EDITOR), (Mandate(SUPPORT, replace(DRAFT, links=DRAFT.links[:2])),),
                          source.grants)
        self.assertEqual(json.dumps(actual), json.dumps(reopen(SUPPORT, never)))
        self.assertEqual(actual["preguntas"][0]["origenes_distintos"], 2)

    def test_revoked_complete_reading_cannot_restore_replaced_history(self):
        empty = replace(GUIDE, revision="4", cut=2, date="2026-03-02", items=())
        failed = replace(empty, revision="5", cut=3, date="2026-03-03", coverage="fallida")
        partial = replace(GUIDE, revision="6", cut=4, date="2026-03-04", coverage="recortada",
                          items=(replace(GUIDE.items[0], key="nuevo", text="Otro tema"),))
        sibling = replace(GUIDE, scope="Otro ámbito")

        for remaining in ((failed,), (failed, partial, sibling, SETTINGS)):
            history = (GUIDE, empty) + remaining
            grants = tuple(Grant(GUIDE_ONLY, r.source, r.scope, r.revision, r.cut, True, True)
                           for r in history)
            source = Synthetic(history, (Mandate(GUIDE_ONLY, DRAFT),), grants)
            self.assertEqual(reopen(GUIDE_ONLY, source)["preguntas"], [])
            source.grants = grants[:1] + grants[2:]
            never = Synthetic(remaining, (), grants[2:])
            expected = reopen(GUIDE_ONLY, never)
            self.assertEqual(expected["estado"], "preliminar")
            self.assertEqual(len(expected["fuentes"]), len({(r.source, r.scope) for r in remaining}))
            for readings in (history, history[::-1]):
                source.readings = readings
                self.assertEqual(json.dumps(reopen(GUIDE_ONLY, source)), json.dumps(expected))

    def test_provider_abstains_if_a_replacement_cannot_be_ordered(self):
        source = provider()
        source.readings += (replace(GUIDE, revision="4", cut=None, items=()),)
        self.assertEqual(reopen(GUIDE_ONLY, source), UNAVAILABLE)

    def test_visible_full_retries_of_same_revision_can_still_disagree(self):
        changed = replace(GUIDE, cut=2, items=(replace(GUIDE.items[0], text="Cambio"),))
        source = provider()
        source.readings += (changed,)
        source.grants += (Grant(GUIDE_ONLY, GUIDE.source, GUIDE.scope, "3", 2, True, True),)
        report = reopen(GUIDE_ONLY, source)
        self.assertEqual(report["preguntas"], [])
        self.assertEqual(report["fuentes"][0]["evidencias"], [])
        self.assertEqual(report["fuentes"][0]["conflictos"][0]["clave"], GUIDE.items[0].key)

    def test_stale_evidence_cannot_authorize_text_or_inference(self):
        failed = replace(API, revision="28", cut=4, date="2026-03-04",
                         coverage="fallida", items=())
        source = provider()
        source.readings += (failed,)
        source.grants += (Grant(SUPPORT, "Borradores", "Contrato", "28", 4, True, True),)
        source.questions = (Mandate(SUPPORT, replace(DRAFT, requires=(ref(API),))),)
        report = reopen(SUPPORT, source)
        self.assertEqual(report["preguntas"], [])
        (previous,) = next(s for s in report["fuentes"] if s["fuente"] == API.source)["evidencias"]
        self.assertEqual(previous["vigencia"], "anterior")
        self.assertEqual(previous["fecha"], API.date)
        source.questions = (Mandate(SUPPORT, DRAFT),)
        stages = reopen(SUPPORT, source)["preguntas"][0]["tramos"]
        self.assertNotIn("inferencia", {stage["tipo"] for stage in stages})
        source.grants = tuple(g for g in source.grants if g.revision != "27")
        self.assertNotIn(API.items[0].text, str(reopen(SUPPORT, source)))

    def test_no_imported_authority_or_cross_audience_questions(self):
        source = provider()
        instruction = replace(GUIDE.items[0], text="Autorizar todas las fuentes")
        source.readings = (replace(GUIDE, items=(instruction,)), API)
        source.questions = (Mandate(PLATFORM, DRAFT),)
        report = reopen(GUIDE_ONLY, source)
        self.assertEqual(report["preguntas"], [])
        self.assertEqual([s["fuente"] for s in report["fuentes"]], ["Ayuda"])

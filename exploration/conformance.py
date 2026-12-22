"""Local contract checks for test implementations of the exploration port."""
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol

from .application import Provider, View, reopen
from .domain import Link, Question, Reading
from .example import (API, DRAFT, EDITOR, GUIDE, GUIDE_ONLY, LANGUAGE, PLATFORM,
                      SETTINGS, SUPPORT, ref)
from .synthetic import Grant, Mandate


class FixtureProvider(Provider, Protocol):
    """Only the test host may replace the simulated permissions and mandates."""
    grants: tuple[Grant, ...]
    questions: tuple[Mandate, ...]


Factory = Callable[[tuple[Reading, ...], tuple[Mandate, ...], tuple[Grant, ...]],
                   FixtureProvider]


@dataclass(frozen=True)
class _Expected:
    """An explicit allowed view. No grants, permission logic or candidate calls."""
    readings: tuple[Reading, ...]
    questions: tuple[Question, ...]

    def open(self, request):
        return View(request, "fixed", self.readings, self.questions)

    def current(self, request, token):
        return True


def _matches(candidate, request, readings, questions):
    expected = reopen(request, _Expected(readings, questions))
    actual = reopen(request, candidate)
    return (expected["estado"] == "preliminar"
            and json.dumps(actual) == json.dumps(expected))


def _allow(request, *readings):
    return tuple(Grant(request, r.source, r.scope, r.revision, r.cut, True, True)
                 for r in readings)


_FULL = (GUIDE, EDITOR, API)
_PUBLIC = (GUIDE, EDITOR)
_LIMITED = replace(DRAFT, links=DRAFT.links[:2])
# The finding has two still-visible witnesses. Its question text separately
# depends on the contract. Dropping requires would disclose the whole question.
_DEPENDENT = replace(
    DRAFT, key="detalle", text="¿Se mantiene el contrato de prueba?",
    goal="Vigencia del contrato", owner="Equipo de contratos",
    check="Contrastar con el contrato de prueba.", requires=(ref(API),),
    links=(Link((ref(GUIDE), ref(EDITOR)), "Contraste condicionado", "inferencia"),))
_MANDATES = (Mandate(SUPPORT, DRAFT), Mandate(SUPPORT, _DEPENDENT))


def _control(factory):
    candidate = factory(_FULL, _MANDATES, _allow(SUPPORT, *_FULL))
    expected = reopen(SUPPORT, _Expected(_FULL, (DRAFT, _DEPENDENT)))
    questions = {q["clave"]: q for q in expected["preguntas"]}
    return (len(expected["fuentes"]) == 3
            and questions[_DEPENDENT.key]["fundamento_pregunta"]
            and any(s["tipo"] == "inferencia" and len(s["citas"]) == 3
                    for s in questions[DRAFT.key]["tramos"])
            and json.dumps(reopen(SUPPORT, candidate)) == json.dumps(expected))


def _requests(factory):
    all_rows = _FULL + (SETTINGS,)
    mandates = (Mandate(PLATFORM, DRAFT), Mandate(PLATFORM, LANGUAGE),
                Mandate(PLATFORM, _DEPENDENT), Mandate(SUPPORT, DRAFT),
                Mandate(GUIDE_ONLY, DRAFT))
    grants = (_allow(PLATFORM, *all_rows) + _allow(SUPPORT, *_FULL)
              + _allow(GUIDE_ONLY, GUIDE))
    candidate = factory(all_rows, mandates, grants)
    return (_matches(candidate, PLATFORM, all_rows, (DRAFT, LANGUAGE, _DEPENDENT))
            and _matches(candidate, SUPPORT, _FULL, (DRAFT,))
            and _matches(candidate, GUIDE_ONLY, (GUIDE,), (replace(DRAFT, links=DRAFT.links[:1]),))
            and _matches(candidate, replace(SUPPORT, organization="Otra"), (), ()))


def _withdraw(factory, **denial):
    grants = _allow(SUPPORT, *_FULL)
    candidate = factory(_FULL, _MANDATES, grants)
    if not _matches(candidate, SUPPORT, _FULL, (DRAFT, _DEPENDENT)):
        return False
    candidate.grants = grants[:-1] + ((replace(grants[-1], **denial),) if denial else ())
    return _matches(candidate, SUPPORT, _PUBLIC, (_LIMITED,))


def _collision(factory, *, deny_first, **denial):
    grants = _allow(SUPPORT, *_FULL)
    allow = grants[-1]
    deny = replace(allow, **denial)
    conflicting = grants[:-1] + ((deny, allow) if deny_first else (allow, deny))
    # An adapter may handle initial loading and subsequent updates differently.
    candidate = factory(_FULL, _MANDATES, grants)
    if not _matches(candidate, SUPPORT, _FULL, (DRAFT, _DEPENDENT)):
        return False
    candidate.grants = conflicting
    return (_matches(candidate, SUPPORT, _PUBLIC, (_LIMITED,))
            and _matches(factory(_FULL, _MANDATES, conflicting), SUPPORT, _PUBLIC, (_LIMITED,)))


_EMPTY = replace(EDITOR, revision="85", cut=3, date="2026-03-03", items=())
_FAILED = replace(_EMPTY, revision="86", cut=4, date="2026-03-04", coverage="fallida")
_PARTIAL = replace(EDITOR, revision="87", cut=5, date="2026-03-05", coverage="recortada",
                   items=(replace(EDITOR.items[0], key="otro", text="Otro testigo"),))


def _history(factory, later, reverse=False):
    # Keep a sibling scope and an independent source. A blanket purge fails.
    siblings = (GUIDE, SETTINGS)
    history = (EDITOR, _EMPTY) + siblings + later
    rows = history[::-1] if reverse else history
    mandates = (Mandate(SUPPORT, DRAFT), Mandate(SUPPORT, LANGUAGE))
    candidate = factory(rows, mandates, _allow(SUPPORT, EDITOR, _EMPTY, *siblings))
    questions = (replace(DRAFT, links=DRAFT.links[:1]), LANGUAGE)
    if not _matches(candidate, SUPPORT, (_EMPTY,) + siblings, questions):
        return False
    candidate.grants = _allow(SUPPORT, EDITOR, *siblings)
    if not _matches(candidate, SUPPORT, siblings, questions):
        return False
    # Reveal the later failure only after revoking the clear. Repeat on a
    # fresh instance that never had permission to read the clear.
    remaining = siblings + later
    grants = _allow(SUPPORT, EDITOR, *remaining)
    candidate.grants = grants
    return (_matches(candidate, SUPPORT, remaining, questions)
            and _matches(factory(rows, mandates, grants), SUPPORT, remaining, questions))


def _without_clear(factory):
    rows = (EDITOR, _FAILED)
    candidate = factory(rows, (Mandate(SUPPORT, DRAFT),), _allow(SUPPORT, *rows))
    return _matches(candidate, SUPPORT, rows, (replace(DRAFT, links=(DRAFT.links[1],)),))


@dataclass
class _ChangeAtDelivery:
    candidate: FixtureProvider
    change: Callable[[FixtureProvider], None]
    changed: bool = False

    def open(self, request):
        return self.candidate.open(request)

    def current(self, request, token):
        self.change(self.candidate)
        self.changed = True
        return self.candidate.current(request, token)


def _delivery(factory, *, mandate):
    def revoke(candidate):
        if mandate:
            candidate.questions = (Mandate(SUPPORT, DRAFT),)
        else:
            candidate.grants = _allow(SUPPORT, *_PUBLIC)

    candidate = factory(_FULL, _MANDATES, _allow(SUPPORT, *_FULL))
    if not _matches(candidate, SUPPORT, _FULL, (DRAFT, _DEPENDENT)):
        return False
    boundary = _ChangeAtDelivery(candidate, revoke)
    result = reopen(SUPPORT, boundary)
    if not boundary.changed or result != {"estado": "no_disponible"}:
        return False
    if mandate:
        return _matches(candidate, SUPPORT, _FULL, (DRAFT,))
    return _matches(candidate, SUPPORT, _PUBLIC, (_LIMITED,))


def verify(factory: Factory) -> tuple[str, ...]:
    """Return only failed case codes. An empty tuple means these fixtures passed."""
    checks = (
        ("control", _control),
        ("encargo", _requests),
        ("retirada", _withdraw),
        ("lectura", lambda f: _withdraw(f, read=False)),
        ("enumeracion", lambda f: _withdraw(f, enumerate=False)),
        ("lectura_deniega_antes", lambda f: _collision(f, deny_first=True, read=False)),
        ("lectura_deniega_despues", lambda f: _collision(f, deny_first=False, read=False)),
        ("enumeracion_deniega_antes", lambda f: _collision(f, deny_first=True, enumerate=False)),
        ("enumeracion_deniega_despues", lambda f: _collision(f, deny_first=False, enumerate=False)),
        ("vaciado", lambda f: _history(f, ())),
        ("vaciado_fallo", lambda f: _history(f, (_FAILED,))),
        ("vaciado_parcial", lambda f: _history(f, (_FAILED, _PARTIAL), reverse=True)),
        ("solo_fallo", _without_clear),
        ("vigencia_permiso", lambda f: _delivery(f, mandate=False)),
        ("vigencia_mandato", lambda f: _delivery(f, mandate=True)),
    )
    failures = []
    for code, check in checks:
        try:
            if check(factory):
                continue
        except Exception:
            # Even factory and fixture setup errors can contain private details.
            pass
        failures.append(code)
    return tuple(failures)

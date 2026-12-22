"""Reopen a derived report at a single access boundary."""
from dataclasses import dataclass
from typing import Protocol

from .domain import Question, Reading, require_text, sources, synthesize


@dataclass(frozen=True)
class Request:
    organization: str
    audience: str
    purpose: str


@dataclass(frozen=True)
class View:
    request: Request
    token: object
    readings: tuple[Reading, ...]
    questions: tuple[Question, ...]


class Provider(Protocol):
    def open(self, request: Request) -> View:
        """Supply only revisions both enumerable and readable for this request."""
        ...

    def current(self, request: Request, token: object) -> bool:
        """Confirm the entire view, including permissions, before delivery."""
        ...


def _ref(ref):
    return {"fuente": ref.source, "ambito": ref.scope,
            "revision": ref.revision, "clave": ref.key}


def _cite(evidence):
    return {**_ref(evidence.ref), "localizador": evidence.item.locator,
            "fecha": evidence.date, "corte": evidence.cut, "cobertura": evidence.coverage,
            "vigencia": "anterior" if evidence.previous else "del corte"}


def _local(report):
    latest = report.latest
    return {
        "fuente": report.source, "ambito": report.scope,
        "cobertura": latest[0].coverage if len(latest) == 1 else "conflicto",
        "ultimo_corte": [{"revision": r.revision, "fecha": r.date, "corte": r.cut,
                          "cobertura": r.coverage} for r in latest],
        "conflictos": [_ref(ref) for ref in report.conflicts],
        "evidencias": [{**_cite(e), "nombre": e.item.name, "texto": e.item.text}
                       for e in report.evidence],
    }


def _global(result):
    key = {"ambito": result.scope, "clave": result.key}
    question = result.question
    if question is None:
        return {**key, "estado": "asignacion_ambigua"}
    return {
        **key, "pregunta": question.text,
        "estado": result.status,
        "objetivo": question.goal,
        **({"fundamento_pregunta": [_cite(e) for e in result.dependencies]}
           if result.dependencies else {}),
        "tramos": [{
            "tipo": f.kind, "hallazgo": f.stage,
            **({"resultado": f.outcome, "evalua_objetivo": f.for_goal} if f.kind == "ensayo" else {}),
            "vigencia": "del corte" if f.current else "requiere nueva lectura",
            "citas": [_cite(e) for e in f.support],
        } for f in result.findings],
        "origenes_distintos": len({e.item.origin for f in result.findings for e in f.support}),
        "siguiente": None if result.status == "respaldado" else {
            "comprobacion": question.check, "puede_hacerla": question.owner},
    }


def reopen(request: Request, provider: Provider) -> dict:
    unavailable = {"estado": "no_disponible"}
    try:
        require_text(request.organization, request.audience, request.purpose)
        view = provider.open(request)
        if view.request != request or not view.token:
            return unavailable
        reports = sources(view.readings)
        result = {
            "estado": "preliminar",
            "alcance": "Fuentes y ámbitos de lectura autorizados. Cada cobertura es local.",
            "fuentes": [_local(report) for report in reports],
            "preguntas": [_global(s) for s in synthesize(reports, view.questions)],
        }
        if provider.current(request, view.token) is True:
            return result
    except Exception:
        # Provider failures may contain restricted data. Never forward diagnostics
        # or serve a cached result when the view cannot be confirmed.
        return unavailable
    return unavailable

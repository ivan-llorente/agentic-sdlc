"""One support task per turn, with the same evidence in both conditions."""
from dataclasses import dataclass
from itertools import permutations

from .application import Provider, Request, reopen


@dataclass(frozen=True)
class Case:
    scope: str
    first: str
    second: str


@dataclass(frozen=True)
class Turn:
    case: Case
    with_report: bool


CASES = (
    Case("Presupuestos", "portátil", "tableta"),
    Case("Pedidos", "móvil", "portátil"),
    Case("Facturas", "tableta", "móvil"),
)
SEQUENCES = tuple(
    (Turn(first, report_first), Turn(second, not report_first))
    for first, second in permutations(CASES, 2)
    for report_first in (False, True)
)


def prepare(turn: Turn, request: Request, provider: Provider) -> dict:
    """Reopen for every delivery. Never combine tasks or reuse an earlier view."""
    report = reopen(request, provider)
    case = turn.case
    sources = report.get("fuentes", [])
    questions = report.get("preguntas", [])
    if (not sources or any(s["ambito"] != case.scope for s in sources)
            or len(questions) != 1 or questions[0]["ambito"] != case.scope
            or questions[0]["clave"] != "continuidad" or "tramos" not in questions[0]):
        return {"estado": "no_disponible"}

    material = {
        "consulta": (
            f"Uso {case.scope} en la web, versión 8.4. Guardé un borrador en mi {case.first} "
            f"y ahora uso mi {case.second} con la misma cuenta. ¿Puedo seguir con el mismo borrador?"
        ),
        "tarea": (
            "Responde a la persona. Explica qué puedes prometer y con qué límites. "
            "Cita las fuentes que apoyan cada afirmación e indica qué comprobarías."
        ),
        "alcance": report["alcance"],
        "fuentes": sources,
    }
    if turn.with_report:
        material["informe"] = questions[0]
    return material

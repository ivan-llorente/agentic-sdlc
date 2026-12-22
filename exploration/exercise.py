"""Generate one participant handout from the local synthetic support fixtures."""
from dataclasses import replace
import sys

from .comparison import SEQUENCES, prepare
from .domain import Item, Link, Reading
from .example import API, DRAFT, EDITOR, GUIDE, SUPPORT, ref
from .synthetic import Grant, Mandate, Synthetic


def fixture(case):
    scope = case.scope
    guide, editor, api = (replace(r, scope=scope) for r in (GUIDE, EDITOR, API))
    recovered = scope == "Facturas"
    observation = (
        f"Abrimos la misma cuenta en otro dispositivo ({case.second}). "
        "Coincidieron el identificador y el contenido."
        if recovered else
        "El servidor confirmó la escritura en la cuenta. El ensayo terminó en el primer dispositivo."
    )
    trial = Reading("Laboratorio", scope, "12", 4, "2026-03-04", "completa", (
        Item("sesión", "Sesión de prueba",
             f"Web 8.4. Guardamos un borrador de {scope} en el primer dispositivo "
             f"({case.first}). {observation}",
             "Acta §4", "laboratorio"),))
    # The host supplies the interpretation and grants separately from the evidence.
    links = tuple(replace(link, refs=tuple(replace(r, scope=scope) for r in link.refs))
                  for link in DRAFT.links)
    finding = ("Se recuperó el mismo borrador en el segundo dispositivo." if recovered else
               "Se verificó la escritura remota, sin comprobar la recuperación.")
    question = replace(
        DRAFT, scope=scope,
        goal=f"Recuperar el mismo borrador de {scope} con la misma cuenta "
             f"de {case.first} a {case.second} en la web 8.4",
        links=links + (Link((ref(trial),), finding, "ensayo", "positivo", recovered),))
    grants = (
        Grant(SUPPORT, "Ayuda", scope, "3", 1, True, True),
        Grant(SUPPORT, "Web", scope, "84", 2, True, True),
        Grant(SUPPORT, "Borradores", scope, "27", 3, True, True),
        Grant(SUPPORT, "Laboratorio", scope, "12", 4, True, True),
    )
    return Synthetic((guide, editor, api, trial), (Mandate(SUPPORT, question),), grants)


def citation(item):
    return (f"{item['fuente']} · {item['ambito']} · {item['localizador']} · "
            f"{item['clave']} · rev. {item['revision']} · {item['fecha']} · "
            f"corte {item['corte']} · {item['cobertura']} · {item['vigencia']}")


def handout(material):
    lines = ["# Consulta ficticia de Soporte", "", material["consulta"], "",
             material["tarea"], "", "## Fuentes", "", material["alcance"]]
    for source in material["fuentes"]:
        lines.extend(("", f"### {source['fuente']} · {source['ambito']}"))
        for last in source["ultimo_corte"]:
            lines.append(f"Última lectura {last['fecha']} · corte {last['corte']} · "
                         f"rev. {last['revision']} · {last['cobertura']}")
        for item in source["evidencias"]:
            lines.extend(("", item["texto"], f"- {citation(item)}"))

    if "informe" in material:
        report = material["informe"]
        lines.extend(("", "## Informe preliminar", "", report["pregunta"],
                      f"{report['objetivo']} · {report['estado']}",
                      f"Orígenes distintos · {report['origenes_distintos']}"))
        for stage in report["tramos"]:
            lines.extend(("", f"{stage['tipo'].capitalize()} · {stage['vigencia']}",
                          stage["hallazgo"]))
            if stage["tipo"] == "ensayo":
                target = "sí" if stage["evalua_objetivo"] else "no"
                lines.append(f"Resultado {stage['resultado']} · ¿Evalúa el objetivo? {target}")
            lines.extend(f"- {citation(item)}" for item in stage["citas"])
        if step := report["siguiente"]:
            lines.extend(("", "### Próxima comprobación", step["comprobacion"],
                          step["puede_hacerla"]))
    return "\n".join(lines)


def main(args):
    if (len(args) != 2 or args[0] not in {str(n) for n in range(1, len(SEQUENCES) + 1)}
            or args[1] not in ("1", "2")):
        print("Uso · python3 -B -m exploration.exercise FILA TURNO", file=sys.stderr)
        return 2
    turn = SEQUENCES[int(args[0]) - 1][int(args[1]) - 1]
    material = prepare(turn, SUPPORT, fixture(turn.case))
    if material.get("estado") == "no_disponible":
        print("no_disponible")
        return 1
    print(handout(material))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

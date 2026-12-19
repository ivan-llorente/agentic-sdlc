"""Read and verify a single impact packet. Only the server follows relationships."""
import json
import re
from textwrap import wrap
from unicodedata import east_asian_width
from urllib.parse import urlencode

from batch_command import error, identifier
from readings_command import PROTOCOL_ERRORS, counter, text
from references_command import component, stamp, validate_pointer, version


def arguments(commands):
    near = commands.add_parser("around", help="Follow visible connections from an item UUID")
    near.add_argument("id")
    near.add_argument("--depth", type=int, choices=(1, 2, 3), default=1)
    near.add_argument("--direction", choices=("in", "out", "both"), default="both")
    near.add_argument("--field", action="append", default=[], help="Relation or reference field, repeatable")
    near.add_argument("--text", action="store_true", help="Evidence in blocks instead of JSON")


def check_identity(item, version_limit, extra):
    expected = {"id", "title", "source", "version", "type", "revision"} | extra
    if "key" in item:
        expected.update(("key", "repository"))
        if (not isinstance(item["key"], dict) or not all(text(k) and component(v) for k, v in item["key"].items())
                or item["repository"] is not None and not text(item["repository"])):
            raise ValueError()
    if "reading" in item:
        expected.update(("reading", "producer", "source_revision", "received_at"))
        if (not identifier(item["reading"]) or not stamp(item["received_at"]) or "key" not in item
                or not all(text(item[k]) for k in ("producer", "source_revision", "repository"))):
            raise ValueError()
    if (set(item) != expected or not identifier(item["id"]) or not version(item["revision"])
            or item["revision"] < 2 or not version(item["version"]) or item["version"] > version_limit
            or not all(text(item[k]) for k in ("title", "source", "type"))):
        raise ValueError()


def check_context(context, key):
    # The catalog may put a context field outside the identity. Compare only shared fields.
    if any(key[k] != context[k] for k in key.keys() & context.keys()):
        raise ValueError()


def endpoints(step, items, result):
    """Check evidence and return an identity plus the two endpoints in traversal order."""
    base = {"origin", "field", "distance", "direction"}
    src, dst = step["origin"], step.get("target")
    source = items[src]
    if "link" in step:
        link = step["link"]
        if (set(step) != base | {"link", "target"} or dst not in items
                or set(link) != {"id", "source", "version", "revision", "label"}
                or not identifier(link["id"]) or not text(link["source"]) or not text(link["label"])
                or not version(link["revision"]) or link["revision"] < 2
                or not version(link["version"]) or link["version"] > result["version"]):
            raise ValueError()
        key = (link["id"],)
    else:
        p = step["reference"]
        validate_pointer(source, p)
        if ("reading" not in source or p["field"] != step["field"]
                or set(step) != base | {"reference"} | ({"target"} if "target" in p else set())):
            raise ValueError()
        check_context(p["context"], source["key"])
        if p["by"] == "key":
            check_context(p["context"], p["literal"].get("key", {}))
        if p["status"] == "resolved":
            target = items[dst]
            if (any(p["target"][k] != target[k] for k in ("id", "revision", "source"))
                    or target["type"] != p["literal"]["type"] or "key" not in target
                    or target["repository"] != p["repository"]):
                raise ValueError()
            check_context(p["context"], target["key"])
            if p["by"] == "key":
                wanted = p["literal"].get("key", {})
                if target["key"] != wanted or any(type(v) != type(wanted[k]) for k,v in target["key"].items()):
                    raise ValueError()
        elif p["status"] == "external":
            dst = (p["repository"], p["literal"]["system"], p["literal"]["id"])
        elif step["direction"] != "out":
            raise ValueError()
        key = (src, step["field"], p["position"])
    return (key, src, dst) if step["direction"] == "out" else (key, dst, src)


def validate(result, project, args):
    if (set(result) != {"schema", "project", "id", "depth", "direction", "fields", "version", "items", "steps"}
            or type(result["schema"]) is not int or result["schema"] != 2 or result["project"] != project
            or result["id"] != args.id or not version(result["version"])
            or result["direction"] != args.direction or result["fields"] != args.field
            or type(result["depth"]) is not int or result["depth"] != args.depth
            or not isinstance(result["items"], list) or not 1 <= len(result["items"]) <= 128
            or not isinstance(result["steps"], list) or len(result["steps"]) > 256):
        raise ValueError()
    items = {}
    for item in result["items"]:
        check_identity(item, result["version"], {"distance"})
        if not counter(item["distance"]) or item["distance"] > result["depth"]:
            raise ValueError()
        if item["id"] in items:
            raise ValueError()
        items[item["id"]] = item
    reached = {args.id: 0}
    seen = set()
    distance = 0
    for step in result["steps"]:
        if (not version(step["distance"]) or not distance <= step["distance"] <= args.depth
                or step["direction"] not in ("in","out") or args.direction not in ("both",step["direction"])
                or not text(step["field"]) or args.field and step["field"] not in args.field):
            raise ValueError()
        distance = step["distance"]
        key, start, end = endpoints(step, items, result)
        if key in seen or reached.get(start) != distance - 1:
            raise ValueError()
        seen.add(key)
        if end is not None:
            reached.setdefault(end, distance)
    if (len(reached) > 128 or [(k,v["distance"]) for k,v in items.items()] !=
            [(k,d) for k,d in reached.items() if isinstance(k,str)]):
        raise ValueError()
    return items


def narrow(line):
    safe = "".join(c if c.isprintable() else repr(c)[1:-1] for c in line)
    for part in wrap(safe, 40, subsequent_indent="  ", break_on_hyphens=False) or [""]:
        fragment, width = "", 0
        for c in part:
            size = 2 if east_asian_width(c) in ("W", "F") else 1
            if width + size > 40:
                yield fragment
                fragment, width = "  ", 2
            fragment += c
            width += size
        yield fragment


def summary(result, items):
    names = {"out":"Saliente", "in":"Entrante", "both":"Ambos sentidos"}
    root = items[result["id"]]
    depth = result["depth"]
    lines = [f'{root["title"]} · rev. {root["revision"]}', "Fuente · "+root["source"],
             f'{names[result["direction"]]} · {depth} salto'+("s" if depth != 1 else ""),
             "Campos · "+(", ".join(result["fields"]) or "todos"), "Proyecto · "+result["project"]]
    if not result["steps"]:
        lines += ["", "Sin conexiones visibles en este alcance.", "Puede existir otro impacto."]
    for edge in result["steps"]:
        origin = items[edge["origin"]]
        dest = items.get(edge.get("target"))
        outbound = edge["direction"] == "out"
        lines += ["", f'Salto {edge["distance"]} · {names[edge["direction"]]}']
        if "link" in edge:
            link = edge["link"]
            lines += [f'{origin["title"]} {link["label"]} {dest["title"]}', "Vínculo · "+link["source"]]
        else:
            p = edge["reference"]
            label = {"resolved":"Resuelta","unresolved":"Pendiente","ambiguous":"Ambigua","external":"Trabajo externo"}
            lines += [f'{origin["title"]} · {p["field"]}[{p["position"]}]',
                      label[p["status"]]+(" · "+dest["title"] if dest else ""),
                      "Cita · "+json.dumps(p["literal"],ensure_ascii=False),
                      "Repositorio · "+origin["repository"],"Lectura · "+origin["source_revision"],
                      "Fuente · "+origin["source"]]
            lines.extend(f'{k} = {v}' for k,v in p["context"].items())
        other = dest if outbound else origin
        if other:
            lines += [f'Ficha · {other["source"]} · rev. {other["revision"]}',other["id"]]
    lines += ["", "Fin del alcance solicitado"]
    return "\n".join(part for line in lines for part in narrow(line))


def run(args, conn, headers, project, unique):
    try:
        if (not identifier(args.id) or len(args.field)>32 or len(args.field)!=len(set(args.field))
                or not all(re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", field) for field in args.field)):
            raise ValueError()
    except ValueError:
        return error("Comprueba el UUID y los campos indicados.")
    query = dict(id=args.id, depth=args.depth, direction=args.direction)
    if args.field:
        query["fields"] = ",".join(args.field)
    try:
        conn.request("GET", "/v2/around?"+urlencode(query), headers=headers)
        response = conn.getresponse()
        if response.status == 422:
            return error("Se superó el límite local. Acota el recorrido o prueba solo salientes (--direction out). "
                         "Si necesitas entradas en un proyecto grande, revisa la capacidad del servicio.", 1)
        if response.status in (400,401,403,404):
            return error("Consulta no disponible. Comprueba ficha, campos, acceso y versión.")
        if response.status != 200:
            raise OSError()
        result = json.loads(response.read(), object_pairs_hook=unique)
        items = validate(result, project, args)
        output = summary(result, items) if args.text else json.dumps(result, indent=2, allow_nan=False)
    except PROTOCOL_ERRORS:
        return error("No se pudo verificar el recorrido. Repite la consulta.",1)
    print(output)
    return 0

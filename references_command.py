"""Read-only terminal adapter for outbound observations, safe for narrow displays."""
from datetime import datetime
import json
from textwrap import wrap

from batch_command import error, identifier
from readings_command import PROTOCOL_ERRORS, counter, text


def version(value):
    return counter(value) and value > 0


def stamp(value):
    return text(value) and datetime.fromisoformat(value).utcoffset() is not None


def component(value):
    return (type(value) is bool or (type(value) is int and abs(value) < 2**53)
            or (text(value) and len(value) <= 500 and "\0" not in value))


def validate(result, project, subject):
    if (set(result) != {"project", "schema", "origin", "references"}
            or result["project"] != project or type(result["schema"]) is not int or result["schema"] != 2):
        raise ValueError()
    item = result["origin"]
    rows = result["references"]
    strings = {"source", "title", "repository", "source_revision", "producer", "type"}
    if (set(item) != strings | {"id", "revision", "version", "reading", "received_at"}
            or not all(text(item[k]) for k in strings)
            or item["id"] != subject or not identifier(item["reading"])
            or not version(item["revision"]) or item["revision"] < 2 or not version(item["version"]) or not stamp(item["received_at"])
            or not isinstance(rows, list) or len(rows) > 128):
        raise ValueError()
    positions = {}
    for row in rows:
        validate_pointer(item, row)
        if row["position"] != positions.get(row["field"], 0) + 1:
            raise ValueError()
        positions[row["field"]] = row["position"]


def validate_declaration(item, row):
    mode = row["by"]
    if (mode not in ("name", "key", "work", "revision")
            or row["repository"] not in (None, item["repository"])
            or (mode == "work" and (row["repository"] != item["repository"] or row["context"]))
            or not text(row["field"]) or not version(row["position"])
            or row["position"] > 128
            or not isinstance(row["context"], dict)
            or not all(text(k) and text(v) for k, v in row["context"].items())):
        raise ValueError()
    literal = row["literal"]
    if not isinstance(literal, dict):
        raise ValueError()
    if mode == "work":
        if set(literal) != {"system", "id"} or not all(text(v) for v in literal.values()):
            raise ValueError()
    elif not text(literal["type"]):
        raise ValueError()
    elif mode == "name":
        if set(literal) != {"type", "name"} or not text(literal["name"]):
            raise ValueError()
    elif mode == "revision":
        if (set(literal) != {"type", "id", "revision"} or not identifier(literal["id"])
                or not version(literal["revision"]) or literal["revision"] < 2):
            raise ValueError()
    elif not ((set(literal) == {"type", "single"} and literal["single"] is True)
              or (set(literal) == {"type", "key"} and isinstance(literal["key"], dict) and literal["key"]
                  and all(text(k) and component(v) for k, v in literal["key"].items()))):
        raise ValueError()


def validate_pointer(item, row):
    mode = row["by"]
    status = row["status"]
    if (set(row) != {"field", "position", "by", "status", "direction", "literal", "repository", "context"}
            | ({"target"} if status == "resolved" else set())
            or status not in ("unresolved", "resolved", "ambiguous", "external")
            or row["direction"] != "out"
            or (status == "external") != (mode == "work")
            or (status == "ambiguous" and mode != "name")):
        raise ValueError()
    validate_declaration(item, row)
    literal = row["literal"]
    if status == "resolved":
        target = row["target"]
        if (set(target) != {"id", "revision", "source", "changed"} or not identifier(target["id"])
                or not version(target["revision"]) or target["revision"] < 2
                or not text(target["source"]) or not stamp(target["changed"])
                or (mode == "revision" and any(literal[k] != target[k] for k in ("id", "revision")))):
            raise ValueError()


def summary(result):
    item = result["origin"]
    lines = [f'{item["title"]} · rev. {item["revision"]}', "Ámbito · " + item["repository"],
             f'Fuente · {item["source"]} · {item["source_revision"]} · {item["producer"]}',
             "Registro · " + item["received_at"], ""]
    if not result["references"]:
        lines.append("Sin referencias declaradas en esta lectura.")
    labels = {"resolved": "Resuelta", "ambiguous": "Ambigua", "unresolved": "Pendiente", "external": "Trabajo externo"}
    for row in result["references"]:
        literal = row["literal"]
        label = labels[row["status"]]
        if row["by"] == "revision":
            label = "Cita histórica · " + label
        lines.append(f'{label} · {row["field"]}[{row["position"]}]')
        if row["status"] == "unresolved":
            lines.append("  Sin destino visible")
        if row["repository"] is None:
            lines.append("  Ámbito · organización")
        if row["by"] == "work":
            lines.append(f'  {literal["system"]} · {literal["id"]}')
        elif row["by"] == "name":
            lines.append(f'  {literal["type"]} · {literal["name"]}')
        elif row["by"] == "revision":
            lines.extend([f'  {literal["type"]} · rev. {literal["revision"]}', "  " + literal["id"]])
        else:
            key = json.dumps(literal["key"], ensure_ascii=False) if "key" in literal else "única"
            lines.append(f'  {literal["type"]} · {key}')
        lines.extend(f"  {k} = {v}" for k, v in row["context"].items())
        if row["status"] == "resolved":
            dest = row["target"]
            lines.extend(["  " + dest["id"], f'  rev. {dest["revision"]} · {dest["source"]}', "  " + dest["changed"]])
    output = []
    for line in lines:
        escaped = "".join(c if c.isprintable() else repr(c)[1:-1] for c in line)
        output.extend(wrap(escaped, 40, subsequent_indent="  ", break_on_hyphens=False) or [""])
    return "\n".join(output)


def run(args, conn, headers, project, unique):
    try:
        if not identifier(args.id):
            raise ValueError()
    except ValueError:
        return error("Se requiere el UUID de una ficha de lectura técnica.")
    try:
        conn.request("GET", "/v2/references?id=" + args.id, headers=headers)
        response = conn.getresponse()
        if response.status in (400, 401, 403, 404):
            return error("Lectura no disponible. Comprueba ficha, acceso y versión del servicio.")
        if response.status != 200:
            raise OSError()
        result = json.loads(response.read(), object_pairs_hook=unique)
        validate(result, project, args.id)
        output = summary(result) if args.text else json.dumps(result, indent=2, allow_nan=False)
    except PROTOCOL_ERRORS:
        return error("No se pudieron comprobar las referencias. Repite la consulta.", 1)
    print(output)
    return 0

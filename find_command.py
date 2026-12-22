"""Structured, read-only population selection. The service owns catalog and visibility rules."""
import json
import sys

from around_command import check_identity, check_context, narrow
from batch_command import error, identifier
from readings_command import PROTOCOL_ERRORS, check_result, text
from references_command import component, validate_declaration, version


def exact(a, b):
    # JSON's true and 1 are distinct, including in composite keys.
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


def validate_item(item, result):
    query = result["query"]
    extra = {"values", "declarations"}
    if "location" in item:
        extra.add("location")
        place = item["location"]
        if (set(place) != {"id", "revision", "field", "source"} or not identifier(place["id"])
                or not version(place["revision"]) or place["revision"] < 2 or not text(place["source"])
                or not text(item["values"][place["field"]])):
            raise ValueError()
    check_identity(item, result["version"], extra)
    values = item["values"]
    rows = item["declarations"]
    if (item["type"] not in query["types"]
            or "repositories" in query and item.get("repository") not in query["repositories"]
            or not isinstance(values, dict) or not all(text(k) and component(v) for k, v in values.items())
            or not all(exact(values[k], v) for k, v in item.get("key", {}).items())
            or not isinstance(rows, list) or len(rows) > 128 or rows and "reading" not in item):
        raise ValueError()
    fields = {condition["field"] for condition in query.get("where", ())}
    about = query.get("about")
    positions = {}
    for row in rows:
        validate_declaration(item, row)
        field = row["field"]
        if (set(row) != {"field", "position", "by", "literal", "repository", "context"}
                or row["position"] <= positions.get(field, 0) or field in values
                or field not in fields and (not about or row["literal"].get("type") != about["type"])
                or any(values[k] != v for k, v in row["context"].items())):
            raise ValueError()
        positions[field] = row["position"]
        check_context(row["context"], row["literal"].get("key", {}))
    # Verify the cited evidence corresponds to the requested filters before printing any item.
    for condition in query.get("where", ()):
        field = condition["field"]
        if ("holds" in condition and not any(r["field"] == field and exact(r["literal"], condition["holds"])
                                            for r in rows)
                or "is" in condition and not exact(values[field], condition["is"])
                or "is_not" in condition and (type(values[field]) is not type(condition["is_not"])
                                             or exact(values[field], condition["is_not"]))
                or "set" in condition and field not in values and field not in positions
                or "not_set" in condition and (field in values or field in positions)):
            raise ValueError()
    if about:
        literals = [r["literal"] for r in rows if r["literal"].get("type") == about["type"]]
        if (not literals and not (about.get("none") or about.get("or_none"))
                or literals and (about.get("none") or "literal" in about and
                                 not any(exact(l, about["literal"]) for l in literals))):
            raise ValueError()


def validate(result, project, query):
    check_result(result, project, {"query", "version", "limit", "items", "more"})
    limit, rows = result["limit"], result["items"]
    if (not exact(result["query"], query) or not version(result["version"])
            or not version(limit) or limit > 100 or not exact(limit, query.get("limit", 20))
            or type(result["more"]) is not bool or not isinstance(rows, list)
            or len(rows) > limit or result["more"] and len(rows) != limit):
        raise ValueError()
    previous = ""
    for item in rows:
        validate_item(item, result)
        if item["id"] <= previous:
            raise ValueError()
        previous = item["id"]


def summary(result):
    query = result["query"]
    lines = []
    if result["more"]:
        lines += ["Hay más coincidencias. Acota filtros", "o aumenta limit hasta 100.", ""]
    n = len(result["items"])
    lines.append("1 coincidencia visible" if n == 1 else f"{n} coincidencias visibles")
    lines += ["Proyecto " + result["project"], "Tipos " + ", ".join(query["types"]),
              "Repositorios " + (", ".join(query["repositories"]) if "repositories" in query else "sin filtro")]
    if not n:
        lines += ["Sin fichas visibles con esos filtros.", "Comprueba el ámbito y las fuentes."]
    for item in result["items"]:
        scope = item.get("repository") or ("organización" if "key" in item else "sin ámbito declarado")
        lines += ["", item["title"], f'Tipo {item["type"]} · revisión {item["revision"]}', "Ámbito " + scope]
        for field in dict.fromkeys(c["field"] for c in query.get("where", ())):
            if field in item["values"]:
                lines.append(field + " = " + json.dumps(item["values"][field], ensure_ascii=False))
            elif not any(r["field"] == field for r in item["declarations"]):
                lines.append(field + " sin valor declarado")
        if "about" in query and not any(r["literal"].get("type") == query["about"]["type"]
                                        for r in item["declarations"]):
            lines.append("Sin declaración de " + query["about"]["type"])
        for row in item["declarations"]:
            literal = row["literal"]
            label = (literal["type"] + " · " + literal["name"] if "name" in literal
                     else json.dumps(literal, ensure_ascii=False))
            lines += [f'{row["field"]}[{row["position"]}] contiene', label]
            lines.extend(f"{k} = {v}" for k, v in row["context"].items())
        if item["declarations"]:
            lines += ["Referencia declarada", "Verificar destino con around"]
        lines.append("Fuente " + item["source"])
        if "reading" in item:
            lines.append(item["producer"] + " · " + item["source_revision"])
        if "location" in item:
            lines.append("Ubicación · " + item["location"]["source"])
        lines += ["UUID de origen", item["id"]]
    return "\n".join(part for line in lines for part in narrow(line))


def run(args, conn, headers, project, unique):
    try:
        body = sys.stdin.buffer.read(65537)
        if not 0 < len(body) <= 65536:
            raise ValueError()
        query = json.loads(body.decode("utf-8"), object_pairs_hook=unique)
        if not isinstance(query, dict) or not isinstance(query["types"], list) or not query["types"]:
            raise ValueError()
    except PROTOCOL_ERRORS:
        return error("Usa un objeto JSON con types de hasta 64 KiB.")
    try:
        conn.request("POST", "/v2/find", body, headers)
        response = conn.getresponse()
        if response.status in (401, 403):
            return error("Acceso denegado. Comprueba los permisos y la sesión.")
        if response.status in (400, 404):
            return error("Consulta inválida o no disponible. Revisa los filtros y la versión del catálogo.")
        if response.status != 200:
            raise OSError()
        result = json.loads(response.read(), object_pairs_hook=unique)
        validate(result, project, query)
        output = summary(result) if args.text else json.dumps(result, indent=2, allow_nan=False)
        output.encode("utf-8")
    except PROTOCOL_ERRORS:
        return error("No se pudo verificar la consulta. Revisa el servicio y repite.", 1)
    print(output)
    return 0

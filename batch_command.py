"""One explicit attempt. Only a verified receipt can attest to ingestion."""
from datetime import datetime
from http.client import HTTPException
import json
import sys
from uuid import UUID


REASONS = {
    "base_unavailable": "Revisa la clave, la vigencia y la ubicación de la ficha",
    "invalid_base": "Identificador o revisión de partida no válidos",
    "invalid_item": "Campos de propuesta no admitidos",
    "invalid_text": "Texto no válido",
    "sensitive_data": "Posibles datos sensibles",
    "undeclared_identity": "Tipo sin identidad declarada",
    "wrong_scope": "Ámbito incompatible",
    "duplicate_key": "Identidad repetida en el lote",
    "incomplete_key": "Clave incompleta",
    "invalid_key": "Clave no válida",
    "invalid_values": "Propiedades no admitidas por el catálogo",
    "invalid_reference": "Revisa las referencias y sus declaraciones",
    "empty_batch": "Lote vacío",
    "invalid_work": "Trabajo de origen no válido",
    "invalid_time": "Fecha de observación no válida",
    "invalid_envelope": "Metadatos no admitidos",
}


def identifier(value):
    return isinstance(value, str) and str(UUID(value)) == value


def rejection(detail, request):
    if detail in ({"error": "body"}, {"error": "invalid fields"}):
        return "Revisa el formato y el catálogo"
    if (not isinstance(detail, dict) or set(detail) != {"error", "reason", "position"}
            or detail["error"] != "batch_rejected"):
        raise ValueError()
    reason, pos = detail["reason"], detail["position"]
    message = REASONS[reason]
    envelope = {"invalid_envelope", "invalid_time", "invalid_work", "empty_batch"}
    if pos is None:
        if reason not in envelope | {"invalid_text", "sensitive_data"}:
            raise ValueError()
        if reason == "empty_batch" and request.get("items") != []:
            raise ValueError()
        return message
    if (reason in envelope or type(pos) is not int or not isinstance(request.get("items"), list)
            or not 1 <= pos <= len(request["items"]) or (reason == "duplicate_key" and pos == 1)):
        raise ValueError()
    return f"Elemento {pos} · {message}"


def validate(result, request, project):
    if (not isinstance(result, dict) or result.get("project") != project
            or set(result) != {"project", "schema", "receipt", "replayed"}
            or type(result.get("schema")) is not int or result["schema"] != 2
            or type(result.get("replayed")) is not bool):
        raise ValueError()
    receipt = result["receipt"]
    items = receipt["items"]
    if (set(receipt) != {"batch_id", "request_id", "version", "items", "received_at"}
            or not isinstance(request["request_id"], str) or type(request["version"]) is not int
            or not isinstance(request["items"], list)
            or not identifier(receipt["batch_id"]) or receipt["request_id"] != request["request_id"]
            or type(receipt["version"]) is not int or receipt["version"] != request["version"]
            or not isinstance(items, list) or not items or len(items) != len(request["items"])
            or datetime.fromisoformat(receipt["received_at"]).utcoffset() is None):
        raise ValueError()
    # Receipts identify new proposals, never the existing records under review.
    seen = {item["base"]["id"] for item in request["items"]
            if isinstance(item, dict) and isinstance(item.get("base"), dict)}
    for pos, item in enumerate(items, 1):
        if (set(item) != {"position", "revision", "id"}
                or type(item["position"]) is not int or item["position"] != pos
                or type(item["revision"]) is not int or item["revision"] != 1
                or not identifier(item["id"]) or item["id"] in seen):
            raise ValueError()
        seen.add(item["id"])


def error(message, status=2):
    print(message, file=sys.stderr)
    return status


def run(conn, headers, project, unique):
    try:
        body = sys.stdin.buffer.read(65537)
        request = json.loads(body.decode("utf-8"), object_pairs_hook=unique)
        if not isinstance(request, dict) or len(body) > 65536 or not request.get("request_id"):
            raise ValueError()
    except (ValueError, RecursionError):
        return error("Se requiere un objeto JSON UTF-8 de hasta 64 KiB con request_id. No se envió.")
    try:
        conn.request("POST", "/v2/batches", body, headers)
        response = conn.getresponse()
        result = json.loads(response.read(), object_pairs_hook=unique)
        if response.status == 409 and result == {"error": "stale or invalid transition"}:
            return error("Conflicto de envío o de catálogo. Comprueba el recibo original y la versión.")
        if (response.status, result) in ((401, {"error": "authorization"}), (403, {"error": "origin"}),
                                         (403, {"error": "reviewer"}), (404, {"error": "not found"})):
            return error("Operación no disponible. Comprueba el acceso y la versión del servicio.")
        if response.status == 400:
            return error(rejection(result, request) + ". Ninguna propuesta registrada.")
        if response.status != 200:
            raise OSError()
        validate(result, request, project)
    except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return error("Resultado desconocido. Repite el mismo envío con idéntico request_id.", 1)
    print(json.dumps(result, indent=2))
    return 0

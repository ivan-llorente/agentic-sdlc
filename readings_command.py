"""Loopback adapters for technical reads and authorized, full-set submissions."""
from datetime import datetime
from http.client import HTTPException
import json
import os
import re
import sys

from batch_command import error, identifier, rejection


FIELDS = {"id", "repository", "producer", "type", "source_revision", "received_at", "count", "generation"}
PROTOCOL_ERRORS = (OSError, HTTPException, ValueError, TypeError, KeyError, RecursionError, OverflowError)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def counter(value):
    return type(value) is int and 0 <= value < 2**53


def envelope(body, unique):
    if not 0 < len(body) <= 65536:
        raise ValueError()
    request = json.loads(body.decode("utf-8"), object_pairs_hook=unique)
    if (not isinstance(request, dict)
            or set(request) != {"version", "request_id", "producer", "repository", "source_revision", "items", "snapshot"}
            or not counter(request["version"]) or not request["version"]
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", request["request_id"])
            or not all(text(request[k]) for k in ("producer", "repository", "source_revision"))
            or not isinstance(request["items"], list)):
        raise ValueError()
    meta = request["snapshot"]
    if (not isinstance(meta, dict) or set(meta) - {"integration_generation"} != {"type", "complete", "count", "generation"}
            or not counter(meta.get("integration_generation", 1)) or not meta.get("integration_generation", 1)
            or not text(meta["type"]) or meta["complete"] is not True
            or not counter(meta["generation"]) or not counter(meta["count"])
            or meta["count"] != len(request["items"])):
        raise ValueError()
    return request


def check_mark(row, extra):
    if (not isinstance(row, dict) or set(row) != FIELDS | extra or not identifier(row["id"])
            or not all(text(row[k]) for k in ("producer", "repository", "type", "source_revision"))
            or not counter(row["generation"]) or not row["generation"] or not counter(row["count"])
            or datetime.fromisoformat(row["received_at"]).utcoffset() is None):
        raise ValueError()


def check_result(result, project, expected):
    if (not isinstance(result, dict) or set(result) != {"schema", "project"} | expected
            or result["project"] != project or type(result["schema"]) is not int or result["schema"] != 2):
        raise ValueError()


def validate_receipt(result, request, project):
    check_result(result, project, {"receipt", "replayed"})
    receipt, meta = result["receipt"], request["snapshot"]
    check_mark(receipt, {"version", "request_id"})
    same = ("version", "request_id", "producer", "repository", "source_revision")
    if (type(result["replayed"]) is not bool or not counter(receipt["version"])
            or any(receipt[k] != request[k] for k in same)
            or receipt["type"] != meta["type"] or receipt["count"] != meta["count"]
            or receipt["generation"] != meta["generation"] + 1):
        raise ValueError()


def validate_readings(result, project):
    check_result(result, project, {"readings"})
    rows = result["readings"]
    if not isinstance(rows, list):
        raise ValueError()
    ids, scopes = set(), set()
    for row in rows:
        check_mark(row, {"integrated"})
        scope = row["repository"], row["type"], row["producer"]
        if ((row["integrated"] is not None and not text(row["integrated"]))
                or row["id"] in ids or scope in scopes):
            raise ValueError()
        ids.add(row["id"])
        scopes.add(scope)


def readings(conn, headers, project, unique):
    try:
        conn.request("GET", "/v2/readings", headers=headers)
        response = conn.getresponse()
        if response.status in (401, 403, 404):
            return error("Lecturas inaccesibles. Comprueba el acceso y la versión del servicio.")
        if response.status != 200:
            raise OSError()
        result = json.loads(response.read(), object_pairs_hook=unique)
        validate_readings(result, project)
    except PROTOCOL_ERRORS:
        return error("No se pudieron comprobar las lecturas. Repite la consulta.", 1)
    print(json.dumps(result, indent=2))
    return 0


def rejected(result, request):
    reasons = {"invalid_generation": "Generación no válida",
               "invalid_derivation": "Revisa el tipo derivado y el ámbito",
               "incomplete_reading": "La lectura está incompleta"}
    if isinstance(result, dict) and result.get("reason") in reasons:
        reason = result["reason"]
        if result == dict(error="batch_rejected", reason=reason, position=None):
            return reasons[reason]
        raise ValueError()
    if isinstance(result, dict) and result.get("reason") in {"empty_batch", "invalid_time", "invalid_work",
                                                            "invalid_base", "base_unavailable", "undeclared_identity"}:
        raise ValueError()
    return rejection(result, request)


def snapshot(conn, project, unique):
    token = os.environ.get("SDLC_PRODUCER_TOKEN", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        return error("Falta una credencial de productor válida en SDLC_PRODUCER_TOKEN. No se envió.")
    try:
        body = sys.stdin.buffer.read(65537)
        request = envelope(body, unique)
    except PROTOCOL_ERRORS:
        return error("Comprueba el objeto JSON UTF-8, el recuento y la lectura completa (64 KiB). No se envió.")
    try:
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        conn.request("POST", "/v2/batches", body, headers)
        response = conn.getresponse()
        result = json.loads(response.read(), object_pairs_hook=unique)
        if response.status == 409 and result == {"error": "stale or invalid transition"}:
            return error("Conflicto. Concilia catálogo, generación y recibo original antes de continuar.")
        if response.status in (401, 403) and result in ({"error": "authorization"}, {"error": "reviewer"},
                                                       {"error": "origin"}, {"error": "producer"}):
            return error("Sin autorización de productor. Comprueba el permiso para este envío.")
        if response.status == 400:
            return error(rejected(result, request) + ". Lectura rechazada.")
        if response.status != 200:
            raise OSError()
        validate_receipt(result, request, project)
        output = json.dumps(result, indent=2)
        if token in output:
            raise ValueError()
    except PROTOCOL_ERRORS:
        return error("Resultado desconocido. Repite el mismo envío con idéntico request_id.", 1)
    print(output)
    return 0

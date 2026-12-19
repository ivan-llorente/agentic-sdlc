"""Public library boundary. Preparation never grants access, sends a request or writes a file."""
from dataclasses import dataclass
import hashlib
import json
import re
import subprocess

from contract_application import collect
from contract_domain import Practice
from openapi_reader import PinnedContracts, decode

TRANSLATOR = "openapi-json/1"


@dataclass(frozen=True)
class Prepared:
    report: bytes
    snapshot: bytes
    query: bytes


def _encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def parse_practice(profile, repository):
    if (set(profile) != {"schema", "practice", "repository", "producer", "sources", "translator", "sends", "reads"}
            or type(profile["schema"]) is not int or profile["schema"] != 1
            or profile["translator"] != TRANSLATOR or profile["repository"] != repository
            or not isinstance(profile["sources"], list)):
        raise ValueError("invalid profile")
    send, read = profile["sends"], profile["reads"]
    if (not isinstance(send, dict) or set(send) != {"type", "repository", "method", "path"}
            or not isinstance(read, dict) or set(read) != {"type", "limit"} or read["type"] != send["type"]):
        raise ValueError("invalid practice")
    return Practice(profile["practice"], profile["producer"], repository, tuple(profile["sources"]),
                    send["type"], send["repository"], send["method"], send["path"], read["limit"])


def _version(catalog, p, project):
    if (not isinstance(project, str) or not project.strip() or project != catalog["project"]
            or type(catalog["schema"]) is not int or catalog["schema"] != 2
            or type(catalog["version"]) is not int or not 1 <= catalog["version"] < 2**53
            or not all(catalog["capabilities"][flag] is True for flag in ("derived_readings", "find"))):
        raise ValueError("incompatible catalog")
    entry, = [c for c in catalog["concepts"] if c["id"] == p.kind]
    identity = entry["identity"]
    properties = {prop["id"]: prop for prop in entry["properties"]}
    required = {p.repo_field, p.method_field, p.path_field}
    if (entry["origin"] != "derived" or identity["practice"] != p.practice
            or identity["scope"] != "repository" or identity["repository_field"] != p.repo_field
            or identity.get("cardinality", "many") != "many"
            or identity["fields"] not in ([p.method_field, p.path_field], [p.path_field, p.method_field])
            or len(properties) != len(entry["properties"])
            or {k for k, prop in properties.items() if prop["required"] is not False} != required
            or any(properties[k]["required"] is not True or properties[k]["primitive"] != "string" for k in required)):
        raise ValueError("incompatible declaration")
    return catalog["version"]


def _item(p, doc, op):
    return dict(type=p.kind, title=op.title, source=f"{doc.source} · paths · {op.title}",
                values={p.repo_field:p.repository, p.method_field:op.method, p.path_field:op.path})


def prepare(root, profile, catalog, *, project, repository, revision, request_id, generation,
            previous_report=None, allow_empty=False, integration_generation=None) -> Prepared:
    """Inputs profile, catalog and previous_report are UTF-8 bytes from trusted configuration.

    Supply the report of the last accepted reading for a replacement. The operator
    must independently check the inventory and receipt before authorizing a send.
    """
    stage = "profile"
    try:
        config = decode(profile, 65536)
        p = parse_practice(config, repository)
        stage = "project and catalog"
        version = _version(decode(catalog, 4 * 1024 * 1024), p, project)
        stage = "intention and previous inventory"
        if (type(generation) is not int or not 0 <= generation < 2**53-1
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",request_id)):
            raise ValueError("invalid intention")
        # A smaller inventory would silently retire the rest of this producer's set.
        scope = dict(project=project, repository=repository, producer=p.producer, practice=p.practice,
                     translator=TRANSLATOR, sources=sorted(p.sources), sends=config["sends"])
        if generation:
            previous = decode(previous_report, 65536)
            if (previous["scope"] != scope or type(previous["generation"]) is not int
                    or previous["generation"] != generation-1):
                raise ValueError("incompatible previous inventory")
        elif previous_report is not None:
            raise ValueError("unexpected previous inventory")
        stage = "revision and coverage (including each empty source)"
        result = collect(p, revision, PinnedContracts(root), allow_empty=allow_empty)
        stage = "snapshot and transport limits"
        items = [_item(p,d,o) for d in result.documents for o in d.operations]
        spec = dict(type=p.kind, generation=generation, complete=True, count=len(items))
        if integration_generation is not None:
            if type(integration_generation) is not int or not 1 <= integration_generation < 2**53:
                raise ValueError("invalid integration generation")
            spec["integration_generation"] = integration_generation
        batch = _encode(dict(version=version, request_id=request_id, repository=repository, producer=p.producer,
                             source_revision=revision, items=items, snapshot=spec))
        if len(batch) > 65536:
            raise ValueError("replacement exceeds transport capacity")
        query = _encode(dict(types=[p.kind], repositories=[repository], limit=p.limit))
        report = _encode(dict(scope=scope, generation=generation, source_revision=revision,
                              request_id=request_id, version=version, profile_sha256=_digest(profile),
                              snapshot_sha256=_digest(batch), count=len(items), empty=not items,
                              empty_sources=[d.source for d in result.documents if not d.operations],
                              documents=[dict(source=d.source, sha256=d.digest, count=len(d.operations))
                                         for d in result.documents]))
        return Prepared(report, batch, query)
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError, OSError, subprocess.SubprocessError):
        # Never include imported values, paths or traces in user-facing diagnostics.
        raise ValueError(f"Preparation stopped. Check {stage}. No replacement.") from None

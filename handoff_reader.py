"""Loopback translations for current decisions. Return only the declared evidence."""
from hashlib import sha256
from http.client import HTTPConnection
import json
import re
from urllib.parse import urlencode

from batch_command import identifier
from contract_domain import Operation
from find_command import exact
from handoff_domain import Citation, Evidence, Observation, Selector
from openapi_reader import decode
from readings_command import check_result, text
from references_command import version
from sync_domain import Mark, Reading, State


def _citation(item, maximum):
    if (item["state"] != "confirmed" or not identifier(item["id"]) or not text(item["source"])
            or not version(item["revision"]) or item["revision"] < 2
            or not version(item["version"]) or item["version"] > maximum):
        raise ValueError()
    return Citation(item["id"], item["revision"], item["version"], item["source"])


def _observe(result, subject, project, maximum, fields, practices):
    def selector(item):
        values = item["values"]
        return Selector(project, item["type"], values[fields.repository],
                        Operation(values[fields.method], values[fields.path]), maximum)

    # The snapshot binds the requested selector even when no record is returned.
    requested = selector(subject)

    def matches(item):
        observed = selector(item)
        if not text(item["title"]) or observed != requested:
            raise ValueError()
        return observed

    if result in ({"status": "unresolved"}, {"status": "unresolved", "reason": "verify_location"}):
        return Observation("unresolved", requested)
    if result["status"] == "ambiguous":
        candidates = result["candidates"]
        if (set(result) != {"status", "candidates"} or not isinstance(candidates, list)
                or len({c["id"] for c in candidates}) != len(candidates) or len(candidates) < 2):
            raise ValueError()
        for candidate in candidates:
            matches(candidate)
            if not identifier(candidate["id"]):
                raise ValueError()
        return Observation("ambiguous", requested)

    item, links = result["item"], result["links"]
    observed = matches(item)
    root = _citation(item, maximum)
    if (set(result) != {"status", "item", "links"} or not isinstance(links, list)
            or result["status"] != ("linked" if links else "no_visible_links")
            or "reading" in item and not identifier(item["reading"]) or "location" in item):
        raise ValueError()
    relations = {p.relation: p.direction for p in practices}
    # A single project snapshot has one representation per visible object.
    # Check before filtering, including identifiers first seen on unrelated links.
    objects = {root.id: item}
    links_seen, evidence = set(), []
    for edge in links:
        link = _citation(edge, maximum)
        other = edge["other"]
        target = _citation(other, maximum)
        direction = edge["direction"]
        src, dst = (root, target) if direction == "out" else (target, root)
        if (target.id in links_seen or target.id in objects and not exact(objects[target.id], other)):
            raise ValueError()
        objects[target.id] = other
        if (link.id in links_seen or link.id in objects
                or direction not in ("in", "out") or not text(edge["type"])
                or (edge["src"], edge["dst"]) != (src.id, dst.id)
                or not version(edge["src_rev"]) or not version(edge["dst_rev"])
                or (edge["src_rev"], edge["dst_rev"]) != (src.revision, dst.revision)):
            raise ValueError()
        links_seen.add(link.id)
        if edge["type"] not in relations:
            continue
        if (direction != relations[edge["type"]] or other["type"] != "decision" or target.id == root.id
                or target.version != 1 or other["kind"] not in ("ADR", "PDR", "MD")
                or not text(other["title"]) or not text(other["body"])):
            raise ValueError()
        evidence.append(Evidence(edge["type"], direction, link, target, other["title"], other["body"]))
    return Observation("resolved", observed, root, item.get("reading"), tuple(evidence))


class _Loopback:
    routes = ()

    def __init__(self, project, port, token):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError()
        self.project, self.port, self.token = project, port, token

    def _request(self, path, body=None, snapshot=None):
        if path.partition("?")[0] not in self.routes:
            raise PermissionError()
        headers = {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"}
        if snapshot is not None:
            headers["X-Context-Snapshot"] = snapshot
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET" if body is None else "POST", "/v2/" + path, body, headers)
            response = conn.getresponse()
            if response.status in (401, 403):
                raise PermissionError()
            if response.status != 200:
                raise ValueError()
            maximum = 4 * 1024 * 1024
            data = decode(response.read(maximum + 1), maximum)
            if (data["project"] != self.project or type(data["schema"]) is not int or data["schema"] != 2):
                raise ValueError()
            return data
        finally:
            conn.close()


class ProjectReader(_Loopback):
    """The host needs its own credential for catalog and integration checks."""
    routes = ("catalog", "sync")

    def __init__(self, config, project):
        if (config["project"] != project
                or not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", config["token"])):
            raise ValueError()
        super().__init__(project, config["port"], config["token"])

    def catalog(self, profile, practices):
        catalog = self._request("catalog")
        fields = profile.operation
        kind, = [c for c in catalog["concepts"] if c["id"] == fields.type]
        props = {p["id"]: p for p in kind["properties"]}
        if (not version(catalog["version"]) or len(props) != len(kind["properties"])
                or any(props[k]["primitive"] != "string" for k in (fields.repository, fields.method, fields.path))
                or profile.producer and kind.get("origin") != "derived"):
            raise ValueError()
        if "identity" in kind:
            identity = kind["identity"]
            if identity["scope"] != "repository" or identity["repository_field"] != fields.repository:
                raise ValueError()
        for p in practices:
            rel, = [r for r in catalog["relations"] if r["id"] == p.relation]
            pair = ("decision", fields.type)
            if (rel["origin"], rel["target"]) != (pair if p.direction == "in" else pair[::-1]):
                raise ValueError()
        return catalog["version"]

    def marks(self, profile):
        scope = dict(repository=profile.repository, producer=profile.producer, type=profile.operation.type)
        data = self._request("sync?" + urlencode(scope))
        check_result(data, self.project, {"scope", "integration", "reading"})
        integration, reading = data["integration"], data["reading"]
        if data["scope"] != scope or reading is not None and not identifier(reading["id"]):
            raise ValueError()
        return State(None if integration is None else Mark(**integration),
                     None if reading is None else Reading(**reading))


def _query(task, profile):
    subjects = [dict(type=profile.operation.type, values=profile.operation.values(task))]
    return subjects, json.dumps(dict(subjects=subjects)).encode()


def _prepare(reader, body):
    first = reader._request("context", body)
    check_result(first, reader.project, {"snapshot"})
    snapshot = first["snapshot"]
    if not re.fullmatch(r"[0-9a-f]{64}", snapshot):
        raise ValueError()
    return snapshot


def _read_context(reader, task, profile, practices):
    subjects, body = _query(task, profile)
    snapshot = _prepare(reader, body)
    data = reader._request("context", body, snapshot)
    check_result(data, reader.project, {"version", "results", "depth", "snapshot"})
    packet = {key: data[key] for key in ("version", "results", "depth")}
    raw = json.dumps([reader.project, subjects, packet], sort_keys=True, ensure_ascii=False, allow_nan=False)
    if (data["snapshot"] != snapshot or sha256(raw.encode()).hexdigest() != snapshot
            or not version(data["version"])
            or type(data["depth"]) is not int or data["depth"] != 1
            or not isinstance(data["results"], list)):
        raise ValueError()
    result, = data["results"]
    return _observe(result, subjects[0], data["project"], data["version"], profile.operation, practices), snapshot


class LocalReader(ProjectReader):
    routes = ProjectReader.routes + ("context",)

    def observe(self, task, profile, practices):
        observation, _ = _read_context(self, task, profile, practices)
        return observation


class RestrictedContext(_Loopback):
    routes = ("context",)

    def __init__(self, project, port, token):
        if type(token) is not str or not re.fullmatch(r"ctx\.[a-zA-Z0-9_-]{43}", token):
            raise ValueError()
        super().__init__(project, port, token)

    def read(self, task, profile, practices):
        return _read_context(self, task, profile, practices)

    def confirm(self, task, profile, snapshot):
        _, body = _query(task, profile)
        if _prepare(self, body) != snapshot:
            raise ValueError("context changed before delivery")

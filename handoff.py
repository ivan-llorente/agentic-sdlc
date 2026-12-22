"""Portable JSON boundary for a new session. The caller supplies its own trusted profile."""
from dataclasses import asdict
import json
from pathlib import Path
import sys

from contract_domain import Operation
from handoff_application import resume
from handoff_domain import Mapping, Practice, Profile, Task
from handoff_reader import LocalReader
from openapi_reader import decode
from readings_command import PROTOCOL_ERRORS


def _load(raw):
    data = decode(raw, 65536)
    schema = data.pop("schema")
    if type(schema) is not int or schema != 1:
        raise ValueError()
    return data


def _profile(raw):
    data = _load(raw)
    if not isinstance(data["practices"], list) or "producer" in data and data["producer"] is None:
        raise ValueError()
    data["operation"] = Mapping(**data["operation"])
    data["practices"] = tuple(Practice(**p) for p in data["practices"])
    return Profile(**data)


def parse_assignment(task: bytes, profile: bytes):
    job = _load(task)
    job["operation"] = Operation(**job["operation"])
    return Task(**job), _profile(profile)


def _report(task, role, profile, handoff):
    observation = handoff.observation
    marks = handoff.marks
    sync = dict(producer=profile.producer, difference=None)
    if marks is not None:
        sync.update(difference=marks.difference, integration=asdict(marks.integration) if marks.integration else None,
                    reading=asdict(marks.reading) if marks.reading else None)
        if sync["reading"]:
            del sync["reading"]["snapshot_sha256"]
    checks = []
    for check in handoff.checks:
        coverage = observation.status
        if observation.subject:
            coverage = "visible_links" if check.evidence else "no_visible_support"
        checks.append(dict(practice=asdict(check.practice), coverage=coverage, links=len(check.evidence),
                           untrusted_evidence=[asdict(item) for item in check.evidence]))
    return dict(schema=1, status=observation.status, task_id=task.id, project=task.project,
                repository=task.repository, role=role, activity=task.activity,
                operation=task.operation.title, type=profile.operation.type, catalog=handoff.version,
                subject=asdict(observation.subject) if observation.subject else None, reading=observation.reading,
                sync=sync, checks=checks, coverage="visible_confirmed_decision_links_one_hop",
                deployment="unverified")


def _read(path):
    with path.open("rb") as stream:
        return stream.read(65537)


def recover(directory, *, project, role, task: bytes, profile: bytes):
    """Use only the local client credential. On failure return a status without evidence."""
    try:
        job, policy = parse_assignment(task, profile)
        if project != job.project:
            raise ValueError()
        policy.select(job, role)
    except PROTOCOL_ERRORS:
        return {"status": "invalid_input"}
    try:
        config = decode(_read(Path(directory) / "client.json"), 65536)
        reader = LocalReader(config, project)
        if reader.token in json.dumps([asdict(job), asdict(policy), role]):
            return {"status": "invalid_input"}
        result = _report(job, role, policy, resume(job, policy, role, reader))
        if reader.token in json.dumps(result, allow_nan=False):
            raise ValueError()
        return result
    except PermissionError:
        return {"status": "denied"}
    except PROTOCOL_ERRORS:
        return {"status": "unverified"}


def arguments(commands):
    handoff = commands.add_parser("resume", help="Rebuild decision context from a task on stdin. Requires --project.")
    handoff.add_argument("--role", required=True)
    handoff.add_argument("--profile", required=True, type=Path)


def run(args):
    try:
        result = recover(args.data, project=args.project, role=args.role,
                         task=sys.stdin.buffer.read(65537), profile=_read(args.profile))
    except PROTOCOL_ERRORS:
        result = {"status": "invalid_input"}
    print(json.dumps(result, indent=2))
    return int(result["status"] in ("invalid_input", "unverified", "denied"))

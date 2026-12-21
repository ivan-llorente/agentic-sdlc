"""Verify one fresh review.py result inside the trusted executor, before model delivery."""
from handoff import parse_assignment
from openapi_reader import decode
from review import COVERAGE, _fields, _number, citation, evidence
from review_domain import Action, Plan, Practice, ProfileMismatch, Review, Scope, verify_profile


_INVALID = (KeyError, ValueError, TypeError, RecursionError)
_ERRORS = ("denied", "invalid_input", "profile_mismatch", "unverified")


def parse_review(task, profile, project, repository, role, commit, profile_sha256):
    if type(profile) is not bytes or len(profile) > 65536:
        raise ValueError()
    verify_profile(profile, profile_sha256)
    job, policy = parse_assignment(task, profile)
    if (job.project, job.repository) != (project, repository):
        raise ValueError()
    selected = policy.select(job, role)
    scope = Scope(project, repository, job.id, job.activity, job.operation.title,
                  policy.operation.type, role, policy.producer)
    return job, policy, Review(scope, tuple(Practice(**vars(p)) for p in selected), commit)


def _action(item):
    _fields(item, "action", "practice", "untrusted_evidence")
    items = item["untrusted_evidence"]
    if not isinstance(items, list):
        raise ValueError()
    return Action(Practice(**item["practice"]), item["action"], tuple(evidence(e) for e in items))


def _verify(packet, review, profile):
    scope_fields = vars(review.scope)
    _fields(packet, "schema", "status", "profile_sha256", "commit", "coverage", "deployment",
            *scope_fields, "revision", "resolution", "catalog", "subject", "checks")
    if (type(packet["schema"]) is not int or packet["schema"] != 2 or packet["status"] != "planned"
            or packet["coverage"] != COVERAGE or packet["deployment"] != "unverified"
            or not isinstance(packet["checks"], list) or len(packet["checks"]) != len(review.practices)):
        raise ValueError()
    # Both the independent assignment and the response must match the same bytes.
    verify_profile(profile, packet["profile_sha256"])
    scope = Scope(**{name: packet[name] for name in scope_fields})
    subject = citation(packet["subject"]) if packet["subject"] is not None else None
    plan = Plan(packet["revision"], packet["resolution"], _number(packet["catalog"]), subject,
                tuple(_action(c) for c in packet["checks"]))
    plan.require_for(review, scope, packet["commit"])


def consume(*, task: bytes, profile: bytes, project: str, repository: str, role: str, commit: str,
            profile_sha256: str, stdout: bytes, returncode: int, stderr: bytes) -> dict:
    """Supply the assignment independently. Never forward raw output or replay a prior call."""
    try:
        _, _, review = parse_review(task, profile, project, repository, role, commit, profile_sha256)
    except ProfileMismatch:
        return {"status": "profile_mismatch"}
    except _INVALID:
        return {"status": "invalid_input"}

    try:
        if type(returncode) is not int or type(stderr) is not bytes or stderr:
            raise ValueError()
        packet = decode(stdout, 4 * 1024 * 1024)
        if returncode == 1 and set(packet) == {"status"} and packet["status"] in _ERRORS:
            return {"status": packet["status"]}
        if returncode != 0:
            raise ValueError()
        _verify(packet, review, profile)
        return packet
    except ProfileMismatch:
        return {"status": "profile_mismatch"}
    except _INVALID:
        return {"status": "unverified"}

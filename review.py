"""Local review step. Only the public resume command sees the client configuration."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import UUID

from review_application import prepare
from review_domain import (Check, Citation, Context, Evidence, Practice, ProfileMismatch,
                           Reading, Review, Scope, verify_profile)


HERE = Path(__file__).resolve().parent
ERRORS = (OSError, KeyError, TypeError, ValueError, RecursionError, subprocess.SubprocessError)
COVERAGE = "visible_confirmed_decision_links_one_hop"


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


def _document(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(obj, dict) or type(obj["schema"]) is not int or obj["schema"] != 1:
        raise ValueError()
    return obj


def _fields(obj, *names):
    if not isinstance(obj, dict) or set(obj) != set(names):
        raise ValueError()


def _number(n, start=1):
    if type(n) is not int or not start <= n < 2**53:
        raise ValueError()
    return n


def _id(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError()
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError()
    value.encode("utf-8")  # JSON escapes can otherwise introduce an unpaired surrogate.
    return value


def _marks(sync):
    producer = sync["producer"]
    if producer is None:
        _fields(sync, "producer", "difference")
        if sync["difference"] is not None:
            raise ValueError()
        return None, None
    _fields(sync, "producer", "difference", "integration", "reading")
    integration, reading = sync["integration"], sync["reading"]
    if integration is not None:
        _fields(integration, "source_revision", "generation")
        _number(integration["generation"])
        integration = _text(integration["source_revision"])
    if reading is not None:
        _fields(reading, "source_revision", "generation", "id", "count")
        _number(reading["generation"])
        reading = Reading(_id(reading["id"]), _text(reading["source_revision"]), _number(reading["count"], 0))
    difference = None if reading is None or integration is None else reading.source_revision != integration
    if sync["difference"] is not difference:
        raise ValueError()
    return integration, reading


def citation(data):
    ref = Citation(**data)
    _id(ref.id)
    _text(ref.source)
    return ref


def evidence(item):
    _fields(item, "relation", "direction", "link", "decision", "title", "body")
    return Evidence(item["relation"], item["direction"], citation(item["link"]),
                    citation(item["decision"]), _text(item["title"]), _text(item["body"]))


def _context(packet):
    _fields(packet, "schema", "status", "task_id", "project", "repository", "role", "activity",
            "operation", "type", "catalog", "subject", "reading", "sync", "checks", "coverage", "deployment")
    if packet["coverage"] != COVERAGE or packet["deployment"] != "unverified":
        raise ValueError()
    catalog = _number(packet["catalog"])
    scope = Scope(packet["project"], packet["repository"], packet["task_id"], packet["activity"],
                  packet["operation"], packet["type"], packet["role"], packet["sync"]["producer"])

    subject = citation(packet["subject"]) if packet["subject"] is not None else None
    if packet["reading"] is not None:
        _id(packet["reading"])
    integration, reading = _marks(packet["sync"])

    checks = []
    if not isinstance(packet["checks"], list):
        raise ValueError()
    for row in packet["checks"]:
        _fields(row, "practice", "coverage", "links", "untrusted_evidence")
        practice = Practice(**row["practice"])
        items = row["untrusted_evidence"]
        if not isinstance(items, list) or _number(row["links"], 0) != len(items):
            raise ValueError()
        coverage = ("visible_links" if items else "no_visible_support") if subject else packet["status"]
        if row["coverage"] != coverage:
            raise ValueError()
        checks.append(Check(practice, tuple(evidence(item) for item in items)))
    return Context(scope, catalog, packet["status"], subject, packet["reading"], integration, reading, tuple(checks))


class Terminal:
    def __init__(self, data, profile, task):
        self.data, self.profile, self.task = data, profile, task

    def read(self, review):
        scope = review.scope
        # Pass the exact bytes used for selection. Never reopen the caller's
        # mutable path or take the temporary directory from the checkout.
        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as profile:
                profile.write(self.profile)
            command = [sys.executable, "-B", "-E", "-s", "-S", HERE / "recall.py",
                       f"--data={self.data}", f"--project={scope.project}", "resume",
                       f"--role={scope.role}", f"--profile={profile.name}"]
            result = subprocess.run(command, input=self.task, cwd=HERE, capture_output=True, timeout=30)
        if result.returncode == 1 and not result.stderr:
            error = json.loads(result.stdout.decode("utf-8"), object_pairs_hook=_unique)
            if error == {"status": "denied"}:
                raise PermissionError()
            if error == {"status": "invalid_input"}:
                raise InvalidInput()
        if result.returncode or result.stderr:
            raise ValueError()
        return _context(_document(result.stdout))


class InvalidInput(ValueError):
    pass


def _request(args, raw):
    if not args.data.is_absolute() or not args.profile.is_absolute() or len(raw) > 65536:
        raise ValueError()
    task = _document(raw)
    with args.profile.open("rb") as stream:
        profile = stream.read(65537)
    if len(profile) > 65536:
        raise ValueError()
    expected = getattr(args, "profile_sha256", None)
    verified = verify_profile(profile, expected) if expected is not None else None
    policy = _document(profile)
    if any((d["project"], d["repository"]) != (args.project, args.repository) for d in (task, policy)):
        raise ValueError()
    operation = task["operation"]
    scope = Scope(args.project, args.repository, task["id"], task["activity"],
                  operation["method"] + " " + operation["path"], policy["operation"]["type"],
                  args.role, policy.get("producer"))
    practices = tuple(Practice(**p) for p in policy["practices"]
                      if p["role"] == scope.role and p["activity"] == scope.activity)
    return Review(scope, practices, args.commit), profile, verified


def render_plan(review, plan, verified):
    result = dict(schema=1, status="planned", commit=review.commit, coverage=COVERAGE,
                  deployment="unverified", **asdict(review.scope), **asdict(plan))
    if verified is not None:
        result.update(schema=2, profile_sha256=verified)
    return result


def run(args, raw):
    try:
        review, profile, verified = _request(args, raw)
    except ProfileMismatch:
        return {"status": "profile_mismatch"}
    except ERRORS:
        return {"status": "invalid_input"}
    try:
        plan = prepare(review, Terminal(args.data, profile, raw))
        return render_plan(review, plan, verified)
    except InvalidInput:
        return {"status": "invalid_input"}
    except PermissionError:
        return {"status": "denied"}
    except ERRORS:
        return {"status": "unverified"}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Default argparse diagnostics can echo caller-supplied values.
        raise InvalidInput()


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    for name in ("project", "repository", "role", "commit"):
        parser.add_argument("--" + name, required=True)
    for name in ("profile", "data"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--profile-sha256", action="append", metavar="HEX",
                        help="Require the assigned profile's SHA-256 (64 lowercase hex digits, once)")
    try:
        args = parser.parse_args()
        args.profile_sha256, = args.profile_sha256 or [None]
        return run(args, sys.stdin.buffer.read(65537))
    except (OSError, ValueError):
        return {"status": "invalid_input"}


if __name__ == "__main__":
    result = main()
    print(json.dumps(result))
    sys.exit(int(result["status"] != "planned"))

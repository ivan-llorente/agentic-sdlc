"""Bind a trusted host's assignment to a read-only, zero-argument terminal tool."""
from collections.abc import Callable
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys

from handoff import _read, _report
from handoff_application import restricted_handoff
from handoff_reader import ProjectReader, RestrictedContext
from openapi_reader import decode
from readings_command import PROTOCOL_ERRORS
from review import _context, render_plan
from review_consumer import consume, parse_review
from review_domain import ProfileMismatch, verify_profile


_CLIENT = Path(__file__).resolve().parent
_TIMEOUT = 40  # review.py gives its own terminal read 30 seconds.


def bind_review(*, task: bytes, profile: bytes, profile_path: Path, profile_sha256: str,
                project: str, repository: str, role: str, commit: str,
                data: Path) -> Callable[[], dict]:
    """Expose only the returned operation, after checking access on every use.

    The host supplies the original profile bytes and digest independently of
    the file that the installed client will open on each call.
    """
    def review_commit():
        if (type(task) is not bytes or type(profile) is not bytes
                or not all(type(s) is str for s in (project, repository, role, commit, profile_sha256))
                or not all(isinstance(p, Path) and p.is_absolute() for p in (data, profile_path))):
            return {"status": "invalid_input"}
        command = [sys.executable, "-B", "-E", "-s", "-S", _CLIENT / "review.py",
                   f"--data={data}", f"--profile={profile_path}", f"--profile-sha256={profile_sha256}",
                   f"--project={project}", f"--repository={repository}", f"--role={role}", f"--commit={commit}"]
        try:
            result = subprocess.run(command, input=task, cwd=_CLIENT, capture_output=True, timeout=_TIMEOUT)
        except (OSError, ValueError, subprocess.SubprocessError):
            return {"status": "unverified"}
        return consume(task=task, profile=profile, profile_sha256=profile_sha256, project=project,
                       repository=repository, role=role, commit=commit, stdout=result.stdout,
                       stderr=result.stderr, returncode=result.returncode)

    return review_commit


def bind_restricted_review(*, task: bytes, profile: bytes, profile_path: Path, profile_sha256: str,
                           project: str, repository: str, role: str, commit: str,
                           data: Path, context_token: str) -> Callable[[], dict]:
    """Keep both credentials inside the trusted host. Expose only the verified result."""
    def review_commit():
        if (type(task) is not bytes or type(profile) is not bytes or type(context_token) is not str
                or not all(type(s) is str for s in (project, repository, role, commit, profile_sha256))
                or not all(isinstance(p, Path) and p.is_absolute() for p in (data, profile_path))):
            return {"status": "invalid_input"}
        try:
            job, policy, review = parse_review(task, profile, project, repository, role, commit, profile_sha256)
            verify_profile(_read(profile_path), profile_sha256)
        except ProfileMismatch:
            return {"status": "profile_mismatch"}
        except PROTOCOL_ERRORS:
            return {"status": "invalid_input"}

        try:
            config = _read(data / "client.json")
            host = ProjectReader(decode(config, 65536), project)
            context = RestrictedContext(project, host.port, context_token)
            assignment = json.dumps([asdict(job), asdict(policy), role, commit, profile_sha256])
            if host.token in assignment or context.token in assignment:
                return {"status": "invalid_input"}
            with restricted_handoff(job, policy, role, commit, host, context) as reading:
                plan = _context(_report(job, role, policy, reading)).plan(review)
                packet = json.dumps(render_plan(review, plan, profile_sha256), allow_nan=False)
                if host.token in packet or context.token in packet:
                    raise ValueError()
                result = consume(task=task, profile=profile, profile_sha256=profile_sha256, project=project,
                                 repository=repository, role=role, commit=commit, stdout=packet.encode(),
                                 stderr=b"", returncode=0)
            verify_profile(_read(profile_path), profile_sha256)
            if _read(data / "client.json") != config:
                raise ValueError()
            return result
        except ProfileMismatch:
            return {"status": "profile_mismatch"}
        except PermissionError:
            return {"status": "denied"}
        except PROTOCOL_ERRORS:
            return {"status": "unverified"}

    return review_commit

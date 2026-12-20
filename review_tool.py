"""Bind a trusted host's assignment to a read-only, zero-argument terminal tool."""
from collections.abc import Callable
from pathlib import Path
import subprocess
import sys

from review_consumer import consume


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

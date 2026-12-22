"""Private, local CI entry point. Never writes grants, logs requests or follows redirects."""
from dataclasses import dataclass
import hashlib
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode

from batch_command import identifier
from contract_producer import parse_practice, prepare
from openapi_reader import PinnedContracts, decode
from readings_command import check_result, validate_receipt
from sync_application import Conflict, Denied, Result, run
from sync_domain import Mark, Reading, State, commit_id


_ERRORS = (KeyError, ValueError, TypeError, RecursionError, OverflowError, OSError, HTTPException,
           subprocess.SubprocessError)


def _encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _hash(data):
    return hashlib.sha256(data).hexdigest()


class _Branch(PinnedContracts):
    def __init__(self, root, branch):
        super().__init__(root)
        self.ref = "refs/heads/" + branch
        self._git("check-ref-format", self.ref)

    def tip(self):
        try:
            # Demand a direct local branch. Do not follow symbolic refs, HEAD or tags.
            raw = self._git("for-each-ref", "--count=1",
                            "--format=%(refname)%00%(symref)%00%(objecttype)%00%(objectname)", self.ref)
            ref, symbolic, kind, oid = raw.decode().rstrip("\n").split("\0")
            if ref == self.ref and not symbolic and kind == "commit" and commit_id(oid):
                return oid
        except _ERRORS:
            pass
        raise ValueError("unverified local branch")

    def descends_from(self, commit, previous):
        try:
            if (len(previous) != len(commit) or self._git("cat-file", "-t", previous) != b"commit\n"
                    or self._git("rev-parse", "--verify", previous + "^{commit}").strip().decode() != previous):
                return False
            self._git("merge-base", "--is-ancestor", previous, commit)
            return True
        except _ERRORS:
            return False


@dataclass(frozen=True, repr=False)
class Mainline:
    """Trusted configuration outside the service repository. Use a fresh call per delivery."""
    directory: Path
    project: str
    root: Path
    branch: str
    repository: str
    producer: str
    kind: str
    profile: bytes

    def record(self, commit, *, reviewer, source):
        """Operator only. Requires independent evidence of integration in the configured repository."""
        return self._run(commit, reviewer, record=True, source=source)

    def sync(self, commit, *, previous_report=None, producer_token=None, allow_empty=False):
        """Without a producer token, prepare for external inspection only."""
        return self._run(commit, producer_token, previous_report=previous_report, allow_empty=allow_empty)

    def _run(self, commit, token, *, record=False, **options):
        try:
            service = _Local(self, token, **options)
        except _ERRORS:
            return Result("verify_configuration", None)
        try:
            main = _Branch(self.root, self.branch)
        except _ERRORS:
            try:
                return Result("verify_main", service.state())
            except (ValueError, Denied, Conflict):
                return Result("verify_service", None)
        return run(main, service, commit, record=record, publish=not record and token is not None)


class _Local:
    def __init__(self, job, token, *, source=None, previous_report=None, allow_empty=False):
        self.job, self.token = job, token
        self.source, self.previous_report, self.allow_empty = source, previous_report, allow_empty
        self.scope = dict(repository=job.repository, producer=job.producer, type=job.kind)
        practice = parse_practice(decode(job.profile, 65536), job.repository)
        if (practice.producer, practice.kind) != (job.producer, job.kind):
            raise ValueError()
        config = decode((Path(job.directory) / "client.json").read_bytes(), 65536)
        self.port, self.client = config["port"], config["token"]
        if (type(job.project) is not str or not job.project.strip() or config["project"] != job.project
                or type(self.port) is not int or not 1 <= self.port <= 65535):
            raise ValueError()

    def _request(self, path, body=None):
        token = self.client if body is None else self.token
        if type(token) is not str or not re.fullmatch("[a-zA-Z0-9_-]{32,128}", token):
            raise Denied()
        if body is not None and (len(body) > 65536 or token.encode() in body or self.client.encode() in body):
            raise ValueError()
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET" if body is None else "POST", "/v2/" + path, body,
                               {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status in (401, 403):
                raise Denied()
            if response.status == 409:
                raise Conflict()
            if response.status != 200:
                raise ValueError()
            limit = 4 * 1024 * 1024 if path == "catalog" else 65536
            data = decode(response.read(limit + 1), limit)
            if (data["project"] != self.job.project or type(data["schema"]) is not int or data["schema"] != 2):
                raise ValueError()
            return data
        finally:
            connection.close()

    def state(self):
        try:
            data = self._request("sync?" + urlencode(self.scope))
            check_result(data, self.job.project, {"scope", "integration", "reading"})
            if data["scope"] != self.scope:
                raise ValueError()
            integration, reading = data["integration"], data["reading"]
            if reading is not None and not identifier(reading["id"]):
                raise ValueError()
            return State(None if integration is None else Mark(**integration),
                         None if reading is None else Reading(**reading))
        except _ERRORS:
            raise ValueError("unverified marks") from None

    def record(self, commit, before):
        try:
            version = self._request("catalog")["version"]
            if type(version) is not int or not 1 <= version < 2**53 or type(self.source) is not str:
                raise ValueError()
            body = dict(version=version, repository=self.job.repository, source_revision=commit,
                        source=self.source, generation=before.integration.generation if before.integration else 0)
            body["request_id"] = _hash(_encode(["integration", self.job.project, body]))
            data = self._request("integrations", _encode(body))
            check_result(data, self.job.project, {"repository", "source_revision", "generation"})
            if data["repository"] != self.job.repository:
                raise ValueError()
            return Mark(data["source_revision"], data["generation"])
        except _ERRORS:
            raise ValueError("unverified integration") from None

    def prepare(self, commit, before):
        try:
            if before.reading:
                before.reading.check_report(decode(self.previous_report, 65536))
            job = self.job
            catalog = self._request("catalog")
            intent = ["sync", job.project, self.scope, _hash(job.profile), commit, catalog["version"],
                      before.integration.generation, before.reading_generation]
            return prepare(job.root, job.profile, _encode(catalog), project=job.project, repository=job.repository,
                           revision=commit, generation=before.reading_generation, request_id=_hash(_encode(intent)),
                           previous_report=self.previous_report, allow_empty=self.allow_empty,
                           integration_generation=before.integration.generation)
        except _ERRORS:
            raise ValueError("check inventory") from None

    def publish(self, candidate):
        try:
            data = self._request("batches", candidate.snapshot)
            validate_receipt(data, decode(candidate.snapshot, 65536), self.job.project)
            row = data["receipt"]
            return Reading(row["source_revision"], row["generation"], row["id"], row["count"],
                           _hash(candidate.snapshot))
        except _ERRORS:
            raise ValueError("unverified publication") from None

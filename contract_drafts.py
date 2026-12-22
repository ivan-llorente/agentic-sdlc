"""Loopback adapter for a private project draft. A receipt never attests to main."""
from dataclasses import asdict, dataclass, field
import hashlib
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
from uuid import UUID

from contract_domain import Operation
from contract_proposal import Proposal, Target, compare_main as _compare_main
from openapi_reader import decode
from proposal_domain import Comparison, Observation, Review as _Review


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _key(value):
    if type(value) is not str or not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("invalid digest")
    return value


def _fingerprint(value):
    return _digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


@dataclass(frozen=True)
class Citation:
    id: str
    revision: int
    source_sha256: str

    def __post_init__(self):
        if (type(self.id) is not str or str(UUID(self.id)) != self.id
                or type(self.revision) is not int or not 2 <= self.revision < 2**53):
            raise ValueError("invalid citation")
        _key(self.source_sha256)

    @classmethod
    def from_item(cls, item):
        return cls(item["id"], item["revision"], _digest(item["source"]))


@dataclass(frozen=True, repr=False)
class Decision:
    """The citation belongs to the reviewed draft, even when two designs are identical."""
    draft_id: str
    proposal_id: str
    reviewer: str
    decision: str
    reason: str

    def __post_init__(self):
        _key(self.draft_id)
        _Review(self.proposal_id, self.reviewer, self.decision)
        if (type(self.reason) is not str or not 1 <= len(self.reason) <= 500 or not self.reason.isprintable()
                or self.reason.strip() != self.reason):
            raise ValueError("invalid reason")


@dataclass(frozen=True, repr=False)
class Recovered:
    id: str
    proposal: Proposal
    citation: Citation | None
    citation_visible: bool | None
    verdict: Decision | None

    def __post_init__(self):
        body = _envelope(self.proposal, self.citation)
        if (_fingerprint(["draft/1", body]) != self.id
                or (self.citation is None and self.citation_visible is not None)
                or (self.citation is not None and type(self.citation_visible) is not bool)):
            raise ValueError("inconsistent receipt")
        if self.verdict is not None:
            self._check(self.verdict)

    def _check(self, verdict):
        if (type(verdict) is not Decision or verdict.draft_id != self.id
                or verdict.proposal_id != self.proposal.design.proposal_id):
            raise ValueError("unrelated decision")

    @property
    def status(self):
        return "pending" if self.verdict is None else self.verdict.decision

    def compare_main(self, root, *, mainline):
        # Git supplies only the observation. The decision stays on the full draft.
        observed = _compare_main(self.proposal, root, mainline=mainline).observed
        return Compared(self.id, self.proposal, self.citation, self.citation_visible, self.verdict, observed)


@dataclass(frozen=True, repr=False)
class Compared(Recovered):
    observed: Observation
    missing: tuple[Operation, ...] = field(init=False)
    additional: tuple[Operation, ...] = field(init=False)
    same_document: bool = field(init=False)
    same_operations: bool = field(init=False)

    def __post_init__(self):
        super().__post_init__()
        surface = Comparison(self.proposal.design, self.observed, None)
        for name in ("missing", "additional", "same_document", "same_operations"):
            object.__setattr__(self, name, getattr(surface, name))


def _envelope(proposal, citation):
    if type(proposal) is not Proposal or (citation is not None and type(citation) is not Citation):
        raise ValueError("invalid material")
    return dict(**asdict(proposal.target), revision=proposal.revision, origin=proposal.origin,
                profile=proposal.profile.decode(), document=proposal.content.decode(),
                proposal_id=proposal.design.proposal_id, citation=asdict(citation) if citation else None)


def _restore(data, project, key):
    raw = data["draft"]
    target = Target(raw["project"], raw["service"], raw["repository"], raw["source"])
    if target.project != project or type(raw["profile"]) is not str or type(raw["document"]) is not str:
        raise ValueError("unexpected material")
    # Run the original profile and OpenAPI translators again. Never replay a cached summary.
    proposal = Proposal(target, raw["revision"], raw["origin"], raw["profile"].encode(), raw["document"].encode())
    pin = Citation(**raw["citation"]) if raw["citation"] is not None else None
    visible = data["citation_visible"]
    if raw != _envelope(proposal, pin):
        raise ValueError("inconsistent receipt")
    verdict = data["verdict"]
    if data["checksum"] != _fingerprint(verdict):
        raise ValueError("invalid verdict checksum")
    decision = Decision(**verdict) if verdict is not None else None
    return Recovered(key, proposal, pin, visible, decision)


class Drafts:
    """Supply the current private workspace directory and an independently known project."""

    def __init__(self, directory, project, *, reviewer=None):
        self.directory = Path(directory)
        self.project = project
        self._reviewer = reviewer

    def _request(self, action, body, fields):
        try:
            config = decode((self.directory / "client.json").read_bytes(), 65536)
            if config["project"] != self.project or body["project"] != self.project:
                raise ValueError()
            token = config["token"] if action == "drafts" else self._reviewer
            port = config["port"]
            if (type(token) is not str or not re.fullmatch("[a-zA-Z0-9_-]+", token)
                    or type(port) is not int or not 0 < port < 65536):
                raise ValueError()
            payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
            if len(payload) > 65536:
                raise ValueError()
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("POST", "/v2/" + action, payload,
                             {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                response = conn.getresponse()
                if response.status == 409:
                    raise DraftConflict("Conflicting decision, draft or citation. Reload before continuing.")
                if response.status != 200:
                    raise ValueError()
                result = decode(response.read(131073), 131072)
            finally:
                conn.close()
            if (set(result) != {"schema", "project"} | fields or result["project"] != self.project
                    or type(result["schema"]) is not int or result["schema"] != 2):
                raise ValueError()
            return result
        except (ValueError, KeyError, TypeError, RecursionError, HTTPException, OSError):
            raise ValueError("Check project, role, material and local service. Outcome unverified.") from None

    def submit(self, proposal, *, citation=None):
        body = _envelope(proposal, citation)
        key = _fingerprint(["draft/1", body])
        if self._request("drafts", body, {"id"})["id"] != key:
            raise ValueError("unverified draft receipt")
        return key

    def ids(self):
        after = None
        while True:
            result = self._request("drafts/list", dict(project=self.project, after=after), {"ids", "more"})
            keys, more = result["ids"], result["more"]
            if (type(keys) is not list or type(more) is not bool or len(keys) > 100 or more and len(keys) != 100
                    or any(_key(k) <= prior for k, prior in zip(keys, [after or ""] + keys))):
                raise ValueError("invalid draft page")
            yield from keys
            if not more:
                return
            after = keys[-1]

    def _read(self, key, verdict=None):
        action = "drafts/get" if verdict is None else "drafts/review"
        body = dict(project=self.project, **({"id": key} if verdict is None else {"verdict": verdict}))
        result = self._request(action, body, {"draft", "citation_visible", "verdict", "checksum"})
        try:
            if verdict is not None and verdict != result["verdict"]:
                raise ValueError()
            return _restore(result, self.project, key)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise ValueError("Unverified draft or review. Do not rely on this result.") from None

    def get(self, key):
        return self._read(_key(key))

    def decide(self, key, verdict):
        """Use both identifiers inspected by the person. A retry must match all fields."""
        if type(verdict) is not Decision or verdict.draft_id != key:
            raise ValueError("explicit review and reason required")
        self.get(key)._check(verdict)
        return self._read(key, asdict(verdict))


class DraftConflict(Exception):
    pass

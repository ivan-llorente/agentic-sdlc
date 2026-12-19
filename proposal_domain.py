"""One intended document, a human decision and a separate observation of main."""
from dataclasses import dataclass
import hashlib
import re

from contract_domain import Document, Practice, require_unambiguous


def _label(value, limit=140):
    if (type(value) is not str or not 1 <= len(value) <= limit
            or value.strip() != value or not value.isprintable()):
        raise ValueError("invalid scope or provenance")


def _digest(value):
    if type(value) is not str or not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("missing digest")


@dataclass(frozen=True)
class Target:
    project: str
    service: str
    repository: str
    source: str

    def __post_init__(self):
        _label(self.project)
        _label(self.service)
        _label(self.repository, 500)
        _label(self.source)

    def require_scope(self, practice: Practice):
        if practice.repository != self.repository or practice.sources != (self.source,):
            raise ValueError("expected exactly the intended document")


@dataclass(frozen=True)
class Review:
    proposal_id: str
    reviewer: str
    decision: str

    def __post_init__(self):
        _digest(self.proposal_id)
        _label(self.reviewer)
        if type(self.decision) is not str or self.decision not in ("accepted", "rejected"):
            raise ValueError("explicit human decision required")


def _check_document(target, document):
    require_unambiguous((document,))
    if type(target) is not Target or document.source != target.source or not document.operations:
        raise ValueError("incomplete or unrelated document")
    _digest(document.digest)


@dataclass(frozen=True)
class Design:
    target: Target
    revision: str
    origin: str
    profile_sha256: str
    document: Document

    def __post_init__(self):
        _check_document(self.target, self.document)
        _label(self.revision)
        _label(self.origin, 500)
        _digest(self.profile_sha256)

    @property
    def proposal_id(self):
        # NUL cannot occur in these printable values. Include the interpretation
        # as well as both exact byte digests, in case the translator evolves.
        t = self.target
        parts = ("design/1", t.project, t.service, t.repository, t.source, self.revision,
                 self.origin, self.profile_sha256, self.document.digest,
                 *(op.title for op in self.document.operations))
        return hashlib.sha256("\0".join(parts).encode()).hexdigest()

    def status(self, review):
        if review is None:
            return "pending"
        if type(review) is not Review or review.proposal_id != self.proposal_id:
            raise ValueError("review does not identify this proposal")
        return review.decision


@dataclass(frozen=True)
class Mainline:
    """Trusted caller attests this exact target and commit on its main branch."""
    target: Target
    commit: str
    verified_by: str

    def __post_init__(self):
        if (type(self.target) is not Target or type(self.commit) is not str
                or not re.fullmatch("(?:[a-f0-9]{40}|[a-f0-9]{64})", self.commit)):
            raise ValueError("expected an attested commit")
        _label(self.verified_by)


@dataclass(frozen=True)
class Observation:
    mainline: Mainline
    document: Document

    def __post_init__(self):
        if type(self.mainline) is not Mainline:
            raise ValueError("missing attestation")
        _check_document(self.mainline.target, self.document)


@dataclass(frozen=True)
class Comparison:
    design: Design
    observed: Observation
    review: Review | None

    def __post_init__(self):
        if self.design.target != self.observed.mainline.target:
            raise ValueError("unrelated observation")
        self.design.status(self.review)
        if self.same_document and not self.same_operations:
            raise ValueError("inconsistent evidence")

    @property
    def status(self):
        return self.design.status(self.review)

    @property
    def missing(self):
        actual = set(self.observed.document.operations)
        return tuple(op for op in self.design.document.operations if op not in actual)

    @property
    def additional(self):
        proposed = set(self.design.document.operations)
        return tuple(op for op in self.observed.document.operations if op not in proposed)

    @property
    def same_operations(self):
        return not self.missing and not self.additional

    @property
    def same_document(self):
        return self.design.document.digest == self.observed.document.digest

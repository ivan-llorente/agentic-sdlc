"""Plan a review for a caller-supplied commit. A matching inventory alone is insufficient."""
from dataclasses import dataclass
from hashlib import sha256
import re


class ProfileMismatch(ValueError):
    """The supplied profile differs from the executor's assignment."""


def verify_profile(content: bytes, expected: str) -> str:
    if not isinstance(content, bytes) or not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise ValueError("invalid profile verification input")
    actual = sha256(content).hexdigest()
    if actual != expected:
        raise ProfileMismatch()
    return actual


@dataclass(frozen=True)
class Practice:
    practice: str
    version: int
    role: str
    activity: str
    relation: str
    direction: str
    check: str
    propose: str
    review: str

    def __post_init__(self):
        if type(self.version) is not int or not 1 <= self.version < 2**53:
            raise ValueError("invalid version")


@dataclass(frozen=True)
class Scope:
    project: str
    repository: str
    task_id: str
    activity: str
    operation: str
    type: str
    role: str
    producer: str | None


@dataclass(frozen=True)
class Review:
    scope: Scope
    practices: tuple[Practice, ...]
    commit: str

    def __post_init__(self):
        if not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", self.commit) or not self.commit.strip("0"):
            raise ValueError("expected a full commit")
        if not self.practices or any((p.role, p.activity) != (self.scope.role, self.scope.activity)
                                     for p in self.practices):
            raise ValueError("wrong practices")


@dataclass(frozen=True)
class Citation:
    id: str
    revision: int
    version: int
    source: str

    def __post_init__(self):
        if (type(self.revision) is not int or not 2 <= self.revision < 2**53
                or type(self.version) is not int or not 1 <= self.version < 2**53):
            raise ValueError("invalid citation")


@dataclass(frozen=True)
class Evidence:
    relation: str
    direction: str
    link: Citation
    decision: Citation
    title: str
    body: str

    def __post_init__(self):
        if self.decision.version != 1:
            raise ValueError("unsupported decision")
        # Links and original decisions go from pending to confirmed to withdrawn.
        # The operation itself can have later confirmed technical revisions.
        if self.link.revision != 2 or self.decision.revision != 2:
            raise ValueError("expected confirmed evidence")


@dataclass(frozen=True)
class Check:
    practice: Practice
    evidence: tuple[Evidence, ...]

    def __post_init__(self):
        if any((e.relation, e.direction) != (self.practice.relation, self.practice.direction)
               for e in self.evidence):
            raise ValueError("wrong relation")


@dataclass(frozen=True)
class Action:
    practice: Practice
    action: str
    untrusted_evidence: tuple[Evidence, ...] = ()


@dataclass(frozen=True)
class Plan:
    revision: str
    resolution: str
    catalog: int
    subject: Citation | None
    checks: tuple[Action, ...]

    @staticmethod
    def _check_evidence(subject, catalog, checks):
        # The first catalog only declares decisions. A later link can cite an
        # earlier operation, but cannot predate the version of its endpoint.
        if not 2 <= subject.version <= catalog:
            raise ValueError("invalid operation version")
        identities = {subject.id: ("subject", subject)}
        by_relation = {}
        for check in checks:
            relation = (check.practice.relation, check.practice.direction)
            if by_relation.setdefault(relation, check.evidence) != check.evidence:
                raise ValueError("inconsistent evidence for one relation")
            seen = set()
            for item in check.evidence:
                if not subject.version <= item.link.version <= catalog:
                    raise ValueError("invalid link version")
                if item.link.id in seen:
                    raise ValueError("duplicate link")
                seen.add(item.link.id)
                decision = ("decision", item.decision, item.title, item.body)
                link = ("link", item.link, relation, item.decision.id)
                if (identities.setdefault(item.decision.id, decision) != decision
                        or identities.setdefault(item.link.id, link) != link):
                    raise ValueError("conflicting identities")

    @classmethod
    def from_checks(cls, review: Review, revision, resolution, catalog, subject, checks):
        if tuple(c.practice for c in checks) != review.practices:
            raise ValueError("different obligations")
        if (revision not in ("unknown", "different", "match")
                or not review.scope.producer and revision != "unknown"
                or resolution not in ("resolved", "ambiguous", "unresolved")):
            raise ValueError("invalid review outcome")
        if subject is not None:
            cls._check_evidence(subject, catalog, checks)
        if revision != "match" or resolution != "resolved":
            return cls(revision, resolution, catalog, None,
                       tuple(Action(p, "abstain") for p in review.practices))
        if subject is None:
            raise ValueError("missing operation")
        return cls(revision, resolution, catalog, subject,
                   tuple(Action(c.practice, "review_with_evidence", c.evidence) if c.evidence
                         else Action(c.practice, "request_support") for c in checks))

    def require_for(self, review: Review, scope: Scope, commit: str):
        """Check the claims visible in a delivered plan, without inventing inventory marks."""
        if (scope, commit) != (review.scope, review.commit):
            raise ValueError("different assignment")
        checks = tuple(Check(a.practice, a.untrusted_evidence) for a in self.checks)
        expected = Plan.from_checks(review, self.revision, self.resolution, self.catalog, self.subject, checks)
        if self != expected:
            raise ValueError("inconsistent action or evidence")


@dataclass(frozen=True)
class Reading:
    id: str
    source_revision: str
    count: int

    def __post_init__(self):
        if (type(self.id) is not str or not self.id.strip()
                or type(self.source_revision) is not str or not self.source_revision.strip()
                or type(self.count) is not int or not 0 <= self.count < 2**53):
            raise ValueError("invalid inventory reading")


@dataclass(frozen=True)
class Context:
    scope: Scope
    catalog: int
    resolution: str
    subject: Citation | None
    subject_reading: str | None
    integration: str | None
    reading: Reading | None
    checks: tuple[Check, ...]

    def plan(self, review: Review) -> Plan:
        if self.scope != review.scope:
            raise ValueError("different task or profile")
        if self.resolution == "resolved":
            if self.subject is None:
                raise ValueError("missing operation")
            if self.scope.producer and self.reading is None:
                raise ValueError("missing producer reading")
            if self.reading is not None and (not self.reading.count or self.subject_reading != self.reading.id):
                raise ValueError("operation outside the declared reading")
        elif (self.resolution not in ("ambiguous", "unresolved") or self.subject is not None or self.subject_reading
              or any(c.evidence for c in self.checks)):
            raise ValueError("evidence without an exact operation")

        if not self.scope.producer or not self.integration or not self.reading:
            revision = "unknown"
        elif self.integration == self.reading.source_revision == review.commit:
            revision = "match"
        else:
            revision = "different"

        return Plan.from_checks(review, revision, self.resolution, self.catalog, self.subject, self.checks)

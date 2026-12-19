"""One work item, one scoped HTTP operation and the questions of the current role."""
from dataclasses import dataclass
import re

from contract_domain import Operation
from sync_domain import State


def _name(value):
    if type(value) is not str or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", value):
        raise ValueError("invalid name")


def _label(value, limit):
    if type(value) is not str or not value.isprintable() or not 1 <= len(value) <= limit or value.strip() != value:
        raise ValueError("invalid label")


@dataclass(frozen=True)
class Task:
    id: str
    activity: str
    project: str
    repository: str
    operation: Operation

    def __post_init__(self):
        if type(self.id) is not str or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", self.id):
            raise ValueError("invalid work id")
        _name(self.activity)
        _label(self.project, 80)
        _label(self.repository, 500)
        if type(self.operation) is not Operation:
            raise ValueError("invalid operation")


@dataclass(frozen=True)
class Mapping:
    type: str
    repository: str
    method: str
    path: str

    def __post_init__(self):
        for name in (self.type, self.repository, self.method, self.path):
            _name(name)
        if len({self.repository, self.method, self.path}) != 3:
            raise ValueError("overlapping operation fields")

    def values(self, task):
        return {self.repository: task.repository, self.method: task.operation.method, self.path: task.operation.path}


@dataclass(frozen=True)
class Practice:
    practice: str
    version: int
    activity: str
    role: str
    relation: str
    direction: str
    check: str
    propose: str
    review: str

    def __post_init__(self):
        for value in (self.practice, self.activity, self.role, self.relation):
            _name(value)
        if (type(self.version) is not int or not 1 <= self.version < 2**53
                or self.direction not in ("in", "out")):
            raise ValueError("invalid practice")
        for value in (self.check, self.propose, self.review):
            _label(value, 300)


@dataclass(frozen=True)
class Profile:
    project: str
    repository: str
    operation: Mapping
    practices: tuple[Practice, ...]
    producer: str | None = None

    def __post_init__(self):
        _label(self.project, 80)
        _label(self.repository, 500)
        if self.producer is not None:
            _label(self.producer, 120)
        if type(self.operation) is not Mapping or type(self.practices) is not tuple or not 1 <= len(self.practices) <= 32:
            raise ValueError("invalid profile")
        seen = set()
        for p in self.practices:
            if type(p) is not Practice or (p.activity, p.role, p.practice) in seen:
                raise ValueError("duplicate or invalid practice")
            seen.add((p.activity, p.role, p.practice))

    def select(self, task, role):
        _name(role)
        if (task.project, task.repository) != (self.project, self.repository):
            raise ValueError("wrong scope")
        chosen = tuple(p for p in self.practices if p.role == role and p.activity == task.activity)
        if not chosen:
            raise ValueError("no practice for this task")
        return chosen


@dataclass(frozen=True)
class Citation:
    id: str
    revision: int
    version: int
    source: str


@dataclass(frozen=True)
class Evidence:
    relation: str
    direction: str
    link: Citation
    decision: Citation
    title: str
    body: str


@dataclass(frozen=True)
class Selector:
    """An operation as identified under one version of the project catalog."""
    project: str
    kind: str
    repository: str
    operation: Operation
    version: int

    def __post_init__(self):
        _label(self.project, 80)
        _name(self.kind)
        _label(self.repository, 500)
        if type(self.operation) is not Operation or type(self.version) is not int or not 1 <= self.version < 2**53:
            raise ValueError("invalid selector")


@dataclass(frozen=True)
class Observation:
    status: str
    selector: Selector
    subject: Citation | None = None
    reading: str | None = None
    evidence: tuple[Evidence, ...] = ()

    def __post_init__(self):
        if type(self.selector) is not Selector:
            raise ValueError("missing selector")
        if self.status == "resolved":
            if self.subject is None:
                raise ValueError("missing subject")
        elif self.status not in ("ambiguous", "unresolved") or self.subject or self.reading or self.evidence:
            raise ValueError("unresolved evidence")

    def require_match(self, task: Task, profile: Profile, version: int):
        if self.selector != Selector(task.project, profile.operation.type, task.repository, task.operation, version):
            raise ValueError("observation outside requested selector")

    def supports(self, practice):
        return tuple(e for e in self.evidence if (e.relation, e.direction) == (practice.relation, practice.direction))

    def require_consistent(self, marks: State):
        if self.subject and (not marks.reading or not marks.reading.count or marks.reading.id != self.reading):
            raise ValueError("subject outside producer reading")

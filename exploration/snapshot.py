"""Local test adapter. Only the fixture host supplies history and changes access."""
from dataclasses import dataclass, fields, replace
from threading import Lock
from weakref import WeakKeyDictionary

from .application import Request, View
from .domain import COVERAGE, Item, Link, Question, Reading, Ref, require_text
from .synthetic import Grant, Mandate


def _immutable(value):
    # The fixture records are frozen, but Python still accepts a list in a
    # tuple field. A retained mutable alias could bypass the access revision.
    if type(value) is tuple:
        return all(_immutable(item) for item in value)
    if type(value) in (Reading, Item, Mandate, Question, Request, Link, Ref, Grant):
        return all(_immutable(getattr(value, f.name)) for f in fields(value))
    return value is None or type(value) in (str, int, bool)


def _batch(values, record):
    batch = tuple(values)
    if not all(type(v) is record and _immutable(v) for v in batch):
        raise ValueError("Invalid fixture")
    return batch


def _validate_request(request):
    if type(request) is not Request:
        raise ValueError("Invalid request")
    require_text(request.organization, request.audience, request.purpose)


def _validate_refs(refs):
    if type(refs) is not tuple:
        raise ValueError("Invalid references")
    for ref in refs:
        if type(ref) is not Ref:
            raise ValueError("Invalid reference")
        require_text(ref.source, ref.scope, ref.revision, ref.key)


def _validate_access(questions, grants):
    # Check the whole wire shape, even records outside the current audience.
    # Whether a witness supports a conclusion remains a domain decision.
    for grant in grants:
        _validate_request(grant.request)
        require_text(grant.source, grant.scope, grant.revision)
        if (type(grant.cut) is not int or grant.cut < 0
                or type(grant.enumerate) is not bool or type(grant.read) is not bool):
            raise ValueError("Invalid grant")
    for mandate in questions:
        _validate_request(mandate.request)
        q = mandate.question
        if type(q) is not Question or type(q.links) is not tuple:
            raise ValueError("Invalid mandate")
        require_text(q.scope, q.key, q.text, q.goal, q.check, q.owner)
        _validate_refs(q.requires)
        for link in q.links:
            if (type(link) is not Link or type(link.for_goal) is not bool
                    or (link.outcome is not None and type(link.outcome) is not str)):
                raise ValueError("Invalid link")
            require_text(link.stage, link.kind)
            _validate_refs(link.refs)


@dataclass(frozen=True)
class _Access:
    revision: int
    questions: tuple[Mandate, ...]
    grants: tuple[Grant, ...]
    suspended: bool = False

    def require_active(self):
        if self.suspended:
            raise RuntimeError("Access suspended")

    def readable(self, request, history):
        # Denials are sticky within this snapshot for this exact identity.
        decisions = {}
        for grant in self.grants:
            if grant.request != request or type(grant.cut) is not int:
                continue
            key = grant.source, grant.scope, grant.revision, grant.cut
            allowed = grant.enumerate is True and grant.read is True
            decisions[key] = decisions.get(key, True) and allowed

        # Inspect the entire history of each permitted scope. A hidden full
        # replacement bounds lookback, even for later unsuccessful attempts.
        scopes = {key[:2] for key, allowed in decisions.items() if allowed}
        limits = {}
        permitted = []
        for row in history:
            scope = row.source, row.scope
            if scope not in scopes:
                continue
            if type(row.cut) is not int or row.cut < 0 or row.coverage not in COVERAGE:
                raise ValueError("Uncertain history")
            if decisions.get((*scope, row.revision, row.cut)):
                permitted.append(row)
            elif row.coverage == "completa":
                limits[scope] = max(row.cut, limits.get(scope, -1))
        return tuple(r for r in permitted if r.cut >= limits.get((r.source, r.scope), -1))


class _Ticket:
    """Opaque identity. Only the issuer records the request and revision."""
    __slots__ = ("__weakref__",)


class SnapshotProvider:
    def __init__(self, readings, questions, grants):
        self._history = _batch(readings, Reading)
        self._access = _Access(0, _batch(questions, Mandate), _batch(grants, Grant))
        self._lock = Lock()
        self._issued = WeakKeyDictionary()

    def __copy__(self):
        with self._lock:
            self._access.require_active()
            return SnapshotProvider(self._history, self._access.questions, self._access.grants)

    @property
    def revision(self) -> int:
        with self._lock:
            return self._access.revision

    def _check_revision(self, expected):
        if type(expected) is not int or expected != self._access.revision:
            raise RuntimeError("Stale revision")

    def renew(self, expected_revision: int, *, questions, grants) -> int:
        """Publish both sets or suspend access. A stale writer changes nothing."""
        with self._lock:
            self._check_revision(expected_revision)
        # Host iterators can block or fail. Never run them under the lock.
        revision = expected_revision + 1
        try:
            candidate = _Access(revision, _batch(questions, Mandate), _batch(grants, Grant))
            _validate_access(candidate.questions, candidate.grants)
        except Exception:
            candidate = _Access(revision, (), (), suspended=True)

        with self._lock:
            self._check_revision(expected_revision)
            self._access = candidate
        if candidate.suspended:
            raise ValueError("Invalid access batch")
        return revision

    @property
    def grants(self) -> tuple[Grant, ...]:
        with self._lock:
            return self._access.grants

    @grants.setter
    def grants(self, values):
        self._update(grants=_batch(values, Grant))

    @property
    def questions(self) -> tuple[Mandate, ...]:
        with self._lock:
            return self._access.questions

    @questions.setter
    def questions(self, values):
        self._update(questions=_batch(values, Mandate))

    def _update(self, **change):
        with self._lock:
            self._access.require_active()
            self._access = replace(self._access, revision=self._access.revision + 1, **change)

    def open(self, request: Request) -> View:
        _validate_request(request)
        token = _Ticket()
        with self._lock:
            access = self._access
            access.require_active()
            self._issued[token] = (request, access.revision)
        questions = tuple(m.question for m in access.questions if m.request == request)
        return View(request, token, access.readable(request, self._history), questions)

    def current(self, request: Request, token: object) -> bool:
        if type(token) is not _Ticket:
            return False
        try:
            _validate_request(request)
        except ValueError:
            return False
        with self._lock:
            return (not self._access.suspended
                    and self._issued.get(token) == (request, self._access.revision))

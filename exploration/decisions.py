"""One controlled, in-process source of complete synthetic access decisions."""
from copy import deepcopy
from dataclasses import dataclass
from threading import Lock
from typing import Protocol

from .application import Request, View
from .domain import DeliveryRevision, Reading, require_text
from .snapshot import SnapshotProvider, _batch, _validate_access
from .synthetic import Grant, Mandate


@dataclass(frozen=True, slots=True, eq=False, repr=False)
class AccessDecision:
    """An issue has its own identity, even when every field repeats."""
    version: int
    questions: tuple[Mandate, ...]
    grants: tuple[Grant, ...]


def _approved(decision):
    if (type(decision) is not AccessDecision or type(decision.version) is not int
            or decision.version < 0 or type(decision.questions) is not tuple
            or type(decision.grants) is not tuple):
        raise ValueError("Invalid fixture decision")
    _validate_access(_batch(decision.questions, Mandate), _batch(decision.grants, Grant))
    return decision


@dataclass(frozen=True, slots=True)
class _Authority:
    approved: AccessDecision
    issue: AccessDecision

    def accepts(self, decision):
        # Identity binds the complete issue to this source and generation.
        return (decision is self.issue and decision.version == self.approved.version
                and decision.questions == self.approved.questions
                and decision.grants == self.approved.grants)


class DecisionHost:
    """The trusted fixture selects whole entries. Readers use only Provider."""

    def __init__(self, readings, catalog: dict[str, AccessDecision]):
        self._history = _batch(readings, Reading)
        self._catalog = {}
        for key, decision in catalog.items():
            require_text(key)
            self._catalog[key] = deepcopy(_approved(decision))
        self._lock = Lock()
        self._revision = 0
        self._authority = None
        self._active = None

    def __copy__(self):
        # A shallow fork would keep serving views after the source withdrew.
        raise TypeError("Cannot copy a decision host")

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    def _advance(self, expected):
        if type(expected) is not int or expected != self._revision:
            raise RuntimeError("Stale revision")
        self._revision += 1
        # Discard the whole issuer of view tokens, including on failure.
        self._active = None

    def issue(self, expected_revision: int, key: str) -> AccessDecision:
        """Replace the current authority. No delivery until renewed."""
        with self._lock:
            self._advance(expected_revision)
            self._authority = None
            if type(key) is not str or key not in self._catalog:
                raise ValueError("Unknown decision")
            approved = self._catalog[key]
            self._authority = _Authority(approved, deepcopy(approved))
            return self._authority.issue

    def withdraw(self, expected_revision: int) -> None:
        with self._lock:
            self._advance(expected_revision)
            self._authority = None

    def renew(self, expected_revision: int, decision: AccessDecision) -> int:
        """Accept only the complete, current issue of this host."""
        with self._lock:
            self._advance(expected_revision)
            if self._authority is None or not self._authority.accepts(decision):
                self._authority = None
                raise ValueError("Invalid access decision")
            # Always install the source's record, never caller-supplied fields.
            approved = self._authority.approved
            self._active = SnapshotProvider(self._history, approved.questions, approved.grants)
            return self._revision

    def open(self, request: Request) -> View:
        with self._lock:
            provider = self._active
        if provider is None:
            raise RuntimeError("Access suspended")
        return provider.open(request)

    def current(self, request: Request, token: object) -> bool:
        with self._lock:
            return self._active is not None and self._active.current(request, token)


class DecisionRecord(Protocol):
    """Dedicated to one fixed synthetic decision, with one trusted writer."""

    def active(self) -> bool:
        """Only an intact, explicit grant can return True."""
        ...

    def save(self, active: bool) -> None:
        """Replace the record before returning. Raise OSError on failure."""
        ...


class RevisionStore(Protocol):
    """One trusted writer. Missing or invalid evidence raises OSError."""

    def read(self) -> DeliveryRevision: ...

    def replace(self, revision: DeliveryRevision) -> None: ...


class VerifiedRecord:
    """DecisionRecord for one host. The authority is outside local recovery."""

    def __init__(self, local: RevisionStore, authority: RevisionStore):
        self._local = local
        self._authority = authority
        self._bound = None

    def active(self) -> bool:
        current = self._authority.read()
        if type(current) is not DeliveryRevision or not current.confirms(self._local.read(), self._bound):
            return False
        # A newer matching pair still requires a new opening.
        self._bound = current
        return True

    def save(self, active: bool) -> None:
        previous = self._authority.read()
        if type(previous) is not DeliveryRevision:
            raise OSError("Missing authority")
        revision = DeliveryRevision(previous.number + 1, active)
        # Revoke at the authority first. Publish a grant there only after
        # its local copy is ready. A split pair cannot authorize delivery.
        stores = (self._local, self._authority) if active else (self._authority, self._local)
        for store in stores:
            store.replace(revision)
        if self._authority.read() != revision or self._local.read() != revision:
            raise OSError("Unconfirmed decision")
        self._bound = revision


class RetainedDecision:
    """Serialized handoff fixture. Only the decision survives a restart."""

    def __init__(self, readings, decision: AccessDecision, record: DecisionRecord):
        self._host = DecisionHost(readings, {"example": decision})
        self._record = record
        if self._confirmed():
            self._activate()

    def _activate(self):
        issued = self._host.issue(self._host.revision, "example")
        self._host.renew(self._host.revision, issued)

    def _confirmed(self):
        try:
            if self._record.active() is True:
                return True
        except OSError:
            pass
        # A failed check also invalidates all outstanding openings.
        self._host.withdraw(self._host.revision)
        return False

    def withdraw(self):
        self._host.withdraw(self._host.revision)
        self._record.save(False)

    def restore(self):
        self._host.withdraw(self._host.revision)
        self._record.save(True)
        self._activate()

    def open(self, request: Request) -> View:
        if not self._confirmed():
            raise RuntimeError("Access suspended")
        return self._host.open(request)

    def current(self, request: Request, token: object) -> bool:
        return self._confirmed() and self._host.current(request, token)

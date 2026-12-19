"""Each invocation has one scope, a trusted commit and at most one write authority."""
from dataclasses import dataclass, field
from typing import Protocol

from sync_domain import Mark, Reading, State, commit_id


class Main(Protocol):
    def tip(self) -> str: ...
    def descends_from(self, commit: str, previous: str) -> bool: ...


class Candidate(Protocol):
    report: bytes
    snapshot: bytes


class Service(Protocol):
    def state(self) -> State: ...
    def record(self, commit: str, before: State) -> Mark: ...
    def prepare(self, commit: str, before: State) -> Candidate: ...
    def publish(self, candidate: Candidate) -> Reading: ...


class Denied(Exception):
    pass


class Conflict(Exception):
    pass


@dataclass(frozen=True)
class Result:
    status: str
    state: State | None
    candidate: Candidate | None = field(default=None, repr=False)


def run(main: Main, service: Service, commit: str, *, record=False, publish=False) -> Result:
    """A repeat can observe an existing mark. Only a verified write returns 'published'."""
    def refresh():
        try:
            return service.state()
        except (ValueError, Denied, Conflict):
            return None

    before = refresh()
    if before is None:
        return Result("verify_service", None)
    failure = "verify_main"
    try:
        if not commit_id(commit) or main.tip() != commit:
            return Result(failure, before)
        action = before.plan(commit, record=record)
        if action not in ("record", "prepare"):
            return Result(action, before)
        failure = "reconcile_history"
        for previous in before.predecessors(commit):
            if not commit_id(previous) or not main.descends_from(commit, previous):
                return Result(failure, before)

        if action == "record":
            failure = "recheck"
            if main.tip() != commit or service.record(commit, before) != before.after_integration(commit):
                return Result(failure, refresh())
            after = refresh()
            if after and after.integration == before.after_integration(commit) and main.tip() == commit:
                return Result("integrated", after)
        else:
            failure = "review_inventory"
            candidate = service.prepare(commit, before)
            failure = "recheck"
            if service.state() != before or main.tip() != commit:
                return Result(failure, refresh())
            if not publish:
                return Result("authorize_snapshot", before, candidate)
            receipt = service.publish(candidate)
            after = refresh()
            if (after and after.integration == before.integration and after.reading == receipt
                    and receipt.source_revision == commit and receipt.generation == before.reading_generation + 1
                    and main.tip() == commit):
                return Result("published", after, candidate)
    except Denied:
        failure = "check_access"
    except Conflict:
        failure = "recheck"
    except ValueError:
        pass
    return Result(failure, refresh())

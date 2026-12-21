"""Reconstruct a handoff without carrying a former client's knowledge or authority."""
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol

from handoff_domain import Evidence, Observation, Practice, Profile, Task
from sync_domain import State


class ProjectChecks(Protocol):
    def catalog(self, profile: Profile, practices: tuple[Practice, ...]) -> int: ...
    def marks(self, profile: Profile) -> State: ...


class Reader(ProjectChecks, Protocol):
    def observe(self, task: Task, profile: Profile, practices: tuple[Practice, ...]) -> Observation: ...


class GrantedContext(Protocol):
    def read(self, task: Task, profile: Profile, practices: tuple[Practice, ...]) -> tuple[Observation, str]: ...
    def confirm(self, task: Task, profile: Profile, snapshot: str) -> None: ...


@dataclass(frozen=True)
class Check:
    practice: Practice
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class Handoff:
    version: int
    observation: Observation
    checks: tuple[Check, ...]
    marks: State | None


def resume(task: Task, profile: Profile, role: str, reader: Reader) -> Handoff:
    practices = profile.select(task, role)
    version = reader.catalog(profile, practices)
    marks = reader.marks(profile) if profile.producer else None
    observed = reader.observe(task, profile, practices)
    observed.require_match(task, profile, version)
    if marks is not None:
        if marks != reader.marks(profile):
            raise ValueError("marks changed during handoff")
        observed.require_consistent(marks)
    checks = tuple(Check(p, observed.supports(p)) for p in practices)
    return Handoff(version, observed, checks, marks)


@contextmanager
def restricted_handoff(task: Task, profile: Profile, role: str, commit: str,
                       project: ProjectChecks, context: GrantedContext):
    """Keep the plan private until the checks on exit have succeeded."""
    practices = profile.select(task, role)
    if not profile.producer:
        raise ValueError("missing producer")
    version = project.catalog(profile, practices)
    marks = project.marks(profile)
    marks.require_current(commit)
    observed, snapshot = context.read(task, profile, practices)
    observed.require_match(task, profile, version)
    if not observed.subject:
        raise ValueError("missing operation")
    observed.require_consistent(marks)
    checks = tuple(Check(p, observed.supports(p)) for p in practices)
    yield Handoff(version, observed, checks, marks)
    # Equal commits alone would miss a move away and back to the same commit.
    if version != project.catalog(profile, practices) or marks != project.marks(profile):
        raise ValueError("project changed during review")
    context.confirm(task, profile, snapshot)

"""Reconstruct a handoff without carrying a former client's knowledge or authority."""
from dataclasses import dataclass
from typing import Protocol

from handoff_domain import Evidence, Observation, Practice, Profile, Task
from sync_domain import State


class Reader(Protocol):
    def catalog(self, profile: Profile, practices: tuple[Practice, ...]) -> int: ...
    def marks(self, profile: Profile) -> State: ...
    def observe(self, task: Task, profile: Profile, practices: tuple[Practice, ...]) -> Observation: ...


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

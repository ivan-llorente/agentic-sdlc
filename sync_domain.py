"""A repository integration and one producer's reading have independent histories."""
from dataclasses import dataclass, field
import re


def commit_id(value):
    return type(value) is str and bool(re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", value))


@dataclass(frozen=True)
class Mark:
    source_revision: str = field(repr=False)
    generation: int

    def __post_init__(self):
        if (type(self.source_revision) is not str or not self.source_revision.strip()
                or type(self.generation) is not int or not 1 <= self.generation < 2**53):
            raise ValueError("invalid mark")


@dataclass(frozen=True)
class Reading(Mark):
    id: str = field(repr=False)
    count: int
    snapshot_sha256: str = field(repr=False)

    def __post_init__(self):
        super().__post_init__()
        if (type(self.count) is not int or not 0 <= self.count < 2**53
                or not re.fullmatch("[a-f0-9]{64}", self.snapshot_sha256)):
            raise ValueError("invalid reading")

    def check_report(self, report):
        if (report["snapshot_sha256"] != self.snapshot_sha256
                or report["source_revision"] != self.source_revision
                or type(report["count"]) is not int or report["count"] != self.count
                or type(report["generation"]) is not int or report["generation"] != self.generation - 1):
            raise ValueError("wrong prior report")


@dataclass(frozen=True)
class State:
    integration: Mark | None
    reading: Reading | None

    def require_current(self, commit: str):
        if (not self.integration or not self.reading or not self.reading.count
                or self.integration.source_revision != commit or self.reading.source_revision != commit):
            raise ValueError("missing or stale inventory")

    @property
    def difference(self):
        if self.integration is None or self.reading is None:
            return None
        return self.integration.source_revision != self.reading.source_revision

    def plan(self, commit, *, record):
        if record:
            return "integrated" if self.integration and self.integration.source_revision == commit else "record"
        if not self.integration or self.integration.source_revision != commit:
            return "record_integration"
        if self.reading and self.reading.source_revision == commit:
            return "same_revision"
        return "prepare"

    def predecessors(self, commit):
        return {mark.source_revision for mark in (self.integration, self.reading)
                if mark and mark.source_revision != commit}

    def after_integration(self, revision):
        return Mark(revision, self.integration.generation + 1 if self.integration else 1)

    @property
    def reading_generation(self):
        return self.reading.generation if self.reading else 0

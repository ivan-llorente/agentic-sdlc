"""Evidence for a bounded contract inventory at one repository revision."""
from dataclasses import dataclass
import re

from contract_domain import Inventory


@dataclass(frozen=True, repr=False)
class Scope:
    project: str
    repository: str
    producer: str
    practice: str
    kind: str
    revision: str


@dataclass(frozen=True, repr=False)
class Claim:
    key: tuple[str, str]
    source: str
    producer: str
    revision: str
    reading: str
    received_at: str
    version: int


@dataclass(frozen=True)
class Coverage:
    inventory: str = "unverified"
    attributed: bool = False
    query: str = "unverified"
    witnesses: int = 0

    @property
    def complete(self):
        return self.inventory == "verified" and self.attributed and self.query == "complete"


def compare_inventory(expected, actual: Inventory):
    """The host supplies a separate manifest. Missing evidence cannot imply an empty set."""
    if type(expected) is not tuple or not 1 <= len(expected) <= 16:
        return "unverified"
    sources = {}
    for pair in expected:
        if type(pair) is not tuple or len(pair) != 2:
            return "unverified"
        name, digest = pair
        if (type(name) is not str or not name or name in sources or type(digest) is not str
                or not re.fullmatch("[a-f0-9]{64}", digest)):
            return "unverified"
        sources[name] = digest
    return "verified" if sources == {d.source: d.digest for d in actual.documents} else "mismatch"


def reconcile(inventory: str, producer: str, reading: str, prepared: set[Claim],
              observed: tuple[Claim, ...], more: bool) -> Coverage:
    """A query can include unrelated producers. Never count them against this reading."""
    keys = {claim.key for claim in prepared}
    seen, matched = set(), set()
    conflict = False
    for claim in observed:
        if claim.key in seen:
            conflict = True
        seen.add(claim.key)
        if claim.producer == producer or claim.reading == reading or claim.key in keys:
            if claim in prepared:
                matched.add(claim)
            else:
                conflict = True
    if conflict or not more and matched != prepared:
        query = "mismatch"
    else:
        query = "truncated" if more else "complete"
    return Coverage(inventory, True, query, len(matched))

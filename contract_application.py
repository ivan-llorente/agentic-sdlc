"""Read every declared source at a single revision or produce no replacement."""
from typing import Protocol

from contract_domain import Document, Inventory, Practice


class ContractReader(Protocol):
    def read(self, source: str, revision: str) -> Document: ...


def collect(practice: Practice, revision: str, reader: ContractReader, *, allow_empty=False) -> Inventory:
    documents = tuple(reader.read(source, revision) for source in practice.sources)
    result = Inventory(practice, documents)
    result.require_reviewable(allow_empty)
    return result

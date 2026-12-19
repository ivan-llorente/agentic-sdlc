"""Compare a versioned design with an independently attested reading."""
from typing import Protocol

from contract_application import ContractReader, collect
from contract_domain import Practice
from proposal_domain import Comparison, Design, Mainline, Observation, Review, Target


def propose(target: Target, revision: str, origin: str, practice: Practice, profile_sha256: str,
            reader: ContractReader) -> Design:
    target.require_scope(practice)
    inventory = collect(practice, revision, reader)
    return Design(target, revision, origin, profile_sha256, inventory.documents[0])


class MainReader(Protocol):
    def observe(self, mainline: Mainline) -> Observation: ...


def compare(design: Design, mainline: Mainline, reader: MainReader, review: Review | None = None):
    design.status(review)
    if type(mainline) is not Mainline or mainline.target != design.target:
        raise ValueError("unexpected mainline")
    observed = reader.observe(mainline)
    if type(observed) is not Observation or observed.mainline != mainline:
        raise ValueError("unrelated reading")
    return Comparison(design, observed, review)

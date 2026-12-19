"""Local proposal boundary. Never builds a snapshot or accepts a report as proof."""
from dataclasses import dataclass, field
import hashlib
import subprocess

from contract_application import collect
from contract_domain import Document
from contract_producer import parse_practice
from openapi_reader import PinnedContracts, decode, operations, validate_source
from proposal_application import compare, propose
from proposal_domain import Comparison, Design, Mainline, Observation, Review, Target


class _MemoryContract:
    def __init__(self, content):
        self.content = content

    def read(self, source, revision):
        parsed = operations(self.content)
        return Document(source, hashlib.sha256(self.content).hexdigest(), parsed)


def _practice(profile, target):
    practice = parse_practice(decode(profile, 65536), target.repository)
    validate_source(target.source)
    return practice


@dataclass(frozen=True)
class Proposal:
    """Keep the original bytes available for review. Never trust a cached summary as input."""
    target: Target
    revision: str
    origin: str
    profile: bytes = field(repr=False)
    content: bytes = field(repr=False)
    design: Design = field(init=False)

    def __post_init__(self):
        if type(self.target) is not Target or type(self.profile) is not bytes or type(self.content) is not bytes:
            raise ValueError("expected a target and exact bytes")
        try:
            practice = _practice(self.profile, self.target)
            design = propose(self.target, self.revision, self.origin, practice,
                             hashlib.sha256(self.profile).hexdigest(), _MemoryContract(self.content))
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            raise ValueError("Check proposal, scope and profile.") from None
        object.__setattr__(self, "design", design)


class _MainContracts:
    def __init__(self, root, profile):
        self.root = root
        self.profile = profile

    def observe(self, mainline):
        practice = _practice(self.profile, mainline.target)
        mainline.target.require_scope(practice)
        inventory = collect(practice, mainline.commit, PinnedContracts(self.root))
        return Observation(mainline, inventory.documents[0])


def compare_main(proposal: Proposal, root, *, mainline: Mainline, review: Review | None = None) -> Comparison:
    """Use only a trusted local root independently bound to the attested target."""
    if type(proposal) is not Proposal:
        raise ValueError("expected a proposal")
    try:
        return compare(proposal.design, mainline, _MainContracts(root, proposal.profile), review)
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError, OSError, subprocess.SubprocessError):
        raise ValueError("Check review, target and attested reading. No comparison.") from None

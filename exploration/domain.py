"""Evidence within one authorized view. No storage, clock or provider."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

WITNESSES = {"completa", "recortada"}
COVERAGE = WITNESSES | {"fallida", "formato_desconocido"}


def require_text(*values):
    if not all(type(value) is str and value.strip() for value in values):
        raise ValueError("Missing identity or content")


@dataclass(frozen=True, slots=True)
class DeliveryRevision:
    """Successive decisions for a single fixed catalog entry."""
    number: int
    granted: bool

    def __post_init__(self):
        if type(self.number) is not int or self.number < 1 or type(self.granted) is not bool:
            raise ValueError("Invalid delivery revision")

    def confirms(self, copy, opening):
        return (self.granted and type(copy) is DeliveryRevision and self == copy
                and (opening is None or self == opening))


@dataclass(frozen=True, order=True)
class Item:
    key: str
    name: str
    text: str
    locator: str
    origin: str  # opaque lineage assigned by the supplier, shared by copies


@dataclass(frozen=True)
class Reading:
    source: str
    scope: str
    revision: str
    cut: int
    date: str
    coverage: str
    items: tuple[Item, ...]

    def validate(self):
        require_text(self.source, self.scope, self.revision, self.date, self.coverage)
        if type(self.cut) is not int or self.cut < 0 or self.coverage not in COVERAGE:
            raise ValueError("Invalid reading")
        if date.fromisoformat(self.date).isoformat() != self.date:
            raise ValueError("Expected YYYY-MM-DD")
        if type(self.items) is not tuple:
            raise ValueError("An explicit tuple of items is required")
        if self.items and self.coverage not in WITNESSES:
            raise ValueError("Failed readings cannot supply witnesses")
        for item in self.items:
            require_text(item.key, item.name, item.text, item.locator, item.origin)


@dataclass(frozen=True, order=True)
class Ref:
    source: str
    scope: str
    revision: str
    key: str


@dataclass(frozen=True)
class Evidence:
    ref: Ref
    item: Item
    cut: int
    date: str
    coverage: str
    previous: bool


@dataclass(frozen=True)
class Source:
    source: str
    scope: str
    latest: tuple[Reading, ...]
    evidence: tuple[Evidence, ...]
    conflicts: tuple[Ref, ...]


def _conflicts(history):
    """A revision is immutable even across retries at different cuts."""
    versions = defaultdict(set)
    censuses = defaultdict(list)
    for reading in history:
        for item in reading.items:
            versions[reading.revision, item.key].add(item)
        if reading.coverage == "completa":
            censuses[reading.revision].append({item.key for item in reading.items})
    return {(rev, key) for (rev, key), variants in versions.items()
            if len(variants) > 1 or any(key not in keys for keys in censuses[rev])}


def _source(source, scope, history):
    conflicts = _conflicts(history)
    batches = defaultdict(set)
    for reading in history:
        identity = reading.revision, reading.cut, reading.date, reading.coverage
        batches[identity].update(reading.items)
    cuts = defaultdict(list)
    for identity, items in batches.items():
        cuts[identity[1]].append(Reading(source, scope, *identity, tuple(sorted(items))))

    # Work backwards. The first sighting supersedes older versions, even
    # when disputed. An exhaustive reading bounds all further lookback.
    evidence, disputed, seen = [], set(), set()
    latest = max(cuts)
    for cut in sorted(cuts, reverse=True):
        attempts = cuts[cut]
        for reading in attempts:
            for item in reading.items:
                if item.key in seen:
                    continue
                ref = Ref(source, scope, reading.revision, item.key)
                if len(attempts) > 1 or (reading.revision, item.key) in conflicts:
                    disputed.add(ref)
                else:
                    evidence.append(Evidence(ref, item, cut, reading.date,
                                             reading.coverage, cut != latest))
        seen.update(item.key for reading in attempts for item in reading.items)
        if any(reading.coverage == "completa" for reading in attempts):
            # Also flag a disputed absence, including a contradictory empty set.
            for reading in attempts:
                for revision, key in conflicts:
                    if revision == reading.revision and key not in seen:
                        disputed.add(Ref(source, scope, revision, key))
            break
    last = sorted(cuts[latest], key=lambda r: (r.revision, r.date, r.coverage, r.items))
    return Source(source, scope, tuple(last), tuple(evidence), tuple(sorted(disputed)))


def sources(readings):
    groups = defaultdict(list)
    for reading in readings:
        reading.validate()
        groups[reading.source, reading.scope].append(reading)
    return tuple(_source(*key, groups[key]) for key in sorted(groups))


@dataclass(frozen=True)
class Link:
    refs: tuple[Ref, ...]  # all witnesses required together
    stage: str
    kind: str
    outcome: str | None = None
    for_goal: bool = False


@dataclass(frozen=True)
class Question:
    scope: str
    key: str
    text: str
    goal: str
    check: str
    owner: str
    links: tuple[Link, ...]
    requires: tuple[Ref, ...] = ()


@dataclass(frozen=True)
class Finding:
    stage: str
    kind: str
    outcome: str | None
    for_goal: bool
    support: tuple[Evidence, ...]

    @property
    def current(self):
        return all(not evidence.previous for evidence in self.support)


@dataclass(frozen=True)
class Synthesis:
    scope: str
    key: str
    question: Question | None
    findings: tuple[Finding, ...]
    dependencies: tuple[Evidence, ...] = ()

    @property
    def status(self):
        if self.question is None:
            return "asignacion_ambigua"
        outcomes = {f.outcome for f in self.findings
                    if f.current and f.kind == "ensayo" and f.for_goal
                    and f.outcome in ("positivo", "negativo")}
        if len(outcomes) == 2:
            return "conflicto"
        if outcomes:
            return "respaldado" if "positivo" in outcomes else "contraejemplo"
        return "pendiente"


def synthesize(reports, questions):
    """Resolve only active links, then check for incompatible assignments."""
    available = {e.ref: e for report in reports for e in report.evidence}
    definitions = defaultdict(set)
    dependencies = defaultdict(set)
    assignments = defaultdict(set)
    for question in questions:
        if type(question.requires) is not tuple:
            raise ValueError("Unspecified question dependencies")
        if not all(ref in available and not available[ref].previous for ref in question.requires):
            continue
        for link in question.links:
            if not link.refs or not all(ref in available for ref in link.refs):
                continue
            refs = tuple(sorted(set(link.refs)))
            if link.kind == "inferencia" and any(available[r].previous for r in refs):
                continue
            require_text(question.scope, question.key, question.text, question.goal,
                         question.check, question.owner, link.stage)
            if link.kind not in {"documentado", "observado", "contrato", "ensayo", "inferencia"}:
                raise ValueError("Unknown evidence type")
            key = question.scope, question.key
            dependencies[key].update(question.requires)
            definitions[key].add((question.text, question.goal, question.check, question.owner))
            outcome = (link.outcome if link.kind == "ensayo"
                       and link.outcome in ("positivo", "negativo") else None)
            assignments[refs].add((key, link.stage, link.kind, outcome, link.for_goal is True))

    ambiguous = set()
    findings = defaultdict(list)
    for refs in sorted(assignments):
        choices = assignments[refs]
        if len(choices) > 1:
            ambiguous.update(key for key, *_ in choices)
            continue
        ((key, stage, kind, outcome, for_goal),) = choices
        findings[key].append(Finding(stage, kind, outcome, for_goal, tuple(available[r] for r in refs)))

    results = []
    for key in sorted(definitions):
        if key in ambiguous or len(definitions[key]) != 1:
            results.append(Synthesis(*key, None, ()))
        else:
            (definition,) = definitions[key]
            required = tuple(available[r] for r in sorted(dependencies[key]))
            results.append(Synthesis(*key, Question(*key, *definition, ()),
                                     tuple(findings[key]), required))
    return tuple(results)

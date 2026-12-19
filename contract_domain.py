"""Contract inventory. Completeness is relative to an explicit list of documents."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Practice:
    practice: str
    producer: str
    repository: str
    sources: tuple[str, ...]
    kind: str
    repo_field: str
    method_field: str
    path_field: str
    limit: int

    def __post_init__(self):
        for value, maximum in ((self.practice, 80), (self.producer, 120), (self.repository, 500)):
            if not isinstance(value, str) or not value.isprintable() or not value.strip() or len(value) > maximum:
                raise ValueError("invalid scope")
        fields = (self.repo_field, self.method_field, self.path_field)
        if (not all(isinstance(s, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", s)
                    for s in (*fields, self.kind)) or len(set(fields)) != len(fields)):
            raise ValueError("invalid field mapping")
        if type(self.limit) is not int or not 1 <= self.limit <= 100:
            raise ValueError("invalid query limit")
        if (not 1 <= len(self.sources) <= 16 or not all(isinstance(s, str) for s in self.sources)
                or len(set(self.sources)) != len(self.sources)):
            raise ValueError("invalid source inventory")


@dataclass(frozen=True)
class Operation:
    method: str
    path: str

    def __post_init__(self):
        if type(self.method) is not str or self.method not in (
                "GET", "PUT", "POST", "DELETE", "OPTIONS", "HEAD", "PATCH", "TRACE"):
            raise ValueError("unsupported operation")
        if (type(self.path) is not str or not self.path.startswith("/") or not self.path.isprintable() or any(
                c.isspace() or c in "?#\\" for c in self.path) or len(self.title) > 140
                or not re.fullmatch(r"(?:[^{}]|\{[^{}/*]+\})+", self.path)):
            raise ValueError("invalid operation path")

    @property
    def title(self):
        return f"{self.method} {self.path}"


@dataclass(frozen=True)
class Document:
    source: str
    digest: str
    operations: tuple[Operation, ...]


def require_unambiguous(documents: tuple[Document, ...]):
    """Apply the same operation identity within one document and across sources."""
    found = set()
    templates = {}
    for doc in documents:
        if type(doc) is not Document or type(doc.source) is not str or type(doc.operations) is not tuple:
            raise ValueError("invalid document")
        for op in doc.operations:
            if type(op) is not Operation:
                raise ValueError("invalid operation")
            shape = re.sub(r"\{[^{}/*]+\}", "{}", op.path)
            if templates.setdefault(shape, op.path) != op.path:
                raise ValueError("ambiguous path templates")
            if op in found:
                raise ValueError("ambiguous operation")
            found.add(op)


@dataclass(frozen=True)
class Inventory:
    practice: Practice
    documents: tuple[Document, ...]

    def __post_init__(self):
        require_unambiguous(self.documents)
        if tuple(d.source for d in self.documents) != self.practice.sources:
            raise ValueError("incomplete inventory")

    def require_reviewable(self, allow_empty):
        if type(allow_empty) is not bool or not allow_empty and any(not d.operations for d in self.documents):
            raise ValueError("empty document requires explicit review")

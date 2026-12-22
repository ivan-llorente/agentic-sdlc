"""In-memory fixture. Grants are supplied by the test host, never by items."""
from dataclasses import dataclass

from .application import Request, View
from .domain import Question, Reading


@dataclass(frozen=True)
class Grant:
    request: Request
    source: str
    scope: str
    revision: str
    cut: int
    enumerate: bool
    read: bool


@dataclass(frozen=True)
class Mandate:
    request: Request
    question: Question


@dataclass
class Synthetic:
    readings: tuple[Reading, ...]
    questions: tuple[Mandate, ...]
    grants: tuple[Grant, ...]

    def _applicable(self, allowed):
        # The provider knows the full replacement history. Only the domain sees
        # visible retries together and can diagnose conflicting revisions.
        scopes = {(source, scope) for source, scope, _, _ in allowed}
        replaced = {}
        visible = []
        for reading in self.readings:
            scope = reading.source, reading.scope
            if not all(type(v) is str for v in scope) or scope not in scopes:
                continue
            if type(reading.cut) is not int or reading.cut < 0:
                if reading.coverage == "completa":
                    raise ValueError("Unknown replacement boundary")
                continue
            if type(reading.revision) is str and (*scope, reading.revision, reading.cut) in allowed:
                visible.append(reading)
            elif reading.coverage == "completa":
                # Invisible replacements cannot be passed to the domain, even
                # as markers. Remove what they superseded at the source.
                replaced[scope] = max(replaced.get(scope, -1), reading.cut)
        return tuple(r for r in visible if r.cut >= replaced.get((r.source, r.scope), -1))

    def open(self, request):
        permitted, denied = set(), set()
        for grant in self.grants:
            if grant.request != request or type(grant.cut) is not int:
                continue
            identity = grant.source, grant.scope, grant.revision, grant.cut
            if grant.enumerate is True and grant.read is True:
                permitted.add(identity)
            else:
                denied.add(identity)
        allowed = permitted - denied
        visible = self._applicable(allowed)
        cases = tuple(m.question for m in self.questions if m.request == request)
        token = request, visible, cases
        return View(request, token, visible, cases)

    def current(self, request, token):
        return self.open(request).token == token

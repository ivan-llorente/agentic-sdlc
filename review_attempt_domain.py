"""A local review attempt can finish without producing a plan."""
from dataclasses import dataclass


_OUTCOMES = ("planned", "invalid_input", "profile_mismatch", "denied", "unverified")


@dataclass(frozen=True)
class ReviewAttempt:
    binding_id: str
    attempt_id: str

    def _event(self, event_id: str, phase: str, at: str) -> dict:
        return dict(schema=1, binding_id=self.binding_id, attempt_id=self.attempt_id,
                    event_id=event_id, phase=phase, at=at)

    def started(self, event_id: str, at: str) -> dict:
        return self._event(event_id, "started", at)

    def finished(self, event_id: str, at: str, duration_ns: int, status: object) -> dict:
        outcome = status if type(status) is str and status in _OUTCOMES else "failed"
        return self._event(event_id, "finished", at) | dict(duration_ns=duration_ns, outcome=outcome)

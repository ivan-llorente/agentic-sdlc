"""Optional, process-local observations for a trusted terminal host."""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from inspect import iscoroutine
from threading import Event
from time import monotonic_ns
from uuid import uuid4

from review_attempt_application import run_observed
from review_tool import bind_restricted_review, bind_review


def _new_id() -> str:
    return uuid4().hex


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ObservedReview:
    binding_id: str
    review_commit: Callable[[], dict]
    _loss: Event

    @property
    def degraded(self) -> bool:
        """A local observation failed at least once on this binding."""
        return self._loss.is_set()


def bind_observed_review(*, observe: Callable[[dict], None], **assignment) -> ObservedReview:
    """Keep the handle and synchronous callback private. Expose only review_commit."""
    return _observe(bind_review(**assignment), observe)


def bind_observed_restricted_review(*, observe: Callable[[dict], None], **assignment) -> ObservedReview:
    """Observe the restricted operation with the same event contract."""
    return _observe(bind_restricted_review(**assignment), observe)


def _observe(review: Callable[[], dict], observe: Callable[[dict], None]) -> ObservedReview:
    binding_id = _new_id()
    loss = Event()

    def deliver(event: dict) -> None:
        returned = observe(event)
        if returned is not None:
            loss.set()
            if iscoroutine(returned):
                returned.close()

    def review_commit():
        return run_observed(review=review, binding_id=binding_id, observe=deliver,
                            mark_degraded=loss.set, new_id=_new_id, now=_now,
                            monotonic_ns=monotonic_ns)

    return ObservedReview(binding_id, review_commit, loss)

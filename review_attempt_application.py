"""Observe one invocation. Only the bound operation determines its result."""
from collections.abc import Callable

from review_attempt_domain import ReviewAttempt


def run_observed(*, review: Callable[[], dict], binding_id: str,
                 observe: Callable[[dict], None], mark_degraded: Callable[[], None],
                 new_id: Callable[[], str], now: Callable[[], str],
                 monotonic_ns: Callable[[], int]) -> dict:
    def emit(event: dict) -> None:
        try:
            observe(event)
        except Exception:
            mark_degraded()

    start = None
    try:
        attempt = ReviewAttempt(binding_id, new_id())
        emit(attempt.started(new_id(), now()))
        start = monotonic_ns()
    except Exception:
        mark_degraded()

    result = None
    try:
        result = review()
        return result
    finally:
        if start is not None:
            try:
                elapsed = monotonic_ns() - start
                status = result.get("status") if result is not None else None
                emit(attempt.finished(new_id(), now(), elapsed, status))
            except Exception:
                mark_degraded()

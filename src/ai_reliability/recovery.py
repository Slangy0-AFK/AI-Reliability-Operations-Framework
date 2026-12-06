"""Bounded retry with an event for every attempt."""

from typing import Callable, TypeVar

from .observability import EventLog

T = TypeVar("T")


def retry(operation: Callable[[], T], retries: int, log: EventLog, trace_id: str) -> T:
    if not 0 <= retries <= 10:
        raise ValueError("retries must be between 0 and 10")
    for attempt in range(1, retries + 2):
        log.emit(trace_id, "recovery", "attempt", attempt=attempt)
        try:
            result = operation()
        except Exception:
            log.emit(trace_id, "recovery", "failed", attempt=attempt)
            if attempt > retries:
                raise
        else:
            log.emit(trace_id, "recovery", "succeeded", attempt=attempt)
            return result
    raise RuntimeError("unreachable")

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from ..errors import CircuitOpen
from ..mathematics import (
    Constraint,
    Measurement,
    Uncertainty,
    estimate_proportion,
    retry_success_probability,
)

T = TypeVar("T")


def retry(operation: Callable[[], T], *, max_retries: int = 2, delay_seconds: float = 0.0) -> T:
    if not isinstance(max_retries, int) or isinstance(max_retries, bool):
        raise ValueError("max_retries must be an integer")
    Constraint("max_retries", minimum=0).require(max_retries)
    Constraint("delay_seconds", minimum=0).require(delay_seconds)
    for attempt in range(max_retries + 1):
        try:
            return operation()
        except Exception:
            if attempt >= max_retries:
                raise
            if delay_seconds:
                time.sleep(delay_seconds)
    raise AssertionError("unreachable")


class CircuitBreaker:
    def __init__(self, failure_threshold: int = 3, reset_seconds: float = 30.0) -> None:
        if failure_threshold < 1 or reset_seconds < 0:
            raise ValueError("invalid circuit breaker configuration")
        self.failure_threshold = failure_threshold
        self.reset_seconds = reset_seconds
        self.failures = 0
        self.attempts = 0
        self.observed_failures = 0
        self.opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        return self.opened_at is not None and time.monotonic() - self.opened_at < self.reset_seconds

    def call(self, operation: Callable[[], T]) -> T:
        if self.is_open:
            raise CircuitOpen("Circuit breaker is open")
        self.attempts += 1
        try:
            result = operation()
        except Exception:
            self.failures += 1
            self.observed_failures += 1
            if self.failures >= self.failure_threshold:
                self.opened_at = time.monotonic()
            raise
        self.failures = 0
        self.opened_at = None
        return result

    def failure_probability(self, *, confidence_level: float = 0.95) -> Uncertainty | None:
        """Wilson estimate from observed calls; independence/stationarity are assumptions."""
        if self.attempts == 0:
            return None
        return estimate_proportion(self.observed_failures, self.attempts, confidence_level=confidence_level)


@dataclass(frozen=True)
class RetryPlan:
    max_retries: int
    per_attempt_failure_probability: float

    @property
    def success_probability(self) -> float:
        return retry_success_probability(self.per_attempt_failure_probability, self.max_retries)

    @property
    def measurement(self) -> Measurement:
        return Measurement(
            "reliability.retry_success_probability", self.success_probability, "probability",
            "RetryPlan", "1 - per_attempt_failure_probability ** (max_retries + 1)",
            inputs=(
                ("per_attempt_failure_probability", self.per_attempt_failure_probability),
                ("max_retries", self.max_retries),
            ),
        )


class HealthRegistry:
    def __init__(self) -> None:
        self._checks: dict[str, Callable[[], bool]] = {}

    def register(self, name: str, check: Callable[[], bool]) -> None:
        self._checks[name] = check

    def check(self) -> dict[str, "HealthResult"]:
        results: dict[str, HealthResult] = {}
        for name, check in self._checks.items():
            try:
                results[name] = HealthResult(bool(check()))
            except Exception as exc:
                results[name] = HealthResult(False, f"{type(exc).__name__}: {exc}")
        return results


@dataclass(frozen=True)
class HealthResult:
    healthy: bool
    error: str | None = None

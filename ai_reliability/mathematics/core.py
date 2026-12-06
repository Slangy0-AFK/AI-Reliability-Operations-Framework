"""Shared measurement, constraint, uncertainty, and error calculations.

Functions are deliberately dependency-free and define their edge cases explicitly.
They provide measurements, not authority to bypass module-specific controls.
"""

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def validate_measurement_inputs(
    inputs: tuple[tuple[str, str | int | float | bool | None], ...]
) -> tuple[tuple[str, str | int | float | bool | None], ...]:
    if not isinstance(inputs, tuple):
        raise ValueError("inputs must be an immutable tuple")
    if not inputs:
        return inputs
    names = set()
    for name, value in inputs:
        if not name or name in names:
            raise ValueError("measurement input names must be non-empty and unique")
        if value is not None and not isinstance(value, (str, int, float, bool)):
            raise ValueError("measurement input values must be scalar")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("measurement inputs must be finite")
        names.add(name)
    return inputs


@dataclass(frozen=True, slots=True)
class Measurement:
    """A reproducible scalar measurement with units, provenance, and formula tag."""

    name: str
    value: float
    unit: str
    source: str
    formula: str
    measured_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    inputs: tuple[tuple[str, str | int | float | bool | None], ...] = ()
    confidence: float | None = None
    sample_size: int | None = None
    calculation_id: str | None = None

    def __post_init__(self) -> None:
        if not self.name or not self.unit or not self.source or not self.formula:
            raise ValueError("measurement name, unit, source, and formula are required")
        if not math.isfinite(self.value):
            raise ValueError("measurement value must be finite")
        if self.confidence is not None and not 0 <= self.confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")
        if self.sample_size is not None and self.sample_size < 0:
            raise ValueError("sample_size must be non-negative")
        if self.calculation_id is not None and not self.calculation_id:
            raise ValueError("calculation_id must be non-empty when supplied")
        if self.measured_at.tzinfo is None or self.measured_at.utcoffset() is None:
            raise ValueError("measured_at must be timezone-aware")
        validate_measurement_inputs(self.inputs)


@dataclass(frozen=True)
class Uncertainty:
    """Point estimate and confidence interval for a Bernoulli proportion."""

    estimate: float
    lower: float
    upper: float
    confidence_level: float
    successes: int
    trials: int
    method: str = "Wilson score interval"

    def __post_init__(self) -> None:
        if not (
            0 <= self.lower <= self.estimate <= self.upper <= 1
            and 0 < self.confidence_level < 1
            and 0 <= self.successes <= self.trials
        ):
            raise ValueError("invalid uncertainty interval")


@dataclass(frozen=True)
class Constraint:
    """Inclusive bounds for a scalar metric; None means that side is unbounded."""

    name: str
    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("constraint name is required")
        if self.minimum is not None and not math.isfinite(self.minimum):
            raise ValueError("minimum must be finite")
        if self.maximum is not None and not math.isfinite(self.maximum):
            raise ValueError("maximum must be finite")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("minimum cannot exceed maximum")

    def accepts(self, value: float) -> bool:
        return (
            math.isfinite(value)
            and (self.minimum is None or value >= self.minimum)
            and (self.maximum is None or value <= self.maximum)
        )

    def require(self, value: float) -> None:
        if not self.accepts(value):
            raise ValueError(f"{self.name}={value!r} violates configured bounds")


@dataclass(frozen=True)
class SetConstraint:
    """Exact allowlist constraint; never interpreted as a probabilistic score."""

    name: str
    allowed_values: frozenset[str]

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("constraint name is required")

    def accepts(self, value: str) -> bool:
        return value in self.allowed_values

    def require(self, value: str) -> None:
        if not self.accepts(value):
            raise ValueError(f"{self.name}={value!r} is not allowed")


def _finite_nonnegative(value: float, name: str) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")


def changed_fraction(previous: dict[str, Any], current: dict[str, Any]) -> float:
    """Changed top-level key fraction over the union of keys; empty/empty is 0."""
    keys = set(previous) | set(current)
    if not keys:
        return 0.0
    changed = sum(
        key not in previous or key not in current or previous[key] != current[key]
        for key in keys
    )
    return changed / len(keys)


def jaccard_distance(left: set[Any] | frozenset[Any], right: set[Any] | frozenset[Any]) -> float:
    """1 - intersection/union for set-valued content; empty/empty is 0."""
    union = left | right
    return 1.0 - len(left & right) / len(union) if union else 0.0


def quality_fraction(passed: int, total: int) -> float | None:
    """Fraction of records/conditions passed; undefined for no observations."""
    if not isinstance(passed, int) or isinstance(passed, bool):
        raise ValueError("passed must be an integer")
    if not isinstance(total, int) or isinstance(total, bool):
        raise ValueError("total must be an integer")
    if passed < 0 or total < 0 or passed > total:
        raise ValueError("require 0 <= passed <= total")
    return passed / total if total else None


def measure_complexity(operation_count: int, input_size: int, *, source: str) -> Measurement | None:
    """Report observed operation count per input item; not an asymptotic proof."""
    if (
        not isinstance(operation_count, int) or isinstance(operation_count, bool)
        or not isinstance(input_size, int) or isinstance(input_size, bool)
        or operation_count < 0 or input_size < 0 or not source
    ):
        raise ValueError("counts must be non-negative integers and source is required")
    if input_size == 0:
        return None
    return Measurement(
        "complexity.operations_per_item", operation_count / input_size, "operations/item", source,
        "observed_operation_count / input_size",
        inputs=(("operation_count", operation_count), ("input_size", input_size)),
        sample_size=input_size,
    )


def retrieval_metrics(
    relevant: set[str] | frozenset[str], retrieved: list[str] | tuple[str, ...]
) -> dict[str, float | None]:
    """Standard precision, recall and reciprocal rank for a single query."""
    unique_retrieved = list(dict.fromkeys(retrieved))
    hits = len(set(unique_retrieved) & set(relevant))
    precision = hits / len(unique_retrieved) if unique_retrieved else None
    recall = hits / len(relevant) if relevant else None
    rank = next((index for index, key in enumerate(unique_retrieved, 1) if key in relevant), None)
    return {
        "precision": precision,
        "recall": recall,
        "reciprocal_rank": 1 / rank if rank is not None else (0.0 if relevant else None),
    }


def combine_independent_errors(errors: list[float] | tuple[float, ...]) -> float:
    """Root-sum-square uncertainty propagation for independent absolute errors."""
    if any(not math.isfinite(error) or error < 0 for error in errors):
        raise ValueError("errors must be finite and non-negative")
    combined = math.hypot(*errors)
    if not math.isfinite(combined):
        raise ValueError("combined error is not finite")
    return combined


def normalize(value: float, minimum: float, maximum: float) -> float:
    """Linear map to [0,1], clamped at endpoints; constant ranges are invalid."""
    if not all(math.isfinite(item) for item in (value, minimum, maximum)) or minimum >= maximum:
        raise ValueError("finite value and an increasing finite range are required")
    if value <= minimum:
        return 0.0
    if value >= maximum:
        return 1.0
    if minimum < 0 < maximum:
        scale = max(abs(minimum), abs(maximum))
        return (value / scale - minimum / scale) / (maximum / scale - minimum / scale)
    return (value - minimum) / (maximum - minimum)


def relative_error(actual: float, reference: float) -> float | None:
    """Absolute relative error; undefined when reference is zero."""
    if not math.isfinite(actual) or not math.isfinite(reference):
        raise ValueError("actual and reference must be finite")
    result = abs(actual - reference) / abs(reference) if reference else None
    if result is not None and not math.isfinite(result):
        raise ValueError("relative error is not finite")
    return result


def weighted_sum(quantities: dict[str, float], rates: dict[str, float]) -> float:
    """Sum quantity*rate for matching keys; rejects negative/non-finite inputs."""
    total = 0.0
    for name, quantity in quantities.items():
        rate = rates.get(name, 0.0)
        _finite_nonnegative(quantity, f"quantity {name}")
        _finite_nonnegative(rate, f"rate {name}")
        total += quantity * rate
    if not math.isfinite(total):
        raise ValueError("weighted sum overflowed")
    return total


def estimate_proportion(
    successes: int, trials: int, *, confidence_level: float = 0.95
) -> Uncertainty | None:
    """Wilson score interval for independent Bernoulli observations.

    The normal quantile is provided for 90%, 95%, and 99% confidence; other
    levels are rejected rather than approximated without a statistics library.
    """
    z_values = {0.90: 1.6448536269514722, 0.95: 1.959963984540054, 0.99: 2.5758293035489004}
    if (
        not isinstance(successes, int) or isinstance(successes, bool)
        or not isinstance(trials, int) or isinstance(trials, bool)
        or trials < 0 or successes < 0 or successes > trials
    ):
        raise ValueError("require 0 <= successes <= trials")
    if confidence_level not in z_values:
        raise ValueError("confidence_level must be one of 0.90, 0.95, or 0.99")
    if trials == 0:
        return None
    z = z_values[confidence_level]
    estimate = successes / trials
    denominator = 1 + z * z / trials
    center = (estimate + z * z / (2 * trials)) / denominator
    margin = z * math.sqrt(estimate * (1 - estimate) / trials + z * z / (4 * trials * trials)) / denominator
    return Uncertainty(estimate, max(0.0, center - margin), min(1.0, center + margin),
                       confidence_level, successes, trials)


def risk_score(likelihood: float, impact: float) -> float:
    """Product of normalized likelihood and impact in [0,1]; reporting only."""
    if not math.isfinite(likelihood) or not math.isfinite(impact):
        raise ValueError("likelihood and impact must be finite")
    if not 0 <= likelihood <= 1 or not 0 <= impact <= 1:
        raise ValueError("likelihood and impact must be normalized to [0, 1]")
    return likelihood * impact


def retry_success_probability(failure_probability: float, retries: int) -> float:
    """Chance of >=1 success under independent, equal-probability attempts."""
    if not math.isfinite(failure_probability) or not 0 <= failure_probability <= 1:
        raise ValueError("failure_probability must be in [0, 1]")
    if not isinstance(retries, int) or isinstance(retries, bool) or retries < 0:
        raise ValueError("retries must be non-negative")
    return 1.0 - failure_probability ** (retries + 1)

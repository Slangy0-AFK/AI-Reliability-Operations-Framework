"""Small deterministic self-checks and non-assertive overhead measurement."""

import statistics
import time
from typing import Any

from .core import (
    Constraint,
    changed_fraction,
    estimate_proportion,
    retry_success_probability,
)
from ..observability.telemetry import Metrics
from .resources import allocate_budget


def run_mathematics_evaluation(*, repetitions: int = 1000) -> dict[str, Any]:
    """Run baseline comparisons and return reproducible inputs/results.

    Timing is informational only; it is not a pass/fail threshold because host
    scheduling and interpreter load vary.
    """
    if repetitions < 1:
        raise ValueError("repetitions must be positive")
    sample = {"context": {"a": 1, "b": 2}, "changed": {"a": 1, "b": 3}}

    def direct_baseline() -> float:
        previous, current = sample["context"], sample["changed"]
        keys = set(previous) | set(current)
        if not keys:
            return 0.0
        return sum(
            key not in previous or key not in current or previous[key] != current[key]
            for key in keys
        ) / len(keys)

    checks = {
        "empty-context-drift-is-zero": changed_fraction({}, {}) == 0.0,
        "context-drift-matches-direct-baseline": (
            changed_fraction(sample["context"], sample["changed"]) == direct_baseline()
        ),
        "wilson-interval-contains-estimate": (
            (estimate := estimate_proportion(7, 10)) is not None
            and estimate.lower <= estimate.estimate <= estimate.upper
        ),
        "retry-model-matches-independent-baseline": abs(
            retry_success_probability(0.2, 2) - (1 - 0.2**3)
        ) < 1e-12,
        "constraint-rejects-over-budget-value": not Constraint("budget", maximum=4).accepts(5),
        "allocation-respects-cap": (
            (allocation := allocate_budget([("a", 2, 3), ("b", 4, 5)], 4)).used_budget <= 4
        ),
    }
    changed_fraction(sample["context"], sample["changed"])
    direct_baseline()
    shared_times = []
    baseline_times = []
    for iteration in range(5):
        operations = (
            (changed_fraction, (sample["context"], sample["changed"]))
            if iteration % 2 == 0 else (direct_baseline, ())
        )
        start = time.perf_counter()
        if operations[1]:
            for _ in range(repetitions):
                operations[0](*operations[1])
        else:
            for _ in range(repetitions):
                operations[0]()
        elapsed = time.perf_counter() - start
        (shared_times if iteration % 2 == 0 else baseline_times).append(elapsed)
    math_seconds = statistics.median(shared_times)
    baseline_seconds = statistics.median(baseline_times)
    metric_times = []
    scalar_times = []
    value = changed_fraction(sample["context"], sample["changed"])
    for iteration in range(5):
        start = time.perf_counter()
        if iteration % 2 == 0:
            metrics = Metrics()
            for _ in range(repetitions):
                metrics.observe(
                    "benchmark.drift", value, unit="fraction", source="math-evaluation",
                    formula="changed key ratio",
                )
            metric_times.append(time.perf_counter() - start)
        else:
            records: list[float] = []
            for _ in range(repetitions):
                records.append(value)
            scalar_times.append(time.perf_counter() - start)
    measurement_seconds = statistics.median(metric_times)
    scalar_seconds = statistics.median(scalar_times)
    return {
        "checks": checks,
        "summary": {
            "executed": len(checks),
            "passed": sum(checks.values()),
            "failed": len(checks) - sum(checks.values()),
        },
        "inputs": {"repetitions": repetitions, "context_key_count": 2},
        "timing_repeats": 5,
        "timing_seconds": {
            "shared_drift_calculation": math_seconds,
            "direct_loop_baseline": baseline_seconds,
            "ratio_to_baseline": math_seconds / baseline_seconds if baseline_seconds else None,
            "metrics_observation": measurement_seconds,
            "scalar_list_append_baseline": scalar_seconds,
            "metrics_observation_ratio": measurement_seconds / scalar_seconds if scalar_seconds else None,
        },
        "limitations": [
            "The timing compares the shared function with an equivalent direct-loop baseline; it is a local micro-measurement, not production overhead.",
            "Metric observation records compact samples; materializing Measurement objects later is not included in this ingestion timing.",
            "The allocation check verifies feasibility, not optimality.",
        ],
    }

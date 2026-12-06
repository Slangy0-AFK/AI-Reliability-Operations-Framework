"""Correctness-gated paired timings for equivalent deterministic operations."""

import copy
import statistics
import time
from collections.abc import Callable
from typing import Any


def compare_equivalent(
    baseline: Callable[[Any], Any], project: Callable[[Any], Any], inputs: Any, *,
    iterations: int = 1, rounds: int = 5,
    equivalent: Callable[[Any, Any], bool] | None = None,
) -> dict[str, Any]:
    """Time matching calls in alternating order after checking their outputs.

    Both paths include a deepcopy of identical inputs and an output check on
    each call. Callers must provide deterministic operations and appropriate
    output equivalence.
    """
    for name, value in (("iterations", iterations), ("rounds", rounds)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    equal = equivalent or (lambda left, right: left == right)
    expected = baseline(copy.deepcopy(inputs))
    if not equal(expected, project(copy.deepcopy(inputs))):
        raise ValueError("baseline and project outputs do not match")
    samples: dict[str, list[dict[str, float]]] = {"baseline": [], "project": []}
    for round_index in range(rounds):
        order = ("baseline", "project") if round_index % 2 == 0 else ("project", "baseline")
        for name in order:
            operation = baseline if name == "baseline" else project
            start_cpu, start = time.process_time(), time.perf_counter()
            for _ in range(iterations):
                result = operation(copy.deepcopy(inputs))
                if not equal(expected, result):
                    raise ValueError(f"{name} output changed during timing")
            seconds, cpu = time.perf_counter() - start, time.process_time() - start_cpu
            samples[name].append({"wall_seconds": seconds, "process_cpu_seconds": cpu})
    baseline_time = statistics.median(sample["wall_seconds"] for sample in samples["baseline"])
    project_time = statistics.median(sample["wall_seconds"] for sample in samples["project"])
    if baseline_time <= 0 or project_time <= 0:
        raise ValueError("timer resolution is insufficient for this workload")
    return {
        "baseline_median_seconds": baseline_time, "project_median_seconds": project_time,
        "speedup": baseline_time / project_time, "rounds": rounds, "iterations": iterations,
        "samples": samples,
        "boundary": (
            "timing includes input deepcopy, operation and per-call output checks; excludes preflight; "
            "process CPU excludes child processes"
        ),
    }

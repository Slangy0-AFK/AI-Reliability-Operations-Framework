"""Resource measurement and a transparent single-budget allocation heuristic."""

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


def fits_budget(required: Mapping[str, float], available: Mapping[str, float]) -> bool:
    """Return whether each requested resource is within its corresponding cap."""
    for name, amount in (*required.items(), *available.items()):
        if not name or not math.isfinite(amount) or amount < 0:
            raise ValueError("resource names and amounts must be valid and non-negative")
    for name, amount in required.items():
        capacity = available.get(name, 0.0)
        if amount > capacity:
            return False
    return True


def serialized_size(value: Any) -> int:
    """UTF-8 byte length of canonical JSON; excludes DB/index/runtime overhead."""
    return len(json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8"))


@dataclass(frozen=True)
class Allocation:
    selected: tuple[str, ...]
    used_budget: float
    total_value: float
    remaining_budget: float
    method: str = "greedy value-per-resource heuristic"


def allocate_budget(
    candidates: Sequence[tuple[str, float, float]], budget: float
) -> Allocation:
    """Greedy 0/1 selection by value/resource ratio for one additive budget.

    Each tuple is (identifier, resource_cost, value). This is a lightweight
    heuristic, not a globally optimal knapsack solver. Dependencies, uncertainty,
    fairness, and multidimensional resources are intentionally not modeled.
    """
    if not math.isfinite(budget) or budget < 0:
        raise ValueError("budget must be finite and non-negative")
    names: set[str] = set()
    for name, cost, value in candidates:
        if not name or name in names:
            raise ValueError("candidate identifiers must be unique and non-empty")
        names.add(name)
        if not math.isfinite(cost) or cost < 0 or not math.isfinite(value) or value < 0:
            raise ValueError("candidate costs and values must be finite and non-negative")
    ranked = sorted(
        enumerate(candidates),
        key=lambda item: (
            -(float("inf") if item[1][1] == 0 and item[1][2] > 0 else (
                item[1][2] / item[1][1] if item[1][1] else 0.0
            )),
            item[0],
        ),
    )
    selected: list[str] = []
    used = total_value = 0.0
    for _, (name, cost, value) in ranked:
        if used + cost <= budget:
            selected.append(name)
            used += cost
            total_value += value
            if not math.isfinite(total_value):
                raise ValueError("allocation value overflowed")
    return Allocation(tuple(selected), used, total_value, budget - used)

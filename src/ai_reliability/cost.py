"""Cost estimates from caller-supplied units and prices only."""

import math
from typing import Mapping


def estimate(usage: Mapping[str, float], prices: Mapping[str, float]) -> float:
    missing = usage.keys() - prices.keys()
    if missing:
        raise ValueError(f"missing prices for: {', '.join(sorted(missing))}")
    if any(not math.isfinite(value) or value < 0 for value in (*usage.values(), *prices.values())):
        raise ValueError("usage and prices must be finite and nonnegative")
    return sum(amount * prices[unit] for unit, amount in usage.items())


def summarize(tasks: list[dict[str, object]], prices: Mapping[str, float]) -> dict[str, float | int | None]:
    amounts = [(task, estimate(task["usage"], prices)) for task in tasks]
    successful = [cost for task, cost in amounts if task["status"] == "success"]
    recovered = [cost for task, cost in amounts if task["status"] == "recovered"]
    failed = [cost for task, cost in amounts if task["status"] == "failed"]
    total = sum(cost for _, cost in amounts)
    return {"total": total, "tasks": len(tasks), "per_task": total / len(tasks) if tasks else None,
            "per_success": total / len(successful) if successful else None,
            "per_recovered": sum(recovered) / len(recovered) if recovered else None, "failure_cost": sum(failed)}

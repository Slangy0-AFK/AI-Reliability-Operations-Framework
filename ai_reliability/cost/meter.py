from dataclasses import dataclass
import math
from typing import Any

from ..mathematics import Measurement, relative_error, weighted_sum
from ..models import to_jsonable


@dataclass(frozen=True)
class CostRates:
    model_input_per_token: float = 0.0
    model_output_per_token: float = 0.0
    compute_per_cpu_second: float = 0.0
    memory_per_gb_second: float = 0.0
    storage_per_gb_day: float = 0.0
    network_per_gb: float = 0.0
    energy_per_kwh: float = 0.0
    coordination_per_second: float = 0.0
    recovery_per_second: float = 0.0

    def __post_init__(self) -> None:
        if any(not math.isfinite(value) or value < 0 for value in self.__dict__.values()):
            raise ValueError("Rates must be finite and non-negative")


@dataclass(frozen=True)
class Usage:
    task_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    cpu_seconds: float = 0.0
    memory_gb_seconds: float = 0.0
    storage_gb_days: float = 0.0
    network_gb: float = 0.0
    energy_kwh: float = 0.0
    coordination_seconds: float = 0.0
    recovery_seconds: float = 0.0
    completed: bool = True
    successful: bool = True
    retries: int = 0

    def __post_init__(self) -> None:
        token_counts = (self.input_tokens, self.output_tokens, self.retries)
        if any(not isinstance(value, int) or isinstance(value, bool) for value in token_counts):
            raise ValueError("token counts and retries must be integers")
        quantities = tuple(value for name, value in self.__dict__.items()
                           if name not in {"task_id", "completed", "successful"})
        if not self.task_id or any(not math.isfinite(value) or value < 0 for value in quantities):
            raise ValueError("task_id is required and usage quantities must be non-negative")
        if self.successful and not self.completed:
            raise ValueError("a successful task must be completed")


class CostMeter:
    def __init__(self, rates: CostRates) -> None:
        self.rates = rates
        self._usage: list[Usage] = []

    def record(self, usage: Usage) -> float:
        self._usage.append(usage)
        return self.cost(usage)

    def cost(self, usage: Usage) -> float:
        return weighted_sum(self._quantities(usage), self._rates())

    @staticmethod
    def _quantities(usage: Usage) -> dict[str, float]:
        return {
            "model_input": usage.input_tokens,
            "model_output": usage.output_tokens,
            "compute": usage.cpu_seconds,
            "memory": usage.memory_gb_seconds,
            "storage": usage.storage_gb_days,
            "network": usage.network_gb,
            "energy": usage.energy_kwh,
            "coordination": usage.coordination_seconds,
            "recovery": usage.recovery_seconds,
        }

    def _rates(self) -> dict[str, float]:
        return {
            "model_input": self.rates.model_input_per_token,
            "model_output": self.rates.model_output_per_token,
            "compute": self.rates.compute_per_cpu_second,
            "memory": self.rates.memory_per_gb_second,
            "storage": self.rates.storage_per_gb_day,
            "network": self.rates.network_per_gb,
            "energy": self.rates.energy_per_kwh,
            "coordination": self.rates.coordination_per_second,
            "recovery": self.rates.recovery_per_second,
        }

    def report(self) -> dict[str, Any]:
        total = sum(self.cost(item) for item in self._usage)
        completed = sum(item.completed for item in self._usage)
        successful = sum(item.successful for item in self._usage)
        total_input_tokens = sum(item.input_tokens for item in self._usage)
        total_output_tokens = sum(item.output_tokens for item in self._usage)
        total_cpu_seconds = sum(item.cpu_seconds for item in self._usage)
        total_memory_gb_seconds = sum(item.memory_gb_seconds for item in self._usage)
        total_energy_kwh = sum(item.energy_kwh for item in self._usage)
        total_storage_gb_days = sum(item.storage_gb_days for item in self._usage)
        total_coordination_seconds = sum(item.coordination_seconds for item in self._usage)
        total_recovery_seconds = sum(item.recovery_seconds for item in self._usage)
        measurements = [
            Measurement(
                "cost.total", total, "configured_currency_units", "CostMeter",
                "sum(measured_quantity * configured_rate)",
                inputs=tuple(
                    [(f"quantity.{name}", value) for name, value in self._total_quantities().items()]
                    + [(f"rate.{name}", value) for name, value in self._rates().items()]
                ),
                sample_size=len(self._usage),
            ),
        ]
        if completed:
            measurements.append(Measurement(
                "cost.per_completed_task", total / completed, "configured_currency_units/task",
                "CostMeter", "total_cost / completed_tasks",
                inputs=(("total_cost", total), ("completed_tasks", completed)),
                sample_size=completed,
            ))
        if successful:
            measurements.append(Measurement(
                "cost.per_successful_task", total / successful, "configured_currency_units/task",
                "CostMeter", "total_cost_including_failed_attempts / successful_tasks",
                inputs=(("total_cost", total), ("successful_tasks", successful)),
                sample_size=successful,
            ))
        if total_energy_kwh:
            measurements.append(Measurement(
                "efficiency.output_tokens_per_kwh", total_output_tokens / total_energy_kwh,
                "output_tokens/kWh", "CostMeter", "output_tokens / measured_energy_kwh",
                sample_size=len(self._usage),
            ))
        if total_cpu_seconds:
            measurements.append(Measurement(
                "efficiency.output_tokens_per_cpu_second", total_output_tokens / total_cpu_seconds,
                "output_tokens/CPU_second", "CostMeter", "output_tokens / measured_cpu_seconds",
                sample_size=len(self._usage),
            ))
        if total_memory_gb_seconds:
            measurements.append(Measurement(
                "efficiency.output_tokens_per_gb_second", total_output_tokens / total_memory_gb_seconds,
                "output_tokens/GB_second", "CostMeter", "output_tokens / measured_memory_gb_seconds",
                sample_size=len(self._usage),
            ))
        if completed and total_storage_gb_days:
            measurements.append(Measurement(
                "cost.storage_gb_days_per_completed_task", total_storage_gb_days / completed,
                "GB_days/task", "CostMeter", "storage_gb_days / completed_tasks",
                sample_size=completed,
            ))
        return {
            "tasks_measured": len(self._usage),
            "successful_tasks": successful,
            "failed_tasks": len(self._usage) - successful,
            "retries": sum(item.retries for item in self._usage),
            "total_cost": total,
            "cost_per_completed_task": total / completed if completed else None,
            "cost_per_successful_task": total / successful if successful else None,
            "rates": self.rates.__dict__,
            "resource_totals": {
                "input_tokens": total_input_tokens, "output_tokens": total_output_tokens,
                "cpu_seconds": total_cpu_seconds, "memory_gb_seconds": total_memory_gb_seconds,
                "energy_kwh": total_energy_kwh,
                "storage_gb_days": total_storage_gb_days,
                "coordination_seconds": total_coordination_seconds,
                "recovery_seconds": total_recovery_seconds,
            },
            "measurements": to_jsonable(measurements),
        }

    def _total_quantities(self) -> dict[str, float]:
        totals = dict.fromkeys(self._rates(), 0.0)
        for usage in self._usage:
            for name, value in self._quantities(usage).items():
                totals[name] += value
        return totals

    @staticmethod
    def compare(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
        old, new = before["total_cost"], after["total_cost"]
        if not math.isfinite(old) or not math.isfinite(new) or old < 0 or new < 0:
            raise ValueError("comparison costs must be finite and non-negative")
        relative = relative_error(new, old)
        relative_change = (new - old) / old if old else None
        if relative_change is not None and not math.isfinite(relative_change):
            raise ValueError("relative cost change is not finite")
        return {"before": old, "after": new, "difference": new - old,
                "relative_change": relative_change,
                "absolute_relative_change": relative}

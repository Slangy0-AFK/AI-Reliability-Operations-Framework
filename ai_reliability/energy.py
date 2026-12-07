"""Transparent hourly energy and retrofit scenario calculations."""

import json
import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import to_jsonable


def _nonnegative(value: float, name: str) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"{name} must be finite and non-negative")


@dataclass(frozen=True)
class EnergyInterval:
    timestamp: datetime
    demand_kwh: float
    renewable_kwh: float
    grid_available: bool
    grid_price_per_kwh: float | None

    def __post_init__(self) -> None:
        if not isinstance(self.timestamp, datetime):
            raise ValueError("timestamp must be a datetime")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        _nonnegative(self.demand_kwh, "demand_kwh")
        _nonnegative(self.renewable_kwh, "renewable_kwh")
        if not isinstance(self.grid_available, bool):
            raise ValueError("grid_available must be a bool")
        if self.grid_price_per_kwh is not None:
            _nonnegative(self.grid_price_per_kwh, "grid_price_per_kwh")
        if self.grid_available and self.grid_price_per_kwh is None:
            raise ValueError("a grid price is required when the grid is available")


@dataclass(frozen=True)
class BatterySystem:
    capacity_kwh: float
    initial_soc_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    charge_efficiency: float
    discharge_efficiency: float
    reserve_kwh: float = 0.0

    def __post_init__(self) -> None:
        for name in (
            "capacity_kwh",
            "initial_soc_kwh",
            "max_charge_kw",
            "max_discharge_kw",
            "reserve_kwh",
        ):
            _nonnegative(getattr(self, name), name)
        if self.capacity_kwh <= 0:
            raise ValueError("capacity_kwh must be positive")
        if not self.reserve_kwh <= self.initial_soc_kwh <= self.capacity_kwh:
            raise ValueError("initial state of charge must be within reserve and capacity")
        for name in ("charge_efficiency", "discharge_efficiency"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 < value <= 1
            ):
                raise ValueError(f"{name} must be greater than 0 and at most 1")
        if self.reserve_kwh > self.capacity_kwh:
            raise ValueError("reserve_kwh cannot exceed battery capacity")


@dataclass(frozen=True)
class GeneratorSystem:
    max_output_kw: float
    cost_per_kwh: float

    def __post_init__(self) -> None:
        _nonnegative(self.max_output_kw, "max_output_kw")
        _nonnegative(self.cost_per_kwh, "cost_per_kwh")


@dataclass(frozen=True)
class EnergyScenario:
    name: str
    intervals: tuple[EnergyInterval, ...]
    battery: BatterySystem | None = None
    generator: GeneratorSystem | None = None
    capital_cost: float = 0.0
    interval_hours: float = 1.0

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("scenario name is required")
        if not isinstance(self.intervals, tuple) or not self.intervals:
            raise ValueError("intervals must be a non-empty tuple")
        if any(not isinstance(row, EnergyInterval) for row in self.intervals):
            raise ValueError("all intervals must be EnergyInterval values")
        if any(
            current.timestamp <= previous.timestamp
            for previous, current in zip(self.intervals, self.intervals[1:])
        ):
            raise ValueError("interval timestamps must be strictly increasing")
        _nonnegative(self.capital_cost, "capital_cost")
        if (
            isinstance(self.interval_hours, bool)
            or not isinstance(self.interval_hours, (int, float))
            or not math.isfinite(self.interval_hours)
            or self.interval_hours <= 0
        ):
            raise ValueError("interval_hours must be finite and positive")


@dataclass(frozen=True)
class RetrofitOption:
    name: str
    capital_cost: float
    renewable_additions_kwh: tuple[float, ...] = ()
    battery: BatterySystem | None = None
    generator: GeneratorSystem | None = None

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("retrofit option name is required")
        _nonnegative(self.capital_cost, "capital_cost")
        if not isinstance(self.renewable_additions_kwh, tuple):
            raise ValueError("renewable_additions_kwh must be an immutable tuple")
        for value in self.renewable_additions_kwh:
            _nonnegative(value, "renewable_additions_kwh")


@dataclass(frozen=True)
class EnergyScenarioResult:
    scenario_name: str
    evidence_kind: str
    intervals: tuple[dict[str, Any], ...]
    summary: dict[str, Any]
    assumptions: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return to_jsonable(self)


class EnergyPlanner:
    """Run reproducible energy-balance scenarios; results are simulations, not site findings."""

    ASSUMPTIONS = (
        "Each interval has constant average demand and renewable generation.",
        "Renewable generation serves load first; surplus charges storage before curtailment.",
        "Grid-connected residual demand is supplied by the grid; storage is not discharged for arbitrage.",
        "During outages, storage serves residual load before the generator.",
        "No grid export, grid charging, cooling, fuel constraints, degradation, or maintenance is modeled.",
        "Capital cost is kept separate; it is not annualized or amortized.",
    )

    def __init__(self) -> None:
        self._results: list[EnergyScenarioResult] = []

    def run(self, scenario: EnergyScenario) -> EnergyScenarioResult:
        state_of_charge = scenario.battery.initial_soc_kwh if scenario.battery else 0.0
        rows: list[dict[str, Any]] = []
        for interval in scenario.intervals:
            direct_renewable = min(interval.demand_kwh, interval.renewable_kwh)
            surplus = interval.renewable_kwh - direct_renewable
            charge_input = 0.0
            battery_output = 0.0
            battery_loss = 0.0
            if scenario.battery is not None:
                battery = scenario.battery
                available_capacity_input = (
                    battery.capacity_kwh - state_of_charge
                ) / battery.charge_efficiency
                charge_input = min(
                    surplus,
                    battery.max_charge_kw * scenario.interval_hours,
                    available_capacity_input,
                )
                stored_energy = charge_input * battery.charge_efficiency
                state_of_charge += stored_energy
                battery_loss += charge_input - stored_energy

            remaining_demand = interval.demand_kwh - direct_renewable
            if not interval.grid_available and scenario.battery is not None:
                battery = scenario.battery
                available_output = max(
                    0.0, state_of_charge - battery.reserve_kwh
                ) * battery.discharge_efficiency
                battery_output = min(
                    remaining_demand,
                    battery.max_discharge_kw * scenario.interval_hours,
                    available_output,
                )
                withdrawn_energy = battery_output / battery.discharge_efficiency
                state_of_charge -= withdrawn_energy
                battery_loss += withdrawn_energy - battery_output
                remaining_demand -= battery_output

            generator_output = 0.0
            grid_import = 0.0
            if interval.grid_available:
                grid_import = remaining_demand
                remaining_demand = 0.0
            elif scenario.generator is not None:
                generator_output = min(
                    remaining_demand,
                    scenario.generator.max_output_kw * scenario.interval_hours,
                )
                remaining_demand -= generator_output

            grid_cost = (
                grid_import * interval.grid_price_per_kwh
                if interval.grid_price_per_kwh is not None
                else 0.0
            )
            generator_cost = (
                generator_output * scenario.generator.cost_per_kwh
                if scenario.generator is not None
                else 0.0
            )
            rows.append({
                "timestamp": interval.timestamp,
                "demand_kwh": interval.demand_kwh,
                "renewable_generation_kwh": interval.renewable_kwh,
                "renewable_to_load_kwh": direct_renewable,
                "battery_charge_input_kwh": charge_input,
                "battery_discharge_output_kwh": battery_output,
                "battery_state_of_charge_kwh": state_of_charge,
                "battery_loss_kwh": battery_loss,
                "grid_import_kwh": grid_import,
                "generator_output_kwh": generator_output,
                "unserved_kwh": remaining_demand,
                "curtailed_renewable_kwh": surplus - charge_input,
                "grid_cost": grid_cost,
                "generator_cost": generator_cost,
            })

        total_demand = math.fsum(row["demand_kwh"] for row in rows)
        renewable_to_load = math.fsum(row["renewable_to_load_kwh"] for row in rows)
        grid_import = math.fsum(row["grid_import_kwh"] for row in rows)
        generator_output = math.fsum(row["generator_output_kwh"] for row in rows)
        unserved = math.fsum(row["unserved_kwh"] for row in rows)
        operating_cost = math.fsum(
            row["grid_cost"] + row["generator_cost"] for row in rows
        )
        summary = {
            "interval_count": len(rows),
            "interval_hours": scenario.interval_hours,
            "total_demand_kwh": total_demand,
            "direct_renewable_to_load_kwh": renewable_to_load,
            "direct_renewable_fraction": (
                renewable_to_load / total_demand if total_demand else None
            ),
            "grid_import_kwh": grid_import,
            "generator_output_kwh": generator_output,
            "unserved_kwh": unserved,
            "unserved_fraction": unserved / total_demand if total_demand else None,
            "curtailed_renewable_kwh": math.fsum(
                row["curtailed_renewable_kwh"] for row in rows
            ),
            "battery_loss_kwh": math.fsum(row["battery_loss_kwh"] for row in rows),
            "operating_cost": operating_cost,
            "capital_cost": scenario.capital_cost,
            "currency_units": "caller_configured",
            "evidence_kind": "simulated",
            "measured_savings": False,
        }
        result = EnergyScenarioResult(
            scenario.name,
            "simulated",
            tuple(rows),
            summary,
            self.ASSUMPTIONS,
        )
        self._results.append(result)
        return result

    def evaluate_retrofit(
        self,
        baseline: EnergyScenario,
        option: RetrofitOption,
    ) -> dict[str, Any]:
        if option.renewable_additions_kwh and (
            len(option.renewable_additions_kwh) != len(baseline.intervals)
        ):
            raise ValueError("renewable additions must match the baseline interval count")
        additions = option.renewable_additions_kwh or (0.0,) * len(baseline.intervals)
        candidate = EnergyScenario(
            name=option.name,
            intervals=tuple(
                replace(row, renewable_kwh=row.renewable_kwh + additions[index])
                for index, row in enumerate(baseline.intervals)
            ),
            battery=option.battery or baseline.battery,
            generator=option.generator or baseline.generator,
            capital_cost=baseline.capital_cost + option.capital_cost,
            interval_hours=baseline.interval_hours,
        )
        baseline_result = self.run(baseline)
        candidate_result = self.run(candidate)
        baseline_operating_cost = baseline_result.summary["operating_cost"]
        candidate_operating_cost = candidate_result.summary["operating_cost"]
        return {
            "baseline": baseline_result.as_dict(),
            "candidate": candidate_result.as_dict(),
            "comparison": {
                "basis": "same demand, grid availability, tariffs, and time intervals",
                "operating_cost_difference": (
                    candidate_operating_cost - baseline_operating_cost
                ),
                "potential_operating_cost_reduction": max(
                    0.0, baseline_operating_cost - candidate_operating_cost
                ),
                "capital_cost_difference": (
                    candidate_result.summary["capital_cost"]
                    - baseline_result.summary["capital_cost"]
                ),
                "demonstrated_savings": False,
                "evidence_kind": "simulated",
            },
        }

    def report(self) -> dict[str, Any]:
        return {
            "scenario_count": len(self._results),
            "evidence_kind": "simulated",
            "scenarios": [result.as_dict() for result in self._results],
        }

    def write_report(self, path: Path | str) -> dict[str, Any]:
        report = self.report()
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as output:
            json.dump(report, output, indent=2, sort_keys=True)
            output.write("\n")
        return report

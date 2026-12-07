"""Run a synthetic hourly dispatch example; no facility measurements are used."""

import json
from datetime import datetime, timedelta, timezone

from ai_reliability import (
    BatterySystem,
    EnergyInterval,
    EnergyPlanner,
    EnergyScenario,
    GeneratorSystem,
    RetrofitOption,
)


def main() -> None:
    start = datetime(2026, 1, 1, 8, tzinfo=timezone.utc)
    baseline = EnergyScenario(
        "synthetic-baseline",
        (
            EnergyInterval(start, 2.0, 0.0, True, 0.2),
            EnergyInterval(start + timedelta(hours=4), 2.0, 4.0, True, 0.2),
            EnergyInterval(start + timedelta(hours=10), 3.0, 0.2, False, None),
        ),
        generator=GeneratorSystem(max_output_kw=1.0, cost_per_kwh=0.5),
    )
    planner = EnergyPlanner()
    result = planner.evaluate_retrofit(
        baseline,
        RetrofitOption(
            "synthetic-solar-storage",
            capital_cost=100.0,
            renewable_additions_kwh=(0.0, 1.0, 0.5),
            battery=BatterySystem(
                capacity_kwh=3.0,
                initial_soc_kwh=0.0,
                max_charge_kw=1.5,
                max_discharge_kw=1.0,
                charge_efficiency=0.9,
                discharge_efficiency=0.9,
            ),
        ),
    )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

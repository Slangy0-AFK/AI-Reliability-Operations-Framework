import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ai_reliability import (
    BatterySystem,
    EnergyInterval,
    EnergyPlanner,
    EnergyScenario,
    GeneratorSystem,
    RetrofitOption,
)


class EnergyPlannerTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def test_hourly_dispatch_balances_energy_during_grid_outage(self):
        scenario = EnergyScenario(
            "outage-case",
            (
                EnergyInterval(self.start, 4, 6, True, 0.2),
                EnergyInterval(self.start + timedelta(hours=1), 4, 0, False, None),
                EnergyInterval(self.start + timedelta(hours=2), 3, 1, True, 0.2),
            ),
            battery=BatterySystem(
                capacity_kwh=4,
                initial_soc_kwh=0,
                max_charge_kw=2,
                max_discharge_kw=2,
                charge_efficiency=1,
                discharge_efficiency=1,
            ),
            generator=GeneratorSystem(max_output_kw=1, cost_per_kwh=0.5),
        )

        result = EnergyPlanner().run(scenario)

        self.assertEqual("simulated", result.evidence_kind)
        self.assertEqual(0, result.intervals[0]["grid_import_kwh"])
        self.assertEqual(2, result.intervals[0]["battery_charge_input_kwh"])
        self.assertEqual(2, result.intervals[1]["battery_discharge_output_kwh"])
        self.assertEqual(1, result.intervals[1]["generator_output_kwh"])
        self.assertEqual(1, result.intervals[1]["unserved_kwh"])
        self.assertEqual(2, result.summary["grid_import_kwh"])
        self.assertEqual(1, result.summary["generator_output_kwh"])
        self.assertEqual(1, result.summary["unserved_kwh"])
        self.assertAlmostEqual(0.9, result.summary["operating_cost"])
        self.assertFalse(result.summary["measured_savings"])
        for interval in result.intervals:
            served_and_unserved = sum(
                interval[key]
                for key in (
                    "renewable_to_load_kwh",
                    "battery_discharge_output_kwh",
                    "grid_import_kwh",
                    "generator_output_kwh",
                    "unserved_kwh",
                )
            )
            self.assertAlmostEqual(interval["demand_kwh"], served_and_unserved)

    def test_battery_reserve_and_efficiency_bound_outage_dispatch(self):
        scenario = EnergyScenario(
            "reserve-case",
            (EnergyInterval(self.start, 10, 0, False, None),),
            battery=BatterySystem(
                capacity_kwh=5,
                initial_soc_kwh=3,
                max_charge_kw=1,
                max_discharge_kw=5,
                charge_efficiency=0.9,
                discharge_efficiency=0.8,
                reserve_kwh=2,
            ),
        )

        interval = EnergyPlanner().run(scenario).intervals[0]

        self.assertAlmostEqual(0.8, interval["battery_discharge_output_kwh"])
        self.assertAlmostEqual(2, interval["battery_state_of_charge_kwh"])
        self.assertAlmostEqual(9.2, interval["unserved_kwh"])
        self.assertAlmostEqual(0.2, interval["battery_loss_kwh"])

    def test_retrofit_comparison_uses_same_demand_and_marks_potential_only(self):
        baseline = EnergyScenario(
            "baseline",
            (
                EnergyInterval(self.start, 5, 2, True, 0.2),
                EnergyInterval(self.start + timedelta(hours=1), 4, 0, True, 0.5),
            ),
        )
        planner = EnergyPlanner()
        comparison = planner.evaluate_retrofit(
            baseline,
            RetrofitOption(
                "solar-plus-storage",
                capital_cost=100,
                renewable_additions_kwh=(2, 1),
                battery=BatterySystem(
                    capacity_kwh=2,
                    initial_soc_kwh=0,
                    max_charge_kw=1,
                    max_discharge_kw=1,
                    charge_efficiency=0.9,
                    discharge_efficiency=0.9,
                ),
            ),
        )

        self.assertEqual("simulated", comparison["comparison"]["evidence_kind"])
        self.assertFalse(comparison["comparison"]["demonstrated_savings"])
        self.assertAlmostEqual(-0.9, comparison["comparison"]["operating_cost_difference"])
        self.assertAlmostEqual(
            0.9, comparison["comparison"]["potential_operating_cost_reduction"]
        )
        self.assertEqual(100, comparison["comparison"]["capital_cost_difference"])
        self.assertEqual("same demand, grid availability, tariffs, and time intervals",
                         comparison["comparison"]["basis"])
        self.assertEqual(2, planner.report()["scenario_count"])

    def test_invalid_tariffs_and_time_order_are_rejected(self):
        with self.assertRaises(ValueError):
            EnergyInterval(self.start, 1, 0, True, None)
        with self.assertRaises(ValueError):
            EnergyScenario(
                "unordered",
                (
                    EnergyInterval(self.start + timedelta(hours=1), 1, 0, True, 0),
                    EnergyInterval(self.start, 1, 0, True, 0),
                ),
            )

    def test_report_writer_preserves_existing_scenario_report(self):
        planner = EnergyPlanner()
        planner.run(EnergyScenario(
            "one-hour",
            (EnergyInterval(self.start, 1, 1, True, 0.1),),
        ))
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "energy.json"
            planner.write_report(target)
            existing = target.read_text()
            with self.assertRaises(FileExistsError):
                planner.write_report(target)
            self.assertEqual(existing, target.read_text())


if __name__ == "__main__":
    unittest.main()

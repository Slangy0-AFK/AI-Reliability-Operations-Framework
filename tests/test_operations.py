import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ai_reliability.agents import AgentCoordinator
from ai_reliability.cost import CostMeter, CostRates, Usage
from ai_reliability.data import RecordValidator
from ai_reliability.errors import CircuitOpen, TaskConflict
from ai_reliability.reliability import CircuitBreaker, retry


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_validation_quarantines_missing_duplicate_conflicting_and_stale(self):
        old = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        validator = RecordValidator(
            {"id": str, "age": int, "updated": str}, frozenset({"id", "age"}),
            unique_by="id", freshness_field="updated", max_age_seconds=60,
        )
        fresh = datetime.now(timezone.utc).isoformat()
        report = validator.validate([
            {"id": "a", "age": 1, "updated": old},
            {"id": "b", "age": 2, "updated": fresh},
            {"id": "b", "age": 2, "updated": fresh},
            {"id": "b", "age": 7, "updated": fresh},
            {"age": 1},
        ])
        self.assertEqual(1, len(report.accepted))
        self.assertEqual(4, len(report.quarantined))
        self.assertAlmostEqual(0.2, report.quality.value)
        self.assertEqual(5, report.quality_uncertainty.trials)
        self.assertTrue(any("stale" in issue for issue in report.issues))
        self.assertTrue(any("duplicate" in issue for issue in report.issues))
        self.assertTrue(any("conflicting" in issue for issue in report.issues))

    def test_task_ownership_permissions_retries_and_dependencies(self):
        coordinator = AgentCoordinator(self.root / "tasks.db", max_retries=1)
        coordinator.register_agent("reader", {"read"})
        coordinator.register_agent("writer", {"read", "write"}, capacity={"cpu": 2})
        coordinator.create_task(
            "first", {"query": "hello"}, required_permissions=frozenset({"write"}),
            required_resources={"cpu": 1},
        )
        coordinator.create_task("second", {}, depends_on=("first",))
        with self.assertRaises(TaskConflict):
            coordinator.claim("second", "writer")
        with self.assertRaises(TaskConflict):
            coordinator.claim("first", "reader")
        coordinator.register_agent("small", {"read", "write"}, capacity={"cpu": 0.5})
        with self.assertRaises(TaskConflict):
            coordinator.claim("first", "small")
        self.assertEqual({"query": "hello"}, coordinator.claim("first", "writer"))
        with self.assertRaises(TaskConflict):
            coordinator.finish("first", "reader")
        self.assertEqual("retry", coordinator.finish("first", "writer", error="temporary"))
        coordinator.claim("first", "writer")
        self.assertEqual("failed", coordinator.finish("first", "writer", error="persistent"))
        with self.assertRaises(TaskConflict):
            coordinator.claim("second", "writer")
        self.assertEqual(1.0, coordinator.coordination_metrics()["measurements"][0].value)

    def test_costs_use_explicit_rates_and_reliability_controls_surface_failure(self):
        meter = CostMeter(CostRates(
            model_input_per_token=0.01, energy_per_kwh=0.5,
            coordination_per_second=0.2, recovery_per_second=0.4,
        ))
        self.assertAlmostEqual(
            2.5, meter.record(Usage(
                "task-1", input_tokens=100, energy_kwh=1, coordination_seconds=1,
                recovery_seconds=2,
            ))
        )
        self.assertEqual(2.5, meter.report()["total_cost"])
        cost_measurement = meter.report()["measurements"][0]
        self.assertEqual(100, dict(cost_measurement["inputs"])["quantity.model_input"])
        self.assertEqual(0.2, dict(cost_measurement["inputs"])["rate.coordination"])
        self.assertEqual(1, CostMeter.compare({"total_cost": 2}, {"total_cost": 3})["difference"])
        with self.assertRaises(ValueError):
            CostMeter.compare({"total_cost": float("nan")}, {"total_cost": 3})
        self.assertEqual("ok", retry(lambda: "ok", max_retries=0))
        breaker = CircuitBreaker(failure_threshold=1, reset_seconds=60)
        with self.assertRaises(ValueError):
            breaker.call(lambda: (_ for _ in ()).throw(ValueError("failed")))
        with self.assertRaises(CircuitOpen):
            breaker.call(lambda: "must not run")
        self.assertEqual(1, breaker.failure_probability().successes)

        allocation = AgentCoordinator.plan_allocation([("a", 1, 2)], 1)
        self.assertEqual(("a",), allocation.selected)


if __name__ == "__main__":
    unittest.main()

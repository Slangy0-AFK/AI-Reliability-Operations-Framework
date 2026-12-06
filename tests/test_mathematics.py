import math
import unittest

from ai_reliability.mathematics import (
    Constraint,
    Measurement,
    SetConstraint,
    allocate_budget,
    changed_fraction,
    combine_independent_errors,
    estimate_proportion,
    fits_budget,
    jaccard_distance,
    measure_complexity,
    normalize,
    quality_fraction,
    relative_error,
    retrieval_metrics,
    risk_score,
    retry_success_probability,
    serialized_size,
    weighted_sum,
)
from ai_reliability.mathematics.evaluation import run_mathematics_evaluation


class SharedMathematicsTests(unittest.TestCase):
    def test_measurement_and_constraints_reject_invalid_values(self):
        measurement = Measurement("latency", 1.25, "seconds", "test", "elapsed")
        self.assertEqual(1.25, measurement.value)
        self.assertEqual((), measurement.inputs)
        self.assertIsNone(measurement.calculation_id)
        bounded = Constraint("latency", minimum=0, maximum=2)
        self.assertTrue(bounded.accepts(2))
        with self.assertRaises(ValueError):
            bounded.require(3)
        with self.assertRaises(ValueError):
            Measurement("bad", float("nan"), "unit", "test", "invalid")
        allowlist = SetConstraint("tool", frozenset({"read"}))
        self.assertTrue(allowlist.accepts("read"))
        self.assertFalse(allowlist.accepts("write"))

    def test_drift_quality_retrieval_and_error_metrics(self):
        self.assertEqual(0, changed_fraction({}, {}))
        self.assertAlmostEqual(1.0, changed_fraction({"a": 1, "b": None}, {"a": 2, "c": 3}))
        self.assertAlmostEqual(2 / 3, jaccard_distance({"a", "b"}, {"b", "c"}))
        self.assertEqual(0.75, quality_fraction(3, 4))
        self.assertIsNone(quality_fraction(0, 0))
        self.assertEqual(0.25, relative_error(10, 8))
        self.assertIsNone(relative_error(1, 0))
        self.assertEqual(5, combine_independent_errors([3, 4]))
        self.assertEqual(0.5, normalize(5, 0, 10))
        self.assertAlmostEqual(0.5, normalize(0, -1e308, 1e308))
        self.assertEqual(2.0, measure_complexity(10, 5, source="test").value)
        self.assertIsNone(measure_complexity(0, 0, source="test"))
        self.assertEqual(
            {"precision": 0.5, "recall": 1.0, "reciprocal_rank": 1.0},
            retrieval_metrics({"answer"}, ["answer", "other"]),
        )
        self.assertIsNone(retrieval_metrics(set(), [])["recall"])

    def test_uncertainty_risk_retries_and_cost_match_simple_baselines(self):
        estimate = estimate_proportion(7, 10)
        self.assertAlmostEqual(0.7, estimate.estimate)
        self.assertLessEqual(estimate.lower, estimate.estimate)
        self.assertGreaterEqual(estimate.upper, estimate.estimate)
        self.assertIsNone(estimate_proportion(0, 0))
        large_sample = estimate_proportion(999_999, 1_000_000)
        self.assertTrue(math.isfinite(large_sample.lower))
        self.assertLessEqual(large_sample.lower, large_sample.upper)
        self.assertAlmostEqual(0.992, retry_success_probability(0.2, 2))
        self.assertEqual(0.4, risk_score(0.5, 0.8))
        self.assertAlmostEqual(11, weighted_sum({"tokens": 10, "cpu": 2}, {"tokens": 1, "cpu": 0.5}))
        for invalid in (-0.1, 1.1, float("nan")):
            with self.assertRaises(ValueError):
                risk_score(invalid, 0.5)

    def test_resource_constraints_and_explicit_greedy_optimizer(self):
        self.assertTrue(fits_budget({"cpu": 1}, {"cpu": 2, "memory": 4}))
        self.assertFalse(fits_budget({"cpu": 3}, {"cpu": 2}))
        with self.assertRaises(ValueError):
            fits_budget({}, {"memory": -1})
        self.assertEqual(15, serialized_size({"b": 1, "a": "x"}))
        result = allocate_budget([("a", 6, 30), ("b", 5, 24), ("c", 5, 24)], 10)
        self.assertAlmostEqual(30, result.total_value)
        self.assertEqual(6, result.used_budget)
        self.assertIn("heuristic", result.method)

    def test_mathematics_evaluation_reports_checks_and_observed_timing(self):
        report = run_mathematics_evaluation(repetitions=20)
        self.assertEqual(6, report["summary"]["executed"])
        self.assertEqual(6, report["summary"]["passed"])
        self.assertGreaterEqual(report["timing_seconds"]["shared_drift_calculation"], 0)
        self.assertGreaterEqual(report["inputs"]["repetitions"], 1)
        repeated = run_mathematics_evaluation(repetitions=20)
        self.assertEqual(report["checks"], repeated["checks"])
        self.assertEqual(report["inputs"], repeated["inputs"])
        self.assertEqual(5, report["timing_repeats"])


if __name__ == "__main__":
    unittest.main()

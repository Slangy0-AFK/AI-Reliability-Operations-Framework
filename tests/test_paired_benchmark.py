import unittest

from ai_reliability.mathematics import changed_fraction
from ai_reliability.mathematics.benchmark import compare_equivalent


class PairedBenchmarkTests(unittest.TestCase):
    def test_equivalent_drift_reference_and_sample_shape(self):
        def direct(pair):
            before, after = pair
            keys = set(before) | set(after)
            return sum(key not in before or key not in after or before[key] != after[key]
                       for key in keys) / len(keys) if keys else 0.0

        result = compare_equivalent(
            direct, lambda pair: changed_fraction(*pair),
            [{"a": 1, "b": 2}, {"a": 1, "b": 3}], iterations=10, rounds=3,
        )
        self.assertAlmostEqual(result["speedup"], result["baseline_median_seconds"] / result["project_median_seconds"])
        self.assertEqual(len(result["samples"]["baseline"]), 3)
        self.assertEqual(len(result["samples"]["project"]), 3)

    def test_mismatch_and_invalid_workload_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "do not match"):
            compare_equivalent(lambda x: x, lambda x: x + 1, 1)
        with self.assertRaises(ValueError):
            compare_equivalent(lambda x: x, lambda x: x, 1, rounds=0)

    def test_intermediate_incorrect_result_is_not_hidden_by_last_result(self):
        calls = 0

        def sometimes_wrong(value):
            nonlocal calls
            calls += 1
            return value + 1 if calls == 2 else value

        with self.assertRaisesRegex(ValueError, "output changed"):
            compare_equivalent(lambda x: x, sometimes_wrong, 1, iterations=2, rounds=1)


if __name__ == "__main__":
    unittest.main()

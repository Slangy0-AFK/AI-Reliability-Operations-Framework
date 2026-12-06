import unittest

from ai_reliability.evaluation import run


class IntegrationTests(unittest.TestCase):
    def test_smoke_evaluation_reports_actual_results(self):
        report = run()
        self.assertTrue(report["passed"], report)
        self.assertEqual(len(report["results"]), 6)
        self.assertTrue(all(result["passed"] and result["expected"] and result["actual"] for result in report["results"]))


if __name__ == "__main__":
    unittest.main()

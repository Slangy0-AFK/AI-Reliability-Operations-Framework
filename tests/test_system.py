import unittest

from ai_reliability.integrations import IntegrationRegistry
from ai_reliability.observability import EventLog
from ai_reliability.system import SystemRuntime


class EchoAdapter:
    def __init__(self, key):
        self.key = key

    def execute(self, payload):
        return {self.key: payload["request"]["value"], "prior": list(payload["context"])}


class BrokenAdapter:
    def execute(self, payload):
        raise RuntimeError("service unavailable")


class SystemRuntimeTests(unittest.TestCase):
    def setUp(self):
        registry = IntegrationRegistry(EventLog())
        registry.register("governance", "admission", "owner/mathmesh", EchoAdapter("allowed"))
        registry.register("retrieval", "evidence", "owner/rag", EchoAdapter("sources"))
        registry.register("broken", "test", "owner/broken", BrokenAdapter())
        self.runtime = SystemRuntime(registry)

    def test_runs_modules_in_order_with_shared_context(self):
        result = self.runtime.run("trace-1", {"value": 7}, ["governance", "retrieval"])
        self.assertEqual(result.status, "completed")
        self.assertEqual([step.module for step in result.steps], ["governance", "retrieval"])
        self.assertEqual(result.steps[1].output["prior"], ["governance"])

    def test_stops_after_failed_module_by_default(self):
        result = self.runtime.run("trace-2", {"value": 7}, ["governance", "broken", "retrieval"])
        self.assertEqual(result.status, "failed")
        self.assertEqual([step.module for step in result.steps], ["governance", "broken"])

    def test_can_continue_and_report_partial_result(self):
        result = self.runtime.run(
            "trace-3", {"value": 7}, ["governance", "broken", "retrieval"],
            stop_on_error=False,
        )
        self.assertEqual(result.status, "partial")
        self.assertEqual(len(result.steps), 3)

    def test_rejects_duplicate_steps(self):
        with self.assertRaises(ValueError):
            self.runtime.run("trace-4", {}, ["governance", "governance"])


if __name__ == "__main__":
    unittest.main()

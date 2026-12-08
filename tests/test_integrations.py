import unittest

from ai_reliability.integrations import IntegrationRegistry
from ai_reliability.observability import EventLog


class EchoAdapter:
    def execute(self, payload):
        return {"received": dict(payload)}


class BrokenAdapter:
    def execute(self, payload):
        raise RuntimeError("service unavailable")


class IntegrationRegistryTests(unittest.TestCase):
    def setUp(self):
        self.log = EventLog(limit=20)
        self.registry = IntegrationRegistry(self.log)

    def test_register_list_and_invoke(self):
        self.registry.register("recall", "memory", "owner/Recall-", EchoAdapter())
        self.assertEqual(self.registry.modules()[0]["repository"], "owner/Recall-")
        result = self.registry.invoke("recall", "trace-1", {"query": "hello"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.output, {"received": {"query": "hello"}})

    def test_duplicate_registration_is_rejected(self):
        self.registry.register("recall", "memory", "owner/Recall-", EchoAdapter())
        with self.assertRaises(ValueError):
            self.registry.register("recall", "memory", "owner/Recall-", EchoAdapter())

    def test_adapter_errors_are_returned_and_logged(self):
        self.registry.register("rag", "evidence", "owner/rag", BrokenAdapter())
        result = self.registry.invoke("rag", "trace-2", {})
        self.assertEqual(result.status, "error")
        self.assertIn("RuntimeError", result.error)
        self.assertTrue(any(event["event"] == "integration_error" for event in self.log.events))

    def test_unknown_module_is_rejected(self):
        with self.assertRaises(KeyError):
            self.registry.invoke("missing", "trace-3", {})


if __name__ == "__main__":
    unittest.main()

import unittest

from ai_reliability.bootstrap import DEFAULT_PIPELINE, MODULES, build_system_runtime


class EchoAdapter:
    def __init__(self, name):
        self.name = name

    def execute(self, payload):
        return {"module": self.name, "context": sorted(payload["context"])}


class BootstrapTests(unittest.TestCase):
    def test_builds_all_five_specialist_modules(self):
        adapters = {name: EchoAdapter(name) for name in MODULES}
        runtime = build_system_runtime(adapters)
        result = runtime.run("trace-bootstrap", {"query": "test"}, DEFAULT_PIPELINE)
        self.assertEqual(result.status, "completed")
        self.assertEqual([step.module for step in result.steps], list(DEFAULT_PIPELINE))
        self.assertEqual(result.steps[-1].output["context"], sorted(DEFAULT_PIPELINE[:-1]))

    def test_requires_all_modules(self):
        with self.assertRaisesRegex(ValueError, "missing adapters"):
            build_system_runtime({"mathmesh": EchoAdapter("mathmesh")})

    def test_rejects_unknown_modules(self):
        adapters = {name: EchoAdapter(name) for name in MODULES}
        adapters["omnibase"] = EchoAdapter("omnibase")
        with self.assertRaisesRegex(ValueError, "unknown adapters"):
            build_system_runtime(adapters)


if __name__ == "__main__":
    unittest.main()

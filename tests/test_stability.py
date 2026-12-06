import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_reliability.config import FrameworkConfig
from ai_reliability.errors import IntegrationError, IntegrationUnavailable
from ai_reliability.framework import ReliabilityFramework
from ai_reliability.stability import StabilityRecommendation, StabilityToolkitAdapter


class StabilityAdapterTests(unittest.TestCase):
    def test_missing_toolkit_does_not_prevent_framework_operation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            framework = ReliabilityFramework(FrameworkConfig(
                data_dir=root / "data", stability_toolkit_repo=root / "missing"
            ))
            adapter = framework.adapters.get("system_stability_toolkit")
            failures = []
            framework.events.subscribe("stability.advisory.failed", failures.append)
            with self.assertRaises(IntegrationUnavailable):
                adapter.recommend(10, trace_id="qualification-1")
            self.assertEqual(1, framework.metrics.snapshot()["stability.advisory.failures"])
            self.assertEqual("IntegrationUnavailable", failures[0].payload["error_type"])
            self.assertEqual("qualification-1", failures[0].trace_id)
            self.assertFalse(framework.health.check()["system_stability_toolkit"].healthy)
            self.assertEqual(1, framework.evaluation.run()["summary"]["unverified"])
            report = framework.qualify()
            status = {item["name"]: item["status"] for item in report["integrations"]}
            self.assertEqual("BLOCKED", status["system_stability_toolkit"])
            framework.agents.register_agent("agent", set())
            framework.agents.create_task("task", {})
            self.assertEqual({}, framework.agents.claim("task", "agent"))

    def test_unconfigured_framework_does_not_register_toolkit(self):
        with tempfile.TemporaryDirectory() as directory:
            framework = ReliabilityFramework(FrameworkConfig(data_dir=Path(directory)))
            self.assertNotIn("system_stability_toolkit", framework.adapters.names())
            self.assertEqual(0, framework.evaluation.run()["summary"]["executed"])

    def test_rejects_bad_inputs_before_running(self):
        adapter = StabilityToolkitAdapter("/missing")
        for kwargs in (
            {"scale": True}, {"scale": 0}, {"scale": 1, "cpu_cores": 1.5},
            {"scale": 1, "memory_mb": float("nan")},
            {"scale": 1, "memory_per_task_mb": 0},
            {"scale": 1, "memory_per_task_mb": None},
            {"scale": 1, "trace_id": ""},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                adapter.recommend(**kwargs)

    def test_process_failures_and_invalid_output_are_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "crash_fix.py").touch()
            adapter = StabilityToolkitAdapter(root)
            cases = (
                (subprocess.CompletedProcess([], 1, "", "ModuleNotFoundError: x"), IntegrationUnavailable),
                (subprocess.CompletedProcess([], 2, "", "bad invocation"), IntegrationError),
                (subprocess.CompletedProcess([], 0, '{"buffer_window": true}', ""), IntegrationError),
                (subprocess.CompletedProcess([], 0,
                    '{"buffer_window": 11, "parallel_tasks": 1, "task_size": 1}', ""), IntegrationError),
                (subprocess.CompletedProcess([], 0, "not json", ""), IntegrationError),
            )
            for result, error in cases:
                with self.subTest(result=result), patch(
                    "ai_reliability.stability.subprocess.run", return_value=result
                ), self.assertRaises(error):
                    adapter.recommend(10)
            with patch(
                "ai_reliability.stability.subprocess.run",
                side_effect=subprocess.TimeoutExpired("toolkit", 1),
            ), self.assertRaises(IntegrationUnavailable):
                adapter.recommend(10)
            with patch(
                "ai_reliability.stability.subprocess.run", side_effect=FileNotFoundError("python")
            ), self.assertRaises(IntegrationUnavailable):
                adapter.recommend(10)

    @unittest.skipUnless(os.environ.get("TEST_STABILITY_TOOLKIT_REPO"), "real toolkit checkout not configured")
    def test_real_toolkit_data_flows_to_metrics_events_and_evaluation(self):
        repository = Path(os.environ["TEST_STABILITY_TOOLKIT_REPO"])
        with tempfile.TemporaryDirectory() as directory:
            framework = ReliabilityFramework(FrameworkConfig(
                data_dir=Path(directory), stability_toolkit_repo=repository
            ))
            adapter = framework.adapters.get("system_stability_toolkit")
            events = []
            framework.events.subscribe("stability.advisory.completed", events.append)
            expected = json.loads(subprocess.check_output([
                sys.executable, "-I", "-B", str(repository.resolve() / "crash_fix.py"),
                "2048", "--json", "--cpu-cores", "2", "--memory-mb", "512",
                "--memory-per-task-mb", "256",
            ], text=True))
            result = adapter.recommend(2048, cpu_cores=2, memory_mb=512)
            self.assertEqual(StabilityRecommendation(**expected), result)
            self.assertEqual(2, result.parallel_tasks)
            self.assertEqual(expected, events[0].payload["recommendation"])
            self.assertEqual(
                {"scale": 2048, "cpu_cores": 2, "memory_mb": 512, "memory_per_task_mb": 256.0},
                events[0].payload["inputs"],
            )
            for name, value in expected.items():
                measurement = framework.metrics.measurements(f"stability.recommended.{name}")[0]
                self.assertEqual(value, measurement.value)
                self.assertEqual(2048, dict(measurement.inputs)["scale"])
                self.assertEqual(2, dict(measurement.inputs)["cpu_cores"])
                self.assertEqual("system_stability_toolkit", measurement.source)
                self.assertEqual("tasks" if name == "parallel_tasks" else "items", measurement.unit)
            self.assertEqual(1, adapter.recommend(2048, cpu_cores=2, memory_mb=0).parallel_tasks)
            self.assertTrue(framework.health.check()["system_stability_toolkit"].healthy)
            self.assertEqual(1, framework.evaluation.run()["summary"]["passed"])
            results = framework.qualify()["integrations"]
            status = {item["name"]: item["status"] for item in results}
            self.assertEqual("ADVISORY", status["system_stability_toolkit"])


if __name__ == "__main__":
    unittest.main()

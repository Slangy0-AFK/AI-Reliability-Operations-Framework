import os
import tempfile
import time
import unittest
from pathlib import Path

from ai_reliability.events import EventBus
from ai_reliability.host_monitor import HostMonitor
from ai_reliability.observability import Metrics
from ai_reliability.stability import StabilityToolkitAdapter


class HostMonitorTests(unittest.TestCase):
    def test_resource_samples_publish_measurements(self):
        metrics, events, observed = Metrics(), EventBus(), []
        events.subscribe("host.resources.sampled", observed.append)
        with tempfile.TemporaryDirectory() as directory:
            monitor = HostMonitor(directory, metrics=metrics, events=events)
            first = monitor.sample()
            time.sleep(0.03)
            second = monitor.sample()
        self.assertIsNone(first["host_cpu_percent"])
        self.assertGreater(second["process_rss_bytes"], 0)
        self.assertGreater(second["host_available_memory_bytes"], 0)
        self.assertGreater(second["disk_free_bytes"], 0)
        self.assertTrue(second["within_limits"])
        self.assertGreaterEqual(second["host_cpu_percent"], 0)
        self.assertLessEqual(second["host_cpu_percent"], 100)
        self.assertEqual(len(observed), 2)
        self.assertEqual(len(metrics.measurements("host.process_rss_bytes")), 2)

    def test_guard_refuses_advisory_when_resources_are_below_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            monitor = HostMonitor(directory, min_free_disk_bytes=10**30)
            with self.assertRaisesRegex(RuntimeError, "guard"):
                monitor.stability_advice(1, StabilityToolkitAdapter(directory))

    def test_latency_comparison_is_reported_without_claiming_causation(self):
        metrics = Metrics()
        with tempfile.TemporaryDirectory() as directory:
            monitor = HostMonitor(directory, metrics=metrics)
            result = monitor.compare_latency([1.0, 2.0, 3.0], [3.0, 4.0, 5.0])
            self.assertEqual(result["latency_ratio"], 2.0)
            self.assertEqual(metrics.measurements("host.latency_ratio")[0].value, 2.0)
            with self.assertRaises(ValueError):
                monitor.compare_latency([0.0], [1.0])
            with self.assertRaises(ValueError):
                monitor.compare_latency(["invalid"], [1.0])

    @unittest.skipUnless(os.environ.get("TEST_STABILITY_TOOLKIT_REPO"), "real toolkit checkout not configured")
    def test_host_sample_flows_to_real_stability_advisory(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = StabilityToolkitAdapter(Path(os.environ["TEST_STABILITY_TOOLKIT_REPO"]))
            recommendation = HostMonitor(directory).stability_advice(32, adapter)
        self.assertGreaterEqual(recommendation.parallel_tasks, 1)
        self.assertLessEqual(recommendation.parallel_tasks, 32)

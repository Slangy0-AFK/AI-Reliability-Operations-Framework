import csv
import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from ai_reliability import (
    Actor,
    EnergyInterval,
    EnergyScenario,
    FrameworkConfig,
    ReliabilityFramework,
    WorkflowStep,
)


class DashboardAndWorkflowTests(unittest.TestCase):
    def test_dashboard_is_loopback_read_only_and_exports_actual_framework_state(self):
        with tempfile.TemporaryDirectory() as directory:
            framework = ReliabilityFramework(FrameworkConfig(data_dir=Path(directory)))
            framework.metrics.increment("jobs.completed", 2)
            framework.health.register("database", lambda: True)
            framework.energy.run(EnergyScenario(
                "synthetic",
                (EnergyInterval(datetime.now(timezone.utc), 1, 0.5, True, 0.2),),
            ))
            server = framework.dashboard_server()
            self.assertEqual("127.0.0.1", server.address[0])
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urlopen(f"{server.url}api/summary", timeout=2) as response:
                    summary = json.load(response)
                self.assertEqual("healthy", summary["health"]["status"])
                self.assertEqual(2.0, summary["metrics"]["counters"]["jobs.completed"])
                self.assertEqual(1, summary["energy"]["scenario_count"])
                self.assertIn("process_cpu_user_seconds", summary["resources"])

                with urlopen(f"{server.url}export/metrics.csv", timeout=2) as response:
                    rows = list(csv.DictReader(response.read().decode("utf-8").splitlines()))
                self.assertEqual("jobs.completed", rows[0]["name"])
                with urlopen(f"{server.url}export/energy.csv", timeout=2) as response:
                    self.assertIn("synthetic", response.read().decode("utf-8"))

                request = Request(server.url, method="POST")
                with self.assertRaises(HTTPError) as error:
                    urlopen(request, timeout=2)
                self.assertEqual(405, error.exception.code)
                error.exception.close()
            finally:
                server.shutdown()
                thread.join(timeout=2)
                server.server_close()

    def test_workflow_authorizes_every_step_and_stops_after_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            framework = ReliabilityFramework(FrameworkConfig(
                data_dir=Path(directory),
                allowed_tools=frozenset({"read", "write"}),
                approval_required_tools=frozenset({"write"}),
            ))
            calls = []
            result = framework.workflow.run(
                "workflow-1",
                (
                    WorkflowStep("read", "read", lambda context: calls.append("read") or "data"),
                    WorkflowStep("write", "write", lambda context: calls.append("write") or "done"),
                    WorkflowStep("never", "read", lambda context: calls.append("never")),
                ),
                Actor("agent"),
            )

        self.assertEqual("failed", result.status)
        self.assertEqual("write", result.failed_step)
        self.assertIn("ApprovalRequired", result.error)
        self.assertEqual(["read"], calls)
        self.assertEqual("data", result.outputs["read"])

    def test_workflow_accepts_explicit_approval_from_caller(self):
        with tempfile.TemporaryDirectory() as directory:
            framework = ReliabilityFramework(FrameworkConfig(
                data_dir=Path(directory),
                allowed_tools=frozenset({"write"}),
                approval_required_tools=frozenset({"write"}),
            ))
            result = framework.workflow.run(
                "approved-workflow",
                (WorkflowStep("write", "write", lambda context: "stored"),),
                Actor("operator"),
                approved_tools=frozenset({"write"}),
            )

        self.assertEqual("completed", result.status)
        self.assertEqual("stored", result.outputs["write"])
        self.assertEqual(1.0, framework.metrics.snapshot()["workflow.steps.completed"])


if __name__ == "__main__":
    unittest.main()

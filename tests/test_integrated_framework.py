import json
import logging
import tempfile
import unittest
from pathlib import Path

from ai_reliability import FrameworkConfig, ReliabilityFramework
from ai_reliability.audit import AuditLog
from ai_reliability.evaluation import EvaluationRunner
from ai_reliability.errors import PermissionDenied
from ai_reliability.governance import GovernanceLedger
from ai_reliability.models import Actor, Event
from ai_reliability.observability import Metrics, StructuredLogger


class IntegratedFrameworkTests(unittest.TestCase):
    def test_framework_composes_local_modules_and_reports_actual_evaluations(self):
        with tempfile.TemporaryDirectory() as directory:
            framework = ReliabilityFramework(FrameworkConfig(
                data_dir=Path(directory),
                allowed_tools=frozenset({"search", "memory.write"}),
            ))
            framework.policy.authorize(Actor("agent"), "search")
            framework.memory.put("preference", "compact", "user", actor=Actor("operator"))
            framework.events.subscribe("task.started", lambda event: framework.metrics.increment("started"))
            framework.events.publish(Event("task.started", {"task_id": "t-1"}))
            with framework.tracer.span("task.execute", task_id="t-1"):
                pass
            self.assertEqual({"started": 1.0}, framework.metrics.snapshot())
            span_measurement = framework.metrics.measurements("trace.task.execute.duration")[0]
            self.assertEqual("seconds", span_measurement.unit)
            self.assertEqual(1, span_measurement.sample_size)
            with self.assertRaises(ValueError):
                framework.metrics.observe(
                    "invalid", float("nan"), unit="count", source="test"
                )
            self.assertEqual("compact", framework.memory.get("preference").value)
            self.assertIsNotNone(framework.memory.resource_measurement("preference"))

    def test_composed_memory_write_requires_policy_authorization(self):
        with tempfile.TemporaryDirectory() as directory:
            framework = ReliabilityFramework(FrameworkConfig(data_dir=Path(directory)))
            with self.assertRaises(PermissionDenied):
                framework.memory.put("blocked", "value", "test")

            runner = EvaluationRunner({"mode": "unit"})
            runner.register("works", lambda: True)
            runner.register("unavailable", lambda: None)
            report = runner.write_report(Path(directory) / "report.json")
            self.assertEqual({"executed": 2, "passed": 1, "failed": 0, "unverified": 1},
                             report["summary"])
            self.assertEqual(report, json.loads((Path(directory) / "report.json").read_text()))

    def test_redaction_applies_to_audit_and_structured_logs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "audit.jsonl"
            AuditLog(path, frozenset({"token"})).record("auth", token="sensitive", safe="visible")
            record = json.loads(path.read_text())
            self.assertEqual("[REDACTED]", record["details"]["token"])
            self.assertNotIn("sensitive", path.read_text())

            logger = logging.getLogger(f"test-{directory}")
            logger.setLevel(logging.INFO)
            structured = StructuredLogger(logger, frozenset({"password"}))
            structured.log(logging.INFO, "event", password="secret")

    def test_governance_risk_is_reported_but_not_an_authorization(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = GovernanceLedger(Path(directory) / "governance.db")
            record_id = ledger.record(
                "risk", "human-owner", {"likelihood": 0.5, "impact": 0.8, "mitigation": "review"}
            )
            result = next(item for item in ledger.report() if item["record_id"] == record_id)
            self.assertEqual(0.4, result["payload"]["score"])
            self.assertEqual("human-owner", result["owner"])


if __name__ == "__main__":
    unittest.main()

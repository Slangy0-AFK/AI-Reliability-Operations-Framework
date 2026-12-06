import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from ai_reliability.cost import CostMeter, CostRates
from ai_reliability.config import FrameworkConfig
from ai_reliability.framework import ReliabilityFramework
from ai_reliability.integrations import (
    EnergyEvidenceAdapter,
    EnergyEvidenceKind,
    EnergyReading,
    RecallHarnessAdapter,
)
from ai_reliability.qualification import (
    QualificationResult,
    QualificationRunner,
    QualificationStatus,
)
from ai_reliability.registry import AdapterRegistry


class QualificationTests(unittest.TestCase):
    def test_component_pass_does_not_claim_ecosystem_qualification(self):
        class PassingAdapter:
            def qualify(self):
                return QualificationResult("recall_deeptrace", QualificationStatus.PASS)

        class BlockedAdapter:
            def qualify(self):
                return QualificationResult(
                    "self_sustaining_energy", QualificationStatus.BLOCKED
                )

        registry = AdapterRegistry()
        registry.register("recall_deeptrace", PassingAdapter())
        registry.register("self_sustaining_energy", BlockedAdapter())

        report = QualificationRunner(registry).run()

        self.assertEqual("PASS", report["integrations"][0]["status"])
        self.assertEqual("BLOCKED", report["integration_status"])
        self.assertNotEqual("PASS", report["qualification_status"])

    def test_missing_required_adapters_are_reported_as_blocked(self):
        report = QualificationRunner(AdapterRegistry()).run()

        self.assertEqual("BLOCKED", report["integration_status"])
        self.assertEqual(2, report["summary"]["statuses"]["BLOCKED"])
        self.assertTrue(all(item["details"]["reason"] for item in report["integrations"]))

    def test_composed_framework_exposes_qualification_report(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            "os.environ", {"AI_RELIABILITY_RECALL_REPO": ""}
        ):
            framework = ReliabilityFramework(FrameworkConfig(data_dir=Path(directory)))

            report = framework.qualify()

        self.assertEqual("BLOCKED", report["qualification_status"])
        self.assertEqual(2, report["summary"]["checked_integrations"])

    def test_harness_bridge_uses_nonwriting_mode_and_disables_remote_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in (
                "recall_harness.py",
                "config/experiment.json",
                "config/capabilities.json",
                "config/integrations.json",
            ):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
            payload = {
                "qualification_status": "BLOCKED",
                "systems": {"zeta_scaling_toolkit": {"status": "NOT TESTED"}},
                "phases": {"1_dependency_environment_validation": "BLOCKED"},
                "commit_identifiers": {"recall": {"commit": "abc123"}},
                "production_readiness": "NOT ASSESSED",
                "original_100k_evidence": {"run_repeated": False},
            }
            adapter = RecallHarnessAdapter(root)

            with patch.dict(
                "os.environ",
                {
                    "RECALL_ALLOW_RAG_GOVERN": "1",
                    "RECALL_ALLOW_REMOTE_AUDIT_WRITES": "1",
                },
            ), patch(
                "ai_reliability.integrations.subprocess.run",
                return_value=CompletedProcess([], 0, json.dumps(payload), ""),
            ) as run:
                result = adapter.qualify()

            self.assertEqual(QualificationStatus.BLOCKED, result.status)
            self.assertEqual("abc123", result.repository_commit)
            command = run.call_args.args[0]
            self.assertIn("run_qualification(write_results=False)", command[-1])
            self.assertFalse(run.call_args.kwargs["env"].get("RECALL_ALLOW_RAG_GOVERN"))
            self.assertFalse(run.call_args.kwargs["env"].get("RECALL_ALLOW_REMOTE_AUDIT_WRITES"))
            self.assertEqual(root.resolve(), run.call_args.kwargs["cwd"])

    def test_energy_measurement_preserves_evidence_kind_and_uses_configured_rate(self):
        reading = EnergyReading(
            2.5,
            "meter-17",
            EnergyEvidenceKind.REAL_MEASUREMENT,
            datetime.now(timezone.utc),
            site_id="site-a",
        )
        measurement = EnergyEvidenceAdapter.measurement(reading)
        meter = CostMeter(CostRates(energy_per_kwh=0.4))

        result = EnergyEvidenceAdapter.record_cost(reading, "task-1", meter)

        self.assertEqual("kWh", measurement.unit)
        self.assertEqual("real_measurement", dict(measurement.inputs)["evidence_kind"])
        self.assertEqual(1.0, result["cost"])
        self.assertFalse(result["facility_savings_demonstrated"])

    def test_report_writer_preserves_existing_evidence(self):
        registry = AdapterRegistry()
        registry.register("recall_deeptrace", RecallHarnessAdapter(Path("/missing/recall")))
        registry.register("self_sustaining_energy", EnergyEvidenceAdapter())
        runner = QualificationRunner(registry)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "qualification.json"
            runner.write_report(path)
            existing = path.read_text()
            with self.assertRaises(FileExistsError):
                runner.write_report(path)
            self.assertEqual(existing, path.read_text())


if __name__ == "__main__":
    unittest.main()

"""Explicit, optional bridges to existing research and operations repositories."""

import json
import math
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from .cost import CostMeter, Usage
from .mathematics import Measurement
from .models import to_jsonable
from .qualification import QualificationResult, QualificationStatus


class EnergyEvidenceKind(str, Enum):
    REAL_MEASUREMENT = "real_measurement"
    SIMULATED = "simulated"
    HISTORICAL = "historical"
    ESTIMATED = "estimated"
    MOCKED = "mocked"
    EXPERIMENTAL = "experimental"


@dataclass(frozen=True)
class EnergyReading:
    energy_kwh: float
    source: str
    evidence_kind: EnergyEvidenceKind
    measured_at: datetime
    site_id: str | None = None

    def __post_init__(self) -> None:
        if (
            isinstance(self.energy_kwh, bool)
            or not isinstance(self.energy_kwh, (int, float))
            or not math.isfinite(self.energy_kwh)
            or self.energy_kwh < 0
        ):
            raise ValueError("energy_kwh must be finite and non-negative")
        if not isinstance(self.source, str) or not self.source:
            raise ValueError("energy reading source is required")
        if not isinstance(self.evidence_kind, EnergyEvidenceKind):
            raise ValueError("evidence_kind must be an EnergyEvidenceKind")
        if not isinstance(self.measured_at, datetime):
            raise ValueError("measured_at must be a datetime")
        if self.measured_at.tzinfo is None or self.measured_at.utcoffset() is None:
            raise ValueError("measured_at must be timezone-aware")
        if self.site_id is not None and not isinstance(self.site_id, str):
            raise ValueError("site_id must be a string when supplied")


class EnergyEvidenceAdapter:
    """Accept sourced energy readings without claiming a connection to the planning project."""

    name = "self_sustaining_energy"

    def qualify(self) -> QualificationResult:
        return QualificationResult(
            self.name,
            QualificationStatus.BLOCKED,
            {
                "reason": (
                    "The inspected Self-Sustaining Energy repository contains engineering "
                    "guidance but no executable planner interface to call."
                ),
                "simulated_results_are_facility_measurements": False,
            },
            capabilities=("ingest_sourced_energy_reading", "calculate_cost_from_configured_rate"),
            evidence_kind="adapter_contract_only",
        )

    @staticmethod
    def measurement(reading: EnergyReading) -> Measurement:
        return Measurement(
            "energy.consumption",
            reading.energy_kwh,
            "kWh",
            reading.source,
            f"reported energy reading ({reading.evidence_kind.value})",
            measured_at=reading.measured_at,
            inputs=(
                ("evidence_kind", reading.evidence_kind.value),
                ("site_id", reading.site_id),
            ),
            sample_size=1,
        )

    @staticmethod
    def record_cost(reading: EnergyReading, task_id: str, meter: CostMeter) -> dict[str, Any]:
        measurement = EnergyEvidenceAdapter.measurement(reading)
        cost = meter.record(Usage(task_id=task_id, energy_kwh=reading.energy_kwh))
        return {
            "measurement": to_jsonable(measurement),
            "cost": cost,
            "currency_units": "configured_currency_units",
            "evidence_kind": reading.evidence_kind.value,
            "facility_savings_demonstrated": False,
        }


class RecallHarnessAdapter:
    """Invoke Recall's existing qualification function in non-writing, opt-in mode."""

    name = "recall_deeptrace"
    CAPABILITIES = (
        "four_system_component_probes",
        "adapter_lifecycle_checks",
        "fault_isolation",
        "cross_system_status_reporting",
    )

    def __init__(
        self,
        repository: Path | None = None,
        *,
        python_executable: str = sys.executable,
        timeout_seconds: float = 180.0,
    ) -> None:
        configured_path = os.environ.get("AI_RELIABILITY_RECALL_REPO")
        self.repository = repository or (
            Path(configured_path).expanduser() if configured_path else None
        )
        if (
            isinstance(timeout_seconds, bool)
            or timeout_seconds <= 0
            or not math.isfinite(timeout_seconds)
        ):
            raise ValueError("timeout_seconds must be finite and positive")
        if not python_executable:
            raise ValueError("python_executable is required")
        self.python_executable = python_executable
        self.timeout_seconds = timeout_seconds

    def qualify(self) -> QualificationResult:
        if self.repository is None:
            return self._blocked("Set AI_RELIABILITY_RECALL_REPO to a Recall checkout.")
        try:
            repository = self.repository.resolve(strict=True)
        except FileNotFoundError:
            return self._blocked(f"Recall checkout does not exist: {self.repository}")
        if not repository.is_dir():
            return self._blocked(f"Recall checkout is not a directory: {repository}")

        required_paths = (
            repository / "recall_harness.py",
            repository / "config" / "experiment.json",
            repository / "config" / "capabilities.json",
            repository / "config" / "integrations.json",
        )
        missing_paths = [str(path) for path in required_paths if not path.is_file()]
        if missing_paths:
            return self._blocked(
                "Recall qualification files are missing.",
                missing_paths=missing_paths,
            )

        environment = os.environ.copy()
        environment.pop("RECALL_ALLOW_RAG_GOVERN", None)
        environment.pop("RECALL_ALLOW_REMOTE_AUDIT_WRITES", None)
        command = [
            self.python_executable,
            "-c",
            (
                "import json; import recall_harness; "
                "print(json.dumps(recall_harness.run_qualification(write_results=False), "
                "sort_keys=True))"
            ),
        ]
        try:
            process = subprocess.run(
                command,
                cwd=repository,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            return self._blocked(
                "Recall qualification exceeded its configured timeout.",
                timeout_seconds=self.timeout_seconds,
            )
        except OSError as error:
            return self._blocked(f"Could not start Recall qualification: {error}")

        if process.returncode != 0:
            error_text = process.stderr.strip()[:1000]
            dependency_failure = any(
                marker in error_text
                for marker in ("ModuleNotFoundError", "ImportError", "FileNotFoundError")
            )
            status = (
                QualificationStatus.BLOCKED
                if dependency_failure
                else QualificationStatus.FAIL
            )
            return QualificationResult(
                self.name,
                status,
                {
                    "reason": "Recall qualification process exited unsuccessfully.",
                    "return_code": process.returncode,
                    "stderr_excerpt": error_text,
                },
                capabilities=self.CAPABILITIES,
                evidence_kind="real_harness_execution",
            )

        try:
            payload = json.loads(process.stdout)
            harness_status = QualificationStatus(payload["qualification_status"])
            systems = payload["systems"]
            phases = payload["phases"]
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            return QualificationResult(
                self.name,
                QualificationStatus.FAIL,
                {
                    "reason": "Recall returned an invalid qualification report.",
                    "error": f"{type(error).__name__}: {error}",
                    "stdout_excerpt": process.stdout.strip()[:1000],
                },
                capabilities=self.CAPABILITIES,
                evidence_kind="real_harness_execution",
            )

        commit = payload.get("commit_identifiers", {}).get("recall", {}).get("commit")
        return QualificationResult(
            self.name,
            harness_status,
            {
                "experiment_id": payload.get("experiment_id"),
                "run_scope": payload.get("run_scope"),
                "phases": phases,
                "systems": systems,
                "workload": payload.get("workload"),
                "performance": payload.get("performance"),
                "production_readiness": payload.get("production_readiness"),
                "original_100k_evidence": payload.get("original_100k_evidence"),
                "commit_identifiers": payload.get("commit_identifiers"),
                "historical_evidence_written": False,
                "remote_govern_and_audit_writes_enabled": False,
            },
            capabilities=self.CAPABILITIES,
            repository_commit=commit,
            evidence_kind="real_harness_execution",
        )

    def _blocked(self, reason: str, **details: Any) -> QualificationResult:
        return QualificationResult(
            self.name,
            QualificationStatus.BLOCKED,
            {"reason": reason, **details},
            capabilities=self.CAPABILITIES,
            evidence_kind="not_run",
        )

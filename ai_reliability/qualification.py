"""Structured qualification results that distinguish integration health from qualification."""

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Mapping

from .registry import AdapterRegistry


class QualificationStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    PARTIAL = "PARTIAL"
    BLOCKED = "BLOCKED"
    NOT_TESTED = "NOT TESTED"
    ADVISORY = "ADVISORY"
    EXPERIMENTAL = "EXPERIMENTAL"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class QualificationResult:
    name: str
    status: QualificationStatus
    details: Mapping[str, Any] = field(default_factory=dict)
    capabilities: tuple[str, ...] = ()
    repository_commit: str | None = None
    evidence_kind: str = "integration_check"
    checked_at: str = field(default_factory=_utc_now)

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("qualification result name is required")
        if not isinstance(self.status, QualificationStatus):
            raise ValueError("status must be a QualificationStatus")

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status.value,
            "details": dict(self.details),
            "capabilities": list(self.capabilities),
            "repository_commit": self.repository_commit,
            "evidence_kind": self.evidence_kind,
            "checked_at": self.checked_at,
        }


class QualificationRunner:
    """Run registered integration checks without equating health with qualification."""

    REQUIRED_INTEGRATIONS = ("recall_deeptrace", "self_sustaining_energy")

    def __init__(self, adapters: AdapterRegistry) -> None:
        self.adapters = adapters

    def run(self) -> dict[str, Any]:
        started_at = _utc_now()
        names = tuple(sorted(set(self.REQUIRED_INTEGRATIONS) | set(self.adapters.names())))
        results = [self._run_one(name) for name in names]
        counts = {
            status.value: sum(result.status is status for result in results)
            for status in QualificationStatus
        }
        integration_status = self._aggregate(result.status for result in results)
        qualification_status = (
            integration_status
            if integration_status in (QualificationStatus.FAIL, QualificationStatus.BLOCKED)
            else QualificationStatus.NOT_TESTED
            if integration_status is QualificationStatus.PASS
            else integration_status
        )
        return {
            "schema_version": 1,
            "started_at": started_at,
            "completed_at": _utc_now(),
            "integration_status": integration_status.value,
            "qualification_status": qualification_status.value,
            "summary": {
                "expected_integrations": len(self.REQUIRED_INTEGRATIONS),
                "checked_integrations": len(results),
                "statuses": counts,
            },
            "integrations": [result.as_dict() for result in results],
            "limitations": [
                "Adapter health and component checks do not qualify the complete ecosystem.",
                (
                    "A full qualification requires explicit acceptance criteria and "
                    "passing cross-system evidence."
                ),
                "Optional integrations are reported as blocked or not tested when prerequisites are absent.",
            ],
        }

    def write_report(
        self, path: Path | str, *, report: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Write a new report, refusing to replace historical evidence."""
        report_data = dict(report) if report is not None else self.run()
        if report_data.get("schema_version") != 1 or "integrations" not in report_data:
            raise ValueError("report must be a framework qualification report")
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as output:
            json.dump(report_data, output, indent=2, sort_keys=True)
            output.write("\n")
        return report_data

    def _run_one(self, name: str) -> QualificationResult:
        try:
            adapter = self.adapters.get(name)
        except LookupError:
            return QualificationResult(
                name,
                QualificationStatus.BLOCKED,
                {"reason": "Required integration adapter is not registered."},
            )

        qualify = getattr(adapter, "qualify", None)
        if not callable(qualify):
            return QualificationResult(
                name,
                QualificationStatus.NOT_TESTED,
                {"reason": "Adapter does not implement the qualification contract."},
            )
        try:
            result = qualify()
        except Exception as error:
            return QualificationResult(
                name,
                QualificationStatus.FAIL,
                {"error": f"{type(error).__name__}: {error}"},
            )
        if not isinstance(result, QualificationResult) or result.name != name:
            return QualificationResult(
                name,
                QualificationStatus.FAIL,
                {"error": "Adapter returned an invalid or mismatched qualification result."},
            )
        return result

    @staticmethod
    def _aggregate(statuses: Iterable[QualificationStatus]) -> QualificationStatus:
        observed = set(statuses)
        for status in (
            QualificationStatus.FAIL,
            QualificationStatus.BLOCKED,
            QualificationStatus.PARTIAL,
            QualificationStatus.EXPERIMENTAL,
            QualificationStatus.ADVISORY,
            QualificationStatus.NOT_TESTED,
        ):
            if status in observed:
                return status
        return QualificationStatus.PASS if observed else QualificationStatus.NOT_TESTED

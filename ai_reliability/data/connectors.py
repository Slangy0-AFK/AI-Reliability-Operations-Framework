import csv
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..mathematics import Measurement, Uncertainty, estimate_proportion, quality_fraction


@dataclass(frozen=True)
class ValidationReport:
    accepted: tuple[dict[str, Any], ...]
    quarantined: tuple[dict[str, Any], ...]
    issues: tuple[str, ...] = ()
    provenance: str = "local"
    quality: Measurement | None = None
    quality_uncertainty: Uncertainty | None = None


class CSVConnector:
    def read(self, path: Path | str) -> list[dict[str, str]]:
        with Path(path).open("r", encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))


class JSONConnector:
    def read(self, path: Path | str) -> list[dict[str, Any]]:
        with Path(path).open("r", encoding="utf-8") as stream:
            value = json.load(stream)
        if isinstance(value, dict):
            return [value]
        if isinstance(value, list) and all(isinstance(item, dict) for item in value):
            return value
        raise ValueError("JSON input must be an object or a list of objects")


@dataclass
class RecordValidator:
    schema: dict[str, type]
    required: frozenset[str] = frozenset()
    unique_by: str | None = None
    freshness_field: str | None = None
    max_age_seconds: float | None = None
    _seen: dict[str, dict[str, Any]] = field(default_factory=dict, init=False)

    def validate(self, records: Iterable[dict[str, Any]], *, provenance: str = "local") -> ValidationReport:
        accepted: list[dict[str, Any]] = []
        quarantined: list[dict[str, Any]] = []
        issues: list[str] = []
        now = datetime.now(timezone.utc)
        for index, record in enumerate(records):
            problem = None
            missing = self.required - record.keys()
            if missing:
                problem = f"record {index}: missing required fields {sorted(missing)}"
            else:
                for key, expected in self.schema.items():
                    if key in record and not isinstance(record[key], expected):
                        problem = f"record {index}: field {key!r} must be {expected.__name__}"
                        break
            if problem is None and self.freshness_field and self.max_age_seconds is not None:
                raw = record.get(self.freshness_field)
                try:
                    timestamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    if timestamp.tzinfo is None:
                        timestamp = timestamp.replace(tzinfo=timezone.utc)
                    if (now - timestamp).total_seconds() > self.max_age_seconds:
                        problem = f"record {index}: {self.freshness_field!r} is stale"
                except (TypeError, ValueError):
                    problem = f"record {index}: {self.freshness_field!r} is not a valid timestamp"
            if problem is None and self.unique_by and self.unique_by in record:
                identity = str(record[self.unique_by])
                previous = self._seen.get(identity)
                if previous is not None:
                    problem = (
                        f"record {index}: duplicate {self.unique_by!r}"
                        if previous == record else f"record {index}: conflicting {self.unique_by!r} record"
                    )
                else:
                    self._seen[identity] = dict(record)
            if problem is None:
                accepted.append(dict(record))
            else:
                quarantined.append(dict(record))
                issues.append(problem)
        score = quality_fraction(len(accepted), len(accepted) + len(quarantined))
        total = len(accepted) + len(quarantined)
        measurement = Measurement(
            "data.validation_quality", score, "fraction", provenance,
            "accepted_records / examined_records",
            inputs=(("accepted_records", len(accepted)), ("examined_records", total)),
            confidence=0.95 if total else None,
            sample_size=total,
        ) if score is not None else None
        uncertainty = estimate_proportion(len(accepted), total) if total else None
        return ValidationReport(
            tuple(accepted), tuple(quarantined), tuple(issues), provenance, measurement, uncertainty
        )

"""Deterministic validation and quarantine for attributed records."""

import csv
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


@dataclass(frozen=True)
class FileSource:
    path: Path

    def records(self) -> list[dict[str, Any]]:
        with self.path.open(encoding="utf-8", newline="") as stream:
            if self.path.suffix.lower() == ".csv":
                return list(csv.DictReader(stream))
            if self.path.suffix.lower() == ".json":
                result = json.load(stream)
                if not isinstance(result, list) or not all(isinstance(item, dict) for item in result):
                    raise ValueError("JSON source must be a list of objects")
                return result
        raise ValueError("unsupported format")


def validate(records: Iterable[dict[str, Any]], required: dict[str, type], key: str,
             source: str, max_age: timedelta | None = None) -> dict[str, Any]:
    if not source or key not in required or (max_age is not None and max_age.total_seconds() < 0):
        raise ValueError("source and required key are needed; max_age must be nonnegative")
    rows = list(records)
    groups: dict[Any, list[int]] = defaultdict(list)
    issues: list[list[str]] = [[] for _ in rows]
    seen: dict[str, int] = {}
    for i, row in enumerate(rows):
        for field, kind in required.items():
            if field not in row or row[field] is None or row[field] == "":
                issues[i].append(f"missing:{field}")
            elif not isinstance(row[field], kind):
                issues[i].append(f"invalid:{field}")
        if key in row and isinstance(row[key], (str, int, float)):
            groups[row[key]].append(i)
        fingerprint = json.dumps(row, sort_keys=True, default=str)
        if fingerprint in seen:
            issues[i].append("duplicate")
            issues[seen[fingerprint]].append("duplicate")
        else:
            seen[fingerprint] = i
        if max_age is not None:
            try:
                timestamp = datetime.fromisoformat(row["updated_at"])
                if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                    raise ValueError("timezone required")
                if datetime.now(timezone.utc) - timestamp > max_age:
                    issues[i].append("stale")
            except (KeyError, ValueError, TypeError):
                issues[i].append("invalid:updated_at")
    for indices in groups.values():
        if len({json.dumps(rows[i], sort_keys=True, default=str) for i in indices}) > 1:
            for i in indices:
                issues[i].append("conflict")
    results = [{"record": row, "source": source, "status": "quarantined" if issues[i] else "accepted",
                "reasons": sorted(set(issues[i]))} for i, row in enumerate(rows)]
    return {"records": results, "score": sum(not issue for issue in issues) / len(rows) if rows else None}

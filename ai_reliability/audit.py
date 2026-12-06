"""Append-only JSON-lines audit records with configurable redaction."""

import json
from pathlib import Path
from threading import Lock
from typing import Any


class AuditLog:
    def __init__(self, path: Path | str, redacted_fields: frozenset[str] = frozenset()) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.redacted_fields = {field.lower() for field in redacted_fields}
        self._lock = Lock()

    def _redact(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: "[REDACTED]" if key.lower() in self.redacted_fields else self._redact(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        return value

    def record(self, action: str, **details: Any) -> None:
        entry = {"action": action, "details": self._redact(details)}
        with self._lock, self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, sort_keys=True, default=str) + "\n")

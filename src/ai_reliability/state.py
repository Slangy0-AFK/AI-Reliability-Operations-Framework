"""Versioned JSON state and attributed facts backed by SQLite."""

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Mapping


def now() -> datetime:
    return datetime.now(timezone.utc)


class SQLiteStore:
    """Local persistence. Access control and encryption must be supplied by the host."""

    CLASSIFICATIONS = {"verified", "user", "retrieved", "inference", "unverified", "outdated"}

    def __init__(self, path: str = ":memory:") -> None:
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS states (task TEXT, version INTEGER, data TEXT NOT NULL, PRIMARY KEY(task, version))")
        self.db.execute("CREATE TABLE IF NOT EXISTS facts (key TEXT, version INTEGER, value TEXT, classification TEXT, source TEXT, expires TEXT, deleted INTEGER NOT NULL, PRIMARY KEY(key, version))")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def save(self, task_id: str, state: Mapping[str, Any]) -> int:
        if not task_id:
            raise ValueError("task_id is required")
        data = json.dumps(dict(state), allow_nan=False)
        with self.db:
            version = self.db.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM states WHERE task = ?", (task_id,)).fetchone()[0]
            self.db.execute("INSERT INTO states VALUES (?, ?, ?)", (task_id, version, data))
        return int(version)

    def load(self, task_id: str, version: int | None = None) -> dict[str, Any]:
        if version is None:
            row = self.db.execute("SELECT data FROM states WHERE task = ? ORDER BY version DESC LIMIT 1", (task_id,)).fetchone()
        else:
            row = self.db.execute("SELECT data FROM states WHERE task = ? AND version = ?", (task_id, version)).fetchone()
        if row is None:
            raise KeyError(task_id)
        return json.loads(row[0])

    def put(self, key: str, value: str, classification: str, source: str, expires: datetime | None = None) -> None:
        if not key or not source or classification not in self.CLASSIFICATIONS:
            raise ValueError("key, source and valid classification required")
        if expires is not None and (expires.tzinfo is None or expires.utcoffset() is None):
            raise ValueError("expiry must include a timezone")
        with self.db:
            version = self.db.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM facts WHERE key = ?", (key,)).fetchone()[0]
            self.db.execute("INSERT INTO facts VALUES (?, ?, ?, ?, ?, ?, 0)", (key, version, value, classification, source, expires.isoformat() if expires else None))

    def get(self, key: str) -> dict[str, Any]:
        row = self.db.execute("SELECT version, value, classification, source, expires, deleted FROM facts WHERE key = ? ORDER BY version DESC LIMIT 1", (key,)).fetchone()
        if not row or row[5] or (row[4] and datetime.fromisoformat(row[4]) <= now()):
            raise KeyError(key)
        return dict(zip(("version", "value", "classification", "source", "expires"), row[:5]))

    def delete(self, key: str, source: str) -> None:
        if not source:
            raise ValueError("source is required")
        self.get(key)
        with self.db:
            version = self.db.execute("SELECT MAX(version) + 1 FROM facts WHERE key = ?", (key,)).fetchone()[0]
            self.db.execute("INSERT INTO facts VALUES (?, ?, NULL, NULL, ?, NULL, 1)", (key, version, source))


def detect_drift(expected: Mapping[str, Any], actual: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Report missing or changed established state; no semantic inference is performed."""
    return [{"field": key, "kind": "missing" if key not in actual else "changed"}
            for key, value in expected.items() if key not in actual or actual[key] != value]

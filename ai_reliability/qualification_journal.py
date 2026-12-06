"""Transactional local action journal for bounded qualification workloads."""

import hashlib
import hmac
import json
import math
import re
import resource
import shutil
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar, cast

from .events import EventBus
from .models import Event
from .observability import Metrics

T = TypeVar("T")
_GENESIS = "0" * 64


def _encoded(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_encoded(value).encode("utf-8")).hexdigest()


class QualificationJournal:
    """Persist sequential action outcomes and verify their hash chain on resume.

    The transaction protects the journal, not external side effects. Operations
    replayed after a process crash must independently be idempotent.
    """

    def __init__(
        self, path: Path | str, run_id: str, config: dict[str, Any], *,
        min_free_bytes: int = 0, metrics: Metrics | None = None, events: EventBus | None = None,
        authentication_key: bytes | None = None,
    ) -> None:
        if not isinstance(run_id, str) or not run_id or len(run_id) > 128:
            raise ValueError("run_id must be a non-empty string of at most 128 characters")
        if isinstance(min_free_bytes, bool) or not isinstance(min_free_bytes, int) or min_free_bytes < 0:
            raise ValueError("min_free_bytes must be a non-negative integer")
        if authentication_key is not None and (
            not isinstance(authentication_key, bytes) or len(authentication_key) < 32
        ):
            raise ValueError("authentication_key must be at least 32 bytes")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.config_digest = _digest(config)
        self.min_free_bytes = min_free_bytes
        self.metrics = metrics
        self.events = events
        self._authentication_key = authentication_key
        with closing(self._connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS qualification_runs (
                    run_id TEXT PRIMARY KEY, config_digest TEXT NOT NULL,
                    last_step INTEGER NOT NULL, head_hash TEXT NOT NULL,
                    authentication_required INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS qualification_actions (
                    run_id TEXT NOT NULL, step INTEGER NOT NULL, payload TEXT NOT NULL,
                    previous_hash TEXT NOT NULL, row_hash TEXT NOT NULL,
                    PRIMARY KEY (run_id, step),
                    FOREIGN KEY (run_id) REFERENCES qualification_runs(run_id)
                );
                CREATE TABLE IF NOT EXISTS qualification_authenticated_heads (
                    run_id TEXT PRIMARY KEY, tag TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES qualification_runs(run_id)
                );
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(qualification_runs)")}
            if "authentication_required" not in columns:
                db.execute(
                    "ALTER TABLE qualification_runs ADD COLUMN authentication_required INTEGER NOT NULL DEFAULT 0"
                )
            db.execute("BEGIN IMMEDIATE")
            created = db.execute(
                "INSERT OR IGNORE INTO qualification_runs "
                "(run_id, config_digest, last_step, head_hash, authentication_required) VALUES (?, ?, 0, ?, ?)",
                (run_id, self.config_digest, _GENESIS, int(authentication_key is not None)),
            ).rowcount == 1
            required = db.execute(
                "SELECT authentication_required FROM qualification_runs WHERE run_id = ?", (run_id,)
            ).fetchone()[0]
            tag = db.execute(
                "SELECT tag FROM qualification_authenticated_heads WHERE run_id = ?", (run_id,)
            ).fetchone()
            if required not in (0, 1):
                raise ValueError("invalid qualification authentication mode")
            if (required or tag is not None) and authentication_key is None:
                raise ValueError("authenticated qualification run requires its authentication key")
            if authentication_key is not None and not required:
                raise ValueError("existing qualification run is not configured for authentication")
            if authentication_key is not None and tag is None:
                if not created:
                    raise ValueError("existing qualification run has no authenticated checkpoint")
                db.execute(
                    "INSERT INTO qualification_authenticated_heads VALUES (?, ?)",
                    (run_id, self._authentication_tag(0, _GENESIS)),
                )
            db.commit()
        self.verify()

    def _authentication_tag(self, step: int, head: str) -> str:
        if self._authentication_key is None:
            raise ValueError("qualification authentication key is not configured")
        payload = _encoded({
            "version": 1, "run_id": self.run_id, "config_digest": self.config_digest,
            "last_step": step, "head_hash": head,
        }).encode("utf-8")
        return hmac.new(self._authentication_key, payload, hashlib.sha256).hexdigest()

    def _verify_authentication(self, db: sqlite3.Connection, step: int, head: str) -> None:
        tag = db.execute(
            "SELECT tag FROM qualification_authenticated_heads WHERE run_id = ?", (self.run_id,)
        ).fetchone()
        required = db.execute(
            "SELECT authentication_required FROM qualification_runs WHERE run_id = ?", (self.run_id,)
        ).fetchone()
        if required is None or required[0] not in (0, 1):
            raise ValueError("invalid qualification authentication mode")
        if self._authentication_key is None:
            if required[0] or tag is not None:
                raise ValueError("authenticated qualification run requires its authentication key")
        elif not required[0] or tag is None or not isinstance(tag[0], str) \
                or re.fullmatch(r"[0-9a-f]{64}", tag[0]) is None or not hmac.compare_digest(
            tag[0], self._authentication_tag(step, head)
        ):
            raise ValueError("qualification checkpoint authentication failed")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def verify(self) -> dict[str, Any]:
        """Validate configuration, SQLite integrity, ordering and every action hash."""
        with closing(self._connect()) as db:
            db.execute("BEGIN")
            integrity = db.execute("PRAGMA integrity_check").fetchone()
            if integrity != ("ok",):
                raise ValueError(f"qualification journal integrity check failed: {integrity}")
            state = db.execute(
                "SELECT config_digest, last_step, head_hash FROM qualification_runs WHERE run_id = ?",
                (self.run_id,),
            ).fetchone()
            if state is None or state[0] != self.config_digest:
                raise ValueError("qualification run configuration does not match")
            self._verify_authentication(db, state[1], state[2])
            previous = _GENESIS
            count = 0
            for step, payload, prior, row_hash in db.execute(
                "SELECT step, payload, previous_hash, row_hash FROM qualification_actions "
                "WHERE run_id = ? ORDER BY step", (self.run_id,),
            ):
                count += 1
                if step != count or prior != previous:
                    raise ValueError(f"qualification journal sequence broken at step {step}")
                record = json.loads(payload)
                if record.get("run_id") != self.run_id or record.get("step") != step:
                    raise ValueError(f"qualification journal payload mismatch at step {step}")
                expected = hashlib.sha256((prior + payload).encode("utf-8")).hexdigest()
                if expected != row_hash:
                    raise ValueError(f"qualification journal hash mismatch at step {step}")
                previous = row_hash
            if state[1] != count or state[2] != previous:
                raise ValueError("qualification journal checkpoint does not match actions")
        return {"run_id": self.run_id, "completed_step": count, "head_hash": previous}

    def run_step(
        self, step: int, repository: str, component: str, action: str,
        inputs: Any, operation: Callable[[], T], *, integration: str | None = None,
        resource_sampler: Callable[[], dict[str, Any]] | None = None,
    ) -> T:
        """Execute one sequential operation and atomically record its outcome."""
        if isinstance(step, bool) or not isinstance(step, int) or step < 1:
            raise ValueError("step must be a positive integer")
        for value in (repository, component, action):
            if not isinstance(value, str) or not value or len(value) > 256:
                raise ValueError("repository, component and action must be non-empty strings")
        if integration is not None and (not isinstance(integration, str) or len(integration) > 256):
            raise ValueError("integration must be a string of at most 256 characters")
        input_id = _digest(inputs)
        if shutil.disk_usage(self.path.parent).free < self.min_free_bytes:
            raise RuntimeError("qualification disk free-space guard triggered")

        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            config_digest, last_step, previous = db.execute(
                "SELECT config_digest, last_step, head_hash FROM qualification_runs WHERE run_id = ?",
                (self.run_id,),
            ).fetchone()
            if config_digest != self.config_digest or step != last_step + 1:
                raise ValueError(f"expected step {last_step + 1}; got {step}, or configuration changed")
            self._verify_authentication(db, last_step, previous)
            started_at = datetime.now(timezone.utc).isoformat()
            start = time.perf_counter()
            cpu_start = time.process_time()
            failure: Exception | None = None
            result: T | None = None
            observed_resources = None
            try:
                result = operation()
                output_id = _digest(result)
                if resource_sampler is not None:
                    observed_resources = resource_sampler()
                    if not isinstance(observed_resources, dict):
                        raise TypeError("resource sampler must return a dictionary")
                    _encoded(observed_resources)
            except Exception as error:
                failure = error
                output_id = None
                observed_resources = None
            duration = time.perf_counter() - start
            cpu_seconds = time.process_time() - cpu_start
            if not math.isfinite(duration) or not math.isfinite(cpu_seconds):
                raise ValueError("non-finite resource measurement")
            payload = _encoded({
                "run_id": self.run_id, "step": step, "repository": repository,
                "component": component, "action": action, "integration": integration,
                "input_sha256": input_id, "output_sha256": output_id,
                "started_at": started_at, "duration_seconds": duration,
                "status": "FAIL" if failure is not None else "PASS",
                "error_type": type(failure).__name__ if failure is not None else None,
                "resources": {
                    "process_cpu_seconds": cpu_seconds,
                    "process_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    "disk_free_bytes": shutil.disk_usage(self.path.parent).free,
                    **({"sampled_process_tree": observed_resources} if observed_resources is not None else {}),
                },
            })
            row_hash = hashlib.sha256((previous + payload).encode("utf-8")).hexdigest()
            db.execute("INSERT INTO qualification_actions VALUES (?, ?, ?, ?, ?)",
                       (self.run_id, step, payload, previous, row_hash))
            db.execute("UPDATE qualification_runs SET last_step = ?, head_hash = ? WHERE run_id = ?",
                       (step, row_hash, self.run_id))
            if self._authentication_key is not None:
                db.execute("UPDATE qualification_authenticated_heads SET tag = ? WHERE run_id = ?",
                           (self._authentication_tag(step, row_hash), self.run_id))
            db.commit()
        if self.metrics is not None:
            self.metrics.increment(f"qualification.action.{'failure' if failure is not None else 'success'}")
            self.metrics.observe(
                "qualification.action.duration", duration, unit="seconds",
                source="qualification_journal", inputs=(("run_id", self.run_id), ("step", step)),
            )
        if self.events is not None:
            self.events.publish(Event("qualification.action", json.loads(payload), trace_id=self.run_id))
        if failure is not None:
            raise failure
        return cast(T, result)

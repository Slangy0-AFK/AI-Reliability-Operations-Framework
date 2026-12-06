import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..errors import TaskConflict
from ..db import connect
from ..mathematics import Measurement, allocate_budget, estimate_proportion, fits_budget


class AgentCoordinator:
    def __init__(self, path: Path | str, *, max_retries: int = 2) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_retries = max_retries
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS agents (
                agent_id TEXT PRIMARY KEY, permissions TEXT NOT NULL, registered_at TEXT NOT NULL,
                capacity TEXT NOT NULL DEFAULT '{}')""")
            agent_columns = {row["name"] for row in db.execute("PRAGMA table_info(agents)")}
            if "capacity" not in agent_columns:
                db.execute("ALTER TABLE agents ADD COLUMN capacity TEXT NOT NULL DEFAULT '{}'")
            db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY, payload TEXT NOT NULL, state TEXT NOT NULL,
                owner TEXT, attempts INTEGER NOT NULL DEFAULT 0, timeout_at TEXT, error TEXT,
                required_permissions TEXT NOT NULL DEFAULT '[]', required_resources TEXT NOT NULL DEFAULT '{}')""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
            if "required_permissions" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN required_permissions TEXT NOT NULL DEFAULT '[]'")
            if "required_resources" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN required_resources TEXT NOT NULL DEFAULT '{}'")
            db.execute("""CREATE TABLE IF NOT EXISTS dependencies (
                task_id TEXT NOT NULL, depends_on TEXT NOT NULL,
                PRIMARY KEY (task_id, depends_on))""")

    def _connect(self) -> sqlite3.Connection:
        db = connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def register_agent(
        self, agent_id: str, permissions: set[str] | frozenset[str],
        *, capacity: dict[str, float] | None = None,
    ) -> None:
        if not agent_id:
            raise ValueError("agent_id is required")
        resources = capacity or {}
        if not fits_budget(resources, resources):
            raise ValueError("agent capacity must be non-negative")
        with self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO agents VALUES (?, ?, ?, ?)",
                (agent_id, json.dumps(sorted(permissions)), datetime.now(timezone.utc).isoformat(),
                 json.dumps(resources, sort_keys=True)),
            )

    def create_task(
        self, task_id: str, payload: dict[str, Any], *, depends_on: tuple[str, ...] = (),
        required_permissions: frozenset[str] = frozenset(),
        required_resources: dict[str, float] | None = None,
    ) -> None:
        resources = required_resources or {}
        if not fits_budget(resources, resources):
            raise ValueError("task resource requirements must be non-negative")
        with self._connect() as db:
            if db.execute("SELECT 1 FROM tasks WHERE task_id = ?", (task_id,)).fetchone():
                raise TaskConflict(f"Task {task_id!r} already exists")
            for dependency in depends_on:
                if dependency == task_id or not db.execute(
                    "SELECT 1 FROM tasks WHERE task_id = ?", (dependency,)
                ).fetchone():
                    raise TaskConflict(f"Dependency {dependency!r} must be an existing different task")
            db.execute(
                """INSERT INTO tasks
                   (task_id, payload, state, required_permissions, required_resources)
                   VALUES (?, ?, 'pending', ?, ?)""",
                (task_id, json.dumps(payload, sort_keys=True), json.dumps(sorted(required_permissions)),
                 json.dumps(resources, sort_keys=True)),
            )
            db.executemany("INSERT INTO dependencies VALUES (?, ?)",
                           [(task_id, dependency) for dependency in depends_on])

    def claim(self, task_id: str, agent_id: str, *, timeout_seconds: float = 300) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            agent = db.execute("SELECT permissions, capacity FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
            if agent is None:
                raise TaskConflict(f"Agent {agent_id!r} is not registered")
            task = db.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            if task is None:
                raise TaskConflict(f"Task {task_id!r} does not exist")
            if task["state"] not in {"pending", "retry"}:
                raise TaskConflict(f"Task {task_id!r} is {task['state']} and cannot be claimed")
            missing_permissions = set(json.loads(task["required_permissions"])) - set(
                json.loads(agent["permissions"])
            )
            if missing_permissions:
                raise TaskConflict(f"Agent lacks task permissions: {sorted(missing_permissions)}")
            if not fits_budget(
                json.loads(task["required_resources"]), json.loads(agent["capacity"])
            ):
                raise TaskConflict(f"Agent capacity is insufficient for task {task_id!r}")
            if timeout_seconds <= 0:
                raise ValueError("timeout_seconds must be positive")
            blocked = db.execute(
                """SELECT d.depends_on FROM dependencies d JOIN tasks t ON t.task_id = d.depends_on
                   WHERE d.task_id = ? AND t.state != 'completed'""", (task_id,)
            ).fetchall()
            if blocked:
                raise TaskConflict(f"Task dependencies are incomplete: {[row['depends_on'] for row in blocked]}")
            attempts = task["attempts"] + 1
            if attempts > self.max_retries + 1:
                raise TaskConflict(f"Task {task_id!r} exceeded its retry limit")
            expires = (now + timedelta(seconds=timeout_seconds)).isoformat()
            cursor = db.execute(
                """UPDATE tasks SET state='running', owner=?, attempts=?, timeout_at=?, error=NULL
                   WHERE task_id=? AND state IN ('pending', 'retry')""",
                (agent_id, attempts, expires, task_id),
            )
            if cursor.rowcount != 1:
                raise TaskConflict(f"Task {task_id!r} was claimed concurrently")
            return json.loads(task["payload"])

    def finish(self, task_id: str, agent_id: str, *, error: str | None = None) -> str:
        with self._connect() as db:
            row = db.execute("SELECT state, owner, attempts FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            if row is None or row["state"] != "running" or row["owner"] != agent_id:
                raise TaskConflict("Only the current task owner may finish a running task")
            state = "failed" if error and row["attempts"] > self.max_retries else (
                "retry" if error else "completed"
            )
            db.execute("UPDATE tasks SET state=?, error=?, owner=NULL, timeout_at=NULL WHERE task_id=?",
                       (state, error, task_id))
            return state

    def recover_timeouts(self) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            rows = db.execute(
                "SELECT task_id, attempts FROM tasks WHERE state='running' AND timeout_at <= ?", (now,)
            ).fetchall()
            for row in rows:
                state = "failed" if row["attempts"] > self.max_retries else "retry"
                db.execute(
                    "UPDATE tasks SET state=?, owner=NULL, timeout_at=NULL, error='timeout' WHERE task_id=?",
                    (state, row["task_id"]),
                )
            return len(rows)

    def task_state(self, task_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT state FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            return row["state"] if row else None

    def coordination_metrics(self) -> dict[str, Any]:
        """Report retry overhead and task failure proportion from persisted local state."""
        with self._connect() as db:
            row = db.execute(
                """SELECT COUNT(*) AS tasks, COALESCE(SUM(attempts), 0) AS attempts,
                   SUM(CASE WHEN attempts > 0 THEN attempts - 1 ELSE 0 END) AS retries,
                   SUM(CASE WHEN attempts > 0 THEN 1 ELSE 0 END) AS claimed,
                   SUM(CASE WHEN state IN ('completed', 'failed') THEN 1 ELSE 0 END) AS terminal,
                   SUM(CASE WHEN state='failed' THEN 1 ELSE 0 END) AS failed
                   FROM tasks"""
            ).fetchone()
        tasks = int(row["tasks"])
        attempts = int(row["attempts"])
        retries = int(row["retries"] or 0)
        claimed = int(row["claimed"] or 0)
        terminal = int(row["terminal"] or 0)
        failed = int(row["failed"] or 0)
        retry_overhead = retries / claimed if claimed else None
        measurements = []
        if retry_overhead is not None:
            measurements.append(Measurement(
                "coordination.retry_overhead", retry_overhead, "retries/task", "AgentCoordinator",
                "retry_claims / tasks_with_a_claim", sample_size=claimed,
                inputs=(("retry_claims", retries), ("claimed_tasks", claimed)),
            ))
        return {
            "measurements": measurements,
            "failure_probability": estimate_proportion(failed, terminal) if terminal else None,
            "tasks": tasks,
            "attempts": attempts,
            "retry_claims": retries,
        }

    @staticmethod
    def plan_allocation(
        candidates: list[tuple[str, float, float]], budget: float
    ):
        """Delegate single-resource planning to the shared, explicitly heuristic optimizer."""
        return allocate_budget(candidates, budget)

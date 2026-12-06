"""Reproducible, small cross-component smoke evaluation; not a benchmark suite."""

import platform
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .coordination import Coordinator
from .cost import estimate
from .data_quality import validate
from .observability import EventLog
from .security import Permission, ToolGate
from .state import SQLiteStore, detect_drift


def run() -> dict[str, Any]:
    results: list[dict[str, Any]] = []

    def check(name: str, expected: str, test: Callable[[], bool]) -> None:
        try:
            passed = bool(test())
            actual = "observed" if passed else "not observed"
        except Exception as exc:
            passed, actual = False, f"error: {type(exc).__name__}"
        results.append({"name": name, "expected": expected, "actual": actual, "passed": passed})

    store = SQLiteStore()
    store.save("task", {"goal": "original"})
    store.save("task", {"goal": "changed"})
    check("checkpoint", "original state restored", lambda: store.load("task", 1) == {"goal": "original"})
    check("drift", "changed goal detected", lambda: detect_drift(store.load("task", 1), store.load("task")) == [{"field": "goal", "kind": "changed"}])
    log = EventLog()
    gate = ToolGate([Permission("agent", "reader", "read", frozenset({"doc"}),
                                datetime.now(timezone.utc) + timedelta(minutes=1))],
                    {"reader": lambda resource: resource}, log)

    def denied() -> bool:
        try:
            gate.execute("evaluation", "agent", "reader", "read", "doc")
        except PermissionError:
            return log.counts["security.denied"] == 1
        return False

    check("approval", "unapproved request denied and logged", denied)
    report = validate([{"id": "1", "value": "a"}, {"id": "1", "value": "b"}],
                      {"id": str, "value": str}, "id", "sample")
    check("data_conflict", "both conflicting records quarantined",
          lambda: all("conflict" in row["reasons"] for row in report["records"]))
    coordinator = Coordinator(log)
    coordinator.assign("task", "agent")
    coordinator.start("task", "agent", 10)
    coordinator.finish("task", "agent", False)
    coordinator.reassign("task", "other")
    check("agent_recovery", "failed task reassigned", lambda: coordinator.tasks["task"].owner == "other")
    check("cost", "caller prices applied", lambda: estimate({"units": 2}, {"units": 0.5}) == 1)
    store.close()
    return {"suite": "local-smoke", "timestamp": datetime.now(timezone.utc).isoformat(),
            "environment": {"python": sys.version.split()[0], "platform": platform.platform()},
            "configuration": {"storage": "in-memory SQLite", "external_services": False},
            "limitations": "Synthetic smoke checks only; not a security, performance, or enterprise qualification.",
            "reproduce": "python -m ai_reliability.evaluation",
            "results": results, "passed": all(item["passed"] for item in results)}


def main() -> None:
    import json
    result = run()
    print(json.dumps(result, indent=2))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

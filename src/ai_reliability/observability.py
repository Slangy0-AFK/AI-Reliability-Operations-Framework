"""Bounded structured events with explicit, allowlisted fields."""

from collections import Counter, deque
from datetime import datetime, timezone
from typing import Any


class EventLog:
    def __init__(self, limit: int = 1000) -> None:
        if limit < 1:
            raise ValueError("limit must be positive")
        self.events: deque[dict[str, Any]] = deque(maxlen=limit)
        self.counts: Counter[str] = Counter()

    def emit(self, trace_id: str, component: str, event: str, **fields: Any) -> None:
        if not trace_id or not component or not event:
            raise ValueError("trace_id, component and event are required")
        # Do not accept arbitrary payloads, exception text, or credentials.
        allowed = {"status", "reason", "task_id", "agent", "tool", "duration_ms", "attempt"}
        entry = {"timestamp": datetime.now(timezone.utc).isoformat(), "trace_id": trace_id,
                 "component": component, "event": event}
        entry.update({key: value for key, value in fields.items() if key in allowed})
        self.events.append(entry)
        self.counts[f"{component}.{event}"] += 1

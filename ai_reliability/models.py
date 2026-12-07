"""Shared data models used across modules."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Actor:
    actor_id: str
    roles: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Event:
    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: str(uuid4()))
    occurred_at: datetime = field(default_factory=utc_now)
    task_id: str | None = None
    trace_id: str | None = None
    source: str | None = None


@dataclass(frozen=True)
class MemoryRecord:
    key: str
    value: str
    source: str
    kind: str = "fact"
    version: int = 1
    created_at: datetime = field(default_factory=utc_now)
    expires_at: datetime | None = None


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    reason: str
    approval_required: bool = False


@dataclass(frozen=True)
class EvaluationResult:
    name: str
    passed: bool | None
    details: str = ""
    duration_seconds: float = 0.0
    limitations: tuple[str, ...] = ()


def to_jsonable(value: Any) -> Any:
    if hasattr(value, "__dataclass_fields__"):
        return {key: to_jsonable(item) for key, item in asdict(value).items()}
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_jsonable(item) for item in value]
    return value

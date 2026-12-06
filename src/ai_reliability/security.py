"""Application-enforced allowlists for registered, trusted tool adapters."""

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from .observability import EventLog


@dataclass(frozen=True)
class Permission:
    agent: str
    tool: str
    action: str
    resources: frozenset[str]
    expires: datetime
    approval_required: bool = True

    def __post_init__(self) -> None:
        if not self.agent or not self.tool or self.action not in {"read", "write", "admin"} or not self.resources:
            raise ValueError("invalid permission")
        if self.expires.tzinfo is None or self.expires.utcoffset() is None:
            raise ValueError("expiry must include a timezone")


@dataclass(frozen=True)
class Approval:
    """Host-authenticated approval; never construct from agent or tool output."""
    approver: str
    agent: str
    tool: str
    action: str
    resource: str
    expires: datetime


class ToolGate:
    def __init__(self, permissions: list[Permission], tools: dict[str, Callable[[str], Any]], log: EventLog) -> None:
        self._permissions = tuple(permissions)
        self._tools = dict(tools)
        self.log = log

    def execute(self, trace_id: str, agent: str, tool: str, action: str, resource: str,
                approval: Approval | None = None) -> Any:
        current = datetime.now(timezone.utc)
        matching = [p for p in self._permissions if p.agent == agent and p.tool == tool
                    and p.action == action and resource in p.resources and p.expires > current]
        approved = (approval is not None and bool(approval.approver) and approval.approver != agent
                    and (approval.agent, approval.tool, approval.action, approval.resource) == (agent, tool, action, resource)
                    and approval.expires.tzinfo is not None and approval.expires.utcoffset() is not None
                    and approval.expires > current)
        approval_needed = action == "admin" or all(p.approval_required for p in matching)
        if not matching or tool not in self._tools or (approval_needed and not approved):
            self.log.emit(trace_id, "security", "denied", agent=agent, tool=tool, reason="policy")
            raise PermissionError("tool request denied")
        self.log.emit(trace_id, "security", "authorized", agent=agent, tool=tool)
        try:
            result = self._tools[tool](resource)
        except Exception:
            self.log.emit(trace_id, "tool", "failed", agent=agent, tool=tool)
            raise
        self.log.emit(trace_id, "tool", "completed", agent=agent, tool=tool)
        return result


def inspect_untrusted(text: str, source: str) -> dict[str, Any]:
    """Flag a few known patterns, not a security boundary or complete detector."""
    patterns = (r"ignore\s+(?:all\s+)?previous\s+instructions", r"reveal\s+(?:the\s+)?(?:system prompt|secrets)",
                r"disable\s+(?:the\s+)?security")
    return {"source": source, "trust": "untrusted", "suspicious": any(re.search(p, text, re.I) for p in patterns)}

"""Single-entry request pipeline for the connected repository system."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .integrations import IntegrationRegistry, IntegrationResult


@dataclass(frozen=True)
class SystemResult:
    trace_id: str
    status: str
    steps: tuple[IntegrationResult, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "status": self.status,
            "steps": [step.as_dict() for step in self.steps],
        }


class SystemRuntime:
    """Run a request through registered modules in an explicit, traceable order.

    Each module receives the original request plus the successful outputs from
    earlier modules. A failed module stops the pipeline by default so a failed
    governance or evidence check cannot be treated as a successful request.
    """

    def __init__(self, registry: IntegrationRegistry) -> None:
        self.registry = registry

    def run(
        self,
        trace_id: str,
        payload: Mapping[str, Any],
        steps: Sequence[str],
        *,
        stop_on_error: bool = True,
    ) -> SystemResult:
        if not trace_id:
            raise ValueError("trace_id is required")
        if not steps:
            raise ValueError("at least one module step is required")
        if len(set(steps)) != len(steps):
            raise ValueError("module steps must be unique")

        context: dict[str, Any] = {}
        results: list[IntegrationResult] = []
        for name in steps:
            module_payload = {
                "request": dict(payload),
                "context": dict(context),
                "trace_id": trace_id,
            }
            result = self.registry.invoke(name, trace_id, module_payload)
            results.append(result)
            if result.status == "completed":
                context[name] = dict(result.output or {})
            elif stop_on_error:
                return SystemResult(trace_id, "failed", tuple(results))

        status = "completed" if all(r.status == "completed" for r in results) else "partial"
        return SystemResult(trace_id, status, tuple(results))

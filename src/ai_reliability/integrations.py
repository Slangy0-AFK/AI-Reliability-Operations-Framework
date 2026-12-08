"""Runtime registry for specialist repository adapters.

The host application supplies authenticated adapters for each connected service.
Every invocation returns a structured result and emits a trace event.
"""
from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter
from typing import Any, Mapping, Protocol

from .observability import EventLog


class RepositoryAdapter(Protocol):
    def execute(self, payload: Mapping[str, Any]) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class IntegrationResult:
    module: str
    status: str
    elapsed_seconds: float
    output: Mapping[str, Any] | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "module": self.module,
            "status": self.status,
            "elapsed_seconds": self.elapsed_seconds,
            "output": dict(self.output) if self.output is not None else None,
            "error": self.error,
        }


@dataclass(frozen=True)
class ModuleRegistration:
    name: str
    role: str
    repository: str


class IntegrationRegistry:
    """Register and invoke repository adapters through one traceable interface."""

    def __init__(self, log: EventLog) -> None:
        self.log = log
        self._adapters: dict[str, RepositoryAdapter] = {}
        self._modules: dict[str, ModuleRegistration] = {}

    def register(
        self,
        name: str,
        role: str,
        repository: str,
        adapter: RepositoryAdapter,
    ) -> None:
        if not name or not role or not repository or name in self._adapters:
            raise ValueError("module name, role, repository must be unique and non-empty")
        if not callable(getattr(adapter, "execute", None)):
            raise TypeError("adapter must provide execute(payload)")
        self._adapters[name] = adapter
        self._modules[name] = ModuleRegistration(name, role, repository)

    def modules(self) -> list[dict[str, str]]:
        return [
            {
                "name": item.name,
                "role": item.role,
                "repository": item.repository,
            }
            for item in self._modules.values()
        ]

    def invoke(
        self,
        name: str,
        trace_id: str,
        payload: Mapping[str, Any],
    ) -> IntegrationResult:
        if not trace_id:
            raise ValueError("trace_id is required")
        adapter = self._adapters.get(name)
        if adapter is None:
            raise KeyError(f"unknown integration module: {name}")

        started = perf_counter()
        self.log.emit(trace_id, name, "integration_started", module=name)
        try:
            output = adapter.execute(payload)
            if not isinstance(output, Mapping):
                raise TypeError("adapter output must be a mapping")
            result = IntegrationResult(
                module=name,
                status="completed",
                elapsed_seconds=perf_counter() - started,
                output=dict(output),
            )
            self.log.emit(
                trace_id,
                name,
                "integration_completed",
                module=name,
                status=result.status,
                duration_ms=round(result.elapsed_seconds * 1000, 3),
            )
            return result
        except Exception as exc:
            result = IntegrationResult(
                module=name,
                status="error",
                elapsed_seconds=perf_counter() - started,
                error=f"{type(exc).__name__}: {exc}",
            )
            self.log.emit(
                trace_id,
                name,
                "integration_error",
                module=name,
                status=result.status,
                reason=result.error or "adapter invocation failed",
            )
            return result

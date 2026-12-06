"""Minimal contracts for replacing local components with external providers."""

from typing import Any, Mapping, Protocol


class StateProvider(Protocol):
    def save(self, task_id: str, state: Mapping[str, Any]) -> int: ...
    def load(self, task_id: str, version: int | None = None) -> dict[str, Any]: ...


class DataSource(Protocol):
    def records(self) -> list[dict[str, Any]]: ...


class Monitor(Protocol):
    def emit(self, trace_id: str, component: str, event: str, **fields: Any) -> None: ...


class ToolAdapter(Protocol):
    def __call__(self, resource: str) -> Any: ...


class EvaluationModule(Protocol):
    def run(self) -> Mapping[str, Any]: ...


class CostProvider(Protocol):
    def estimate(self, usage: Mapping[str, float]) -> float: ...


class SecurityPolicy(Protocol):
    def allows(self, agent: str, tool: str, action: str, resource: str) -> bool: ...


class AgentCoordinator(Protocol):
    def assign(self, task_id: str, owner: str, dependencies: tuple[str, ...] = ()) -> None: ...


class MemoryProvider(Protocol):
    def put(self, key: str, value: str, classification: str, source: str) -> None: ...
    def get(self, key: str) -> dict[str, Any]: ...

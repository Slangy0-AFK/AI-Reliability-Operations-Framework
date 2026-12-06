"""Registry for optional integration adapters."""

from typing import Any


class AdapterRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, Any] = {}

    def register(self, name: str, adapter: Any) -> None:
        if name in self._adapters:
            raise ValueError(f"Adapter {name!r} is already registered")
        self._adapters[name] = adapter

    def get(self, name: str) -> Any:
        try:
            return self._adapters[name]
        except KeyError as exc:
            raise LookupError(f"Adapter {name!r} is unavailable") from exc

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))

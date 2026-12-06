"""Synchronous in-process event bus."""

from collections import defaultdict
from collections.abc import Callable

from .models import Event


class EventBus:
    def __init__(self) -> None:
        self._subscribers: dict[str, list[Callable[[Event], None]]] = defaultdict(list)

    def subscribe(self, name: str, handler: Callable[[Event], None]) -> None:
        self._subscribers[name].append(handler)

    def publish(self, event: Event) -> None:
        for handler in tuple(self._subscribers.get(event.name, ())):
            handler(event)

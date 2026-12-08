"""Build the standard six-repository runtime from configured adapters."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .integrations import IntegrationRegistry, RepositoryAdapter
from .observability import EventLog
from .system import SystemRuntime

MODULES = {
    "mathmesh": (
        "request-governance-and-admission",
        "Slangy0-AFK/mathmesh-governor",
    ),
    "recall": (
        "persistent-memory-and-retrieval",
        "Slangy0-AFK/Recall-",
    ),
    "deterministic-rag": (
        "evidence-retrieval-grounding-and-audit",
        "Slangy0-AFK/deterministic-rag-governor",
    ),
    "zeta": (
        "attention-and-compute-components",
        "Slangy0-AFK/zeta-scaling-toolkit",
    ),
    "system-stability": (
        "workload-and-resource-planning",
        "Slangy0-AFK/System-Stability-Toolkit",
    ),
}

DEFAULT_PIPELINE = (
    "mathmesh",
    "recall",
    "deterministic-rag",
    "zeta",
    "system-stability",
)


def build_system_runtime(
    adapters: Mapping[str, RepositoryAdapter],
    *,
    log: EventLog | None = None,
) -> SystemRuntime:
    """Create the complete coordinator runtime from five specialist adapters.

    Each adapter can wrap a local Python component with CallableAdapter or a
    deployed JSON service with JsonHttpAdapter. The function validates that
    all five modules are supplied before returning the runtime.
    """
    missing = sorted(set(MODULES) - set(adapters))
    unknown = sorted(set(adapters) - set(MODULES))
    if missing or unknown:
        details = []
        if missing:
            details.append("missing adapters: " + ", ".join(missing))
        if unknown:
            details.append("unknown adapters: " + ", ".join(unknown))
        raise ValueError("; ".join(details))

    registry = IntegrationRegistry(log or EventLog())
    for name, (role, repository) in MODULES.items():
        registry.register(name, role, repository, adapters[name])
    return SystemRuntime(registry)

# Repository integration guide

## Central coordinator

The **AI Reliability & Operations Framework** is the coordination layer for the repository suite. It provides shared task ownership, state and memory contracts, data validation, recovery, observability, cost reporting, and a common adapter registry.

The **OmniBase AI** application is the user-facing interface. It connects to the coordinator through an authenticated host API. **Zeta Scaling Toolkit** supplies specialist compute and attention components to the execution layer.

## Connected repository map

| Repository | System role | Adapter contract |
|---|---|---|
| [OmniBase AI](https://github.com/Slangy0-AFK/omnibase-ai) | User interface | Authenticated host API |
| [Zeta Scaling Toolkit](https://github.com/Slangy0-AFK/zeta-scaling-toolkit) | Attention and compute components | Python adapter |
| [Recall / DeepTrace](https://github.com/Slangy0-AFK/Recall-) | Persistent memory and retrieval | Memory and retrieval adapter |
| [MathMesh Governor](https://github.com/Slangy0-AFK/mathmesh-governor) | Request governance and admission | Authenticated HTTP adapter |
| [Deterministic RAG Governor](https://github.com/Slangy0-AFK/deterministic-rag-governor) | Retrieval grounding and audit | Python or HTTP adapter |
| [System Stability Toolkit](https://github.com/Slangy0-AFK/System-Stability-Toolkit) | Workload and resource planning | Python adapter |
| [Self-Sustaining Energy](https://github.com/Slangy0-AFK/Self-Sustaining-energy-) | Facility energy domain data | Validated data-source adapter |
| [Hamiltonian-Path Blockers research](https://github.com/Slangy0-AFK/-Hamiltonian-Path-Blockers-Partition-Rank-Circuit-Bounds-and-a-Conditional-Reduction) | Mathematical analysis reference | Versioned research-data source |
| [GB200 engineering package — OpenAI edition](https://github.com/Slangy0-AFK/OpenAI-version-gb200-nvl72-feed-package) | Data-center engineering reference | Versioned document source |
| [GB200 engineering package — Claude edition](https://github.com/Slangy0-AFK/claude-gb200-feed-package) | Data-center engineering reference | Versioned document source |

The machine-readable inventory is [integrations/repositories.json](../integrations/repositories.json). The runtime adapter contract is implemented in `ai_reliability.integrations.IntegrationRegistry`, and the single-entry ordered request pipeline is implemented in `ai_reliability.system.SystemRuntime`.

## Runtime contract

Each executable module is connected by a host-supplied adapter with an `execute(payload)` method. The adapter returns a JSON-compatible mapping. The registry:

1. Registers the module name, role, and source repository.
2. Routes calls through one interface.
3. Records start, completion, and error events against the same trace ID.
4. Returns a structured result with module name, status, elapsed time, output, or error.

Example:

```python
from ai_reliability.integrations import IntegrationRegistry
from ai_reliability.observability import EventLog

registry = IntegrationRegistry(EventLog(limit=1000))
registry.register(
    "system-stability",
    "workload-and-resource-planning",
    "Slangy0-AFK/System-Stability-Toolkit",
    stability_adapter,
)
result = registry.invoke(
    "system-stability",
    trace_id="request-123",
    payload={"workload_size": 2048},
)
```

Adapters own service authentication, input translation, timeouts, retries, and response validation. The host supplies deployment endpoints and credentials through its own secure configuration. A module is available to the coordinator when its adapter is registered at startup. The `SystemRuntime` entry point runs a declared sequence of registered modules, passes earlier successful outputs forward as context, and stops on a failed step by default.

## Request flow

```text
OmniBase AI
    |
Authenticated host API
    |
AI Reliability coordinator
    |-- Recall: memory and retrieval
    |-- Deterministic RAG: evidence alignment and retrieval audit
    |-- MathMesh: admission and request governance
    |-- Zeta: compute and attention operations
    |-- System Stability: workload planning
    |-- Energy and GB200 sources: engineering context
    |-- HAMPATH research: mathematical reference
    |
Shared trace, decision record, recovery and response
```

## Integration rules

- Give each request one trace ID and carry it across every module call.
- Keep each repository independently versioned and deployable.
- Use authenticated adapters for network services and least-privilege credentials.
- Validate data, units, source versions, and provenance before a module result is used.
- Record module version, result status, elapsed time, and decision reason.
- Treat a failed or unavailable module as an explicit result; do not silently treat it as a successful check.
- Keep engineering reference material separate from live sensor or facility telemetry.
- Keep mathematical research claims tied to their documented proof status.

## Integration status

The shared registry and adapter execution contract are implemented in this repository. The inventory defines the module roles and adapter types. Live service connections require the corresponding host adapters and deployment endpoints to be configured; repository registration does not itself create credentials, deploy services, or establish network access.


## Deployment configuration

Remote modules use `JsonHttpAdapter` with HTTPS endpoints and optional bearer tokens supplied through environment variables. The example variable names are in [integrations/.env.example](../integrations/.env.example). For example:

```python
import os

from ai_reliability import IntegrationRegistry, JsonHttpAdapter
from ai_reliability.observability import EventLog

registry = IntegrationRegistry(EventLog())
registry.register(
    "mathmesh",
    "request-governance-and-admission",
    "Slangy0-AFK/mathmesh-governor",
    JsonHttpAdapter(
        os.environ["MATHMESH_URL"],
        token_env="MATHMESH_TOKEN",
    ),
)
```

For local Python repositories, wrap the repository's public callable with `CallableAdapter` and register it under the matching module name. For engineering and mathematical repositories, load versioned source documents through the host's approved document adapter and preserve repository revision and source metadata. The [publishing guide](PUBLISHING.md) describes the PyPI 0.2.0 release process.


## Unified request entry point

The application submits one request to the coordinator. The host chooses the module sequence required for that request and calls the single runtime entry point:

```python
from ai_reliability import IntegrationRegistry, SystemRuntime, JsonHttpAdapter
from ai_reliability.observability import EventLog

registry = IntegrationRegistry(EventLog())
registry.register(
    "mathmesh",
    "request-governance-and-admission",
    "Slangy0-AFK/mathmesh-governor",
    JsonHttpAdapter("https://mathmesh.example/api/requests", token_env="MATHMESH_TOKEN"),
)
registry.register(
    "deterministic-rag",
    "retrieval-grounding-and-audit",
    "Slangy0-AFK/deterministic-rag-governor",
    JsonHttpAdapter("https://rag.example/api/requests", token_env="DETERMINISTIC_RAG_TOKEN"),
)

runtime = SystemRuntime(registry)
result = runtime.run(
    trace_id="request-001",
    payload={"query": "question text", "user_id": "user-123"},
    steps=["mathmesh", "deterministic-rag"],
)
```

The same registry accepts `CallableAdapter` instances for local Python modules. Each service endpoint must implement the shared JSON request/response contract. The repository test suite covers ordered execution, context handoff, and failure handling.

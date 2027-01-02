# Six-repository system integration

## Central coordinator

The **AI Reliability & Operations Framework** is the single coordination layer. It provides the shared adapter registry, ordered request runtime, trace IDs, execution records, and common result format.

The system contains six repositories:

| Repository | Role | Connection |
|---|---|---|
| [AI Reliability & Operations Framework](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework) | Central coordination and request routing | Python package |
| [MathMesh Governor](https://github.com/Slangy0-AFK/mathmesh-governor) | Request admission, identity, policy, budgets, and audit | Authenticated HTTP adapter |
| [Recall](https://github.com/Slangy0-AFK/Recall-) | Persistent memory and retrieval | Python or authenticated HTTP adapter |
| [Deterministic RAG Governor](https://github.com/Slangy0-AFK/deterministic-rag-governor) | Evidence retrieval, source checks, cache decisions, and audit | Python or authenticated HTTP adapter |
| [Zeta Scaling Toolkit](https://github.com/Slangy0-AFK/zeta-scaling-toolkit) | Attention and compute components | Local Python adapter |
| [System Stability Toolkit](https://github.com/Slangy0-AFK/System-Stability-Toolkit) | Workload, queue, concurrency, and batch planning | Local Python adapter |

The machine-readable list is [integrations/repositories.json](../integrations/repositories.json).

## Request runtime

The `build_system_runtime` function validates and registers all five specialist adapters. The required adapter keys are `mathmesh`, `recall`, `deterministic-rag`, `zeta`, and `system-stability`. The returned `SystemRuntime` accepts one request, a trace ID, and an ordered list of registered modules. Each module receives the original request and the successful outputs from earlier modules. A module failure stops the request by default, so an unsuccessful admission or evidence check is not treated as a successful result.

The coordinator supports two adapter types:

- `CallableAdapter` wraps a local Python function.
- `JsonHttpAdapter` calls a configured HTTPS JSON endpoint with an optional bearer token.

Each adapter translates the shared request into the module's native inputs and returns a JSON object. Service-specific credentials and endpoints belong in deployment environment settings, not in source control.

## Suggested request sequence

1. **MathMesh** evaluates request admission and policy.
2. **Recall** retrieves relevant persistent memory.
3. **Deterministic RAG** retrieves and checks supporting evidence.
4. **Zeta** runs the required compute or attention operation.
5. **System Stability** supplies workload and resource recommendations when needed.
6. The coordinator returns the collected outputs with the shared trace ID.

The host can select a shorter sequence when a request does not require every module. Module names and order are explicit in each runtime call.

## Runtime example

```python
from ai_reliability import DEFAULT_PIPELINE, build_system_runtime
from ai_reliability.adapters import CallableAdapter, JsonHttpAdapter

adapters = {
    "mathmesh": JsonHttpAdapter("https://mathmesh.example/api/requests", token_env="MATHMESH_TOKEN"),
    "recall": JsonHttpAdapter("https://recall.example/api/requests", token_env="RECALL_TOKEN"),
    "deterministic-rag": JsonHttpAdapter("https://rag.example/api/requests", token_env="DETERMINISTIC_RAG_TOKEN"),
    "zeta": CallableAdapter(zeta_function),
    "system-stability": CallableAdapter(stability_function),
}
runtime = build_system_runtime(adapters)
result = runtime.run(
    trace_id="request-001",
    payload={"query": "question text"},
    steps=DEFAULT_PIPELINE,
)
print(result.as_dict())
```

## Operational requirements

- Configure only the endpoints and credentials used by the deployed modules.
- Keep one trace ID across the complete request.
- Preserve each module's source version and audit reference in its output.
- Treat admission and evidence failures as request failures.
- Use local Python adapters for Zeta and System Stability when installed in the coordinator environment.
- Keep module versions independently managed; update the coordinator package when its public runtime contract changes.

The coordinator package provides the shared runtime and adapter interfaces. Actual module calls depend on the adapter implementations and deployment settings supplied by the host.

# Architecture

## Composition

`ReliabilityFramework` is the composition root. It builds independent local services under the configured data directory: `MemoryStore` and `AgentCoordinator` use SQLite; `AuditLog` writes JSON Lines; the event bus, metrics, tracing, health registry, adapter registry, policy engine, cost meter, and governance ledger are directly usable separately.

Shared dataclasses in `ai_reliability.models` provide actor, event, memory, policy, and evaluation shapes. `ai_reliability.mathematics` provides common `Measurement`, scalar/set constraints, uncertainty and resource calculations used by memory, security, data, agents, reliability, telemetry, cost, governance, and evaluation. `FrameworkConfig` validates operational settings. `FrameworkError` subclasses give callers typed failure signals. Optional adapters execute trusted external code only when explicitly invoked.

```text
Caller / existing AI platform
  ├─ PolicyEngine ── audit log
  ├─ MemoryStore ── SQLite (versions, sessions, checkpoints)
  ├─ AgentCoordinator ── SQLite (agents, tasks, dependencies)
  ├─ Data readers + RecordValidator
  ├─ EventBus / Metrics / Tracer / HealthRegistry
  ├─ CircuitBreaker / retry
  ├─ shared mathematics / CostMeter / GovernanceLedger
  └─ EvaluationRunner / AdapterRegistry
```

## Persistence and event semantics

SQLite is local to one process/host deployment; callers choose paths and backups. Memory entries are append-versioned per key and each value is checksummed. Checkpoints are checksummed JSON. Session state is stored as checksummed JSON. `MemoryStore.context_drift` compares changed top-level keys; it is not semantic model drift analysis. Events are synchronous, in-process dispatch: handler errors propagate and no durability/replay is provided.

Coordination operations use SQLite transactions and conditional state updates. Task dependencies must already exist, preventing forward references and cycles through the public creation method. An agent's registered permission set must cover task requirements before claim. External work is not transactionally coupled with SQLite; callers must make task operations idempotent.

## Extension points

`AdapterRegistry` holds explicitly named adapters. `ReliabilityFramework`
registers a non-writing bridge to Recall's existing qualification harness and
an energy-reading evidence adapter. The Recall checkout is not imported or
executed until `qualify()` is called; the configured checkout must be trusted.
Other source systems can register caller-implemented adapters that preserve
provenance and validate records before use. The registry is not a security
sandbox.

When `stability_toolkit_repo` is configured, the framework registers the
System-Stability advisory adapter and its interface probes with health,
qualification, and evaluation. Advisory outputs flow into shared measurements
and in-process events; failure events and counters reflect adapter execution,
not detected system crashes. Consumers may use the limits for resource planning,
but they are never enforced automatically. See the [toolkit guide](integrations/system-stability-toolkit.md).

## Design constraints

The package favors standard-library components and explicit local configuration. OpenTelemetry-compatible export, remote databases, model providers, energy sensors, service authentication, dashboard UI, and distributed locking are not implemented. See [limitations](LIMITATIONS.md).

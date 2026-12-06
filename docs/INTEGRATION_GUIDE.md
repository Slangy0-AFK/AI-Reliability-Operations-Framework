# Integration guide

Implement the protocols in `ai_reliability.interfaces` in trusted application code. `StateProvider` saves and loads JSON-compatible mappings by task and version; `MemoryProvider` stores explicitly classified values and source; `DataSource.records` returns record dictionaries; `Monitor.emit` records a trace, component and event. Security policies and tool adapters must be enforced by the host at the execution boundary. Coordinators, cost providers, and evaluation modules can be replaced using the corresponding protocols. These are structural typing contracts, not automatic plugins or compatibility guarantees.

The built-in SQLite store provides checkpoint versions; `load(task_id, version)` retrieves a checkpoint and can be used to restore application state. The caller decides when a checkpoint is valid and how to resume. Sources may use `FileSource` for CSV/JSON or implement `DataSource` for databases, APIs, document stores, and event streams; ingestion, credentials, pagination and network security belong to the adapter. Use `validate` before consumption and review the returned records and reasons. Data quality is not AI interpretation.

For orchestration, assign a unique task ID and owner, list existing dependency IDs, start only after dependencies complete, and record success or failure. Poll `check_timeouts` and use `reassign` after failure/timeout. The coordinator is not a distributed lock. Route every tool call through `ToolGate`, supply authenticated approvals from a trusted host, and restrict resources in the tool's own service too. Pass the same opaque trace ID to events across components. Export and persistence of events, OpenTelemetry, and actual resource measurement are host responsibilities.

## Optional future integration points

No adapter has been implemented or verified against the following projects; no capability is asserted about them:

* [Zeta Scaling Toolkit](https://github.com/Slangy0-AFK/zeta-scaling-toolkit): a future adapter could exchange context/memory measurements and retrieval evaluations.
* [Recall / DeepTrace](https://github.com/Slangy0-AFK/Recall-): a future adapter could expose retrieval, checkpoints, model adapters, coordination, or qualification results.
* [Self-Sustaining Energy](https://github.com/Slangy0-AFK/Self-Sustaining-energy-): a future adapter could supply measured facility energy, power, cooling, utilization and costs.

Agree on schemas, units, versioning, provenance, authentication, failure handling and retention before implementing any adapter. None of these repositories is required by the core.

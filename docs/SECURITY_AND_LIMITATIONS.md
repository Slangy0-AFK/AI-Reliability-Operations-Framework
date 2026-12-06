# Security model and limitations

## Trust boundaries

The application host, registered tool callables, policy configuration, identities, and approval objects are trusted. Documents, retrieval results, model responses, and agents are not. `inspect_untrusted` reports a few textual patterns with source attribution; it is easy to evade and is not a classifier or a gate. Keep retrieved text in a data channel, never as policy or system instructions. A model's judgment is not an authorization decision.

`ToolGate` denies by default, matches agent/tool/action/resource exactly, checks permission expiry, and logs allow/deny decisions. Administrative calls always need a non-self approval; other calls follow the configured approval requirement. The host must authenticate approvers and agents, authorize the approver for the action, bind approvals to an immutable request and verify expiry. An `Approval` is just a data object, not proof of identity. Never create it from an agent or untrusted tool response. Permissions are supplied by the trusted host and cannot be changed through tool responses.

The gate only protects calls actually routed through it. It does not sandbox Python, prevent registered adapters from accessing other resources, impose execution time limits, cancel running tools, revoke an already-running operation, prevent replay of approvals, enforce roles for approvers, or protect against hostile in-process code. Register only trusted, narrowly scoped adapters and enforce restrictions independently in the underlying service. Failures propagate rather than being reported as success.

## Data, privacy, and operations

SQLite files and process memory are not encrypted or access controlled by this library. A deletion marker hides the latest fact but **does not erase historical versions or SQLite pages**. State checkpoints have no expiry or deletion API. `EventLog` limits the number of retained events and excludes arbitrary fields, but caller-provided identifiers and allowed fields can still contain sensitive information. Use opaque IDs, do not pass credentials, and provide external redaction, retention, secure storage, and durable tamper-resistant auditing. Counters outlive evicted events during the process lifetime.

This is single-process prototype code: no concurrency guarantees, transactional distributed workflows, access control for memory, durable agent coordination, automatic timeout cancellation, circuit breaker, monitoring export, or resilience to process/host failures beyond saved SQLite checkpoints. Retry is immediate and may repeat side effects; use idempotent operations. Timeouts require the host to call `check_timeouts` and cannot stop a running worker.

Data validation is deterministic and quarantines conflicting records rather than selecting a winner. It does not establish truth or provide persistent quarantine, schema evolution, full provenance, or secure connectors. The JSON report includes original records and needs the same protection as the source. Cost is an estimate based on inputs and excludes anything not recorded; no prices or savings are inferred. Evaluation is synthetic and narrow. A passing test suite does not establish security or enterprise readiness.

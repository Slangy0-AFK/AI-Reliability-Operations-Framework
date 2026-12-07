# Limitations and unverified capabilities

This initial release implements practical local primitives. It is not a complete enterprise platform, and the tests do not certify system-level safety or reliability.

## Not implemented

- Write-capable or remote database connectors, NoSQL, API mutation, arbitrary document parsing/indexing, and message-broker/event-stream delivery. Current readers are bounded local SQLite/text and allow-listed JSON GET; event import is in-process only.
- Direct Zeta, MathMesh, and Deterministic RAG adapters in this package; their current integration path is through Recall's optional four-system harness.
- The optional System-Stability adapter provides workload advice, not host monitoring, crash detection, automatic enforcement, or safety guarantees.
- Retrieval ranking/indexing, semantic memory drift detection, automatic duplicate fact resolution, conversation summarization, or conflict arbitration.
- Mathematical certification, calibrated source trust, semantic drift, optimal multidimensional scheduling, or deployment-level performance evaluation. See `MATHEMATICAL_LIMITATIONS.md`.
- Remote/distributed multi-agent coordination, cycle-aware dependency scheduling beyond public API constraints, process workers, or transactional external side effects.
- OpenTelemetry exporter/instrumentation, tracing backend, metrics server, alerting, or central error tracking. The local read-only dashboard is loopback-only, has no authentication, and is not an operational monitoring service.
- Facility energy/network/CPU/memory measurement collection; process resource reporting is cumulative CPU time and peak RSS only. The energy evidence adapter accepts caller-sourced readings, while the separate hourly dispatch model is synthetic and its costs depend entirely on caller-supplied quantities and prices.
- A mathematically certified model, risk probability calibration, semantically grounded context drift, globally optimal scheduling, or statistically powered performance claims.
- Durable or transactional workflow execution, rollback of external side effects, governance workflow enforcement, digital signatures, policy lifecycle, ROI calculation from financial evidence, or tamper-proof audit. The sequential workflow helper is in-process and must be paired with trusted host approvals.
- Universal prompt-injection defense or tool sandbox.
- Broad compatibility matrices, load testing, deployment certification, or enterprise performance claims.

## Operational caveats

SQLite and local JSONL are single-host storage choices. Backups, permissions, encryption, migration, and lifecycle management belong to the deployer. A circuit breaker is in-memory and not shared across instances. Evaluation checks are caller-registered; unregistered capabilities are not tested. The Recall bridge executes code from a caller-configured checkout when `qualify()` is explicitly called; only use a trusted checkout. Qualification reports preserve blocked/untested states and do not assess production readiness. Health checks return false with an attached error for failed checks, but callers must export and act on those results.

## Next steps before an enterprise pilot

Choose a supported deployment boundary; threat-model actual tools and data flows; add identity/approval enforcement at tool gateways; define retention and key management; implement and integration-test only required connectors; add telemetry export and alerting; run resilience/load tests against representative systems; and obtain security/legal review for the actual deployment.

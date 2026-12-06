# Limitations and unverified capabilities

This initial release implements practical local primitives. It is not a complete enterprise platform, and the tests do not certify system-level safety or reliability.

## Not implemented

- Connectors for SQL/NoSQL databases, APIs, document formats, message brokers/event streams, and an executable Self-Sustaining Energy planner.
- Direct Zeta, MathMesh, and Deterministic RAG adapters in this package; their current integration path is through Recall's optional four-system harness.
- The optional System-Stability adapter provides workload advice, not host monitoring, crash detection, automatic enforcement, or safety guarantees.
- Retrieval ranking/indexing, semantic memory drift detection, automatic duplicate fact resolution, conversation summarization, or conflict arbitration.
- Mathematical certification, calibrated source trust, semantic drift, optimal multidimensional scheduling, or deployment-level performance evaluation. See `MATHEMATICAL_LIMITATIONS.md`.
- Remote/distributed multi-agent coordination, cycle-aware dependency scheduling beyond public API constraints, process workers, or transactional external side effects.
- OpenTelemetry exporter/instrumentation, tracing backend, dashboards/UI, metrics server, alerting, resource sampling, or central error tracking.
- Facility energy/network/CPU/memory measurement collection; the energy evidence adapter only accepts caller-sourced readings, and cost values depend entirely on supplied quantities and prices.
- A mathematically certified model, risk probability calibration, semantically grounded context drift, globally optimal scheduling, or statistically powered performance claims.
- Governance workflow enforcement, digital signatures, policy lifecycle, ROI calculation from financial evidence, or tamper-proof audit.
- Universal prompt-injection defense or tool sandbox.
- Broad compatibility matrices, load testing, deployment certification, or enterprise performance claims.

## Operational caveats

SQLite and local JSONL are single-host storage choices. Backups, permissions, encryption, migration, and lifecycle management belong to the deployer. A circuit breaker is in-memory and not shared across instances. Evaluation checks are caller-registered; unregistered capabilities are not tested. The Recall bridge executes code from a caller-configured checkout when `qualify()` is explicitly called; only use a trusted checkout. Qualification reports preserve blocked/untested states and do not assess production readiness. Health checks return false with an attached error for failed checks, but callers must export and act on those results.

## Next steps before an enterprise pilot

Choose a supported deployment boundary; threat-model actual tools and data flows; add identity/approval enforcement at tool gateways; define retention and key management; implement and integration-test only required connectors; add telemetry export and alerting; run resilience/load tests against representative systems; and obtain security/legal review for the actual deployment.

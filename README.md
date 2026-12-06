# AI Reliability & Operations Framework

A local-first, Python framework for adding reliability, security controls, data validation, coordination, observability, and measured cost accounting around existing AI systems. It does not require a particular model, cloud, or agent platform.

> **Scope:** This release is a working set of local building blocks, not an enterprise-ready control plane or security certification. See [limitations](docs/LIMITATIONS.md) and [threat model](docs/THREAT_MODEL.md) before production use.

## What is implemented

| Area | Local implementation |
|---|---|
| Memory | SQLite versioning, source/kind metadata, checksummed records, session state, checkpoints, retention, search, conflict signal, key-based deletion, basic context-change report |
| Security | Fail-closed tool allowlist, approval gate, actor identity, input provenance labels, redacted append-only audit events |
| Data | CSV/JSON readers and schema, required-field, duplicate/conflict, and freshness validation with quarantine reports |
| Coordination | SQLite agent registration, permission checks, task ownership, dependencies, retry limits, timeouts, and recovery |
| Observability | Structured logging, field redaction, in-process counters and spans, health checks |
| Reliability | Bounded retry helper and circuit breaker |
| Cost | Configurable rates for token, compute, memory, storage, network, and energy usage; per-task and comparison reports |
| Governance | Traceable owner, risk, incident, approval, and change records |
| Evaluation | Registered local checks with environment/configuration, duration, failures, and explicit unverified results |
| Mathematics | Shared measurements, constraints, drift/retrieval/data quality metrics, Wilson intervals, risk reporting, retry estimates, resource feasibility, budget heuristic, and weighted cost formula |

These modules are independently importable and are composed by `ReliabilityFramework`. SQLite, JSON, CSV, and Python's standard library are sufficient for the local path.

## Install

Python 3.10+ is supported. From a checkout:

```bash
python -m pip install .
```

For development and tests:

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

No paid service is required. Optional dependencies are not installed by default.

## Quick start

```python
from pathlib import Path

from ai_reliability import Actor, FrameworkConfig, ReliabilityFramework
from ai_reliability.cost import CostRates, Usage

framework = ReliabilityFramework(
    FrameworkConfig(
        data_dir=Path("./.ai-reliability"),
        allowed_tools=frozenset({"knowledge.search", "memory.write"}),
        approval_required_tools=frozenset({"records.delete"}),
    ),
    rates=CostRates(model_input_per_token=0.000001),
)

framework.policy.authorize(Actor("assistant"), "knowledge.search")
operator = Actor("operator")
framework.memory.put("project", "AI reliability rollout", source="operator", actor=operator)
framework.memory.checkpoint("run-42", {"phase": "discovery"}, actor=operator)
framework.costs.record(Usage("run-42", input_tokens=1200, successful=True))
print(framework.costs.report())
```

The runnable end-to-end example is [examples/quickstart.py](examples/quickstart.py). The optional API/schema example is in [docs/API.md](docs/API.md).

## Optional integrations

`AdapterRegistry` accepts caller-provided adapters without coupling the core to a vendor. The project-specific repositories `Slangy0-AFK/zeta-scaling-toolkit`, `Slangy0-AFK/Recall-`, and `Slangy0-AFK/Self-Sustaining-energy-` are **not copied or assumed installed**; verified adapters for them are not included yet. See [integration status](docs/INTEGRATIONS.md).

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Mathematical foundation](MATHEMATICAL_FOUNDATION.md), [model catalog](MATHEMATICAL_MODEL_CATALOG.md), [assumptions](MATHEMATICAL_ASSUMPTIONS.md), [validation](MATHEMATICAL_VALIDATION.md), [limitations](MATHEMATICAL_LIMITATIONS.md), [integration guide](MATHEMATICAL_INTEGRATION_GUIDE.md)
- [Security and threat model](docs/THREAT_MODEL.md)
- [Limitations and unverified capabilities](docs/LIMITATIONS.md)
- [Deployment guidance](docs/DEPLOYMENT.md)
- [Integration guide](docs/INTEGRATIONS.md)
- [API overview](docs/API.md)
- [Configuration example](config.example.json)
- [Contributing](CONTRIBUTING.md)

## License

Distributed under the MIT License; see [LICENSE](LICENSE).

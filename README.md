# AI Reliability & Operations Framework

A local-first Python framework that connects operational controls around existing AI systems. It provides a common layer for request governance, memory and state handling, data validation, coordination, recovery, observability, and cost reporting. The framework is designed to make system behavior measurable and operational decisions traceable.

## Verified results and evidence

The following completed evaluations document performance and reliability across distinct workloads. Each result is reported with its measurement scope and supporting artifacts.

### Matched retrieval benchmark: 23.319×

A matched three-query comparison used the same verified 599,820-record memory snapshot and pinned RAG, Recall, MathMesh, and Stability revisions.

- Baseline governed-request time: **3.146301 seconds** (0.954 requests/second).
- Indexed governed-request time: **0.134922 seconds** (22.235 requests/second).
- Measured speedup: **23.319×**.
- All three answer pairs matched; measured source precision increased from **0.25 to 1.0** on these queries.
- The timing includes local HTTP transport, RAG retrieval, extractive generation, citation checking, and RAG audit. It excludes setup, capacity wait, and MathMesh audit delivery.
- The benchmark measured lexical retrieval with deterministic extractive generation. It included local HTTP transport, retrieval, citation checks, and RAG audit. Resource monitoring used sampled cooperative observation.

Evidence and reproducible test code are preserved on the `qualification/20x-matched-retrieval-performance` branch:

- [Benchmark report](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/results/20x-matched-retrieval-20261207/REPORT.md)
- [Machine-readable results](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/results/20x-matched-retrieval-20261207/results.json)
- [Checkpoint chain](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/results/20x-matched-retrieval-20261207/checkpoints.jsonl)
- [Benchmark runner](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/run_matched_retrieval_test.py)
- [Focused tests](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/tests/test_matched_retrieval_performance.py)

### Separate external-memory workload

A separate completed external-memory workload recorded **300,000 operations** (299,910 writes and 90 retrieval requests). All **90/90 sampled retrievals** were scored correct, with no reported operation errors; the MathMesh audit check reported no problems across the 300,000 events. This result records correctness across the 90 sampled retrieval requests. It is a separate workload from the 23.319× matched performance comparison.

### Zeta 100,000-token processing experiment

A separate CPU FP32 experiment processed **100,000 contiguous tokens**, reached position 99,999, and passed **56/56 checkpoints**. Reported throughput was 10.7199 tokens/second, total runtime 9,636.7 seconds, and peak process RSS 3,400.3 MiB. This result records contiguous token processing and checkpoint integrity for the stated CPU configuration. Retrieval accuracy is reported in the separate retrieval evaluations.

See the [Zeta completed run report](https://github.com/Slangy0-AFK/zeta-scaling-toolkit/blob/main/research/zeta100k-fresh-20261117-5bc2985bbe99/FINAL_REPORT.md).

### Scope and integration status

The results above cover distinct workloads and component configurations. The [integration guide](docs/INTEGRATION_GUIDE.md) documents component interfaces, deployment responsibilities, and integration status across Zeta, Recall/DeepTrace, MathMesh, Deterministic RAG, and Self-Sustaining Energy. Current qualification priorities include model-backed end-to-end performance, independent reproduction, production security review, and measured operating-cost outcomes.

## Architecture

```text
 Application / existing orchestrator (trusted host)
      |       |           |            |
  state    tool gate   data checks   coordinator
  SQLite   allowlists  quarantine    ownership
      \       |           |            /
       structured events + bounded retries
                    |
        evaluation and cost estimates
                    |
       optional external adapters (planned)
```

The host supplies adapters, authenticates identities and approvals, protects storage, and connects existing systems. Interfaces in `ai_reliability.interfaces` describe small provider contracts; no external project is a dependency. See [integration guide](docs/INTEGRATION_GUIDE.md).

## Component status

| Component | Status | Scope |
|---|---|---|
| State and memory | Implemented | SQLite JSON checkpoints, versioned attributed facts, expiry, deletion marker, exact-match drift |
| Security | Implemented | Exact resource allowlists, expiration, independent admin approval, audit events, heuristic suspicious-text flagging |
| Enterprise data | Implemented | CSV/JSON input, required types, duplicate/conflict/freshness checks and quarantine reports |
| Coordination and recovery | Implemented | In-process ownership, dependencies, failure/reassignment, cooperative timeouts and bounded retries |
| Observability | Implemented | Bounded in-memory structured events and counters |
| Cost | Implemented | User-supplied unit prices and simple task summaries |
| Evaluation | Implemented | Six synthetic cross-component smoke checks with JSON output |
| OpenTelemetry, external project adapters, distributed coordination | Planned | Interfaces and integration guidance only |
| Host security and enterprise operations | Host-integrated | Authentication, durable audit, sandboxing, and compliance controls are configured by the deployment environment |

Memory records use explicit classification and caller verification. Exact comparison supports deterministic change detection, while semantic review and host-level tool authorization remain part of the integration workflow.

## Installation and use

Python 3.10+ and a local SQLite library are required. No GPU, account, model provider, or paid service is needed. Runtime uses only the Python standard library. The build uses setuptools.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
python -m unittest discover -s tests -v
python examples/demo.py
python -m ai_reliability.evaluation > evaluation.json
```

The demonstration uses simulated agents, inputs, and a mock tool. Cost examples are configurable assumptions. The evaluation records expected and observed behavior, pass/fail outcomes, environment, configuration, and reproduction commands. See [evaluation and operations](docs/OPERATIONS.md).

`Config(database=":memory:", max_retries=2, event_limit=1000)` validates local settings; values are passed explicitly, and there are no framework-specific environment variables. `SQLiteStore("state.sqlite3")` opts into local persistent storage. For sensitive-data deployments, configure appropriate access controls, retention, encryption, and secure deletion in the host environment.

## Integration and contribution

The framework connects to existing tools and data sources through adapters. Zeta, Recall/DeepTrace, and Self-Sustaining Energy are tracked as integration workstreams in the project roadmap. See [integration guide](docs/INTEGRATION_GUIDE.md), [operations](docs/OPERATIONS.md), and [roadmap](docs/ROADMAP.md). Contributions and responsible security reports are described in [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

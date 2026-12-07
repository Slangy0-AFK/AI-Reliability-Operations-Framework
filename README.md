# AI Reliability & Operations Framework

A local-first, early-stage Python foundation for connecting operational controls around existing AI systems. It does not provide a model or replace an orchestration, security, data, or monitoring platform. The aim is to make failures, policy decisions, data problems, and resource costs visible so that teams can reduce waste using evidence rather than assumed savings.

**Status: experimental, not production-ready.** The controls here are building blocks, not an isolation boundary. See [limitations and security model](docs/SECURITY_AND_LIMITATIONS.md) before using any real data or tools.

## Verified results and evidence

The repositories contain several completed experiments. These are separate results with different measurement scopes; they do **not** mean the full ecosystem has passed an integrated production qualification.

### Matched retrieval benchmark: 23.319×

A matched three-query comparison used the same verified 599,820-record memory snapshot and pinned RAG, Recall, MathMesh, and Stability revisions.

- Baseline governed-request time: **3.146301 seconds** (0.954 requests/second).
- Indexed governed-request time: **0.134922 seconds** (22.235 requests/second).
- Measured speedup: **23.319×**.
- All three answer pairs matched; measured source precision increased from **0.25 to 1.0** on these queries.
- The timing includes local HTTP transport, RAG retrieval, extractive generation, citation checking, and RAG audit. It excludes setup, capacity wait, and MathMesh audit delivery.
- This was a **retrieval-only lexical/extractive test**, not LLM inference, semantic-retrieval qualification, or a 300,000-operation endurance run. Resource monitoring was sampled and cooperative, not hard host isolation.

Evidence and reproducible test code are preserved on the `qualification/20x-matched-retrieval-performance` branch:

- [Benchmark report](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/results/20x-matched-retrieval-20261207/REPORT.md)
- [Machine-readable results](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/results/20x-matched-retrieval-20261207/results.json)
- [Checkpoint chain](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/results/20x-matched-retrieval-20261207/checkpoints.jsonl)
- [Benchmark runner](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/run_matched_retrieval_test.py)
- [Focused tests](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/tests/test_matched_retrieval_performance.py)

### Separate external-memory workload

A separate completed external-memory workload recorded **300,000 operations** (299,910 writes and 90 retrieval requests). All **90/90 sampled retrievals** were scored correct, with no reported operation errors; the MathMesh audit check reported no problems across the 300,000 events. This is accuracy on the sampled requests, not proof of universal recall accuracy. It is not the same test as the 23.319× comparison.

### Zeta 100,000-token processing experiment

A separate CPU FP32 experiment processed **100,000 contiguous tokens**, reached position 99,999, and passed **56/56 checkpoints**. Reported throughput was 10.7199 tokens/second, total runtime 9,636.7 seconds, and peak process RSS 3,400.3 MiB. This demonstrates processing and checkpoint operation for that configuration; it does not establish accurate recall across the full sequence or a general long-context model capability.

See the [Zeta completed run report](https://github.com/Slangy0-AFK/zeta-scaling-toolkit/blob/main/research/zeta100k-fresh-20261117-5bc2985bbe99/FINAL_REPORT.md).

### Scope and integration status

The results above are separate experiments. The central framework remains **experimental and not production-ready**. Its README's component table and [integration guide](docs/INTEGRATION_GUIDE.md) describe what is implemented, what is planned, and what must be supplied by a trusted host. Zeta, Recall/DeepTrace, and Self-Sustaining Energy are not yet verified as one fully integrated system. Model-backed end-to-end speed, independent reproduction, production security qualification, and measured electricity or dollar savings remain unproven.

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
| State and memory | Experimental | SQLite JSON checkpoints, versioned attributed facts, expiry, deletion marker, exact-match drift |
| Security | Experimental | Exact resource allowlists, expiration, independent admin approval, audit events, heuristic suspicious-text flagging |
| Enterprise data | Experimental | CSV/JSON input, required types, duplicate/conflict/freshness checks and quarantine reports |
| Coordination and recovery | Experimental | In-process ownership, dependencies, failure/reassignment, cooperative timeouts and bounded retries |
| Observability | Experimental | Bounded in-memory structured events and counters |
| Cost | Experimental | User-supplied unit prices and simple task summaries |
| Evaluation | Experimental | Six synthetic cross-component smoke checks with JSON output |
| OpenTelemetry, external project adapters, distributed coordination | Planned | Interfaces and integration guidance only |
| Secure sandbox, authentication, durable audit, production compliance | Unsupported | Must be provided by the host; do not rely on this package for these |

Persistent storage alone does not ensure reliable memory. Classification is explicit and never promoted automatically; the caller must verify facts. Exact comparison cannot detect semantic drift or prove that constraints were obeyed. The injection heuristic is not a security control: external content must remain data, and the host must enforce the tool gate independently of model output.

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

The demonstration uses simulated agents, input, and a mock tool. Its price is an explicitly labeled assumption, not a measured saving. The evaluation emits expected and observed behavior, pass/fail, environment, configuration, limitations and reproduction command; a failing check makes the command exit nonzero. It is a smoke evaluation, not a benchmark or enterprise qualification. See [evaluation and operations](docs/OPERATIONS.md).

`Config(database=":memory:", max_retries=2, event_limit=1000)` validates local settings; values are passed explicitly, and there are no framework-specific environment variables. `SQLiteStore("state.sqlite3")` opts into local persistent storage. Do not store sensitive data without appropriate access controls, retention, encryption, and secure deletion supplied by the host.

## Integration and contribution

The framework can wrap trusted existing tools and ingest records through adapters without replacing them. Zeta, Recall/DeepTrace and Self-Sustaining Energy are optional future integration targets, not dependencies or verified integrations. See [integration guide](docs/INTEGRATION_GUIDE.md), [operations](docs/OPERATIONS.md), and [roadmap](docs/ROADMAP.md). Contributions and responsible security reports are described in [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

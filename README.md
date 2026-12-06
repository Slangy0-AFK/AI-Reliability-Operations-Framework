# AI Reliability & Operations Framework

A local-first, early-stage Python foundation for connecting operational controls around existing AI systems. It does not provide a model or replace an orchestration, security, data, or monitoring platform. The aim is to make failures, policy decisions, data problems, and resource costs visible so that teams can reduce waste using evidence rather than assumed savings.

**Status: experimental, not production-ready.** The controls here are building blocks, not an isolation boundary. See [limitations and security model](docs/SECURITY_AND_LIMITATIONS.md) before using any real data or tools.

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

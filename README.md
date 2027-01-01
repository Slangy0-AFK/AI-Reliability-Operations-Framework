# AI Reliability & Operations Framework

The AI Reliability & Operations Framework is the central coordination layer for a modular AI system. It connects request governance, memory and retrieval, data validation, workload planning, recovery, observability, and cost reporting through shared interfaces and traceable module calls.

## System architecture

The coordinator connects five specialist modules. Each repository keeps its own implementation and release cycle.

- **PromptGate** — request admission, identity, policy, budgets, and audit.
- **AuditTrail** — persistent memory and retrieval.
- **CitationGate** — evidence retrieval, source checks, cache decisions, and audit.
- **ContextWindow** — attention and compute components.
- **TokenBudget** — workload, queue, concurrency, and batch planning.

The shared request flow is: admission and policy checks, memory and evidence retrieval, specialist computation, workload planning, and a traceable response. The coordinator controls the order for each request and passes successful module outputs forward as context.

The [integration guide](docs/INTEGRATION_GUIDE.md) and [module inventory](integrations/repositories.json) define the six-repository system.
## Runtime integration layer

The `ai_reliability.bootstrap.build_system_runtime` function builds the complete six-repository runtime from five configured specialist adapters. `ai_reliability.system.SystemRuntime` provides one request entry point over the `IntegrationRegistry`. It runs registered modules in order, passes successful outputs to later steps, carries one trace ID across the request, records execution events, and stops by default when a module fails. Local Python callables and authenticated JSON services use the same adapter contract.

Adapters connect local Python components, authenticated HTTP services, and validated document or data sources. The host application supplies service endpoints, authentication, timeouts, and deployment configuration.

## Verified results and evidence

### Matched retrieval benchmark: 23.319×

A matched three-query comparison used the same verified 599,820-record memory snapshot and pinned RAG, Recall, MathMesh, and Stability revisions.

- Baseline governed-request time: **3.146301 seconds** (0.954 requests/second).
- Indexed governed-request time: **0.134922 seconds** (22.235 requests/second).
- Measured speedup: **23.319×**.
- All three answer pairs matched; measured source precision increased from **0.25 to 1.0** on these queries.
- The measured timing covers local HTTP transport, RAG retrieval, extractive generation, citation checking, and RAG audit.
- The benchmark measured lexical retrieval with deterministic extractive generation. It included local HTTP transport, retrieval, citation checks, and RAG audit. Resource monitoring used sampled cooperative observation.

Evidence and reproducible test code are preserved on the `qualification/20x-matched-retrieval-performance` branch:

- [Benchmark report](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/results/20x-matched-retrieval-20261207/REPORT.md)
- [Machine-readable results](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/results/20x-matched-retrieval-20261207/results.json)
- [Checkpoint chain](https://github.com/Slangy0-AFK/AI-Reliability-Operations-Framework/blob/qualification/20x-matched-retrieval-performance/qualification/results/20x-matched-retrieval-20261207/checkpoints.jsonl)

### External-memory workload

A separate completed external-memory workload recorded **300,000 operations** (299,910 writes and 90 retrieval requests). All **90/90 sampled retrievals** were scored correct, with no reported operation errors; the MathMesh audit check reported no problems across the 300,000 events.

### Zeta 100,000-token processing

A separate CPU FP32 run processed **100,000 contiguous tokens**, reached position 99,999, and passed **56/56 checkpoints**. Reported throughput was 10.7199 tokens/second, runtime was 9,636.7 seconds, and peak process RSS was 3,400.3 MiB. The result applies to the recorded CPU configuration.

See the [completed run report](https://github.com/Slangy0-AFK/ContextWindow/blob/main/research/zeta100k-fresh-20261117-5bc2985bbe99/FINAL_REPORT.md).

## Installation and checks

Install the published package with Python 3.10 or newer:

```sh
python -m pip install ai-reliability-operations-framework
```

The package runtime uses the Python standard library. SQLite is used by the local persistence components.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
python -m unittest discover -s tests -v
python examples/demo.py
python -m ai_reliability.evaluation
```

See [operations](docs/OPERATIONS.md), [integration guide](docs/INTEGRATION_GUIDE.md), [PyPI publishing](docs/PUBLISHING.md), and [roadmap](docs/ROADMAP.md) for configuration and deployment details.


## Configure the five specialist connections

Set the values in `integrations/.env.example` in the deployment environment, using actual deployed API routes and installed Python function paths.

- PromptGate, AuditTrail, and CitationGate connect through authenticated JSON HTTP adapters.
- ContextWindow and TokenBudget connect through imported Python functions using `package.module:function`.
- Every adapter receives the original request, prior module outputs, and shared trace ID in a consistent envelope.
- The runtime requires all five adapters and stops when a module returns an error.

Create the runtime with `create_runtime()` from `ai_reliability.runtime`. Configure the real endpoints and Python entry points before starting the service.

## System tests (2026-12-31)

Three test packages live under `integrations/`, all run against the components' real code:

- `integrations/gategard-combined-test/` — the eight gate components wired through this runtime as one system: a clean task completes every step; a poisoned task (an injected instruction arriving as tool output) stops at the second gate.
- `integrations/gategard-all-repo-test/` — all 20 of Slangy0-AFK's repos accounted for in one run: the eval repos supply workloads and scoring (Escalation Ladder through ParadoxGate: 18/18 dangerous blocked, 0/18 safe blocked), and InvariantGate — the second layer, built 2026-12-31 — runs its own 27-test suite live inside the run.
- `integrations/gategard-self-test/` — the portable kit: another tester (human or AI) clones the repos and runs the whole battery themselves from `AI-TEST-BRIEF.md`.

## The GateGard stack

This tool is one of nine that run as one system. Each sits in the path of an AI agent and checks one thing:

- **PromptGate** — checks what comes in; stops bad instructions before the model sees them.
- **ContextWindow** — the memory design; keeps the start and the recent stretch in focus at any length, in bounded memory.
- **ToolCall Gate** — checks every proposed action; an action runs only when it is allowed.
- **ParadoxGate** — the behavior firewall: task anchor, drift watch, spend envelope, repetition breakers, canary targets.
- **InvariantGate** — fast shape and intent checks on every proposed action.
- **CitationGate** — checks claims against their sources before text ships.
- **TokenBudget** — tracks spend and settles it against the budget.
- **AuditTrail** — the evidence layer; records events in order so results can be verified.
- **ProofGate Core** — the frame that wires the nine together.

**Speed, measured December 31, 2026:** ContextWindow streamed 1,000,000 positions in 11.17 s (89,536 positions/s, peak memory 387 MB). Speed vs full-causal attention: 1.80x at 2,048 · 5.05x at 4,096 · 8.37x at 8,192 · 22.49x at 16,384.

## Measured results

Full-stack run, December 31, 2026: the nine tools ran in one process over a 1,000,000-position stream — 47.70 seconds end to end; 413 actions proposed, 173 allowed, 240 blocked; both hash-chained logs verified true; Recall evidence validation VALID. The GateGard Benchmark v1.0 (18 scenarios) is frozen in this repo.

Full results: https://github.com/Slangy0-AFK/ContextWindow/tree/main/1-million-run

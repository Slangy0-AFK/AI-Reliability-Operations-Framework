# API overview

All examples use public Python APIs from the `ai_reliability` package.

## Compose the framework

```python
from pathlib import Path
from ai_reliability import FrameworkConfig, ReliabilityFramework

framework = ReliabilityFramework(FrameworkConfig(data_dir=Path("./state")))
```

Composition creates local files in the chosen directory.

## Memory and checkpoints

`framework.memory.put(key, value, source, kind="fact", actor=...)` returns a versioned `MemoryRecord`; `kind` is `fact` or `inference`. When composed in `ReliabilityFramework`, writes, checkpoints, session changes, and deletion are policy-authorized as `memory.write` or `memory.delete`; include those actions in the allowlist and supply an `Actor`. A standalone `MemoryStore` has no configured policy unless an authorization callback is supplied. `get`, `versions`, `search`, `conflicts`, and `delete` provide read/history/search/conflict/deletion operations. `save_session`/`load_session` persist session dictionaries. `checkpoint`/`restore` persist and verify task state. `context_drift(old, new)` returns changed top-level keys and a ratio.

## Authorization

```python
from ai_reliability import Actor

framework.policy.authorize(Actor("operator"), "knowledge.search")
framework.policy.authorize(Actor("operator"), "records.delete", approved=True)
```

Only configured allowlisted tools can be authorized; configured approval-required tools raise `ApprovalRequired` if `approved` is false. The caller must enforce this decision on the real action.

## Coordination

Register an agent with permissions, create tasks with required permissions/dependencies, claim, then finish with or without an error. `recover_timeouts()` re-queues or fails expired leases according to the retry limit. `task_state(id)` inspects current state.

## Evaluation report

Register checks returning `True`, `False`, `None` (unverified), or an `EvaluationResult`. Exceptions become failed results. `write_report(path)` serializes environment/configuration, test details, summary counts, and limitations. A report only speaks to registered checks.

## Integration qualification

With `FrameworkConfig(stability_toolkit_repo=Path(...))`, use
`framework.adapters.get("system_stability_toolkit").recommend(...)` for
workload advice. `framework.evaluation.run()` and `framework.health.check()`
exercise the advisory interface, not system health. See the
[toolkit guide](integrations/system-stability-toolkit.md) for inputs,
measurements, events, errors, and limitations.

`framework.qualify()` checks the registered optional integrations and returns
statuses, capabilities, repository revisions, and evidence details. Point
`AI_RELIABILITY_RECALL_REPO` at a trusted Recall checkout to call the existing
DeepTrace/four-system harness in non-writing mode. Missing services or source
checkouts are reported as `BLOCKED`; successful component checks do not qualify
the complete ecosystem. Use `QualificationRunner.write_report(path, report=...)`
to save a report without rerunning checks; an existing report is never replaced.
`EnergyReading` carries a source, timezone-aware timestamp, and explicit
evidence kind so simulated and real-reported values remain distinguishable.

## Shared mathematics

`ai_reliability.mathematics.Measurement` records a finite scalar, unit, source, formula, timestamp, and optional confidence/sample count. `Constraint` and `SetConstraint` express hard predicates. Functions such as `estimate_proportion`, `retrieval_metrics`, `retry_success_probability`, and `fits_budget` are documented with assumptions in [MATHEMATICAL_FOUNDATION.md](../MATHEMATICAL_FOUNDATION.md). They report evidence; they do not authorize actions or assert that inputs are accurate.

## Cost

`CostRates` takes caller-provided rates per token/resource unit. `Usage` records measured task quantities and success/failure. `CostMeter.record` returns estimated cost according to those inputs; `report` aggregates measurements and `compare(before, after)` reports a difference without asserting savings.

## Data connectors

`ai_reliability.data` provides local CSV/JSON readers, a bounded `SQLiteConnector`
that accepts read-only parameterized queries, and a bounded UTF-8
`TextDocumentConnector` for `.txt`, `.md`, and `.rst` files. `JSONAPIConnector`
performs bounded JSON GET requests only to configured origins; external HTTP,
redirects, and non-allow-listed origins are rejected. `EventConnector` validates
imported event records and attaches the supplied source to every event before
publishing it to the synchronous in-process event bus. These readers do not
provide database writes, API mutations, durable event delivery, or document
parsing/indexing.

```python
from ai_reliability.data import JSONAPIConnector, RecordValidator, SQLiteConnector

rows = SQLiteConnector("./records.sqlite3").read(
    "SELECT id, status FROM jobs WHERE status = ?", ("complete",)
)
api_rows = JSONAPIConnector({"api.example.test"}).read_json(
    "https://api.example.test/v1/jobs", {"limit": 20}
)
validated = RecordValidator(
    {"id": int, "status": str},
    required=frozenset({"id", "status"}),
    unique_by="id",
).validate(rows + api_rows, provenance="local API and SQLite")
```

## Sequential workflows

`framework.workflow.run(workflow_id, steps, actor, ...)` runs registered
`WorkflowStep` actions sequentially. Every tool is authorized by the configured
policy before its action is called; an unapproved protected tool stops the
workflow and returns a `failed` result with the failed step and error. The caller
may pass `approved_tools` only after a trusted human approval. Workflow actions
are in-process and are not transactional: completed side effects are not rolled
back if a later step fails. Use `AgentCoordinator` for persisted task ownership,
dependencies, retries, and timeout recovery.

```python
from ai_reliability import Actor, WorkflowStep

result = framework.workflow.run(
    "daily-report",
    (
        WorkflowStep("read", "reports.read", lambda context: load_report()),
        WorkflowStep("summarize", "reports.summarize",
                     lambda context: summarize(context["read"])),
    ),
    Actor("operator"),
)
if result.status != "completed":
    raise RuntimeError(f"{result.failed_step}: {result.error}")
```

## Local dashboard

`framework.dashboard_server(port=8765)` creates an HTTP server bound only to
`127.0.0.1`. It provides GET-only `/api/summary`, `/api/health`, `/api/metrics`,
and `/api/energy` endpoints plus JSON/CSV downloads under `/export/`. Use a
trusted local environment; the endpoints have no authentication and are not
intended for exposure beyond loopback. `ResourceSampler` reports cumulative
process CPU time and peak resident memory when the platform exposes it; these
are not utilization samples. The dashboard does not run qualification checks or
collect external facility telemetry.

## Energy dispatch scenarios

`EnergyScenario` accepts ordered timezone-aware intervals with demand, renewable
generation, grid availability, and caller-supplied tariffs. Optional
`BatterySystem` and `GeneratorSystem` values configure simple dispatch limits
and costs. `EnergyPlanner.run` returns an explicitly simulated interval report;
`evaluate_retrofit` compares scenarios on the same demand, grid, tariffs, and
timestamps. It reports operating-cost differences separately from unannualized
capital cost, and never claims measured savings or payback. For assumptions and
a runnable synthetic example, see
[examples/energy_scenario.py](../examples/energy_scenario.py).

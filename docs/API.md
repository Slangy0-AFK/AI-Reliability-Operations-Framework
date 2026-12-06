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

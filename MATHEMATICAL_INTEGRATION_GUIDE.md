# Mathematical Integration Guide

## Emit a shared measurement

```python
from ai_reliability.mathematics import Measurement

latency = Measurement(
    name="model.request_latency",
    value=0.42,
    unit="seconds",
    source="gateway.metrics",
    formula="monotonic_end - monotonic_start",
    sample_size=1,
)
```

Only attach confidence when its meaning is explicit; use a reported interval or source explanation if needed.

## Enforce hard constraints

Use `Constraint.require(value)` for numeric boundaries and `SetConstraint.accepts(value)` for exact allowlists. For sensitive actions, continue to use `PolicyEngine.authorize(actor, action, approved=...)`; do not turn a score into authorization.

## Integrate by module

- **Memory:** call `MemoryStore.context_drift(old, new)` for exact structural change; `evaluate_retrieval(relevant, retrieved)` for labelled retrieval evaluation; `resource_measurement(key)` for canonical payload bytes. Interpret the latter as logical size only.
- **Data:** `RecordValidator.validate` returns accepted/quarantined rows, source label, a shared quality measurement, and Wilson interval. Provenance is not a verified source-trust score.
- **Agents:** declare required resource amounts when creating tasks and agent capacity at registration. `claim` fails if permissions or capacity do not satisfy the task. Use `plan_allocation` only for rough single-budget ordering; dependencies are enforced separately.
- **Security:** the exact tool set and approval gate are hard controls. Governance risk scores do not participate in this decision.
- **Reliability:** `RetryPlan` gives the independent-attempt estimate; `retry()` enforces configured retry count. Circuit breaker failure intervals are observational and do not adjust thresholds automatically.
- **Monitoring:** `Metrics.observe` records a `Measurement`; `Tracer` can publish span wall-time measurements to a shared `Metrics` instance.
- **Costs:** report measured `Usage` using explicit `CostRates`; check units, period, and failed/retry work. Compare two reports without describing a reduction as savings until inputs are comparable.
- **Governance:** risk records with normalized `likelihood` and `impact` get a score for prioritization. Approval and ownership remain assigned to people.

## Experimental mathematics

Do not silently replace exact controls or established baselines with a research model. Register an evaluation, state a baseline, supply provenance/configuration, retain failure and unverified statuses, test edge cases, and document numerical and statistical assumptions before opting in.

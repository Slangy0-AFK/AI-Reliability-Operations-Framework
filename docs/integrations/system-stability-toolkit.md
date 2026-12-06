# System-Stability Toolkit integration

**Inspected:** `main` at
[`9e7a254ee9607b23ae35b756110d3713ad0dac45`](https://github.com/Slangy0-AFK/System-Stability-Toolkit/commit/9e7a254ee9607b23ae35b756110d3713ad0dac45).

The framework's optional adapter invokes the repository's existing `crash_fix.py`
JSON CLI; it does not copy or alter the toolkit. The toolkit recommends buffer,
parallel-task, and task-size limits. It does not provide continuous monitoring,
failure detection, evaluations, or an API for applying these limits.

## Setup and usage

Clone the [actual toolkit](https://github.com/Slangy0-AFK/System-Stability-Toolkit)
separately, review and trust its code, and configure its checkout:

```python
from pathlib import Path
from ai_reliability import FrameworkConfig, ReliabilityFramework

framework = ReliabilityFramework(FrameworkConfig(
    data_dir=Path("./state"),
    stability_toolkit_repo=Path("/path/to/System-Stability-Toolkit"),
))
adapter = framework.adapters.get("system_stability_toolkit")
limits = adapter.recommend(2048, cpu_cores=2, memory_mb=512, memory_per_task_mb=256)
print(limits)
print(framework.metrics.measurements("stability.recommended.parallel_tasks"))
print(framework.evaluation.run())  # runs the registered interface probe
print(framework.health.check())   # also runs the interface probe
```

The adapter needs a Python interpreter and the toolkit's standard-library-only
script. It uses the current interpreter by default; standalone callers can set
`python_executable` and `timeout_seconds` on `StabilityToolkitAdapter` from
`ai_reliability.stability`. If CPU or memory inputs are omitted, the toolkit
detects them internally; the adapter cannot report the detected values. Supply
explicit inputs for reproducible provenance. `memory_mb` and
`memory_per_task_mb` use the toolkit's MB convention. The toolkit floors its
parallel recommendation at one even if the supplied memory cannot support one
task: callers must independently check resource feasibility.

Successful calls emit the three exact advisory values as individual
`stability.recommended.*` measurements, with input metadata and `items` or
`tasks` units. They increment `stability.advisory.successes` and publish
`stability.advisory.completed`; execution failures increment
`stability.advisory.failures` and publish `stability.advisory.failed`. Events are
synchronous and in-process. Consumers, including application code coordinating
Zeta or Recall, can subscribe and decide how to use the advisory; neither
project consumes it automatically. Recall's separate harness remains unchanged.

The health check and evaluation exercise only the advisory interface with
synthetic inputs, not machine health. Qualification reports `ADVISORY` on a
successful probe, `BLOCKED` when unavailable, and `FAIL` on malformed output or
process errors. Runtime calls raise `IntegrationUnavailable` or
`IntegrationError`; invalid caller inputs raise `ValueError`. Without a
configured checkout, no adapter or check is registered and the core operates
independently. A configured missing checkout does not prevent construction.

The subprocess executes trusted checkout code, is not a sandbox, and has a
10-second default timeout. Recommendations are not enforced or guarantees of
workload safety, fault probability, thermal health, or stability. No continuous
monitoring, external metrics export, automatic cross-project communication, or
crash remediation is provided. Recall's earlier independent harness probe was
`BLOCKED` because its local checkout was not configured.

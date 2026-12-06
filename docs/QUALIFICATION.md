# Qualification reports

`ReliabilityFramework.qualify()` runs registered adapters and returns a
versioned JSON-compatible report. The Recall adapter is opt-in: point
`AI_RELIABILITY_RECALL_REPO` at a trusted checkout of Recall's
`copilot/stack-qualification` branch, then call `qualify()`. The adapter calls
the existing `run_qualification(write_results=False)` entry point, so Recall
does not write or replace its historical evidence. It disables the environment
flags that opt in to remote RAG governance requests and MathMesh audit writes.
Configured read-only service health checks may still run.

```python
from pathlib import Path

from ai_reliability import FrameworkConfig, ReliabilityFramework
from ai_reliability.qualification import QualificationRunner

framework = ReliabilityFramework(FrameworkConfig())
report = framework.qualify()
QualificationRunner(framework.adapters).write_report(
    Path("reports/qualification.json"), report=report
)
```

Report files are created exclusively; an existing file raises `FileExistsError`
and remains unchanged. The framework is usable without optional integrations,
but a missing expected integration is reported as `BLOCKED`, not as a
successful connection.

## Status semantics

- `PASS`: the specific reported check passed; not a system-level certification.
- `FAIL`: an executed check failed or returned invalid evidence.
- `PARTIAL`: some evidence passed, but the stated scope is incomplete.
- `BLOCKED`: required code, dependencies, configuration, or evidence is absent.
- `NOT TESTED`: no check was executed for the capability.
- `ADVISORY`: a recommendation, not an enforced guarantee.
- `EXPERIMENTAL`: behavior is exploratory and has not met production criteria.

The report keeps integration status separate from ecosystem qualification.
Even all passing adapter probes produce `qualification_status: NOT TESTED`
until complete acceptance criteria and cross-system evidence are evaluated.
Any failed or blocked required integration propagates to the report status.

Recall's component output is nested under the `recall_deeptrace` record and
includes its four-system statuses, phases, workload, performance, exact commits,
production-readiness label, and historical-100K preservation marker. The
framework does not convert an attention/cache probe into a retrieval result,
does not rerun the historical 100K experiment, and does not infer a production
guarantee from status alone.

On 2026-12-06, the bridge was exercised against Recall's
`copilot/stack-qualification` commit
`b5d516ea0e5a36156e716d29cb39a26d8c88d613`. The harness returned `BLOCKED`:
all four upstream system adapters were blocked because no upstream checkouts or
services were configured. No long benchmark ran; the tracked historical
`RECALL_TEST_RESULTS.json` remained unchanged. This is a real harness execution
with missing integrations, not a passing cross-repository qualification.

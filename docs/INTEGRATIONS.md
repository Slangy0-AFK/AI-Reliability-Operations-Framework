# Integration guide and inspected status

The core runs without external repositories or services. `ReliabilityFramework`
registers two optional integration adapters by default, plus the
System-Stability adapter when a checkout is configured:

- `recall_deeptrace` invokes Recall's existing qualification function only when
  `framework.qualify()` is called.
- `self_sustaining_energy` accepts sourced energy readings and applies
  caller-configured energy rates. It does not invoke the energy project's
  planning guidance. A separate local `EnergyPlanner` provides a transparent
  simulation, not an integration with that project or facility evidence.
- `system_stability_toolkit` calls the toolkit's workload advisory CLI on
  demand and exposes advisory metrics, events, and interface probes. See the
  [setup and limitations](integrations/system-stability-toolkit.md).

The Recall adapter uses `AI_RELIABILITY_RECALL_REPO` or an explicit
`RecallHarnessAdapter(repository=...)` path. It runs the configured checkout's
`recall_harness.run_qualification(write_results=False)` with no shell, and
removes the opt-in environment flags for remote RAG and MathMesh writes. The
harness can make configured read-only health requests. A checkout is executable
code: configure only a repository revision you trust. No optional project is
imported or executed during framework construction.

```python
from ai_reliability import FrameworkConfig, ReliabilityFramework

framework = ReliabilityFramework(FrameworkConfig())
report = framework.qualify()
print(report["qualification_status"])
```

Qualification reports distinguish `PASS`, `FAIL`, `PARTIAL`, `BLOCKED`,
`NOT TESTED`, `ADVISORY`, and `EXPERIMENTAL`. A passing component or health
check does not qualify the complete ecosystem. The overall qualification
remains `NOT TESTED` when integration probes pass but complete-system acceptance
criteria have not been evaluated. Reports written with `write_report` refuse
to replace existing files.

## Repository inspection snapshot

The following public repository revisions were inspected on 2026-12-06. These
are evidence references, not pinned dependencies; Recall's development branches
were inspected separately from `main`.

| Repository | Inspected branch and commit | Verified public surface | Status in this framework |
|---|---|---|---|
| [zeta-scaling-toolkit](https://github.com/Slangy0-AFK/zeta-scaling-toolkit) | `main` `e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c` | Python package with attention, KV cache, checkpoint and provenance helpers; experimental | Recall's bounded component probe returned `BLOCKED`; no Zeta checkout was configured |
| [Recall-](https://github.com/Slangy0-AFK/Recall-) | `main` `96d02c1061d3d16b3118ba1a81c2b2a3412c7470`; `copilot/stack-qualification` `b5d516ea0e5a36156e716d29cb39a26d8c88d613`; `copilot/zeta-deeptrace-initial-setup` `6effe4ff3fd7bf4cee44faa2fad521a31d71034a` | `main` README only; development branch includes `recall_harness.py`, DeepTrace, and four adapters | Ran the existing harness non-writing at `b5d516e`; overall `BLOCKED`, all four external systems `BLOCKED`; no evidence was modified |
| [mathmesh-governor](https://github.com/Slangy0-AFK/mathmesh-governor) | `main` `1f739e8d8b971fa5cee5bd847513c5db4afd73a3` | Self-hosted Node.js/PostgreSQL app; `evaluateVoteParity` and `/api/health` | Recall's parity and optional read-only health checks returned `BLOCKED`; no checkout or service was configured |
| [System-Stability-Toolkit](https://github.com/Slangy0-AFK/System-Stability-Toolkit) | `main` `9e7a254ee9607b23ae35b756110d3713ad0dac45` | `crash_fix.py` provides workload-limit recommendations; advisory only | Optional direct CLI adapter; independent Recall probe previously `BLOCKED` |
| [Deterministic-RAG-Governor](https://github.com/Slangy0-AFK/Deterministic-RAG-Governor) | `main` `7eee42bc77757e8a23138b9b65c8a1072c88ca9d` | FastAPI service; `/health`, `/ready`, and state-changing combined `/govern` | Recall's safe health/retrieval probes returned `BLOCKED`; no checkout or service was configured |
| [Self-Sustaining-energy-](https://github.com/Slangy0-AFK/Self-Sustaining-energy-) | `main` `c21cd55ca67bca0a9f84ca40750dc5b5a638f38f` | Engineering/design guides; no executable planner or dispatch API was found | `BLOCKED` for a project-code connection; sourced readings can be ingested by the local evidence adapter |

The Recall development branch was run from a temporary checkout in non-writing
mode. Its environment and individual adapter phases were `PARTIAL`, all four
external systems were `BLOCKED` because their checkouts/services were not
configured, cross-system qualification was `BLOCKED`, and production readiness
was `NOT ASSESSED`. The existing tracked Recall result file was unchanged; no
historical 100K experiment was repeated. This framework preserves those
statuses and the complete report in the qualification result.

## Integration guides

- [Zeta Scaling Toolkit](integrations/zeta-scaling-toolkit.md)
- [Recall / DeepTrace](integrations/recall-deeptrace.md)
- [MathMesh Governor](integrations/mathmesh-governor.md)
- [System-Stability Toolkit](integrations/system-stability-toolkit.md)
- [Deterministic RAG Governor](integrations/deterministic-rag-governor.md)
- [Self-Sustaining Energy](integrations/self-sustaining-energy.md)

No source code from the inspected repositories was copied. The full ecosystem
is not independently qualified; local tests, a real Recall harness execution,
and mocked bridge-contract tests are identified separately.

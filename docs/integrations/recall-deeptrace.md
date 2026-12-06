# Recall / DeepTrace integration

**Inspected revisions:**

- `main`: `96d02c1061d3d16b3118ba1a81c2b2a3412c7470`
- `copilot/stack-qualification`:
  [`b5d516ea0e5a36156e716d29cb39a26d8c88d613`](https://github.com/Slangy0-AFK/Recall-/commit/b5d516ea0e5a36156e716d29cb39a26d8c88d613)
- `copilot/zeta-deeptrace-initial-setup`:
  `6effe4ff3fd7bf4cee44faa2fad521a31d71034a`

`main` currently has only a brief project README. The development branch
contains the existing `recall_harness.py`, DeepTrace qualification, and
adapters for Zeta, MathMesh, System-Stability, and Deterministic RAG. The
framework wraps its `run_qualification(write_results=False)` function rather
than duplicating the harness. Configure a trusted local checkout with
`AI_RELIABILITY_RECALL_REPO`; invoking `framework.qualify()` executes that
checkout's Python code. The adapter does not write Recall evidence and disables
the harness's opt-in remote mutation flags.

The existing qualification function was run in non-writing mode at commit
`b5d516ea0e5a36156e716d29cb39a26d8c88d613`. Recall returned `BLOCKED`: all four
external adapters were blocked because no upstream checkouts/services were
configured; no long benchmark ran and the tracked historical result remained
unchanged. If prerequisites are unavailable in later runs, the report preserves
`BLOCKED`, `PARTIAL`, or `NOT TESTED`. A passing four-system component run does
not qualify the larger ecosystem.

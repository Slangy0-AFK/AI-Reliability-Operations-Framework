# Qualification blocker follow-up

The full 300,000-operation qualification and fair live comparison remain
**BLOCKED** and were not started. The shared host most recently reported
3,875,684 KiB available RAM and no swap, below the existing 4 GiB preflight
minimum for the bounded pretrained service. This minimum is not a validated
capacity estimate for the complete run. No guard was lowered.

## Work and verification

| Work | Result and scope |
|---|---|
| RAG interrupted retrieval | Explicit audit reconciliation checks chain health, one matching release, answer, and event before journaling without resending. Missing evidence and already-journaled failures remain blocked. |
| Actual RAG service | [Bounded extractive probe](../../evidence/rag-audit-reconciliation-final-pilot.json) passed: two writes, one audited recovery, service restart and no reissued request. The controlled fault discarded a completed response; it was not a mid-write network disconnect or model-backed test. |
| Benchmark helper | Every timed operation's result is now checked; verification cost is included in both timed paths. No full-system speedup was measured. |
| DeepTrace positions | Requests beyond the available stream and altered or absent literal ground truth are rejected. Word estimates are labeled and deterministic, and planned fact padding must match the fragment-token count. Plans are not model results. |
| DeepTrace / Zeta | The existing validated evaluator now uses actual Zeta runner inference and generation. A tiny random Llama reference model exercised the connection, not the pinned pretrained model. The prefill cache is not reused; retention is unknown. |

The staged Framework snapshot passed **78 tests and 34 subtests**, including
the actual Stability and Energy checkouts. The whole working tree passed
**92 tests and 34 subtests**; it contained unrelated pre-existing changes.
The relevant Recall DeepTrace, tiny-model and pretrained-runner tests passed
**52 tests**. The pre-existing real RAG restart rehearsal also passed.

Revisions: Framework parent
`c09887987b625e3ce647857de497a4def879dd0e` (the commit containing this report
identifies the resulting Framework revision), Recall
`e37dcefa5dba90e45f788aefac76f63daf697553`, RAG
`bb708112bc62f811e03d27b63563be2bc203bcd1`, Zeta
`e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c`, Stability
`9e7a254ee9607b23ae35b756110d3713ad0dac45`, and MathMesh
`1f739e8d8b971fa5cee5bd847513c5db4afd73a3`. Energy is
`aa22cd7f356c3d546718da5f9cbe49dcdd396345` and remains simulation-only.
Nothing was pushed or merged.

The bounded commands used Python 3.12 from the clean pretrained-service
environment and the committed local RAG, Recall and Zeta checkouts:

```sh
ROOT=/home/codespace/.copilot/session-state/420b71ab-c62e-456d-8cc7-29f7b80a66df/files
PY="$ROOT/pretrained-service-clean-venv/bin/python"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
PYTHONPATH=. "$PY" qualification/rag_reconciliation_probe.py \
  --rag-repository "$ROOT/rag-inspection" --recall-repository "$ROOT/Recall-qualification"
(
  cd "$ROOT/Recall-qualification"
  PYTHONPATH=.:$ROOT/zeta-scaling-toolkit "$PY" -m pytest -q -p no:cacheprovider \
    tests/test_deeptrace_pretrained.py tests/test_zeta_pretrained_runner.py \
    tests/test_deeptrace.py tests/test_retrieval_dataset_positions.py deeptrace/tests/test_deeptrace.py
)
```

The Framework suite command ran from a staged snapshot with
`TEST_STABILITY_TOOLKIT_REPO=$ROOT/System-Stability-Toolkit`,
`TEST_ENERGY_PROJECT_REPO=$ROOT/Self-Sustaining-energy-inspection`,
`PYTHONPATH=.:$ROOT/Recall-qualification:$ROOT/zeta-scaling-toolkit`, and
`"$PY" -m pytest -q -p no:cacheprovider tests`.

## Remaining qualification requirements

- Implement and verify the full distributed 300,000-operation workload,
  semantic and multi-fact retrieval, deletion, all requested question
  categories and complete cross-component event propagation.
- Establish and measure a correctness-matched live end-to-end baseline and
  optimized path including model, retrieval, audit and integration overhead.
  The 20x target is **not measured or achieved**.
- Test actual recovery under service interruption, including failed journal
  actions and ambiguous writes. RAG audit health and database reads are not
  an atomic transaction; hash chains are not authenticated.
- Use a dedicated host with empirically verified memory, CPU and disk capacity.
  The pinned model has 8,192 native positions, and Zeta attention is quadratic;
  larger model-token distances require a compatible validated execution path.
  External-memory step distance is not model context distance.
- Qualify all requested retrieval distances and categories using live stored
  facts. This assessment executed **zero qualifying long-distance queries**;
  accuracies, precision, recall and latency percentiles are unmeasured.

The [previous assessment](../300k-20261206-integration-followup/QUALIFICATION_REPORT.md)
and historical experiments are preserved. Reproduction instructions and
additional limits are in the [workload guide](../../../docs/readiness/INTEGRATED_MEMORY_WORKLOAD.md)
and [blocker list](../../../docs/readiness/BLOCKED_CAPABILITIES.md).

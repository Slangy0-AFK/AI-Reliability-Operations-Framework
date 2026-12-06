# Integrated qualification follow-up: blocked

Assessment: 2026-12-06 17:14 UTC. **No 300,000-operation qualification or
fair live benchmark was launched.** The shared host reported 3,755,332 KiB
available memory, below the existing 4 GiB minimum even for the bounded
pretrained service; it has no swap and about 13.26 GB free disk. The minimum
is not a sufficient-capacity estimate for the complete workload. No safety
guard was lowered. An earlier separate framework-only run reached 124,165
actions; it is not progress on this latest-revision integrated run.

## Status

| Criterion | Status | Evidence or limitation |
|---|---|---|
| 300,000 sequential integrated operations | BLOCKED | 0 executed in this assessment; implementation and capacity incomplete. |
| Model-backed retrieval at all requested distances and categories | BLOCKED | 0 qualifying queries; no accuracy, latency, recall or precision measured. |
| Fair live baseline and optimized throughput, 20x target | BLOCKED | Neither equivalent full-system throughput nor speedup measured. |
| Framework/Recall/RAG event propagation | PARTIAL | Two actual RAG audit events checked across a service restart in an extractive, five-write rehearsal; model, Zeta, Stability and MathMesh are not covered by this event protocol. |
| MathMesh audit recovery | PARTIAL | An actual disposable service accepted one write; a deliberately discarded completed response was reconciled to one row, and its one-entry chain was checked. This does not prove recovery from a mid-write disconnect or exactly-once delivery. |
| Model and tokenizer | PARTIAL | Configurable bounded context; native 8,192 positions, quadratic attention and conservative allocation/work proxies still apply. The expanded limit was not exercised with the real pretrained model. |
| Full memory integrity and distributed recovery | BLOCKED | Local bounded restart works; full-run replay, distributed idempotency and authenticated checkpoints remain unverified. |
| Resource measurements | BLOCKED | Full-run CPU, peak process-tree RAM, throughput, storage growth, and latency are not measured. The supervisor is sampled and cooperative. |
| Energy | PARTIAL | Screening simulation only, not facility telemetry. |

For each immediate, 1K, 4K, 8K, 16K, 32K, 64K, 100K, 200K and near-300K
distance, and each exact, paraphrased, multi-fact, relationship, updated,
conflicting, distractor and never-stored category, **0 qualifying queries**
were run. Correct, incorrect, missing and false-retrieval counts, accuracy,
precision, recall and latency percentiles are unmeasured. An external-memory
step distance is not a model token-context distance.

## Revisions and verification

The Framework changes in this report follow parent
`6da0273eed139063ea3c37daac45232a4bd70cb9`; the commit containing this report
identifies the resulting Framework revision. Other inspected revisions:
Recall `93214e1a3610cd6d62bdc7fcf5ceac43e3f1f890`, RAG
`bb708112bc62f811e03d27b63563be2bc203bcd1`, Zeta
`e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c`, Stability
`9e7a254ee9607b23ae35b756110d3713ad0dac45`, MathMesh
`1f739e8d8b971fa5cee5bd847513c5db4afd73a3`, and Energy
`aa22cd7f356c3d546718da5f9cbe49dcdd396345`. The Framework working tree also
contained unrelated pre-existing changes; its whole-working-tree test result
below is not a clean-install result.

- Framework working-tree suite, with real Stability and Energy checkouts
  configured: **87 passed, 34 subtests passed**.
- The staged Framework snapshot, excluding unrelated working-tree changes:
  **73 passed, 34 subtests passed**; both bounded live probes also passed from
  that snapshot.
- RAG full suite: **9 passed, 19 subtests passed**, one third-party
  deprecation warning.
- Bounded Recall selection: **137 passed, 15 subtests passed, 1 skipped**.
  The skipped test requires simultaneous configured read-only MathMesh and
  RAG health endpoints. Both actual services were separately exercised by
  the bounded probes. Large default-model tests in
  `test_smollm2_architecture.py` and `test_smollm2_checkpoint_loader.py` were
  not run on the shared host. Two old shell-structure assertions initially
  failed because they expected Hugging Face field names instead of the
  existing Recall shell fields; after correcting the assertions the selected
  suite produced the result above.
- The existing pinned Python environment's `pip check` reported no broken
  requirements. A new complete clean install at these revisions was not run.
- [RAG event/restart evidence](../../evidence/versioned-rag-restart-pilot.json)
  and [MathMesh reconciliation evidence](../../evidence/mathmesh-reconciliation-pilot.json)
  contain the live bounded results. Neither is the required model-backed
  qualification.

## Reproduction commands

From the Framework root, using the existing disposable test environment:

```sh
ROOT=/home/codespace/.copilot/session-state/420b71ab-c62e-456d-8cc7-29f7b80a66df/files
PY="$ROOT/pretrained-service-clean-venv/bin/python"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
PYTHONPATH=. "$PY" qualification/integrated_workload_probe.py \
  --rag-repository "$ROOT/rag-inspection" --recall-repository "$ROOT/Recall-qualification"
PYTHONPATH=qualification "$PY" qualification/mathmesh_reconciliation_probe.py \
  --mathmesh-repository "$ROOT/mathmesh-inspection" --recall-repository "$ROOT/Recall-qualification" \
  --node-modules "$ROOT/ecosystem-readiness/final-install/node-deps/node_modules"
```

The MathMesh probe starts a temporary resource-capped PostgreSQL container and
Node service; both probes use synthetic data and disposable credentials. See
the [workload guide](../../../docs/readiness/INTEGRATED_MEMORY_WORKLOAD.md) for
service and supervisor limitations and the
[blocker list](../../../docs/readiness/BLOCKED_CAPABILITIES.md) for outstanding
engineering and external requirements. Historical benchmark evidence remains
unchanged. No push or merge was performed.

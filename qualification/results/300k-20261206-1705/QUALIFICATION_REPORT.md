# 300,000-step integrated qualification: blocked

Assessment: 2026-12-06 17:05 UTC. **The requested qualification was not
started.** The shared host had 4,013,252 KiB available RAM (about 3.83 GiB),
below the existing 4 GiB minimum for even the bounded pretrained service
pilot. The host has 2 affinity CPUs, no swap, and approximately 13 GiB free
disk. That pilot previously reached 2,561,028,096 bytes model-service peak
RSS. Its preflight minimum is not a validated capacity estimate for the full
workload. The guard was not lowered and no full workload was launched.

The existing runner also lacks the required semantic and multi-fact retrieval,
all-component action tracing, native event propagation, remote recovery and
correctness-matched full-system baseline. The pinned model's native context
is 8,192 positions; the current runner is limited to 128 tokens and the RAG
backend to 64. Zeta's current attention materializes quadratic attention
scores. Removing software guards would not demonstrate long-context
correctness or sufficient capacity.

## Revisions inspected

| Component | Branch | HEAD |
|---|---|---|
| Framework | development/ecosystem-qualification-readiness | `6da0273eed139063ea3c37daac45232a4bd70cb9` |
| Recall | development/ecosystem-qualification-readiness | `dc2528df08c40dba23672fe416806c6d3cfe03ae` |
| Zeta | main | `e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c` |
| Stability | main | `9e7a254ee9607b23ae35b756110d3713ad0dac45` |
| RAG | development/govern-bearer-auth | `13d1d0b7526a69b948e6d0018dfb0e7a44b455c5` |
| MathMesh | main | `1f739e8d8b971fa5cee5bd847513c5db4afd73a3` |
| Energy | feature/versioned-simulation-api | `aa22cd7f356c3d546718da5f9cbe49dcdd396345` |

The framework has unrelated existing working-tree changes; the Stability
checkout has modified tracked Python bytecode. Neither was modified by this
assessment. The older `qualification/ecosystem-versions.json` describes an
earlier readiness snapshot, not the revisions above. A clean combined
installation at the latest revisions has not been established.

## Criteria and measurements

| Criterion | Status | Result |
|---|---|---|
| All 300,000 integrated operations | BLOCKED | No new run; 0 of 300,000 operations executed in this assessment. |
| Fair live baseline and optimized throughput | BLOCKED | Not measured; no equivalent end-to-end workloads are available. |
| Measured 20x speedup | BLOCKED | No valid baseline or speedup; target not demonstrated. |
| Live model-backed retrieval at all requested distances and categories | BLOCKED | Not run; no qualifying query results. |
| Memory integrity and distributed recovery | BLOCKED | Local bounded recovery exists; full-run and remote exactly-once behavior remain unverified. |
| Native event propagation and complete audit | BLOCKED | Prior pilots explicitly propagated IDs; this is not a native shared event protocol. |
| MathMesh connection reliability | BLOCKED | A prior attempt failed with `RemoteDisconnected`; a retry passed under different resource caps. Root cause and recovery under load remain unverified. |
| Resource and cost measurements for the complete run | BLOCKED | Total runtime, CPU, peak process-tree RAM, storage growth, model/retrieval latency and audit/checkpoint overhead were not measured for this run. |
| Energy | PARTIAL | The connected energy project's screening API is a simulation, not facility telemetry. |

### Retrieval matrix

For **each** requested distance (immediate, 1K, 4K, 8K, 16K, 32K,
64K, 100K, 200K and near 300K) and each category (exact match, paraphrase,
multi-fact, relationship, conflicting/updated facts, distractors and
never-stored information), the status is **BLOCKED**: 0 queries were run in
this assessment. Correct, incorrect, missing and false-retrieval counts,
accuracy, recall, precision and latency percentiles are **not measured**.
No cached, replay or short-range result is substituted for those queries.

## Earlier evidence, not this qualification

- An earlier, separate framework-only memory workload stopped at **124,165 of
  300,000** journaled actions, with 0 recorded failures. It used earlier
  Framework and Recall revisions and did not execute the full integrated
  model workload. Its journal state was read without modification: head hash
  `198e657300bca2aa3522c4b47de892ca5b745d0eec637adb6d0c23d797038d10`.
  The preserved report, journal and memory database are in
  `/home/codespace/.copilot/session-state/420b71ab-c62e-456d-8cc7-29f7b80a66df/files/memory-qualification-20261206/`.
  This checkpoint cannot be counted as progress of a new latest-revision
  integrated qualification.
- A prior combined pilot returned the stored synthetic fact “The synthetic
  vault contains blue marbles.” exactly through the pretrained model path,
  with one correlated RAG audit row and one MathMesh audit row. It was one
  short exact-key question, not a long-distance retrieval test. Its detailed
  [evidence](../../evidence/combined-pretrained-live.json) includes the
  earlier MathMesh failure.
- A prior two-sample-per-mode decoding comparison reported a 21.65x latency
  ratio for one short request. Its modes differed in reference-validation
  frequency, and it omitted model/service startup; it is **not** a fair
  full-system 20x result. See the [raw comparison](../../evidence/pretrained-rag-paired-decoding.json).
- The [authenticated extractive recovery pilot](../../evidence/integrated-memory-resume-pilot.json)
  verified five memory steps and two audited retrievals after service restart.
  It did not use an LLM or prove distributed exactly-once behavior.

## Inspection commands

The assessment used `git status --short`, `git branch --show-current` and
`git rev-parse HEAD` in each checkout; `grep -E
'MemTotal|MemAvailable|SwapTotal|SwapFree' /proc/meminfo`; `df -h
/workspaces /home/codespace`; `nproc`; and read-only SQLite access to the
preserved journal. No qualification command was run and no evidence was
overwritten. The earlier bounded probe's setup and commands are documented in
[the workload guide](../../../docs/readiness/INTEGRATED_MEMORY_WORKLOAD.md).

## Requirements to proceed

Use an isolated, dedicated host with validated memory, CPU and disk capacity
for the actual combined workload; then implement and verify the missing
retrieval categories, event/audit integration and safe distributed replay.
Establish and run the equivalent live baseline before the full 300,000-step
workload. Authenticate and protect test services appropriately, keep data
synthetic, and preserve the existing evidence. The
[blocker list](../../../docs/readiness/BLOCKED_CAPABILITIES.md) details the
remaining implementation and external requirements.

# Memory and governed retrieval prerequisites

This is an incremental integration, **not** a completed 300,000-step model
qualification. Earlier benchmark evidence is unchanged.

## Implemented

`MemoryStore.put_many` writes ordered records in one SQLite transaction.
Every record receives the normal policy check; duplicate keys get successive
versions. A denial, invalid input, or SQLite failure leaves the entire batch
unwritten. Authorization audit entries are separate side effects and are not
rolled back with the database transaction. Unlike repeated `put` calls, a
failed batch cannot leave earlier records committed. Callers should use
bounded batches and must not assume atomicity with the separate qualification
journal or any remote service.

`qualification/framework_memory_rag.py` is an explicitly enabled **test-only**
backend for the actual RAG service. It retrieves the latest checksummed
framework memory by exact key using `retrieve memory <key>` and returns the
stored value extractively. It disables governor caching so updates and deletes
are not served from an old cache. Missing or corrupt records result in a hold.
This is neither semantic retrieval nor model generation. The governor's
citation check can also hold short or otherwise unsuitable stored values.

The Recall RAG adapter now optionally returns a released answer when
`include_answer=True`; by default it continues to omit answer content. Held
answers are never returned. Its govern opt-in remains required.

**Security:** the RAG govern endpoint accepts an agent ID rather than
authenticating a caller, and framework memory reads are not policy-gated.
Loopback is not a security boundary on a shared host. Use this backend only
with disposable synthetic data; never expose it to sensitive data or use it
as production authorization.

## Verified live path

On 2026-12-06 the disposable actual RAG service, framework SQLite memory and
Recall adapter passed: initial and updated values matched; deletion and a
corrupted checksum were held; an unregistered agent and unauthorized admin
request were rejected; a correlated framework event, Recall request, returned
answer and RAG audit row matched; a stopped service reported failure and
returned the recovered value after restart. The correlated ID is explicitly
propagated; this does not establish a native cross-system event protocol.
This probe did not connect Zeta, Stability, or MathMesh to the same operation.

Reproduce after installing the isolated RAG dependencies described in
[the run guide](FULL_QUALIFICATION_RUN_GUIDE.md), using the Recall branch
containing the opt-in answer change:

```sh
PYTHONPATH=. /path/to/venv/bin/python qualification/memory_rag_probe.py \
  --rag-repository /path/to/deterministic-rag \
  --recall-repository /path/to/Recall
```

The probe creates temporary synthetic records and test credentials and stops
its service. It requires the actual service and Recall repositories.
The framework suite passed **55 tests plus 11 subtests** in the existing dirty
working tree and **41 tests plus 11 subtests** in a clean staged snapshot,
both with the actual Stability Toolkit configured. Recall's adapter-contract
tests passed **6 tests**. The clean snapshot also passed the live probe.

## Bounded memory-write comparison

Run `python -m qualification.benchmark_memory_batch --records 1000 --rounds 3`
from the framework root. This compares the same 1,000 ordered writes and
per-write policy checks, with alternating order, fresh SQLite databases,
duplicate-key versions and final-value checks. Both runs checked audit counts;
the second also checked each audit decision.
It times framework memory writes only, not service calls, retrieval, model
inference or the end-to-end ecosystem. Batch failure semantics differ.

Two three-round runs on the shared host gave median speedups of **17.86x** and
**26.28x** respectively, demonstrating substantial variability. In the
second run the individual-write median was 1.1472 s (871.7 records/s), the
batch median was 0.04365 s (22,908.5 records/s), and the process high-water
RSS was 29,568 KiB. Each final memory database was 208,896 bytes and each
policy audit log was 142,000 bytes. Peak RSS covers the whole benchmark process,
not per-mode peaks; CPU samples and individual wall times are in the
[benchmark evidence](../../qualification/evidence/memory-batch-benchmarks.json).
The [live probe evidence](../../qualification/evidence/memory-rag-live.json)
contains no service credentials. This does **not** establish a 20x ecosystem or retrieval
speedup, nor comparable failure semantics.

## Still blocked

The pinned pretrained model/tokenizer path and reference-logit pilot are not
implemented. The inspected model's supported context is 8,192 positions, and
the current Zeta attention materializes quadratic attention scores. Exact-key
lookup cannot establish paraphrase, multi-fact, token-distance or model-context
retrieval accuracy. Shared service authentication, native event propagation,
all-component orchestration, end-to-end checkpoint/idempotency guarantees,
safe resource capacity and a correctness-matched ecosystem baseline still
need implementation or validation. No full 300K test was launched for this
change. See [remaining blockers](BLOCKED_CAPABILITIES.md).

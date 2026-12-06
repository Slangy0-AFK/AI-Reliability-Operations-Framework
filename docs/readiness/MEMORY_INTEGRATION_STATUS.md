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

An optional `idempotency_key` makes a batch replayable after the memory
transaction commits but the separate journal transaction is interrupted.
The store rechecks authorization, verifies the original input and persisted
records, and returns their original versions instead of writing duplicates.
Reusing a key for different input or replaying missing/corrupt records fails
closed. Batch receipts and checksums are not authenticated, and this guarantee
does not extend to remote RAG, MathMesh or other external side effects.

`qualification/framework_memory_rag.py` is an explicitly enabled **test-only**
backend for the actual RAG service. It retrieves the latest checksummed
framework memory by exact key using `retrieve memory <key>` and returns the
stored value extractively. It disables governor caching so updates and deletes
are not served from an old cache. Missing or corrupt records result in a hold.
This is neither semantic retrieval nor model generation. The governor's
citation check can also hold short or otherwise unsuitable stored values.

An additional opt-in test backend connects that same exact-key store to the
pinned pretrained model through Recall's Zeta runner. It uses the tokenizer's
chat template and bounded greedy generation, then the actual RAG citation
gate. The model path is not a substitute for semantic retrieval or production
authorization. A first non-chat request was held by the citation gate; with a
chat template a single synthetic fact was returned exactly. Both outcomes are
preserved in [failed-attempt evidence](../../qualification/evidence/pretrained-memory-rag-attempt.json)
and [successful-attempt evidence](../../qualification/evidence/pretrained-memory-rag-chat-attempt.json).
The independent 6- and 7-token pretrained reference-logit pilot is recorded
[separately](../../qualification/evidence/pretrained-zeta-pilot.json).

The test backend additionally supports `FRAMEWORK_RAG_RETRIEVAL_MODE=lexical`
and `FRAMEWORK_RAG_MODEL_SIZE=135m`; defaults remain exact-key and 360M.
Lexical search uses an opt-in SQLite FTS5 index over stored values, literal
ASCII terms, OR matching and BM25 ranking. It is not semantic retrieval.
The index is rebuilt on initial enablement, maintained transactionally by
SQLite triggers, and checked for integrity on enablement. Searches return only
latest, unexpired versions, verify record checksums and honor the store's
optional per-instance read policy. The test service must use synthetic data;
opening a database without a policy is not production authorization.

The pinned 135M model revision
`12fd25f77366fa6b3b4b768ec3050bf629380bac` and tokenizer passed a short
[Zeta/reference check](../../qualification/evidence/small-pretrained-zeta-pilot.json).
An authenticated actual RAG service with Framework memory and Recall returned
two short original/updated facts exactly; an absent-fact request was held by
the citation gate. All three versioned events and audit rows matched.
[Model-backed evidence](../../qualification/evidence/small-model-lexical-rag-pilot.json)
does not establish long-distance or semantic accuracy.

A single matched-validation three-query comparison timed only the governed
requests, excluding service/model startup and the intervening memory writes.
Both paths performed live model execution and produced matching outcomes:
the repeated-prefix baseline took 13.2857 s (0.2258 queries/s); live KV
caching took 4.2624 s (0.7038 queries/s), a **3.12x** ratio. This is one
non-isolated sample, not the requested full-system benchmark. See
[baseline](../../qualification/evidence/small-model-lexical-rag-replay-equivalent-comparison.json)
and [optimized](../../qualification/evidence/small-model-lexical-rag-cached-comparison.json).
No response cache or recorded replay supplied the answers.

DeepTrace was also run on the 135M pretrained runner. Raw and chat-format
controls failed exact match; with a 32-token answer budget the model included
the correct code in a sentence instead of the requested code-only answer and
gave a false answer for an absent project. The paired retrievals are
inconclusive because their positive control failed. See
[raw](../../qualification/evidence/small-model-deeptrace-raw-pilot.json),
[chat 12](../../qualification/evidence/small-model-deeptrace-chat12-pilot.json),
and [chat 32](../../qualification/evidence/small-model-deeptrace-chat32-pilot.json).
These are short tests, not 300K qualification results.

The 135M probes used one CPU thread, a 2.3 GB per-process address-space cap,
3 GiB startup headroom, a 2 GiB available-memory stop threshold and a sampled
1,600 MiB process-tree RSS limit. The largest sampled tree RSS across the
recorded probes was approximately 1.18 GB. These guards were specific to
short disposable pilots; they do not prove capacity for the complete run.
To reproduce with the clean pretrained environment, download the public
snapshot as described below, substituting the 135M model ID and revision. With Linux
`prlimit` installed and sufficient free host resources, run from this
repository:

```sh
PYTHONPATH=. /path/to/venv/bin/python -m qualification.supervised_small_model_probe \
  --kind rag --recall-repository /path/to/Recall \
  --zeta-repository /path/to/zeta-scaling-toolkit \
  --rag-repository /path/to/deterministic-rag \
  --model-directory /path/to/135m/snapshot --decode-mode cached \
  --output /path/to/new-evidence.json
```

Use `--decode-mode replay-equivalent` for the recomputed-prefix comparison,
`--kind zeta` for the short independent logit check, or `--kind deeptrace
--prompt-format chat --max-new-tokens 32` for the short DeepTrace controls.
The output file must not already exist. An `execution_status` of `PASS`
only means the process completed; inspect DeepTrace's individual correctness
results. The RAG probe verifies its expected outcomes before exiting.
Host monitoring is sampled; the OS address-space cap and the observer do not
isolate other users or make long-running qualification safe.

On the same shared host, two alternating samples per mode for one live
synthetic fact gave a median 51.221 s with repeated-prefix decoding and
2.366 s with cached decoding: **21.65x for this request only**. All four
answers matched exactly. Both modes validated processed logits and greedy
tokens against the independent reference; the baseline repeats validation
for every prefix, whereas cached decoding validates once at the end. Service
startup and model loading are excluded. This small, non-isolated experiment
does not establish 20x for other tasks or the ecosystem. See the
[paired samples](../../qualification/evidence/pretrained-rag-paired-decoding.json).

One subsequent combined probe exercised Framework memory, Recall, the actual
RAG service, the pinned model through Zeta, the real Stability advisory and an
authenticated MathMesh audit write. The answer matched the synthetic fact,
both audit stores contained the explicitly propagated correlation ID, and
unauthorized admin/audit requests were rejected. Stability advice was recorded
but not enforced. The first combined attempt failed with MathMesh
`RemoteDisconnected`; its exact cause was not determined. A retry that
limited the model process separately and capped the Node heap passed.
[Combined evidence](../../qualification/evidence/combined-pretrained-live.json)
records process CPU and peak RSS. The full raw output remains in session
evidence; framework host samples do not include subprocesses.

The Recall RAG adapter now optionally returns a released answer when
`include_answer=True`; by default it continues to omit answer content. Held
answers are never returned. Its govern opt-in remains required.

**Security:** the RAG govern endpoint accepts an agent ID rather than
authenticating a caller, and framework memory reads are not policy-gated.
Loopback is not a security boundary on a shared host. Use this backend only
with disposable synthetic data; never expose it to sensitive data or use it
as production authorization.

**Later security update:** the RAG development branch adds optional per-agent
bearer authentication, and framework memory instances can opt into read
policy checks. The authenticated extractive workload pilot rejects missing and
incorrect credentials and resumes after a service restart. Both protections
are optional; separate SQLite access, transport security and identity
propagation still require a trusted deployment boundary. The original
pretrained pilot above used the earlier unauthenticated service.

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

For the pretrained combined probe, create a separate Python 3.12 environment
with `sh qualification/setup_pretrained.sh /path/to/new/venv`. This installs
the CPU Torch wheel and
[`requirements-pretrained-service-lock.txt`](../../qualification/requirements-pretrained-service-lock.txt).
A clean Python 3.12 environment was installed with this script; `pip check`
reported no broken requirements. The combined live probe also passed in
that clean environment with the 4 GiB preflight guard enabled: one exact
answer, one correlated audit row in each service, and unauthorized admin
requests rejected (RAG 403; MathMesh 401). The cached request took 2.775 s
and model-service lifetime peak RSS was 2,559,717,376 bytes; this single
sample is not a benchmark.

Final tests on the staged snapshots passed: framework **47 tests plus 11
subtests**, and selected Recall tests **83 passed** with the real Zeta,
Stability and MathMesh checkouts configured. The framework working-tree suite
also passed **61 tests plus 11 subtests**. The staged snapshots passed the
same bounded live probe independently of unrelated working-tree changes.

Prepare the pinned public
model snapshot and isolated MathMesh Node dependencies as described in
Recall's `LOCAL_MODEL_PILOT.md` and the [run guide](FULL_QUALIFICATION_RUN_GUIDE.md).
The following downloads only public pinned files into an isolated cache,
without using a stored Hugging Face token; the runner verifies their hashes:

```sh
HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HOME=/path/to/new/model-cache \
  /path/to/venv/bin/python -c 'from huggingface_hub import snapshot_download; print(snapshot_download(
    "HuggingFaceTB/SmolLM2-360M-Instruct",
    revision="a10cc1512eabd3dde888204e902eca88bddb4951",
    allow_patterns=["config.json", "model.safetensors", "tokenizer.json",
                    "tokenizer_config.json", "special_tokens_map.json",
                    "vocab.json", "merges.txt"], max_workers=1, token=False))'
```

The printed snapshot path is the `--model-directory` below. The downloaded
weights and tokenizer occupied about 694 MiB in the observed cache.
Then run from the framework root:

```sh
PYTHONPATH=. /path/to/venv/bin/python qualification/combined_pretrained_probe.py \
  --rag-repository /path/to/deterministic-rag \
  --recall-repository /path/to/Recall \
  --zeta-repository /path/to/zeta-scaling-toolkit \
  --model-directory /path/to/pinned/model/snapshot \
  --mathmesh-repository /path/to/mathmesh \
  --node-modules /path/to/isolated/node_modules \
  --stability-repository /path/to/System-Stability-Toolkit
```

This requires Linux `prlimit`, Docker, Node, at least 4 GiB available memory
and 2 GiB free disk at preflight, plus additional headroom on a shared host.
The model service's virtual address space is capped at 3,276,800,000 bytes;
the temporary PostgreSQL container is capped at 256 MiB and the Node heap at
256 MiB. Preflight sampling does not continuously enforce host-wide limits.
The actual pilot's model service peaked at 2,561,028,096 bytes RSS. All data
and credentials used by these probes are synthetic and temporary.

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

The pinned pretrained model/tokenizer now has a bounded reference-logit pilot;
it has not been qualified for long context. The model's supported context is 8,192 positions, and
the current Zeta attention materializes quadratic attention scores. Exact-key
lookup cannot establish paraphrase, multi-fact, token-distance or model-context
retrieval accuracy. Shared service authentication, native event propagation,
all-component orchestration, end-to-end checkpoint/idempotency guarantees,
safe resource capacity and a correctness-matched ecosystem baseline still
need implementation or validation. No full 300K test was launched for this
change. See [remaining blockers](BLOCKED_CAPABILITIES.md).

# Bounded integrated-memory workload

## Disk-backed external-memory run

`qualification/run_external_memory_300k.py` runs the structured 300,000-action
plan on local RAG, Recall and MathMesh services. Run it once with `--side
baseline` and once with `--side indexed`, supplying the paths shown by
`--help`. Each side has its own owner-only state directory, credentials,
checkpoint key and persistent PostgreSQL volume. The PostgreSQL container is
stopped at exit but its volume is retained for audit and resume. Resume with
the same arguments and unchanged repository revisions. The runner records
25,000-action measurement segments and restarts RAG at action 150,000.

Both modes use actual versioned SQLite records, RAG and MathMesh audit paths.
Baseline searches the question's lexical terms; indexed mode searches its
numeric identifiers. The extractive adapter understands only the structured
qualification question templates and selects text from retrieved records. An
absent exact key returns an explicit refusal. It is not semantic retrieval or
model inference, and operation distance is not a model context length.
Differences in results or source precision must be reported when comparing
the modes; neither a speed target nor equivalent correctness is assumed.
Resource checks are sampled, not hard isolation; the runner reserves 2 GiB
host memory and 2 GiB free disk and supervises the RAG, MathMesh and database
processes. It does not replace the stricter model preflight guard.

After both sides finish, `qualification/compare_external_memory.py` accepts
their state directories, final segment outputs and checkpoint key files. It
checks authenticated measurement segments, complete journals, matching
workloads, retrieval evidence and MathMesh audit summaries before calculating
throughput. A 20× result requires correct answers and complete relevant
sources on both sides, with no reduction in indexed-source precision. If
interruption boundaries differ, it reports the observed restart-inclusive
speed ratio but marks the 20× qualification blocked rather than treating the
unmatched runs as a fair comparison.
`qualification/render_external_memory_report.py` renders the completed
comparison and final segment outputs, including per-category answers,
latencies, resource samples and explicit model-backed limitations. Recovery
evidence from auxiliary fault checks and storage sampling must be supplied
in the corresponding state directories.

The opt-in workload in `qualification/integrated_memory_workload.py` writes
synthetic facts and a changing, versioned `current` value to the framework's actual
SQLite memory and retrieves selected
facts through a supplied Recall RAG adapter. Each write and retrieval is a
separate, hash-chained journal action. Retrieval results are checked against
the expected value and exactly one matching row in the actual RAG SQLite audit;
their request IDs, external-memory **step** distance and answer hashes are
stored in checksummed framework checkpoints.

With `--propagate-events`, the workload sends version 1 event metadata through
Recall to the actual RAG `/govern` API. It checks the echoed event and matching
audit payload, then rechecks both checkpoint and audit on resume. This opt-in
changes the journal configuration and cannot be enabled on an existing run.
The RAG transport metadata is not authenticated by this mechanism, and no
propagation into model internals, Zeta or Stability is claimed. Use only
non-sensitive event metadata.

On resume the journal, saved memory and completed retrieval checkpoints and
audit rows are verified. Memory writes use idempotent batch keys. Before a
remote request, a persistent intent is written; an interrupted or failed
remote action stops the run and requires reconciliation rather than silently
repeating a potentially charged request. For a process interrupted before
its retrieval action was journaled, stop the original client and explicitly
invoke `--reconcile-pending-retrieval` with the original configuration. The
command checks RAG chain health and exactly one audit release with the expected
answer and event, then journals the result without sending another request.
An audit-reconstructed result is marked `recovered_from_audit`. A checkpoint
already saved before the interruption is preserved. The journal action is
`reconcile_retrieve`; its duration is recovery time, not the lost request's
retrieval latency, and must not be used as a live retrieval-speed sample.
Missing or mismatched
audit evidence stops reconciliation. For the latest retrieval already
journaled as failed, `--reconcile-failed-retrieval` can record an authenticated
recovery checkpoint after verifying the same RAG release and event without
resending. It requires the checkpoint key and event propagation; it preserves
the failed journal action and its error type, and records recovery duration
separately. A completed run with such a failure reports
`recovered_failed_actions` and does not report `all_journaled_actions_passed`. A held,
missing, mismatched or unverifiable audit cannot be reconciled this way. Older
intents without a recorded loop-wait duration also require manual handling.
The RAG health check and database read are separate, non-atomic operations;
the service and supplied audit database must actually correspond. A matching
row proves neither exactly-once effects nor delivery to the original client.
The RAG integration test additionally drops a real HTTP connection after the
service has committed its response, restarts the service, and verifies
audit-based recovery without a duplicate request. It uses extractive
generation and does not demonstrate a disconnect during a database write.
Without an authentication key, hashes are not authenticated. The separate
databases are not a distributed transaction. Only clean interruption between
actions resumes automatically.

An optional `--checkpoint-key-file` enables HMAC authentication for the
journal head and memory intent/result checkpoints. The key must be a regular
file owned by the current user, inaccessible to group and others, containing
32 to 4096 bytes; symlinks are rejected. The same key must be supplied on
every resume. Existing unsigned runs cannot be silently upgraded, and an
unmodified signed run cannot be opened without its key. A caller must always
require the key; a database attacker could remove its local authentication
mode marker. Store the key separately from the
database and protect it from other users. Authentication detects changes
without the key but does not detect restoring a complete older valid snapshot;
an independent trusted monotonic anchor is required for rollback detection.
Memory records themselves retain their existing unkeyed checksums.

The opt-in `IntegrationOutbox` persists HMAC-authenticated event intents and
receipts for Recall's `record_integration_event` adapter and MathMesh's new
idempotent integration audit endpoint. When enabled in the workload, it
persists one event per action before execution and delivers it after the
action is journaled. A retrieval uses the same event in RAG and MathMesh.
Resume verifies completed-action coverage and retries a pending delivery with
the original event. RAG and other external operations do not become idempotent
merely because the outbox exists. Its database likewise needs an independent
anchor against rollback or deletion. Audit delivery and loop-gate wait are
outside individual journal action durations; wall-clock measurements must
include both.

The cooperative Linux resource supervisor samples selected process trees,
host-available RAM and disk free space. It checks limits before admitting each
action, and the latest sampled process-tree CPU/RSS and sample age are recorded
with each journal action. A stop detected during an in-flight call cannot
cancel it safely. Sampling can miss transient or reparented children, shared
RSS can be counted more than once, and containers or separately launched
services must be monitored explicitly. This is not a hard cgroup limit.
Supply `--additional-service-pid` for separately launched database or other
service processes that must be included in the sampled trees.

`--measure-run` requires authenticated checkpoints and records a start and end
measurement segment around `workload.run`. Its wall time includes journal
validation, gate waits, retrieval and integration-audit delivery, but excludes
service startup and CLI preflight. Resource summaries cover the supervisor's
entire sampled lifetime, including preflight, and report sampled peak process
tree RSS, sample-average and peak CPU, minimum host-available RAM and minimum
disk free space. These samples can miss transient peaks and do not provide
container hard limits. An exception records an exception segment; a hard
process loss can leave a start without an end and must not be counted as a
completed measurement. Segments alone do not establish a matched baseline,
account for downtime between restarts, or prevent rollback of a complete older
snapshot.
Add `--verify-grounded-results` to a measured grounded run to verify stored
memory and audited retrievals after completion, include that work in segment
wall time, print the full retrieval report and authenticate its SHA-256 in the
segment checkpoint. This does not turn incorrect or missing answers into
passes, and partial segments do not produce a completed retrieval report.
New measurement checkpoints also bind the run configuration, boot ID, CPU
affinity, thread settings, monotonic endpoints and sampled SQLite state sizes.
The SQLite sizes cover only the framework's local memory, journal and outbox
files and their sidecars, not RAG or PostgreSQL storage.

`qualification/compare_integrated_workloads.py` can compare two completed
grounded runs from their authenticated checkpoints and saved final JSON
outputs:

```sh
python -m qualification.compare_integrated_workloads \
  --baseline-state /path/to/baseline-state --baseline-output /path/to/baseline.json \
  --baseline-key-file /path/to/baseline.key \
  --optimized-state /path/to/optimized-state --optimized-output /path/to/optimized.json \
  --optimized-key-file /path/to/optimized.key
```

Both runs must use the 300K plan, identical configuration, host and monitored
resource controls, matching interruption boundaries, full MathMesh audit
verification and grounded result verification. The baseline uses
`FRAMEWORK_RAG_DECODE_MODE=replay-equivalent`, which recomputes model prefixes
live; the optimized mode uses `cached` per-request KV decoding, not cached
answers. Every planned query must have a correct live answer, matching
retrieved content, model provenance and token counts. The comparator rejects
missing segment endpoints, nonidentical sources and audit-recovered responses.
It includes measured restart gaps in wall time. It reports a **candidate**
speedup only: service PID/endpoint ownership and complete environment
equivalence are not independently attested, model evidence is backend-reported,
and whole-store rollback still needs an independent anchor. The 20x
qualification status therefore remains blocked even if the numeric candidate
speedup exceeds the target.

## Reproduce the bounded live probe

With the previously documented isolated service environment and actual source
checkouts:

```sh
PYTHONPATH=. /path/to/venv/bin/python qualification/integrated_workload_probe.py \
  --rag-repository /path/to/rag --recall-repository /path/to/recall
```

The command starts and stops a disposable actual RAG service, registers a
temporary test agent, writes five distinct facts and five versions of the
current value, checks two audited
retrievals with versioned events, interrupts between actions, stops and restarts
the service, and resumes. The test service enables the opt-in RAG bearer-authentication
change; missing and invalid credentials are rejected. It uses extractive
responses, **not an LLM**. Optionally add
`--zeta-repository /path/to/zeta --model-directory /path/to/pinned/snapshot`
to use the pretrained backend; this requires 4 GiB available memory at
preflight and has not yet been verified for this workload.
[Pilot evidence](../../qualification/evidence/integrated-memory-resume-pilot.json)
records the extractive pass and the blocked pretrained attempt.
`qualification/rag_reconciliation_probe.py` separately exercises the explicit
reconciliation path using an actual disposable RAG service, synthetic data and
a deliberately discarded response after receipt; it does not simulate a
mid-write network disconnect or use a model. See
[reconciliation evidence](../../qualification/evidence/rag-audit-reconciliation-final-pilot.json).
The authenticated rehearsal used local RAG commit
`13d1d0b7526a69b948e6d0018dfb0e7a44b455c5` and Recall commit
`7b88838123ccfe43d56d5370a8b3fc271a97fab5`; those commits must be made
available to another machine before reproduction. The subsequent local
Recall commit `dc2528df08c40dba23672fe416806c6d3cfe03ae` bounds retained
logits in the equivalent replay baseline.
The final staged framework snapshot passed 71 tests and 30 subtests with the
actual Stability and energy checkouts configured, and the authenticated
extractive recovery rehearsal also passed from that snapshot.

`qualification/run_integrated_memory.py --help` exposes the same workload
against an already running test service. The service must use the workload's
`STATE_DIR/memory.sqlite3` and the supplied real audit database, and its test
agent must already be registered and funded. Use a new directory, synthetic
data, a loopback service, a correct service PID, explicit resource limits, and
`RECALL_ALLOW_RAG_GOVERN=1`. Enable RAG's per-agent authentication and set
the corresponding secret in `RECALL_RAG_AGENT_TOKEN` (or name a different
environment variable with `--agent-token-env`). Credentials in environment
variables may be readable by other processes; this is not production
credential isolation. The PID is caller-supplied, not independently
verified to own the HTTP endpoint. The RAG governor allows only three requests
per agent per 300 seconds. The runner reads the local governor's loop ledger
and waits for capacity, checking the supervisor; the configurable wait has a
finite timeout. Another caller can race that check, in which case a held
request is recorded as a failure, not silently retried or bypassed.
The wait occurs before the retrieval action and is not included in that
action's journal duration; its elapsed time is stored in the retrieval
checkpoint.

With `--propagate-events --require-backend-execution`, the workload requires
RAG's response and matching audit row to report backend calls for both
retrieval and generation. Missing provenance, answer-cache hits and
retrieval-cache hits stop the run; the setting is part of the immutable run
configuration. This requires a RAG revision that records execution
provenance and a Recall revision that exposes it. It does not prove that the
backend is model-backed or distinguish live decoding from replay within the
backend: those require separately verified configuration and evidence.

For exact-key distance coverage, `--retrieval-distances 0 1000 4000` cycles
through the supplied distances in memory writes; zero retrieves the current
value. The selected distance must be smaller than the number of writes
already completed at its first scheduled query; schedules with insufficient
history or distances that would never be exercised are rejected before the
run starts. With `--record-action-distances`, the checkpoint also records
`distance_actions`, the difference
between the retrieval journal action and the target write action, including
intervening retrieval actions. Distances are part of the immutable run
configuration and are not model-token distances. This option does not add
semantic questions or make this workload a complete qualification.
Alternatively, `--retrieval-action-distances 1000 4000` schedules exact
distances in journal actions and records them automatically. Each distance
must point to an existing write, not an intervening retrieval; infeasible
schedules are rejected before the run. These are operation distances, not
token distances.
For nonuniform or adjacent retrievals, `--retrieval-plan` accepts a JSON array
of `[action_number, action_distance]` pairs. Action numbers are 1-based,
ordered and unique; each target must be an earlier write action. With this
option, the total action count is `--steps` writes plus the number of planned
retrievals. The plan is bound to the run configuration and cannot be changed
on resume. By default it generates only exact-key queries.
`--retrieval-categories` can instead supply one category per plan entry:
`exact`, `paraphrased`, `multi-fact`, `relationship`, `date`, `distractor`,
`updated-fact`, `conflicting-fact`, or `negative-control`. The relationship, date and distractor
questions require `--synthetic-dataset structured`, which stores deterministic
asset-to-group assignments, dates and identifiers in each fact. The default
`markers` dataset and existing runs retain their original format.
This mode requires authenticated checkpoints, event propagation and backend
execution evidence. It checks the stored ground truth before making a request,
compares the response with the matching audit decision, and persists the
question, expected answer, release decision and strict outcome. Held responses
are recorded as missing; released unsupported answers to negative controls are
false retrievals. Resume verifies the audit and authenticated checkpoints.
Audit-reconstructed results are marked and cannot be treated as delivered live
responses or live latency samples. New client responses record request latency;
earlier checkpoints and audit-recovered responses have no latency sample.
`--retrieval-report` verifies completed grounded results and groups outcomes and
client-request latency by category, operation distance, distance kind and
response source. It reports exact string match, not semantic answer equivalence
or semantic answer correctness. With
`GOVERNOR_SYNTHETIC_RETRIEVAL_DIGESTS=1` in the RAG service and
`--require-retrieval-evidence` in the runner (RAG development revision
`b81006a3f03b21bdfbb3de1bec671b820abfdc9b`), it also compares audited hashes
of retrieved synthetic chunks to ground-truth content. Precision and recall
are micro-averaged over distinct content hashes, not source identities, and
only over queries with recorded retrieval evidence. Counts show the number of
measured queries; unavailable evidence is not treated as an empty retrieval.
Do not enable RAG's digest option for sensitive data: hashes can reveal
low-entropy text by guessing. The latency excludes gate wait, checkpoint,
verification and integration-audit delivery, and is not full-workload latency.
With RAG revision `0483e0fcfcdd348a3102857a65e495b5b697d6e8`,
`GOVERNOR_SYNTHETIC_MODEL_EVIDENCE=1` and `--require-model-evidence`, the
pretrained adapter records model/tokenizer/Zeta revisions, token counts,
decode mode and model execution time in the audit. Missing evidence when
generation was attempted fails the action. These fields are reported by the
backend and are not an independent model attestation. `cached` refers to
per-request model KV caching, not cached answers; `replay` and
`replay-equivalent` are reported separately and do not by themselves establish
qualification.

The reported distance for `updated-fact` is the anchor to a prior version, not
the distance to the latest answer. It checks the current version after earlier
versions were stored; it does not present conflicting versions to the model.
`conflicting-fact` instead retrieves the earlier and current versions as ordered
source chunks using the test-only hybrid adapter. A correct answer qualifies
only when audit evidence confirms that both versions were retrieved in that
order; outdated answers are counted separately. Its distance is also an anchor
to the older version, not the distance to the expected current answer.
`MemoryStore.get_version` performs an indexed, authorized and checksummed
historical read; like `versions`, it includes expired history. The hybrid
adapter refuses to supply an expired earlier version.
The model context must fit both sources, the question and generated tokens;
increase `FRAMEWORK_RAG_MAX_TOKENS` only within the model and resource limits.
A `negative-control` has no stored target;
its distance is likewise an anchor, not evidence of long-range retrieval.
These synthetic questions do not establish general semantic understanding.
Backend execution evidence alone does not prove live model inference. This mode
does not establish the requested full multi-category qualification.
`--grounded-300k-plan --steps 299910 --synthetic-dataset structured` selects
90 distributed retrieval actions and 299,910 write actions. Each supported category is scheduled once at
action distances 2, 1,000, 4,000, 8,000, 16,000, 32,000, 64,000, 100,000,
200,000 and 299,000. Distance 2 is a near-immediate control, not zero distance;
update and negative-control distances are anchors as described above. The plan
is not evidence that any action ran and does not provide the model-control
checks required by the complete qualification.
The test-only pretrained RAG adapter also supports
`FRAMEWORK_RAG_RETRIEVAL_MODE=hybrid`: explicit `retrieve memory <key>`
commands read the latest key version, while other queries use the existing
lexical index. Lexical retrieval is not semantic search, and the backend does
not itself establish that generated answers are correct.

To enable MathMesh auditing, also provide `--propagate-events`,
`--checkpoint-key-file`, and `--mathmesh-service-pid`, with the local
`RECALL_MATHMESH_BASE_URL`, `RECALL_MATHMESH_ADMIN_TOKEN`, and
`RECALL_ALLOW_REMOTE_AUDIT_WRITES=1` environment variables. MathMesh must
provide the idempotent `recordIntegrationAudit` endpoint; an older service is
not retry-safe. Its PID is also caller-supplied, and monitoring the Node
service does not automatically monitor a separate PostgreSQL process.
With a MathMesh revision supporting full-snapshot verification and a Recall
revision exposing `verify_full_audit`, `--verify-mathmesh-full-chain` checks the
complete MathMesh ledger after a completed workload. When combined with
`--measure-run`, the scan is included in segment wall time and its response is
authenticated in the segment checkpoint. A chain with fewer rows than
completed workload actions is rejected. The runner also compares the signed
local outbox's ordered event-ID, sequence and row-hash commitment with the
matching run's records in the MathMesh snapshot. The scan is not run for a partial
segment, may take substantial time and cannot be cancelled by the cooperative
guard during an in-flight HTTP call. It does not independently anchor the
ledger against restoring an older valid snapshot of both stores.

`--stability-repository /path/to/System-Stability-Toolkit` with
`--checkpoint-key-file` runs the real toolkit's workload advisory at each
execution or recovery preflight. It uses a fresh host resource sample, records
the recommendation, framework events and measurements in an authenticated
checkpoint, and fails before admitting workload actions if the advisory fails.
The host and advisory events share a framework correlation ID. The toolkit's
CLI does not receive that ID or emit native events, and MathMesh does not
receive this preflight event. The toolkit script path and SHA-256 are bound to
the run configuration and rechecked around preflight; this is not continuous
monitoring or verification of every dependency. Advice is not automatically
applied and does not replace resource limits.

## Qualification limits

This is a prerequisite, not the full qualification runner. It tests synthetic
facts, deterministic version changes and step distances, not token distances,
general semantic retrieval, model long context, deletion,
all-repository actions or a 20x end-to-end comparison. MathMesh auditing and
the Stability preflight are optional. It does not instrument all actions inside
remote services or prove exactly-once remote effects. Dedicated capacity,
security and a correctness-matched ecosystem baseline are still needed.

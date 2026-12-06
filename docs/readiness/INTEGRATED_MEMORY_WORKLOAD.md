# Bounded integrated-memory workload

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
The metadata is not authenticated, and no propagation into model internals,
Zeta, Stability, or MathMesh is claimed. Use only non-sensitive event metadata.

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
audit evidence stops reconciliation; an action already journaled as failed
requires manual investigation and cannot be automatically reconciled. Older
intents without a recorded loop-wait duration also require manual handling.
The RAG health check and database read are separate, non-atomic operations;
the service and supplied audit database must actually correspond. A matching
row proves neither exactly-once effects nor delivery to the original client.
Hashes are not authenticated and the
separate databases are not a distributed transaction. Only clean interruption
between actions resumes automatically.

The cooperative Linux resource supervisor samples selected process trees,
host-available RAM and disk free space. It checks limits before admitting each
action, and the latest sampled process-tree CPU/RSS and sample age are recorded
with each journal action. A stop detected during an in-flight call cannot
cancel it safely. Sampling can miss transient or reparented children, shared
RSS can be counted more than once, and containers or separately launched
services must be monitored explicitly. This is not a hard cgroup limit.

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

## Qualification limits

This is a prerequisite, not the full qualification runner. It tests exact-key
facts, deterministic version changes and step distances, not token distances,
semantic/paraphrased or multi-fact retrieval, model long context, deletion,
all-repository actions or a 20x end-to-end comparison. MathMesh and Stability
are not called by this workload. It does not instrument all actions inside
remote services or prove exactly-once remote effects. Dedicated capacity,
security and a correctness-matched ecosystem baseline are still needed.

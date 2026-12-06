# Action tracing

`QualificationJournal.run_step` records explicitly wrapped actions with a
run ID, monotonic step number, repository/component/action, optional
integration, UTC timestamp, duration, input/output SHA-256 identifiers,
pass/fail status, error **type**, process CPU time, process lifetime peak RSS
and available disk space. Each committed action extends a SHA-256 chain and
atomically updates the SQLite checkpoint. Configuration is represented by a
digest; the caller must preserve the non-secret configuration separately.

Inputs and outputs are not stored, and secrets must not be put into metadata.
Digests of low-entropy inputs are not anonymization. Errors omit their message
to reduce disclosure, so protected diagnostic logs are needed for details.
The hashes are not signed. Resource values exclude child processes and are not
per-operation RAM averages. Metrics/events are opt-in and after commit; their
failure cannot roll back an already committed action.

Instrumentation is **not automatic**: only explicitly wrapped top-level
operations are journaled. It does not trace every nested repository action,
permission decision, network transfer, retry, checkpoint or cost. It is not a
complete distributed correlation/event contract, CSV exporter, continuous
resource reporter or resumable exactly-once orchestrator. These remain required
before the full-action qualification.

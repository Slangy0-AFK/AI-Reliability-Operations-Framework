# Stability and recovery instrumentation

The real Stability Toolkit returns advisory parallelism, buffering and task-size
limits. It does not sample the host, detect failures, isolate processes, enforce
limits or recover work. Its eight unit tests passed, and the framework's
configured real-adapter and sampled-resource advisory tests passed.

The framework's new `HostMonitor` explicitly samples Linux `/proc` host CPU
and available memory, this process's CPU and RSS, and filesystem free space.
It can emit framework metrics/events, reject an advisory request below
configured free-space/memory thresholds, and compare caller-supplied median
latency windows. The first CPU sample has no utilization. Process metrics
exclude children, host memory is not a container-limit guarantee, and there
is no automatic watcher or enforcement.

The `QualificationJournal` records a sequential action and hash-chain head in
one SQLite transaction; it detects tampering, changed configuration and
sequence gaps. Tests terminate a subprocess during an uncommitted action and
verify that the step can be recorded after restart; disk guard, corruption and
error paths were tested. This proves local journal recovery, not recovery of
arbitrary services or exactly-once external effects. Such operations require
idempotency and their own recovery protocol. SHA-256 is not authenticated;
metrics/events publish after the database commit and may be absent on a crash.
Linux `ru_maxrss` values are process-lifetime peak KiB, not average RSS.

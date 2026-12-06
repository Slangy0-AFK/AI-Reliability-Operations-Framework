# Mathematical Limitations

- Equations are standard descriptive calculations with stated assumptions, not a theorem that the system as a whole is safe or reliable.
- Measurement metadata is caller-supplied; the library cannot verify units, provenance, source truth, or sampling quality.
- Context drift is exact key/value change, not semantic drift. Retrieval metrics require labels.
- Risk scores can hide disagreements in likelihood/impact inputs; they remain reporting aids and never replace policy or human accountability.
- Confidence intervals do not repair biased data, dependence, distribution shift, or small/selected samples.
- Retry success math assumes independence and constant failure probability.
- The task-allocation helper is a greedy single-resource heuristic, not a global optimizer.
- The coordinator prevents duplicate claims on one task ID but does not detect semantic duplicate tasks, conflicting agent outputs, or incompatible decisions across different task IDs.
- Task dependencies/ownership are local scheduling controls, not a distributed consensus protocol.
- Resource and storage values are logical estimates unless collected by trusted host instrumentation.
- Cost reports cannot demonstrate savings without measured comparisons, consistent boundaries, and real user-supplied rates.
- Correlated uncertainty, calibrated source reliability, cost uncertainty, and statistical power analysis are not yet modeled.
- Performance timing in the unit evaluation is host-sensitive and not a production benchmark.
- The in-memory metric sample buffer is not bounded and currently has no retention/persistence policy; high-volume callers should aggregate or drain samples.
- In the local microbenchmark, `Metrics.observe` ingestion was about 20.2 times the cost of raw scalar list append (0.94 versus 0.047 microseconds/sample); this difference includes timestamp capture, validation, and metadata tuple construction. Benchmark representative end-to-end workloads before enabling it on hot paths.
- No external project's model or reported improvement has been independently validated here.

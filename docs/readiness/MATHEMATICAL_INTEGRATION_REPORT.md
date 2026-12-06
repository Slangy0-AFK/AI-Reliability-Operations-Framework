# Mathematical integration

The framework's existing mathematical foundation provides drift, numerical and
resource helpers and an existing evaluation module. A new correctness-gated
paired timing helper was tested against an independently written changed-key
fraction reference with identical input. It alternates order and reports median
wall timings and per-process CPU samples, with the same input-copy cost on
both paths. It is an enabling primitive, not a completed repository or
ecosystem benchmark.

MathMesh's own parity/math tests passed in its unit suite. The Zeta pilot
compared incremental and full-prefix logits, while Recall tests independently
checked rotary dimensions and cache offsets. These bounded checks do not
establish mathematical equivalence across all modules, long contexts, general
optimization accuracy, or universal numerical stability. The existing budget
allocator is heuristic; do not describe it as a globally optimal solver.
Input units, numerical tolerances and reproducibility must be specified for
each future workload.

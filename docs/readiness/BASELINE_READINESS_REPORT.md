# Baseline readiness

The new `compare_equivalent` helper tests matching outputs before timing,
alternates order, deep-copies identical inputs for both paths and stores
individual wall/process-CPU samples plus the median-time ratio
`baseline / project`. It validates the last result of each batch against the
preflight reference; callers must use deterministic functions and supply
appropriate numerical equivalence. Timings include copying and the operation
but exclude output checks and preflight; process CPU excludes child processes.
Both its success and mismatch/invalid-input paths were tested.

This helper alone does not establish suitable end-to-end workloads or
baselines. The earlier bounded 15x investigation measured up to 3.414x on one
Zeta microbenchmark; it did not demonstrate 15x for the ecosystem. No new
full 15x run or savings measurement was made. Equivalent, correctness-checked
baselines for Recall, energy, the full framework and the combined live stack,
along with per-component memory/network/energy and cost attribution, remain
to be defined, measured and reproduced.

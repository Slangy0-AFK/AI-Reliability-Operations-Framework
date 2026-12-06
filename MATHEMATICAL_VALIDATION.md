# Mathematical Validation

## Automated coverage

`python -m unittest discover -s tests -v` exercises:

- Boundary and invalid-value validation for shared measurements and constraints.
- Drift, Jaccard, quality fraction, retrieval precision/recall/rank, relative error, normalization, and independent error combination against hand-calculated baselines.
- Wilson point estimates and interval bounds, retry-probability arithmetic, risk bounds, and weighted sums.
- Resource feasibility, JSON byte length, and greedy allocation on a small hand-solvable example.
- Mathematical evaluation check results and nonnegative timing observations.
- Operational integration: data quality intervals, policy allowlisting, task resource capacity, cost outputs, circuit failure estimates, and memory retrieval/storage metrics.
- Corruption, conflict, dependency, retry, and approval boundary behavior in existing framework tests.

The registered evaluation in `ai_reliability.mathematics.evaluation.run_mathematics_evaluation()` compares six deterministic calculations with elementary baselines. Timing compares shared drift calculation to an equivalent direct-loop baseline and compact `Metrics.observe` ingestion to scalar-list append; it records the median of five alternating measurements and ratios but deliberately has no flaky pass/fail threshold.

## Reproducibility

Mathematical results depend on supplied inputs and current Python floating-point behavior. The evaluation function returns inputs, outputs, check statuses, and local timing data; timing varies by host and is not a benchmark claim. Evaluation report timestamps/IDs vary, so compare numeric results and input/configuration metadata rather than expecting identical serialized files.

## Performance and claimed improvements

This change introduces small Python calculations at measurement/validation boundaries. `Metrics.observe` stores compact tuples and only materializes full measurement objects when `measurements()` is read, reducing per-sample object construction in the ingestion path. The current benchmark does not include that later materialization, does not measure storage growth, and does not exercise a production workload. No framework-level improvement in safety, speed, cost, or reliability has been demonstrated.

## Local execution record

Validated on Python 3.14.2 in the development workspace on 2026-12-06:

- `python -m unittest discover -s tests -v`: **15 tests passed** (0.211 s).
- `python -m compileall -q ai_reliability tests examples`: passed.
- `run_mathematics_evaluation(repetitions=50000)`: **6/6 deterministic checks passed**.
- Five alternating timing samples, median: shared drift calculation **0.1403 s** vs direct-loop baseline **0.1533 s** (ratio **0.915**); compact `Metrics.observe` **0.0472 s** vs scalar-list append **0.00233 s** (ratio **20.24**), each for 50,000 samples.
- The metric-ingestion ratio includes timestamp capture, validation, and tuple construction; at these test inputs it is about **0.94 microseconds per observation**, versus about **0.047 microseconds** for raw list append. This small local comparison is not an end-to-end overhead result. Reading/materializing all `Measurement` objects and memory growth were not included.
- `python examples/quickstart.py` and `python -m pip check`: passed.

The timing can vary substantially with host/interpreter load. The drift micro-result is not evidence that the full mathematical foundation makes the framework faster. No framework-level safety, speed, cost, or reliability improvement is claimed.

## Execution record

No external project's historical experiment was rerun. This validation is not a full enterprise integration or production performance test.

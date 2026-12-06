# Mathematical Foundation

## Purpose and boundaries

This package provides shared calculations and measurements so framework modules use consistent units, edge cases, and provenance. It is an engineering aid, not a proof of safety, statistical certification, or authorization engine. Discrete policy checks remain mandatory regardless of measured risk.

The implementation is `ai_reliability/mathematics/`; named functions and tests are indexed in [the model catalog](MATHEMATICAL_MODEL_CATALOG.md) and [validation record](MATHEMATICAL_VALIDATION.md).

## Shared measurement format

`Measurement(name, value, unit, source, formula, measured_at, inputs, confidence, sample_size, calculation_id)` is the common scalar record. Values must be finite; confidence, when present, is in `[0,1]`; sample size is non-negative. Optional scalar `inputs` record the operands needed to reproduce a calculation; `calculation_id` may be supplied by a caller that has a stable trace identifier. `formula` and `source` are descriptive provenance, not proof that source data is accurate.

`Constraint` represents inclusive scalar bounds. `SetConstraint` represents an exact discrete allowlist. Both enforce predicates; a risk score is never a substitute for them.

## Models in use

### Context and retrieval

For mappings \(A\) and \(B\), context drift is:

\[
D(A,B)=\frac{|\{k\in A\cup B:\;k\notin A\;\lor\;k\notin B\;\lor\;A_k\ne B_k\}|}{|A\cup B|}
\]

The empty union maps to 0. This measures exact top-level key/value changes; it does not infer semantic drift. `MemoryStore.context_drift` reports changed keys, the ratio, and a shared `Measurement`.

For set-valued records, Jaccard distance is \(1-|A\cap B|/|A\cup B|\), with empty/empty defined as 0. Retrieval evaluation reports standard precision (unique relevant returned / unique returned), recall (unique relevant returned / relevant), and reciprocal rank of the first relevant item. Empty denominators are `None`, not fabricated zero performance. No search-quality claim follows without labelled relevance data.

### Data quality and uncertainty

Record quality is accepted/examined, undefined for zero records. The validator also reports Wilson score interval for the corresponding Bernoulli pass rate. For \(x\) accepted of \(n\) examined and z-score \(z\), with \(\hat p=x/n\):

\[
\text{center}=\frac{\hat p+z^2/(2n)}{1+z^2/n},\qquad
\text{half-width}=\frac{z\sqrt{\hat p(1-\hat p)/n+z^2/(4n^2)}}{1+z^2/n}.
\]

Intervals are clipped to `[0,1]`. The implementation supports 90%, 95%, and 99% levels. It assumes independent, identically distributed binary outcomes; a selected convenience interval does not establish representativeness or source reliability.

### Risk and permissions

The governance reporting score is \(R=L\times I\), where likelihood \(L\) and impact \(I\) are caller-supplied normalized values in `[0,1]`. This simple ordinal prioritization product is for reporting only. `PolicyEngine` separately enforces exact actor/tool allowlist and explicit approval constraints; no score can authorize a denied operation.

### Retry probability

With per-attempt failure probability \(p\) and \(r\) retries, the model estimates:

\[
P(\text{at least one success})=1-p^{r+1}.
\]

Assumptions: independent attempts, stationary failure probability, and retryable failures. Real outages are correlated, so treat this as a sensitivity estimate, not an SLA.

### Cost, errors, and resources

Configured cost is \(\sum_i q_i c_i\), with measured quantity \(q_i\) and user-supplied unit rate \(c_i\). No price is inferred. Relative error is \(|x-x_\mathrm{ref}|/|x_\mathrm{ref}|\), undefined for zero reference. Independent absolute errors combine by root-sum-square; do not use that formula for correlated errors.

`fits_budget` checks each requested resource against a named capacity. `allocate_budget` is a deterministic greedy value/resource heuristic for one additive budget; it is not globally optimal and ignores dependencies, fairness, and uncertainty. `serialized_size` counts canonical UTF-8 JSON bytes only, not database, index, allocator, or filesystem overhead.

## Operational links

- Memory uses shared context drift, retrieval metrics, and logical serialized-size measurement.
- Security uses `SetConstraint` for exact allowlisting; measured risk is informational only.
- Data quality uses shared quality fraction and Wilson uncertainty.
- Agent task claims use the shared multi-resource budget predicate; a planning helper uses the named greedy optimizer.
- Reliability exposes a Wilson estimate over observed circuit-breaker calls and an independent-attempt retry model, while retry limits remain hard constraints.
- Observability emits shared measurements for caller observations and traced elapsed time; sample ingestion stores compact values and materializes `Measurement` objects on read.
- Cost uses the common weighted-sum calculation and emits common cost/efficiency measurements.
- Governance risk records may include the normalized product score without changing approval responsibility.
- Evaluation includes deterministic mathematical baseline checks and timing observations.

## Research integration decision

The related projects were inspected; evidence and decisions are in [Integration Guide](docs/INTEGRATIONS.md). No model-training, long-context retrieval, or energy-sizing algorithm has been copied. The evidence discipline of explicit units, source, and uncertainty is incorporated in the shared measurement metadata. Refer to [assumptions](MATHEMATICAL_ASSUMPTIONS.md) and [limitations](MATHEMATICAL_LIMITATIONS.md).

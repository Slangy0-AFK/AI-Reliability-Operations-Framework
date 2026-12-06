# Mathematical Assumptions

This page records assumptions attached to equations in [the foundation](MATHEMATICAL_FOUNDATION.md).

## Measurement and data

- A measurement's numeric value is finite and its unit/source/formula strings correctly describe it; the code validates shape, not truth.
- Validation quality treats each examined record as an equally weighted Bernoulli pass/fail outcome. Correlated, stratified, or differently weighted records need a different model.
- Wilson intervals use normal quantiles for the explicitly supported confidence levels. The interval is descriptive under independent representative observations; it is not a guarantee.
- Retrieval metrics require an external relevance judgement. Empty relevant/returned sets are represented as undefined where a denominator would be zero.

## Memory and context

- Context keys and values have stable equality semantics. The drift fraction gives each key equal weight and only inspects the supplied top-level mapping.
- JSON byte size is a logical payload measure, not storage consumption.
- Memory conflict means different literal values observed for one key. It does not resolve truth, recency, or source authority.

## Security and governance

- Likelihood and impact are human/configuration-supplied normalized numbers. Multiplication is a lightweight prioritization convention, not calibrated risk probability.
- The risk score has no branch that authorizes a tool. Exact permission and approval constraints are independent.
- Set allowlists represent exact action identifiers; wildcard/role inheritance semantics are not implied.
- Human approval is trusted only if the host application's approval flow is trustworthy.

## Reliability and resources

- \(1-p^{r+1}\) assumes equal independent attempt failure probabilities. Network/service outages commonly violate this.
- Wilson failure estimates use observed calls; stationarity and representative sampling are unverified. A circuit breaker still uses its configured count threshold, not the estimate.
- Resource quantities/capacities use the same units and time window. Missing capacity means zero.
- The greedy budget heuristic ranks by value/cost and skips candidates that do not fit remaining capacity; it may miss a globally better combination and does not model dependencies.
- Empirical operation-count density is a local count divided by input size. It does not infer asymptotic complexity from one measurement.
- Root-sum-square error propagation assumes independent absolute errors.

## Costs

- Quantities are measured by the integrator and rates are entered by the operator. They must use compatible currencies and units, cover the relevant failure/retry/recovery scope, and represent the same reporting interval.
- Reported cost per successful task allocates all recorded costs, including failed attempts, across successful tasks. It is not necessarily the marginal cost of a successful task.
- Coordination and recovery costs are separate caller-measured seconds multiplied by their own configured rates; do not count these and the same CPU usage twice.
- Zero usage or missing rates are not interpreted as evidence that the actual resource was free; defaults are zero for an unconfigured estimate.

## External research

The external repositories' claims and assumptions are author-reported. No benchmark was rerun for this implementation. See [integration research notes](docs/INTEGRATIONS.md); in particular, energy examples are synthetic/illustrative and Zeta retrieval evidence must not be conflated with stream-processing integrity.

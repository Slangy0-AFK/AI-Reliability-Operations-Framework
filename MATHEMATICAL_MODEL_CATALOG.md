# Mathematical Model Catalog

Every model below names implementation, inputs/outputs, assumptions, limitation, and focused validation.

| Model / equation | Implementation and purpose | Inputs → outputs | Assumptions and limitations | Tests |
|---|---|---|---|---|
| Common scalar measurement | `mathematics.Measurement`; traceable units, formula, source, input operands, sample count, confidence, timestamp, optional caller trace ID | Named finite scalar + metadata → `Measurement` | Metadata can be wrong; inputs are scalar summaries, not necessarily the complete source dataset | `test_measurement_and_constraints_reject_invalid_values` |
| Scalar bounds / exact allowlist | `Constraint`, `SetConstraint`; enforce operational limits and permissions | Value + bound/set → accepts bool or `ValueError` | Bounds are inclusive; no probabilistic interpretation | Same test; policy tests |
| Linear normalization | \(\mathrm{clamp}((x-a)/(b-a),0,1)\) | Finite scalar and increasing range → `[0,1]` | Linear scale may not be meaningful for nonlinear metrics | `test_drift_quality_retrieval_and_error_metrics` |
| Context changed fraction | \(|\mathrm{changed\ union\ keys}|/|\mathrm{union\ keys}|\) | Two mappings → `[0,1]` fraction; empty union 0 | Exact top-level comparison; no semantic meaning | `test_drift_quality_retrieval_and_error_metrics`; memory tests |
| Jaccard distance | \(1-|A\cap B|/|A\cup B|\) | Sets → `[0,1]`, empty/empty 0 | Set-valued representation required | Same test |
| Retrieval metrics | Precision, recall, reciprocal rank | Relevant IDs + ordered retrieved IDs → values or `None` for undefined denominator | Relevance labels must be supplied; duplicate retrieved IDs count once | Same test; memory tests |
| Validation quality | accepted/examined | Validated records → measurement, `None` on empty input | Pass/fail outcomes treated as observations; does not score severity | `test_validation_quarantines_missing_duplicate_conflicting_and_stale` |
| Empirical complexity density | observed operation count / input size | Integer operation/input counts → operations per item or `None` at size zero | A point measurement, not an asymptotic complexity proof | `test_drift_quality_retrieval_and_error_metrics` |
| Wilson proportion interval | Wilson score interval | Integer successes/trials + confidence level → point estimate and interval | Independent Bernoulli observations; supported confidence levels only | `test_uncertainty_risk_retries_and_cost_match_simple_baselines` |
| Risk score | \(L\times I\) | Normalized likelihood/impact → `[0,1]` reporting score | Subjective inputs; not a calibrated probability or decision | Same test; governance risk tests |
| Retry success estimate | \(1-p^{r+1}\) | Per-attempt failure probability and retry count → modeled success chance | IID, stationary attempts; correlated outages violate assumptions | Same test and reliability tests |
| Weighted resource cost | \(\sum q_i c_i\) | Nonnegative quantities and configured rates → cost total | Unit/currency consistency and rate accuracy are caller responsibilities | `test_costs_use_explicit_rates_and_reliability_controls_surface_failure` |
| Relative error/change | \(|x-x_\mathrm{ref}|/|x_\mathrm{ref}|\) | Finite values → ratio or `None` for zero reference | Reference must be meaningful and comparable | Math tests and cost comparison tests |
| Independent error combination | \(\sqrt{\sum_i e_i^2}\) | Nonnegative absolute errors → combined error | Errors must be independent; correlated errors are not supported | `test_drift_quality_retrieval_and_error_metrics` |
| Resource feasibility | each requested amount \(\le\) matching capacity | Resource maps → bool | Missing capacity is zero; units/measurement basis must match | `test_resource_constraints_and_explicit_greedy_optimizer`; agent tests |
| Budget selection heuristic | Sort by value/resource; greedily take fitting items | Unique candidate IDs, one budget → allocation and leftover | Deterministic heuristic, not optimal; no task dependencies/fairness/multiple budgets | Same test and math evaluation |
| Coordination retry overhead | retry claims / tasks with a claim | Agent state counts → measurement | Does not count unclaimed tasks as retries; persistence is local SQLite state | `test_task_ownership_permissions_retries_and_dependencies` |
| Logical storage size | canonical JSON UTF-8 length | JSON-serializable value → bytes | Excludes SQLite and physical storage overhead | Same test; memory tests |

## Not included as a validated model

No semantic context-drift model, source-trust calibration, Markov outage model, causal failure model, global multi-resource optimizer, energy dispatch model, or performance improvement estimator is claimed. Such work needs domain data and separate validation before integration.

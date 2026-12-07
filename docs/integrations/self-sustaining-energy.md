# Self-Sustaining Energy integration

**Inspected:** `main` at
[`c21cd55ca67bca0a9f84ca40750dc5b5a638f38f`](https://github.com/Slangy0-AFK/Self-Sustaining-energy-/commit/c21cd55ca67bca0a9f84ca40750dc5b5a638f38f).

The inspected repository provides engineering guides, not an executable
retrofit planner, hourly dispatch model, or supported integration API. Its code
connection is therefore `BLOCKED`; the framework does not invent an interface
or claim simulated savings.

`EnergyEvidenceAdapter` accepts caller-sourced `EnergyReading` values with
timezone-aware timestamps and an explicit evidence kind. It can attach a
configured energy rate through `CostMeter`. A `real_measurement` label is
caller-supplied and is not independently verified; simulation, estimates,
historical, mocked, and experimental values remain distinguishable in the
result. No facility savings are inferred.

The framework also provides a separate local `EnergyPlanner` for explicit
synthetic hourly dispatch and retrofit scenarios. This is not an integration
with the inspected project and does not provide engineering recommendations,
facility measurements, lifecycle cost, or demonstrated savings. See the
[API overview](../API.md#energy-dispatch-scenarios) and the runnable
[synthetic example](../../examples/energy_scenario.py).

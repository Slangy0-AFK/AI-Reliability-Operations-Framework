# Energy interface status

The actual Self-Sustaining Energy repository at
`c21cd55ca67bca0a9f84ca40750dc5b5a638f38f` consists of engineering guidance,
assessment templates and equipment/testing registers; it exposes no executable
retrofit, dispatch or hourly model API. There is therefore no honest adapter
that calls those requested project operations. The framework's pre-existing
uncommitted `EnergyPlanner` is a separate local simulation, not that repository,
and is not included in this readiness commit.

Hourly modelling, microgrid dispatch, power allocation, financial estimates,
capital costs, equipment utilization, and scenario comparisons are **not
verified as an integration** with the energy repository. Complete these by
providing a supported executable implementation and its versioned input/output
contract, then integrating and testing its actual interface. Real facility
telemetry and defensible engineering/economic inputs are separately required
for real-world measurements. Synthetic scenarios and configured rates must
remain labelled simulations/estimates; no actual savings are asserted.

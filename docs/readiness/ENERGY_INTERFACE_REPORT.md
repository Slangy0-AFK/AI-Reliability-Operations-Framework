# Energy interface status

**Later update:** a versioned, standard-library screening simulation has been
added to a development branch of the actual energy project, and the optional
framework `EnergyProjectAdapter` calls that project's CLI, publishes
simulation-labelled metrics and exposes a one-hour advisory evaluation.
This is newly implemented functionality, not a pre-existing workbook API.
It models configured hourly energy flows and costs; it does not supply facility
telemetry, validated engineering savings, a detailed outage/generator model
or an optimization proof. The earlier assessment below describes the original
repository revision and remains historical.

The new project API is available at local commit
`aa22cd7f356c3d546718da5f9cbe49dcdd396345`. Register the optional adapter as
`EnergyProjectAdapter("/path/to/energy", metrics=metrics, events=events)` with
the framework's `AdapterRegistry` under its `name`. `simulate(request,
trace_id=...)` invokes the project's isolated Python CLI; its inputs and output
contract are documented in the project checkout's `docs/15-simulation-api.md`.
The registry's qualification check reports an advisory one-hour simulation,
not full ecosystem or site qualification. Missing project paths and invalid
requests are reported explicitly.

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

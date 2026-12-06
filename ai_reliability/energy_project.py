"""Optional adapter for the Self-Sustaining Energy screening simulation."""

import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .errors import IntegrationError, IntegrationUnavailable
from .events import EventBus
from .models import EvaluationResult, Event
from .observability import Metrics
from .qualification import QualificationResult, QualificationStatus


class EnergyProjectAdapter:
    """Run a trusted energy-project checkout; outputs are simulations only."""

    name = "self_sustaining_energy"
    capabilities = ("hourly_screening_simulation", "configured_energy_costs")

    def __init__(
        self, repository: Path | str, *, metrics: Metrics | None = None,
        events: EventBus | None = None, python_executable: str = sys.executable,
        timeout_seconds: float = 10.0,
    ) -> None:
        if not python_executable:
            raise ValueError("python_executable is required")
        if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
            raise ValueError("timeout_seconds must be finite and positive")
        self.repository = Path(repository).expanduser()
        self.metrics = metrics
        self.events = events
        self.python_executable = python_executable
        self.timeout_seconds = timeout_seconds

    def simulate(self, request: dict[str, Any], *, trace_id: str | None = None) -> dict[str, Any]:
        if not isinstance(request, dict):
            raise ValueError("energy request must be a dictionary")
        if trace_id is not None and (not isinstance(trace_id, str) or not trace_id):
            raise ValueError("trace_id must be a non-empty string")
        try:
            encoded = json.dumps(request, allow_nan=False)
        except (TypeError, ValueError) as error:
            raise ValueError("energy request must contain finite JSON values") from error
        try:
            payload = self._run(encoded, request)
        except IntegrationError as error:
            if self.metrics is not None:
                self.metrics.increment("energy.simulation.failures")
            if self.events is not None:
                self.events.publish(Event("energy.simulation.failed",
                                          {"source": self.name, "error_type": type(error).__name__},
                                          trace_id=trace_id))
            raise
        if self.metrics is not None:
            self.metrics.increment("energy.simulation.successes")
            self.metrics.observe(
                "energy.simulated.grid_import", payload["totals"]["grid_import_kwh"], unit="kWh",
                source=self.name, formula="project screening simulation",
            )
            self.metrics.observe(
                "energy.simulated.operating_cost", payload["costs"]["operating_cost"], unit="configured_currency",
                source=self.name, formula="project screening simulation",
            )
        if self.events is not None:
            self.events.publish(Event("energy.simulation.completed", {
                "source": self.name, "evidence_kind": "simulation",
                "hours": len(payload["hours"]),
            }, trace_id=trace_id))
        return payload

    def _run(self, encoded: str, request: dict[str, Any]) -> dict[str, Any]:
        try:
            repository = self.repository.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise IntegrationUnavailable("Energy project checkout is unavailable") from error
        if not (repository / "energy_sim" / "v1.py").is_file():
            raise IntegrationUnavailable("Versioned energy simulation API is unavailable")
        command = [
            self.python_executable, "-I", "-B", "-c",
            "import runpy,sys; sys.path.insert(0,sys.argv[1]); "
            "runpy.run_module('energy_sim',run_name='__main__')", str(repository),
        ]
        try:
            process = subprocess.run(
                command, input=encoded, capture_output=True, text=True, timeout=self.timeout_seconds,
                check=False, env={"PATH": os.environ.get("PATH", "")},
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise IntegrationUnavailable("Energy simulation process unavailable or timed out") from error
        if process.returncode:
            raise IntegrationError(f"Energy simulation exited {process.returncode}: {process.stderr.strip()[:1000]}")
        try:
            def reject_constant(value: str) -> None:
                raise ValueError(f"non-finite JSON constant {value}")

            payload = json.loads(process.stdout, parse_constant=reject_constant)
            if (not isinstance(payload, dict)
                    or set(payload) != {"version", "hours", "totals", "final_soc_kwh", "utilization", "costs"}
                    or payload.get("version") != "1"
                    or not isinstance(payload.get("hours"), list)
                    or not isinstance(request.get("load_kw"), list)
                    or len(payload["hours"]) != len(request["load_kw"])):
                raise ValueError("unexpected version or hourly results")
            for section, key in (("totals", "grid_import_kwh"), ("costs", "operating_cost")):
                value = payload[section][key]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ValueError("invalid simulated measurement")
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            raise IntegrationError("Energy simulation returned invalid output") from error
        return payload

    def evaluate(self) -> EvaluationResult:
        request = {
            "version": "1", "load_kw": [2], "renewable_kw": [1],
            "retrofit": {"load_reduction_fraction": 0, "renewable_scale": 1},
            "battery": {"capacity_kwh": 0, "initial_soc_kwh": 0, "minimum_soc_kwh": 0,
                        "max_charge_kw": 0, "max_discharge_kw": 0,
                        "charge_efficiency": 1, "discharge_efficiency": 1},
            "grid": {"max_import_kw": 2, "max_export_kw": 0},
            "costs": {"capital_cost": 0, "fixed_operating_cost_per_hour": 0,
                      "import_cost_per_kwh": 0.5, "export_credit_per_kwh": 0},
        }
        try:
            result = self.simulate(request)
        except IntegrationUnavailable as error:
            return EvaluationResult(self.name, None, details=str(error))
        except IntegrationError as error:
            return EvaluationResult(self.name, False, details=str(error))
        passed = result["totals"]["grid_import_kwh"] == 1 and result["costs"]["operating_cost"] == 0.5
        return EvaluationResult(
            self.name, passed, details="one-hour configured screening scenario",
            limitations=("Simulation only; no facility telemetry or verified savings.",),
        )

    def qualify(self) -> QualificationResult:
        result = self.evaluate()
        status = (QualificationStatus.ADVISORY if result.passed is True else
                  QualificationStatus.BLOCKED if result.passed is None else QualificationStatus.FAIL)
        return QualificationResult(
            self.name, status, {"result": result.details},
            capabilities=self.capabilities, evidence_kind="synthetic_simulation_interface_probe",
        )

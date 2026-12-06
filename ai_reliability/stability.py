"""Optional bridge to System-Stability-Toolkit's workload advisory CLI."""

import json
import math
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from .errors import IntegrationError, IntegrationUnavailable
from .events import EventBus
from .models import EvaluationResult, Event
from .observability import Metrics
from .qualification import QualificationResult, QualificationStatus


@dataclass(frozen=True)
class StabilityRecommendation:
    buffer_window: int
    parallel_tasks: int
    task_size: int


class StabilityToolkitAdapter:
    """Run a trusted toolkit checkout on demand; never apply its advice."""

    name = "system_stability_toolkit"
    capabilities = ("workload_limit_recommendations",)

    def __init__(
        self,
        repository: Path | str,
        *,
        metrics: Metrics | None = None,
        events: EventBus | None = None,
        python_executable: str = sys.executable,
        timeout_seconds: float = 10.0,
    ) -> None:
        if not python_executable:
            raise ValueError("python_executable is required")
        if isinstance(timeout_seconds, bool) or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        self.repository = Path(repository).expanduser()
        self.metrics = metrics
        self.events = events
        self.python_executable = python_executable
        self.timeout_seconds = timeout_seconds

    def recommend(
        self,
        scale: int,
        *,
        cpu_cores: int | None = None,
        memory_mb: float | None = None,
        memory_per_task_mb: float = 256.0,
        trace_id: str | None = None,
    ) -> StabilityRecommendation:
        if isinstance(scale, bool) or not isinstance(scale, int) or scale < 1:
            raise ValueError("scale must be a positive integer")
        if cpu_cores is not None and (
            isinstance(cpu_cores, bool) or not isinstance(cpu_cores, int) or cpu_cores < 1
        ):
            raise ValueError("cpu_cores must be a positive integer")
        if trace_id is not None and (not isinstance(trace_id, str) or not trace_id.strip()):
            raise ValueError("trace_id must be a non-empty string")
        for name, value, allow_zero in (
            ("memory_mb", memory_mb, True),
            ("memory_per_task_mb", memory_per_task_mb, False),
        ):
            if (value is None and not allow_zero) or (value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0 or (not allow_zero and value == 0)
            )):
                raise ValueError(f"{name} must be finite and {'non-negative' if allow_zero else 'positive'}")

        inputs = (
            ("scale", scale), ("cpu_cores", cpu_cores), ("memory_mb", memory_mb),
            ("memory_per_task_mb", memory_per_task_mb),
        )
        try:
            result = self._run(scale, cpu_cores, memory_mb, memory_per_task_mb)
        except IntegrationError as error:
            if self.metrics is not None:
                self.metrics.increment("stability.advisory.failures")
            if self.events is not None:
                self.events.publish(Event(
                    "stability.advisory.failed",
                    {"source": self.name, "error": str(error),
                     "error_type": type(error).__name__, "inputs": dict(inputs)},
                    trace_id=trace_id,
                ))
            raise

        if self.metrics is not None:
            self.metrics.increment("stability.advisory.successes")
            for key, value in asdict(result).items():
                self.metrics.observe(
                    f"stability.recommended.{key}", value, unit="tasks" if key == "parallel_tasks" else "items",
                    source=self.name, formula="toolkit advisory output", inputs=inputs,
                )
        if self.events is not None:
            self.events.publish(Event(
                "stability.advisory.completed",
                {"source": self.name, "recommendation": asdict(result), "inputs": dict(inputs)},
                trace_id=trace_id,
            ))
        return result

    def _run(
        self, scale: int, cpu_cores: int | None, memory_mb: float | None,
        memory_per_task_mb: float,
    ) -> StabilityRecommendation:
        try:
            script = self.repository.resolve() / "crash_fix.py"
        except (OSError, RuntimeError) as error:
            raise IntegrationUnavailable(f"Cannot resolve toolkit checkout: {error}") from error
        if not script.is_file():
            raise IntegrationUnavailable(f"Toolkit script not found: {script}")
        command = [
            self.python_executable, "-I", "-B", str(script), str(scale), "--json",
            "--memory-per-task-mb", str(memory_per_task_mb),
        ]
        if cpu_cores is not None:
            command.extend(("--cpu-cores", str(cpu_cores)))
        if memory_mb is not None:
            command.extend(("--memory-mb", str(memory_mb)))
        try:
            process = subprocess.run(
                command, capture_output=True, text=True, timeout=self.timeout_seconds, check=False
            )
        except subprocess.TimeoutExpired as error:
            raise IntegrationUnavailable("Toolkit advisory timed out") from error
        except OSError as error:
            raise IntegrationUnavailable(f"Could not start toolkit advisory: {error}") from error
        except UnicodeError as error:
            raise IntegrationError(f"Toolkit advisory returned invalid text: {error}") from error
        if process.returncode:
            message = process.stderr.strip()[:1000]
            error_type = IntegrationUnavailable if (
                "ModuleNotFoundError" in message or "ImportError" in message
            ) else IntegrationError
            raise error_type(f"Toolkit advisory exited {process.returncode}: {message}")
        try:
            payload = json.loads(process.stdout)
            keys = ("buffer_window", "parallel_tasks", "task_size")
            if not isinstance(payload, dict) or set(payload) != set(keys):
                raise ValueError("unexpected recommendation fields")
            if any(type(payload[key]) is not int or not 1 <= payload[key] <= scale for key in keys):
                raise ValueError("recommendation values must be positive integers within workload scale")
            return StabilityRecommendation(**payload)
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            raise IntegrationError(f"Invalid toolkit advisory output: {error}") from error

    def health_check(self) -> bool:
        """Check the advisory process, not the host's health."""
        self.recommend(1, cpu_cores=1, memory_mb=256)
        return True

    def evaluate(self) -> EvaluationResult:
        try:
            result = self.recommend(1, cpu_cores=1, memory_mb=256)
        except IntegrationUnavailable as error:
            return EvaluationResult(self.name, None, details=str(error))
        except IntegrationError as error:
            return EvaluationResult(self.name, False, details=str(error))
        return EvaluationResult(
            self.name, True, details=json.dumps(asdict(result), sort_keys=True),
            limitations=("Checks the advisory interface only; does not evaluate system stability.",),
        )

    def qualify(self) -> QualificationResult:
        evaluation = self.evaluate()
        status = (
            QualificationStatus.ADVISORY if evaluation.passed is True
            else QualificationStatus.BLOCKED if evaluation.passed is None
            else QualificationStatus.FAIL
        )
        return QualificationResult(
            self.name, status, {"result": evaluation.details},
            capabilities=self.capabilities, evidence_kind="advisory_interface_probe",
        )

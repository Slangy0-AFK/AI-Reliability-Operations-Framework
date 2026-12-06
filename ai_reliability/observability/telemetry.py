import json
import logging
import math
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from ..mathematics import Measurement
from ..mathematics.core import validate_measurement_inputs


class StructuredLogger:
    def __init__(self, logger: logging.Logger, redact_fields: frozenset[str] = frozenset()) -> None:
        self.logger = logger
        self.redact_fields = {field.lower() for field in redact_fields}

    def log(self, level: int, message: str, **fields: Any) -> None:
        safe = {
            key: "[REDACTED]" if key.lower() in self.redact_fields else value
            for key, value in fields.items()
        }
        self.logger.log(level, json.dumps({"message": message, **safe}, sort_keys=True, default=str))


class Metrics:
    def __init__(self) -> None:
        self._counters: dict[str, float] = {}
        self._measurements: list[
            tuple[str, float, str, str, str, tuple[tuple[str, Any], ...], float]
        ] = []

    def increment(self, name: str, amount: float = 1.0) -> None:
        self._counters[name] = self._counters.get(name, 0.0) + amount

    def snapshot(self) -> dict[str, float]:
        return dict(self._counters)

    def observe(
        self, name: str, value: float, *, unit: str, source: str,
        formula: str = "direct observation",
        inputs: tuple[tuple[str, str | int | float | bool | None], ...] = (),
    ) -> None:
        numeric_value = float(value)
        if not name or not unit or not source or not formula or not math.isfinite(numeric_value):
            raise ValueError("measurement metadata is required and value must be finite")
        validated_inputs = validate_measurement_inputs(inputs)
        self._measurements.append(
            (name, numeric_value, unit, source, formula, validated_inputs, time.time())
        )

    def measurements(self, name: str | None = None) -> tuple[Measurement, ...]:
        if name is None:
            samples = self._measurements
        else:
            samples = [item for item in self._measurements if item[0] == name]
        return tuple(
            Measurement(
                item[0], item[1], item[2], item[3], item[4],
                measured_at=datetime.fromtimestamp(item[6], timezone.utc),
                inputs=item[5],
                sample_size=1,
            )
            for item in samples
        )


class Tracer:
    def __init__(self, metrics: Metrics | None = None) -> None:
        self.metrics = metrics

    @contextmanager
    def span(self, name: str, **attributes: Any) -> Iterator[dict[str, Any]]:
        span = {"name": name, "attributes": attributes, "started_at": time.time()}
        try:
            yield span
        finally:
            ended_at = time.time()
            span["duration_seconds"] = ended_at - span["started_at"]
            if self.metrics is not None:
                self.metrics.observe(
                    f"trace.{name}.duration", span["duration_seconds"],
                    unit="seconds", source="Tracer.span", formula="wall-clock elapsed time",
                    inputs=(
                        ("started_at_unix_seconds", span["started_at"]),
                        ("ended_at_unix_seconds", ended_at),
                    ),
                )

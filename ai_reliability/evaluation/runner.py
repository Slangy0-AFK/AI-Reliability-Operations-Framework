import json
import platform
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..models import EvaluationResult, to_jsonable


class EvaluationRunner:
    def __init__(self, configuration: dict[str, Any] | None = None) -> None:
        self.configuration = configuration or {}
        self._tests: dict[str, Callable[[], bool | None | EvaluationResult]] = {}

    def register(self, name: str, test: Callable[[], bool | None | EvaluationResult]) -> None:
        if name in self._tests:
            raise ValueError(f"Evaluation {name!r} is already registered")
        self._tests[name] = test

    def run(self, *, environment: dict[str, Any] | None = None) -> dict[str, Any]:
        results = []
        for name, test in self._tests.items():
            started = time.monotonic()
            try:
                result = test()
                duration = time.monotonic() - started
                results.append(
                    result if isinstance(result, EvaluationResult)
                    else EvaluationResult(name, result, duration_seconds=duration)
                )
            except Exception as exc:
                results.append(EvaluationResult(
                    name, False, details=f"{type(exc).__name__}: {exc}",
                    duration_seconds=time.monotonic() - started,
                ))
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "environment": {"python": platform.python_version(), **(environment or {})},
            "configuration": self.configuration,
            "results": to_jsonable(results),
            "summary": {
                "executed": len(results),
                "passed": sum(result.passed is True for result in results),
                "failed": sum(result.passed is False for result in results),
                "unverified": sum(result.passed is None for result in results),
            },
            "limitations": [
                "Only registered local checks are executed; this report is not a certification.",
                "Evaluation coverage and environment depend on the caller's registered checks.",
            ],
        }

    def write_report(self, path: Path | str, **kwargs: Any) -> dict[str, Any]:
        report = self.run(**kwargs)
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
        return report

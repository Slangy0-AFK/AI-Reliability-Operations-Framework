"""Linux host and current-process samples for qualification workloads."""

import os
import math
import numbers
import shutil
import statistics
import time
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .events import EventBus
from .models import Event
from .observability import Metrics
from .stability import StabilityRecommendation, StabilityToolkitAdapter


def _read_kib(path: Path, field: str) -> int:
    for line in path.read_text().splitlines():
        name, _, value = line.partition(":")
        if name == field:
            parts = value.split()
            if len(parts) != 2 or parts[1] != "kB":
                raise ValueError(f"unexpected {field} format in {path}")
            return int(parts[0]) * 1024
    raise ValueError(f"{field} is not available in {path}")


def _host_cpu() -> tuple[int, int]:
    parts = Path("/proc/stat").read_text().splitlines()[0].split()
    if parts[0] != "cpu" or len(parts) < 9:
        raise ValueError("unexpected /proc/stat CPU format")
    values = [int(value) for value in parts[1:9]]
    return sum(values), values[3] + values[4]


class HostMonitor:
    """Take explicit samples; this class does not start a background watcher."""

    def __init__(
        self, disk_path: Path | str, *, min_free_disk_bytes: int = 0,
        min_available_memory_bytes: int = 0, metrics: Metrics | None = None,
        events: EventBus | None = None,
    ) -> None:
        for value in (min_free_disk_bytes, min_available_memory_bytes):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("resource thresholds must be non-negative integers")
        self.disk_path = Path(disk_path)
        self.min_free_disk_bytes = min_free_disk_bytes
        self.min_available_memory_bytes = min_available_memory_bytes
        self.metrics = metrics
        self.events = events
        self._previous_cpu: tuple[int, int] | None = None
        self._previous_process: tuple[float, float] | None = None

    def sample(self, *, trace_id: str | None = None) -> dict[str, Any]:
        if trace_id is not None and (not isinstance(trace_id, str) or not trace_id.strip()):
            raise ValueError("trace_id must be a non-empty string")
        total, idle = _host_cpu()
        now = time.monotonic()
        process_cpu = time.process_time()
        host_percent = None
        process_percent = None
        if self._previous_cpu is not None:
            delta_total = total - self._previous_cpu[0]
            delta_idle = idle - self._previous_cpu[1]
            if delta_total > 0 and 0 <= delta_idle <= delta_total:
                host_percent = 100.0 * (delta_total - delta_idle) / delta_total
        if self._previous_process is not None and now > self._previous_process[0]:
            process_percent = 100.0 * (process_cpu - self._previous_process[1]) / (now - self._previous_process[0])
        self._previous_cpu = (total, idle)
        self._previous_process = (now, process_cpu)
        sample = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "host_cpu_percent": host_percent,
            "process_cpu_percent_one_core": process_percent,
            "process_rss_bytes": _read_kib(Path("/proc/self/status"), "VmRSS"),
            "host_available_memory_bytes": _read_kib(Path("/proc/meminfo"), "MemAvailable"),
            "disk_free_bytes": shutil.disk_usage(self.disk_path).free,
        }
        sample["within_limits"] = (
            sample["disk_free_bytes"] >= self.min_free_disk_bytes
            and sample["host_available_memory_bytes"] >= self.min_available_memory_bytes
        )
        if self.metrics is not None:
            for name, value in sample.items():
                if name in ("timestamp", "within_limits") or value is None:
                    continue
                self.metrics.observe(
                    f"host.{name}", value, unit="percent" if name.endswith("percent") or name.endswith("one_core") else "bytes",
                    source="host_monitor",
                )
        if self.events is not None:
            self.events.publish(Event("host.resources.sampled", sample, trace_id=trace_id))
        return sample

    def stability_advice(
        self, scale: int, adapter: StabilityToolkitAdapter, *, trace_id: str | None = None,
    ) -> StabilityRecommendation:
        """Use a fresh host sample as advisory input; do not enforce its result."""
        sample = self.sample(trace_id=trace_id)
        if not sample["within_limits"]:
            raise RuntimeError("host resource guard triggered")
        options = {"trace_id": trace_id} if trace_id is not None else {}
        return adapter.recommend(
            scale, cpu_cores=len(os.sched_getaffinity(0)),
            memory_mb=sample["host_available_memory_bytes"] / (1024 * 1024),
            **options,
        )

    def compare_latency(self, baseline: Sequence[float], recent: Sequence[float]) -> dict[str, float]:
        """Compare two caller-supplied duration windows, without implying causality."""
        for values in (baseline, recent):
            if not values or any(
                isinstance(v, bool) or not isinstance(v, numbers.Real) or not math.isfinite(v) or v <= 0
                for v in values
            ):
                raise ValueError("latency windows must contain positive finite seconds")
        first, last = statistics.median(baseline), statistics.median(recent)
        ratio = last / first
        if self.metrics is not None:
            self.metrics.observe(
                "host.latency_ratio", ratio, unit="ratio", source="host_monitor",
                formula="recent median / baseline median",
                inputs=(("baseline_samples", len(baseline)), ("recent_samples", len(recent))),
            )
        return {"baseline_median_seconds": first, "recent_median_seconds": last,
                "latency_ratio": ratio}

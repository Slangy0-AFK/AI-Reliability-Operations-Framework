"""Opt-in cooperative resource guard for Linux qualification workloads.

Enter the supervisor before admitting work, then call ``check()`` before each
new journal action and arrange for long operations to poll ``stop_event``.
On stop, finish or safely abort the in-flight action, close services, and verify
the qualification journal before resuming. No process is signalled or killed.
If an operation raises an exception, QualificationJournal records a failed
action and advances; callers must decide how to reconcile its side effects.
"""

import math
import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .host_monitor import _read_kib


class ResourceStop(RuntimeError):
    """Work must not be admitted because the resource guard stopped."""


@dataclass(frozen=True)
class ResourceSample:
    monotonic_seconds: float
    process_count: int
    tree_rss_bytes: int
    tree_cpu_percent_one_core: float | None
    host_available_memory_bytes: int
    disk_free_bytes: Mapping[str, int]

    def __post_init__(self) -> None:
        object.__setattr__(self, "disk_free_bytes", MappingProxyType(dict(self.disk_free_bytes)))


@dataclass(frozen=True)
class _Process:
    pid: int
    parent: int
    start: int
    cpu_ticks: int
    rss_bytes: int


def _processes() -> dict[int, _Process]:
    """Read live /proc entries, tolerating only processes that vanish mid-read."""
    page_size = os.sysconf("SC_PAGE_SIZE")
    processes = {}
    for path in Path("/proc").iterdir():
        if not path.name.isdecimal():
            continue
        try:
            stat = (path / "stat").read_text()
        except (FileNotFoundError, ProcessLookupError):
            continue
        end = stat.rfind(")")
        if end < 0:
            raise ValueError(f"invalid process stat for {path.name}")
        fields = stat[end + 1:].split()
        if len(fields) < 22 or int(stat[:stat.find(" ")]) != int(path.name):
            raise ValueError(f"invalid process stat for {path.name}")
        pid = int(path.name)
        process = _Process(
            pid, int(fields[1]), int(fields[19]),
            int(fields[11]) + int(fields[12]), int(fields[21]) * page_size,
        )
        if min(process.parent, process.start, process.cpu_ticks, process.rss_bytes) < 0:
            raise ValueError(f"invalid process counters for {pid}")
        processes[pid] = process
    return processes


class ResourceSupervisor:
    """Continuously sample explicit roots and descendants; latch a cooperative stop.

    CPU is the sampled delta in user+system ticks, expressed as percent of one
    core (and may exceed 100). RSS sums per-process resident pages, including
    shared pages multiple times. Disk limits apply to free bytes on each path's
    filesystem. This is sampled monitoring, not a hard limit or a process manager.
    Roots must remain alive; separately launched services need their own root PID.
    CPU is unavailable until the second sample. Short-lived or reparented
    descendants can be missed, and host memory is not cgroup headroom.
    """

    def __init__(
        self, root_pids: list[int] | tuple[int, ...], *,
        disk_limits: Mapping[Path | str, int],
        min_available_memory_bytes: int = 0,
        max_tree_rss_bytes: int | None = None,
        max_tree_cpu_percent_one_core: float | None = None,
        interval_seconds: float = 1.0,
    ) -> None:
        if not root_pids or any(isinstance(p, bool) or not isinstance(p, int) or p <= 0 for p in root_pids):
            raise ValueError("root_pids must contain positive process IDs")
        if not disk_limits:
            raise ValueError("at least one disk path and limit is required")
        for value in (min_available_memory_bytes, *disk_limits.values()):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("minimum resource limits must be non-negative integers")
        if max_tree_rss_bytes is not None and (
            isinstance(max_tree_rss_bytes, bool) or not isinstance(max_tree_rss_bytes, int)
            or max_tree_rss_bytes <= 0
        ):
            raise ValueError("max_tree_rss_bytes must be a positive integer")
        for value, name in ((interval_seconds, "interval_seconds"),
                            (max_tree_cpu_percent_one_core, "max_tree_cpu_percent_one_core")):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value <= 0
            ):
                raise ValueError(f"{name} must be positive and finite")
        if interval_seconds is None or not 0.1 <= interval_seconds <= 60:
            raise ValueError("interval_seconds must be between 0.1 and 60")
        self._roots = set(root_pids)
        self._disk_limits: dict[str, int] = {}
        for path, limit in disk_limits.items():
            path = str(Path(path))
            self._disk_limits[path] = max(limit, self._disk_limits.get(path, 0))
        self._min_memory = min_available_memory_bytes
        self._max_rss = max_tree_rss_bytes
        self._max_cpu = max_tree_cpu_percent_one_core
        self._interval = interval_seconds
        self._root_starts: dict[int, int] = {}
        self._previous: dict[tuple[int, int], int] | None = None
        self._previous_time: float | None = None
        self._ticks_per_second = os.sysconf("SC_CLK_TCK")
        self._stop = threading.Event()
        self._closed = threading.Event()
        self._lock = threading.Lock()
        self._reason: str | None = None
        self._latest: ResourceSample | None = None
        self._sample_count = 0
        self._peak_rss = 0
        self._cpu_sum = 0.0
        self._cpu_count = 0
        self._cpu_peak: float | None = None
        self._min_host_memory: int | None = None
        self._min_disk: dict[str, int] = {}
        self._thread: threading.Thread | None = None
        self._started = False

    @property
    def stop_event(self) -> threading.Event:
        return self._stop

    @property
    def latest_sample(self) -> ResourceSample | None:
        with self._lock:
            return self._latest

    def summary(self) -> dict[str, object]:
        """Return sampled maxima and averages, including periods between actions."""
        with self._lock:
            return {
                "sample_count": self._sample_count,
                "peak_tree_rss_bytes": self._peak_rss if self._sample_count else None,
                "mean_tree_cpu_percent_one_core": self._cpu_sum / self._cpu_count if self._cpu_count else None,
                "peak_tree_cpu_percent_one_core": self._cpu_peak,
                "min_host_available_memory_bytes": self._min_host_memory,
                "min_disk_free_bytes": dict(self._min_disk),
            }

    def _sample(self) -> ResourceSample:
        processes = _processes()
        for pid in self._roots:
            process = processes.get(pid)
            if process is None:
                raise RuntimeError(f"root process {pid} is unavailable")
            if pid in self._root_starts and self._root_starts[pid] != process.start:
                raise RuntimeError(f"root process {pid} was replaced")
            self._root_starts[pid] = process.start
        children: dict[int, list[int]] = {}
        for process in processes.values():
            children.setdefault(process.parent, []).append(process.pid)
        selected = set(self._roots)
        pending = list(self._roots)
        while pending:
            for child in children.get(pending.pop(), ()):
                if child not in selected:
                    selected.add(child)
                    pending.append(child)
        current = {(processes[pid].pid, processes[pid].start): processes[pid].cpu_ticks for pid in selected}
        now = time.monotonic()
        cpu = None
        if self._previous is not None:
            elapsed = now - self._previous_time
            if elapsed <= 0:
                raise RuntimeError("non-increasing monotonic clock")
            delta = 0
            for identity, ticks in current.items():
                previous = self._previous.get(identity, 0)
                if ticks < previous:
                    raise RuntimeError("process CPU counter decreased")
                delta += ticks - previous
            cpu = 100.0 * delta / self._ticks_per_second / elapsed
        self._previous, self._previous_time = current, now
        return ResourceSample(
            now, len(selected), sum(processes[pid].rss_bytes for pid in selected), cpu,
            _read_kib(Path("/proc/meminfo"), "MemAvailable"),
            {path: shutil.disk_usage(path).free for path in self._disk_limits},
        )

    def _latch(self, reason: str) -> None:
        with self._lock:
            if self._reason is None:
                self._reason = reason
                self._stop.set()

    def _observe(self) -> None:
        try:
            sample = self._sample()
            with self._lock:
                self._latest = sample
                self._sample_count += 1
                self._peak_rss = max(self._peak_rss, sample.tree_rss_bytes)
                self._min_host_memory = (sample.host_available_memory_bytes if self._min_host_memory is None
                                         else min(self._min_host_memory, sample.host_available_memory_bytes))
                for path, free in sample.disk_free_bytes.items():
                    self._min_disk[path] = min(self._min_disk.get(path, free), free)
                if sample.tree_cpu_percent_one_core is not None:
                    self._cpu_sum += sample.tree_cpu_percent_one_core
                    self._cpu_count += 1
                    self._cpu_peak = (sample.tree_cpu_percent_one_core if self._cpu_peak is None
                                      else max(self._cpu_peak, sample.tree_cpu_percent_one_core))
            if sample.host_available_memory_bytes < self._min_memory:
                self._latch("host available memory below limit")
            elif any(sample.disk_free_bytes[path] < limit for path, limit in self._disk_limits.items()):
                self._latch("disk free space below limit")
            elif self._max_rss is not None and sample.tree_rss_bytes > self._max_rss:
                self._latch("process tree RSS above limit")
            elif (self._max_cpu is not None and sample.tree_cpu_percent_one_core is not None
                  and sample.tree_cpu_percent_one_core > self._max_cpu):
                self._latch("process tree CPU above limit")
        except Exception as error:
            self._latch(f"resource sampling failed ({type(error).__name__})")

    def start(self) -> "ResourceSupervisor":
        if self._started:
            raise RuntimeError("resource supervisor cannot be restarted")
        self._started = True
        self._observe()
        self.check()
        self._thread = threading.Thread(target=self._watch, name="resource-supervisor", daemon=True)
        try:
            self._thread.start()
        except Exception as error:
            self._thread = None
            self._latch(f"resource watcher failed to start ({type(error).__name__})")
            self.check()
        return self

    def _watch(self) -> None:
        while not self._closed.wait(self._interval):
            self._observe()
            if self._stop.is_set():
                return

    def check(self) -> None:
        """Raise on a latched stop or if monitoring is not active."""
        with self._lock:
            if self._reason is not None:
                raise ResourceStop(self._reason)
            if self._stop.is_set():
                raise ResourceStop("stop requested")
            if not self._started or self._closed.is_set():
                raise RuntimeError("resource supervisor is not active")

    def close(self) -> None:
        self._closed.set()
        if self._thread is not None:
            self._thread.join()

    def __enter__(self) -> "ResourceSupervisor":
        return self.start()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

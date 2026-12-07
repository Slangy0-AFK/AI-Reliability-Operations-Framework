import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_reliability.qualification_journal import QualificationJournal
from ai_reliability.resource_supervisor import (
    ResourceSample, ResourceStop, ResourceSupervisor, _Process, _processes,
)


def sample(*, rss=100, cpu=None, memory=1000, disk=1000):
    return ResourceSample(1.0, 1, rss, cpu, memory, {".": disk})


class ResourceSupervisorTests(unittest.TestCase):
    def test_vanished_process_during_proc_read_does_not_stop_sampling(self):
        current = Path("/proc") / str(os.getpid())
        vanished = Path("/proc/999999999")
        stat = (current / "stat").read_text()

        def read(path, *args, **kwargs):
            if path == vanished / "stat":
                raise ProcessLookupError("process exited during read")
            if path == current / "stat":
                return stat
            raise AssertionError(f"unexpected path {path}")

        with patch.object(Path, "iterdir", return_value=iter((vanished, current))), \
             patch.object(Path, "read_text", autospec=True, side_effect=read):
            self.assertEqual(set(_processes()), {os.getpid()})

    def test_summary_covers_samples_between_actions(self):
        supervisor = ResourceSupervisor([1], disk_limits={".": 0})
        with patch.object(supervisor, "_sample", side_effect=[
            sample(rss=100, memory=1000, disk=900), sample(rss=250, cpu=50, memory=700, disk=800),
            sample(rss=120, cpu=150, memory=900, disk=850),
        ]):
            for _ in range(3):
                supervisor._observe()
        self.assertEqual(supervisor.summary(), {
            "sample_count": 3, "peak_tree_rss_bytes": 250,
            "mean_tree_cpu_percent_one_core": 100.0, "peak_tree_cpu_percent_one_core": 150,
            "min_host_available_memory_bytes": 700, "min_disk_free_bytes": {".": 800},
        })

    def test_tree_accounting_overlapping_roots_and_new_child(self):
        supervisor = ResourceSupervisor([10, 11], disk_limits={".": 0})
        first = {
            10: _Process(10, 1, 100, 100, 1000),
            11: _Process(11, 10, 101, 200, 2000),
            20: _Process(20, 1, 102, 300, 9000),
        }
        second = {
            10: _Process(10, 1, 100, 110, 1100),
            11: _Process(11, 10, 101, 220, 2100),
            12: _Process(12, 11, 103, 10, 300),
            20: first[20],
        }
        with patch("ai_reliability.resource_supervisor._processes", side_effect=[first, second]), \
             patch("ai_reliability.resource_supervisor.time.monotonic", side_effect=[1.0, 3.0]), \
             patch("ai_reliability.resource_supervisor._read_kib", return_value=5000), \
             patch("ai_reliability.resource_supervisor.shutil.disk_usage") as disk:
            disk.return_value.free = 4000
            a, b = supervisor._sample(), supervisor._sample()
        self.assertEqual((a.process_count, a.tree_rss_bytes, a.tree_cpu_percent_one_core), (2, 3000, None))
        self.assertEqual((b.process_count, b.tree_rss_bytes), (3, 3500))
        self.assertAlmostEqual(b.tree_cpu_percent_one_core, 100 * 40 / supervisor._ticks_per_second / 2)
        with self.assertRaises(TypeError):
            b.disk_free_bytes["."] = 0

    def test_preflight_guards_and_sampling_failure_latch(self):
        cases = [
            (sample(memory=99), {"min_available_memory_bytes": 100}, "memory"),
            (sample(disk=99), {"disk_limits": {".": 100}}, "disk"),
            (sample(rss=101), {"max_tree_rss_bytes": 100}, "RSS"),
            (OSError("private detail"), {}, "sampling failed"),
        ]
        for result, options, reason in cases:
            with self.subTest(reason=reason):
                options = {"disk_limits": {".": 0}, **options}
                supervisor = ResourceSupervisor([1], **options)
                with patch.object(supervisor, "_sample", side_effect=[result]):
                    with self.assertRaisesRegex(ResourceStop, reason):
                        supervisor.start()
                self.assertTrue(supervisor.stop_event.is_set())
                with self.assertRaises(ResourceStop):
                    supervisor.check()
                supervisor.close()

    def test_watcher_stops_between_journal_actions_and_finishes_inflight(self):
        supervisor = ResourceSupervisor([1], disk_limits={".": 0},
                                        max_tree_cpu_percent_one_core=100, interval_seconds=0.1)
        operation_started = threading.Event()

        def subsequent_sample():
            if not operation_started.wait(2):
                raise RuntimeError("operation did not start")
            return sample(cpu=101)

        with tempfile.TemporaryDirectory(dir=".") as directory:
            journal = QualificationJournal(Path(directory) / "journal.sqlite3", "run", {})
            with patch.object(supervisor, "_sample",
                              side_effect=lambda: sample() if not operation_started.is_set() else subsequent_sample()):
                with supervisor:
                    def operation():
                        operation_started.set()
                        self.assertTrue(supervisor.stop_event.wait(2))
                        return "completed"
                    supervisor.check()
                    self.assertEqual(journal.run_step(1, "framework", "test", "work", {}, operation), "completed")
                    with self.assertRaisesRegex(ResourceStop, "CPU"):
                        supervisor.check()
            self.assertEqual(journal.verify()["completed_step"], 1)
            self.assertFalse(supervisor._thread.is_alive())
        with self.assertRaises(RuntimeError):
            supervisor.start()

    def test_watcher_failure_and_thread_start_failure_stop_work(self):
        supervisor = ResourceSupervisor([1], disk_limits={".": 0}, interval_seconds=0.1)
        with patch.object(supervisor, "_sample", side_effect=[sample(), OSError("private detail")]):
            with supervisor:
                self.assertTrue(supervisor.stop_event.wait(2))
                with self.assertRaisesRegex(ResourceStop, r"sampling failed \(OSError\)"):
                    supervisor.check()
        supervisor = ResourceSupervisor([1], disk_limits={".": 0})
        with patch.object(supervisor, "_sample", return_value=sample()), \
             patch("ai_reliability.resource_supervisor.threading.Thread.start", side_effect=RuntimeError("failed")):
            with self.assertRaisesRegex(ResourceStop, "watcher failed to start"):
                supervisor.start()
        self.assertTrue(supervisor.stop_event.is_set())
        supervisor.close()

    def test_disappearing_or_reused_root_fails_closed(self):
        supervisor = ResourceSupervisor([10], disk_limits={".": 0})
        first = {10: _Process(10, 1, 100, 10, 100)}
        for next_processes in ({}, {10: _Process(10, 1, 101, 1, 100)}):
            supervisor._root_starts.clear()
            with patch("ai_reliability.resource_supervisor._processes", side_effect=[first, next_processes]), \
                 patch("ai_reliability.resource_supervisor._read_kib", return_value=100), \
                 patch("ai_reliability.resource_supervisor.shutil.disk_usage") as disk:
                disk.return_value.free = 100
                supervisor._sample()
                with self.assertRaises(RuntimeError):
                    supervisor._sample()

    def test_decreasing_cpu_counter_fails_closed(self):
        supervisor = ResourceSupervisor([10], disk_limits={".": 0})
        snapshots = [
            {10: _Process(10, 1, 100, 10, 100)},
            {10: _Process(10, 1, 100, 9, 100)},
        ]
        with patch("ai_reliability.resource_supervisor._processes", side_effect=snapshots), \
             patch("ai_reliability.resource_supervisor.time.monotonic", side_effect=[1, 2]), \
             patch("ai_reliability.resource_supervisor._read_kib", return_value=100), \
             patch("ai_reliability.resource_supervisor.shutil.disk_usage") as disk:
            disk.return_value.free = 100
            supervisor._observe()
            supervisor._observe()
        with self.assertRaisesRegex(ResourceStop, "sampling failed"):
            supervisor.check()

    def test_real_child_is_monitored_and_closed_without_signals(self):
        child = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.read()"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            with ResourceSupervisor([os.getpid()], disk_limits={".": 0}, interval_seconds=0.1) as supervisor:
                supervisor.check()
                self.assertGreaterEqual(supervisor.latest_sample.process_count, 2)
                self.assertGreater(supervisor.latest_sample.tree_rss_bytes, 0)
            self.assertIsNone(child.poll())
        finally:
            child.communicate(timeout=3)

    def test_invalid_configuration_and_inactive_check(self):
        for kwargs in (
            {"root_pids": [], "disk_limits": {".": 0}},
            {"root_pids": [True], "disk_limits": {".": 0}},
            {"root_pids": [1], "disk_limits": {}},
            {"root_pids": [1], "disk_limits": {".": -1}},
            {"root_pids": [1], "disk_limits": {".": 0}, "interval_seconds": float("nan")},
            {"root_pids": [1], "disk_limits": {".": 0}, "interval_seconds": 0.01},
            {"root_pids": [1], "disk_limits": {".": 0}, "max_tree_cpu_percent_one_core": 0},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ResourceSupervisor(**kwargs)
        supervisor = ResourceSupervisor([1], disk_limits={".": 0})
        with self.assertRaises(RuntimeError):
            supervisor.check()
        supervisor.close()
        with self.assertRaises(RuntimeError):
            supervisor.check()


if __name__ == "__main__":
    unittest.main()

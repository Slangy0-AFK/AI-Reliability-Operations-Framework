#!/usr/bin/env python3
"""Compare equivalent ordered memory writes with and without atomic batching."""

import argparse
import json
import resource
import statistics
import tempfile
import time
from pathlib import Path

from ai_reliability import Actor, FrameworkConfig, ReliabilityFramework


def benchmark(count: int, rounds: int, root: Path) -> dict:
    if count < 1 or rounds < 1:
        raise ValueError("count and rounds must be positive")
    actor = Actor("batch-benchmark")
    entries = [(f"record-{i % 251:04d}", f"value-{i:08d}", "benchmark") for i in range(count)]
    expected = {key: value for key, value, _ in entries}
    samples = {"baseline": [], "batch": []}
    for round_index in range(rounds):
        order = ("baseline", "batch") if round_index % 2 == 0 else ("batch", "baseline")
        observed = {}
        for mode in order:
            framework = ReliabilityFramework(FrameworkConfig(
                data_dir=root / f"{round_index}-{mode}", retention_days=None,
                allowed_tools=frozenset({"memory.write"}),
            ))
            cpu_start, start = time.process_time(), time.perf_counter()
            if mode == "baseline":
                records = [framework.memory.put(key, value, source, actor=actor)
                           for key, value, source in entries]
            else:
                records = framework.memory.put_many(entries, actor=actor)
            elapsed = time.perf_counter() - start
            cpu = time.process_time() - cpu_start
            observed[mode] = [(r.key, r.value, r.source, r.kind, r.version) for r in records]
            for key, value in expected.items():
                final = framework.memory.get(key)
                if final is None or final.value != value:
                    raise AssertionError(f"persisted result mismatch for {key}")
            data_dir = root / f"{round_index}-{mode}"
            with (data_dir / "audit.jsonl").open() as audit:
                decisions = [json.loads(line) for line in audit]
            if len(decisions) != count or any(
                item["action"] != "policy.decision"
                or item["details"]["tool"] != "memory.write"
                or item["details"]["decision"] != "Allowed by configured policy"
                for item in decisions
            ):
                raise AssertionError(f"unexpected authorization audit for {mode}")
            samples[mode].append({
                "wall_seconds": elapsed, "process_cpu_seconds": cpu,
                "memory_database_bytes": (data_dir / "memory.sqlite3").stat().st_size,
                "audit_log_bytes": (data_dir / "audit.jsonl").stat().st_size,
            })
        if observed["baseline"] != observed["batch"]:
            raise AssertionError("baseline and batch returned different records or versions")
    baseline = statistics.median(sample["wall_seconds"] for sample in samples["baseline"])
    batch = statistics.median(sample["wall_seconds"] for sample in samples["batch"])
    if batch <= 0 or baseline <= 0:
        raise ValueError("timer resolution is insufficient")
    return {
        "records_per_round": count, "rounds": rounds,
        "baseline_median_seconds": baseline, "batch_median_seconds": batch,
        "baseline_records_per_second": count / baseline,
        "batch_records_per_second": count / batch, "speedup": baseline / batch,
        "samples": samples, "process_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "correctness": "ordered records, versions, final values and per-write authorization audit counts match",
        "boundary": "framework memory writes only; setup and post-write validation excluded",
        "limitations": "batch is atomic while individual writes commit separately; not an ecosystem benchmark",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=int, default=1000)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="memory-batch-benchmark-") as directory:
        result = benchmark(args.records, args.rounds, Path(directory))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

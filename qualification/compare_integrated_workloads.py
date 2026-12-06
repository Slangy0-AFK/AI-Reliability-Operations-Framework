#!/usr/bin/env python3
"""Compare two authenticated, complete 300K live-model workload measurements."""

import argparse
import hashlib
import json
import math
import sqlite3
from pathlib import Path
from uuid import UUID

from ai_reliability.memory import MemoryStore
from ai_reliability.qualification_journal import QualificationJournal
from qualification.grounded_questions import grounded_300k_plan
from qualification.run_integrated_memory import read_checkpoint_key

TOTAL = 300_000


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _segments(memory: MemoryStore, run_id: str) -> list[dict]:
    prefix = f"qualification:{run_id}:measurement:"
    with sqlite3.connect(memory.path) as db:
        names = [row[0] for row in db.execute(
            "SELECT name FROM checkpoints WHERE substr(name, 1, ?) = ?", (len(prefix), prefix)
        )]
    starts = {name[:-6] for name in names if name.endswith(":start")}
    ends = {name[:-4] for name in names if name.endswith(":end")}
    if not starts or starts != ends or len(names) != 2 * len(starts):
        raise ValueError("measurement segments are incomplete or have unexpected checkpoint names")
    segments = []
    for base in starts:
        segment_id = base[len(prefix):]
        if str(UUID(segment_id)) != segment_id:
            raise ValueError("invalid measurement segment ID")
        start, end = memory.restore(base + ":start"), memory.restore(base + ":end")
        if not isinstance(start, dict) or not isinstance(end, dict):
            raise ValueError("measurement checkpoints are missing")
        if any(start.get(field) != end.get(field) for field in (
            "run_id", "segment_id", "started_at", "start_step", "start_head_hash",
            "monotonic_start_seconds", "machine", "run_config", "measurement_controls",
            "state_storage_start_bytes", "preflight_checkpoint",
        )) or start.get("run_id") != run_id or start.get("segment_id") != segment_id:
            raise ValueError("measurement start and end checkpoints do not match")
        begin, finish = end.get("monotonic_start_seconds"), end.get("monotonic_end_seconds")
        if (type(begin) not in (int, float) or type(finish) not in (int, float)
                or not math.isfinite(begin) or not math.isfinite(finish) or finish <= begin
                or end.get("wall_seconds") != finish - begin):
            raise ValueError("invalid measurement monotonic timing")
        if end.get("status") not in ("returned", "exception"):
            raise ValueError("invalid measurement segment status")
        if (not isinstance(end.get("machine"), dict) or not end["machine"].get("boot_id")
                or not isinstance(end.get("run_config"), dict)
                or not isinstance(end.get("measurement_controls"), dict)
                or not isinstance(end.get("resources"), dict)
                or type(end["resources"].get("sample_count")) is not int
                or end["resources"]["sample_count"] < 1
                or type(end.get("state_storage_start_bytes")) is not int
                or type(end.get("state_storage_end_bytes")) is not int
                or end["state_storage_start_bytes"] < 0 or end["state_storage_end_bytes"] < 0):
            raise ValueError("measurement segment lacks host, controls or resource samples")
        segments.append(end)
    segments.sort(key=lambda item: item["monotonic_start_seconds"])
    previous_step, previous_head, previous_time = 0, "0" * 64, None
    for segment in segments:
        if (segment.get("start_step") != previous_step or segment.get("start_head_hash") != previous_head
                or type(segment.get("end_step")) is not int or segment["end_step"] < previous_step
                or (previous_time is not None and segment["monotonic_start_seconds"] < previous_time)
                or segment["machine"] != segments[0]["machine"]
                or segment["run_config"] != segments[0]["run_config"]
                or segment["measurement_controls"] != segments[0]["measurement_controls"]):
            raise ValueError("measurement segments overlap, have gaps or changed configuration")
        previous_step, previous_head = segment["end_step"], segment["end_head_hash"]
        previous_time = segment["monotonic_end_seconds"]
    if previous_step != TOTAL or segments[-1]["status"] != "returned":
        raise ValueError("measurement does not cover a successfully completed 300K workload")
    return segments


def _read_run(state_dir: Path, output_path: Path, key: bytes) -> dict:
    if not (state_dir / "memory.sqlite3").is_file() or not (state_dir / "journal.sqlite3").is_file():
        raise ValueError("workload memory and journal databases must exist")
    with output_path.open("rb") as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("workload output exceeds 16 MiB")
    output = json.loads(raw)
    if not isinstance(output, dict) or not isinstance(output.get("run_id"), str):
        raise ValueError("invalid workload output")
    run_id = output["run_id"]
    memory = MemoryStore(state_dir / "memory.sqlite3", retention_days=None, checkpoint_authentication_key=key)
    segments = _segments(memory, run_id)
    final = segments[-1]
    config = final["run_config"]
    controls = final["measurement_controls"]
    plan, categories = grounded_300k_plan()
    if (not isinstance(config, dict) or not isinstance(controls, dict)
            or controls.get("full_audit") is not True or controls.get("verify_grounded") is not True
            or config.get("require_backend_execution") is not True
            or config.get("require_retrieval_evidence") is not True
            or config.get("require_model_evidence") is not True
            or config.get("event_schema_version") != 1
            or config.get("steps") != 299_910 or config.get("synthetic_dataset") != "structured"
            or config.get("retrieval_plan") != [list(item) for item in plan]
            or config.get("retrieval_categories") != list(categories)
            or not config.get("integration_audit_identity")
            or not isinstance(config.get("stability_identity"), str) or not config["stability_identity"]):
        raise ValueError("measurement lacks required live retrieval or full audit controls")
    journal = QualificationJournal(state_dir / "journal.sqlite3", run_id, config, authentication_key=key)
    state = journal.verify()
    if (state["completed_step"] != TOTAL or state["head_hash"] != final["end_head_hash"]
            or output.get("measurement_segment") != final or output.get("complete") is not True
            or output.get("completed_step") != TOTAL or output.get("head_hash") != state["head_hash"]
            or output.get("all_journaled_actions_passed") is not True
            or output.get("recovered_failed_actions") != 0):
        raise ValueError("journal or output does not match the successful measurement")
    report = output.get("grounded_retrieval_report")
    if not isinstance(report, dict) or _digest(report) != final.get("grounded_report_sha256"):
        raise ValueError("grounded retrieval report does not match the authenticated measurement")
    if (report.get("run_id") != run_id or report.get("completed_step") != TOTAL
            or report.get("head_hash") != state["head_hash"]
            or report.get("complete") is not True):
        raise ValueError("retrieval report does not match the completed journal")
    for segment in segments:
        name = segment.get("preflight_checkpoint")
        if not isinstance(name, str) or not name.startswith(f"qualification:{run_id}:stability:"):
            raise ValueError("authenticated Stability preflight evidence is missing")
        stability = memory.restore(name)
        if (not isinstance(stability, dict) or stability.get("run_id") != run_id
                or stability.get("status") != "PASS" or stability.get("advice_applied") is not False
                or not isinstance(stability.get("toolkit_script_sha256"), str)
                or not config["stability_identity"].endswith(":" + stability["toolkit_script_sha256"])):
            raise ValueError("authenticated Stability preflight evidence is inconsistent")
    stability_output = output.get("stability_preflight")
    if (not isinstance(stability_output, dict)
            or stability_output.get("checkpoint") != segments[-1]["preflight_checkpoint"]
            or memory.restore(stability_output["checkpoint"])
            != {k: v for k, v in stability_output.items() if k != "checkpoint"}):
        raise ValueError("final Stability preflight output does not match its checkpoint")
    audit = final.get("mathmesh_full_audit")
    if (not isinstance(audit, dict) or audit.get("status") != "PASS"
            or not isinstance(audit.get("response"), dict)
            or audit["response"].get("scope") != "full_snapshot"
            or audit["response"].get("ok") is not True
            or not isinstance(audit["response"].get("integrationRun"), dict)
            or audit["response"]["integrationRun"].get("runId") != run_id
            or audit["response"]["integrationRun"].get("count") != TOTAL):
        raise ValueError("complete run-specific MathMesh audit evidence is required")
    return {"segments": segments, "config": config, "report": report, "journal": journal.path,
            "elapsed": final["monotonic_end_seconds"] - segments[0]["monotonic_start_seconds"]}


def _compare_retrievals(baseline: dict, optimized: dict) -> int:
    plan, categories = grounded_300k_plan()
    left, right = baseline.get("retrievals"), optimized.get("retrievals")
    if not isinstance(left, list) or not isinstance(right, list) or len(left) != len(plan) or len(right) != len(plan):
        raise ValueError("both reports must contain every planned retrieval")
    for (action, distance), category, before, after in zip(plan, categories, left, right):
        distance_kind = ("anchor" if category in {"negative-control", "updated-fact", "conflicting-fact"}
                         else "target")
        for item, mode in ((before, "replay-equivalent"), (after, "cached")):
            if (not isinstance(item, dict) or item.get("action") != action or item.get("distance_actions") != distance
                    or item.get("category") != category or item.get("distance_kind") != distance_kind
                    or item.get("outcome") != "correct"
                    or item.get("released") is not True or item.get("recovered_from_audit") is True
                    or item.get("execution") != {"retrieval": "backend", "generation": "backend"}
                    or (category == "conflicting-fact" and item.get("conflict_sources_verified") is not True)):
                raise ValueError(f"retrieval {action} lacks correct live results")
            model, retrieval = item.get("model_execution"), item.get("retrieval_evidence")
            if (not isinstance(model, dict) or model.get("backend") != "zeta-pretrained"
                    or model.get("decode_mode") != mode or not isinstance(retrieval, dict)
                    or not isinstance(retrieval.get("chunk_sha256"), list)):
                raise ValueError(f"retrieval {action} lacks required model or source evidence")
            for value in (model.get("model_execution_seconds"), item.get("retrieval_latency_seconds")):
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    raise ValueError(f"retrieval {action} lacks valid live timing")
            if category == "negative-control":
                if (item.get("expected") != [] or item.get("answer") != "I cannot answer from the supplied sources."
                        or retrieval["chunk_sha256"]):
                    raise ValueError(f"negative control {action} produced a false retrieval or answer")
            elif (not isinstance(item.get("expected"), list) or item.get("answer") not in item["expected"]
                  or retrieval.get("content_recall") != 1):
                raise ValueError(f"retrieval {action} does not match all required stored sources")
        for field in ("query", "expected", "answer", "category", "distance_kind"):
            if before.get(field) != after.get(field):
                raise ValueError(f"retrieval {action} differs between workloads")
        if before["retrieval_evidence"]["chunk_sha256"] != after["retrieval_evidence"]["chunk_sha256"]:
            raise ValueError(f"retrieval {action} used different sources")
        for field in ("backend", "model_id", "model_revision", "tokenizer_id", "tokenizer_revision",
                      "zeta_revision", "precision", "input_tokens", "output_tokens"):
            if before["model_execution"].get(field) != after["model_execution"].get(field):
                raise ValueError(f"retrieval {action} used different model inputs or provenance")
    return len(plan)


def _compare_journals(left: Path, right: Path, left_id: str, right_id: str) -> None:
    with sqlite3.connect(left) as a, sqlite3.connect(right) as b:
        sql = "SELECT step, payload FROM qualification_actions WHERE run_id=? ORDER BY step"
        rows_a, rows_b = a.execute(sql, (left_id,)), b.execute(sql, (right_id,))
        count = 0
        for (step_a, raw_a), (step_b, raw_b) in zip(rows_a, rows_b):
            count += 1
            before, after = json.loads(raw_a), json.loads(raw_b)
            if step_a != count or step_b != count:
                raise ValueError("journal steps differ")
            for field in ("repository", "component", "action", "integration", "input_sha256", "status"):
                if before.get(field) != after.get(field) or (field == "status" and before.get(field) != "PASS"):
                    raise ValueError(f"journal action {count} differs or failed")
            if before["action"] == "write" and before.get("output_sha256") != after.get("output_sha256"):
                raise ValueError(f"memory write {count} returned different results")
        if count != TOTAL:
            raise ValueError("journals do not contain the full workload")


def compare(baseline: dict, optimized: dict) -> dict:
    left, right = baseline["segments"], optimized["segments"]
    if left[0]["machine"] != right[0]["machine"]:
        raise ValueError("measurements do not use the same host, affinity, storage and thread settings")
    if left[0]["measurement_controls"] != right[0]["measurement_controls"]:
        raise ValueError("measurement and resource controls differ")
    def comparable_config(config: dict) -> dict:
        return {key: value for key, value in config.items()
                if key not in {"service_identity", "integration_audit_identity"}}
    if comparable_config(baseline["config"]) != comparable_config(optimized["config"]):
        raise ValueError("workload configurations differ")
    if [(s["start_step"], s["end_step"], s["status"], s["error_type"]) for s in left] != [
        (s["start_step"], s["end_step"], s["status"], s["error_type"]) for s in right
    ]:
        raise ValueError("checkpoint and interruption boundaries differ")
    queries = _compare_retrievals(baseline["report"], optimized["report"])
    _compare_journals(baseline["journal"], optimized["journal"],
                      baseline["report"]["run_id"], optimized["report"]["run_id"])
    baseline_rate, optimized_rate = TOTAL / baseline["elapsed"], TOTAL / optimized["elapsed"]
    speedup = optimized_rate / baseline_rate
    def timing(run: dict) -> dict:
        queries = run["report"]["retrievals"]
        latencies = sorted(item["retrieval_latency_seconds"] for item in queries)
        return {
            "retrieval_mean_seconds": sum(latencies) / len(latencies),
            "retrieval_p50_seconds": latencies[math.ceil(0.50 * len(latencies)) - 1],
            "retrieval_p95_seconds": latencies[math.ceil(0.95 * len(latencies)) - 1],
            "retrieval_p99_seconds": latencies[math.ceil(0.99 * len(latencies)) - 1],
            "backend_reported_model_seconds": sum(item["model_execution"]["model_execution_seconds"]
                                                  for item in queries),
            "retrieval_queries_per_workload_second": len(queries) / run["elapsed"],
            "framework_sqlite_start_bytes": run["segments"][0]["state_storage_start_bytes"],
            "framework_sqlite_end_bytes": run["segments"][-1]["state_storage_end_bytes"],
            "segment_resource_summaries": [item["resources"] for item in run["segments"]],
        }
    return {
        "operations": TOTAL, "verified_live_queries": queries,
        "baseline_wall_seconds": baseline["elapsed"], "optimized_wall_seconds": optimized["elapsed"],
        "baseline_operations_per_second": baseline_rate, "optimized_operations_per_second": optimized_rate,
        "baseline_measurements": timing(baseline), "optimized_measurements": timing(optimized),
        "candidate_speedup": speedup, "target_20x_achieved": None, "qualification_status": "BLOCKED",
        "wall_scope": "first measured segment start through final segment end, including restart downtime",
        "limitations": "candidate comparison only: model provenance is backend-reported; service PID ownership and "
                       "full-system environment equivalence are not independently attested; full-snapshot rollback "
                       "requires an independent anchor",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for side in ("baseline", "optimized"):
        parser.add_argument(f"--{side}-state", type=Path, required=True)
        parser.add_argument(f"--{side}-output", type=Path, required=True)
        parser.add_argument(f"--{side}-key-file", type=Path, required=True)
    args = parser.parse_args()
    baseline = _read_run(args.baseline_state, args.baseline_output, read_checkpoint_key(args.baseline_key_file))
    optimized = _read_run(args.optimized_state, args.optimized_output, read_checkpoint_key(args.optimized_key_file))
    print(json.dumps(compare(baseline, optimized), indent=2))


if __name__ == "__main__":
    main()

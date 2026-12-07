#!/usr/bin/env python3
"""Compare complete authenticated external-memory qualification measurements."""

import argparse
import json
import math
from pathlib import Path

from ai_reliability.memory import MemoryStore
from ai_reliability.qualification_journal import QualificationJournal
from qualification.compare_integrated_workloads import TOTAL, _compare_journals, _digest, _segments
from qualification.grounded_questions import grounded_300k_plan
from qualification.run_integrated_memory import read_checkpoint_key


def read_run(state: Path, output_path: Path, key: bytes) -> dict:
    if not (state / "memory.sqlite3").is_file() or not (state / "journal.sqlite3").is_file():
        raise ValueError("workload memory and journal databases must exist")
    with output_path.open("rb") as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("workload output exceeds 16 MiB")
    output = json.loads(raw)
    if not isinstance(output, dict) or not isinstance(output.get("run_id"), str):
        raise ValueError("invalid workload output")
    run_id = output["run_id"]
    memory = MemoryStore(state / "memory.sqlite3", retention_days=None, checkpoint_authentication_key=key)
    segments = _segments(memory, run_id)
    final = segments[-1]
    config, controls = final["run_config"], final["measurement_controls"]
    plan, categories = grounded_300k_plan()
    if (controls.get("full_audit") is not True or controls.get("verify_grounded") is not True
            or config.get("require_backend_execution") is not True
            or config.get("require_retrieval_evidence") is not True
            or config.get("require_model_evidence") is True
            or config.get("event_schema_version") != 1
            or config.get("steps") != 299_910 or config.get("synthetic_dataset") != "structured"
            or config.get("retrieval_plan") != [list(item) for item in plan]
            or config.get("retrieval_categories") != list(categories)
            or not config.get("integration_audit_identity") or not config.get("stability_identity")):
        raise ValueError("measurement lacks required external-memory controls")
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
    journal = QualificationJournal(state / "journal.sqlite3", run_id, config, authentication_key=key)
    verified = journal.verify()
    if (verified["completed_step"] != TOTAL or verified["head_hash"] != final["end_head_hash"]
            or output.get("measurement_segment") != final or output.get("complete") is not True
            or output.get("completed_step") != TOTAL
            or output.get("head_hash") != verified["head_hash"]
            or output.get("all_journaled_actions_passed") is not True
            or output.get("recovered_failed_actions") != 0):
        raise ValueError("journal or output does not match the successful measurement")
    report = output.get("grounded_retrieval_report")
    if (not isinstance(report, dict) or _digest(report) != final.get("grounded_report_sha256")
            or report.get("run_id") != run_id or report.get("head_hash") != verified["head_hash"]
            or report.get("completed_step") != TOTAL or report.get("complete") is not True):
        raise ValueError("grounded report does not match the authenticated measurement")
    audit = final.get("mathmesh_full_audit")
    response = audit.get("response") if isinstance(audit, dict) else None
    if (not isinstance(audit, dict) or audit.get("status") != "PASS" or not isinstance(response, dict)
            or response.get("scope") != "full_snapshot" or response.get("ok") is not True
            or not isinstance(response.get("integrationRun"), dict)
            or response["integrationRun"].get("runId") != run_id
            or response["integrationRun"].get("count") != TOTAL):
        raise ValueError("complete run-specific MathMesh audit evidence is required")
    return {
        "segments": segments, "config": config, "report": report, "journal": journal.path,
        "elapsed": final["monotonic_end_seconds"] - segments[0]["monotonic_start_seconds"],
    }


def compare(baseline: dict, optimized: dict) -> dict:
    left, right = baseline["segments"], optimized["segments"]
    if left[0]["machine"] != right[0]["machine"]:
        raise ValueError("measurements do not use the same host, affinity, storage and thread settings")
    if left[0]["measurement_controls"] != right[0]["measurement_controls"]:
        raise ValueError("measurement and resource controls differ")
    def comparable(config: dict) -> dict:
        return {key: value for key, value in config.items()
                if key not in {"service_identity", "integration_audit_identity"}}
    if comparable(baseline["config"]) != comparable(optimized["config"]):
        raise ValueError("workload configurations differ")
    matching_boundaries = [(s["start_step"], s["end_step"], s["status"], s["error_type"]) for s in left] == [
        (s["start_step"], s["end_step"], s["status"], s["error_type"]) for s in right
    ]
    plan, categories = grounded_300k_plan()
    before, after = baseline["report"].get("retrievals"), optimized["report"].get("retrievals")
    if not isinstance(before, list) or not isinstance(after, list) or len(before) != len(plan) or len(after) != len(plan):
        raise ValueError("both reports must contain every planned retrieval")
    correctness = True
    for (action, distance), category, a, b in zip(plan, categories, before, after):
        for item in (a, b):
            if (not isinstance(item, dict) or item.get("action") != action
                    or item.get("distance_actions") != distance or item.get("category") != category
                    or item.get("recovered_from_audit") is True
                    or item.get("execution") != {"retrieval": "backend", "generation": "backend"}
                    or not isinstance(item.get("retrieval_evidence"), dict)):
                raise ValueError(f"retrieval {action} lacks live external-memory evidence")
            latency = item.get("retrieval_latency_seconds")
            if type(latency) not in (int, float) or not math.isfinite(latency) or latency < 0:
                raise ValueError(f"retrieval {action} lacks valid request latency")
            if (item.get("outcome") != "correct"
                    or (category == "conflicting-fact" and item.get("conflict_sources_verified") is not True)
                    or (category != "negative-control"
                        and (item["retrieval_evidence"].get("content_recall") != 1
                             or item.get("released") is not True
                             or item.get("answer") not in item.get("expected", [])))
                    or (category == "negative-control"
                        and (item.get("released") is not True
                             or item.get("answer") != "I cannot answer from the supplied sources."
                             or item["retrieval_evidence"].get("chunk_sha256") != []))):
                correctness = False
        if any(a.get(field) != b.get(field) for field in ("query", "expected", "category", "distance_kind")):
            raise ValueError(f"retrieval {action} differs between workloads")
        baseline_precision = a["retrieval_evidence"].get("content_precision")
        optimized_precision = b["retrieval_evidence"].get("content_precision")
        if (baseline_precision is not None
                and (optimized_precision is None or optimized_precision < baseline_precision)):
            correctness = False
    _compare_journals(baseline["journal"], optimized["journal"],
                      baseline["report"]["run_id"], optimized["report"]["run_id"])
    baseline_rate, optimized_rate = TOTAL / baseline["elapsed"], TOTAL / optimized["elapsed"]
    speedup = optimized_rate / baseline_rate
    def timing(items: list[dict], elapsed: float) -> dict:
        latencies = sorted(item["retrieval_latency_seconds"] for item in items)
        return {
            "retrieval_mean_seconds": sum(latencies) / len(latencies),
            "retrieval_p50_seconds": latencies[math.ceil(0.50 * len(latencies)) - 1],
            "retrieval_p95_seconds": latencies[math.ceil(0.95 * len(latencies)) - 1],
            "retrieval_p99_seconds": latencies[math.ceil(0.99 * len(latencies)) - 1],
            "queries_per_workload_second": len(latencies) / elapsed,
        }
    return {
        "operations_per_run": TOTAL, "retrievals_per_run": len(plan),
        "baseline_wall_seconds": baseline["elapsed"], "optimized_wall_seconds": optimized["elapsed"],
        "baseline_operations_per_second": baseline_rate, "optimized_operations_per_second": optimized_rate,
        "speedup": speedup, "correctness_requirements_passed": correctness,
        "matching_checkpoint_and_interruption_boundaries": matching_boundaries,
        "comparison_status": "COMPARABLE_CANDIDATE" if matching_boundaries else "BLOCKED",
        "target_20x_achieved": (speedup >= 20 and correctness) if matching_boundaries else None,
        "baseline_retrieval_timing": timing(before, baseline["elapsed"]),
        "optimized_retrieval_timing": timing(after, optimized["elapsed"]),
        "baseline_groups": baseline["report"]["groups"], "optimized_groups": optimized["report"]["groups"],
        "baseline_segments": [{key: segment.get(key) for key in
                               ("start_step", "end_step", "status", "error_type", "wall_seconds")}
                              for segment in left],
        "optimized_segments": [{key: segment.get(key) for key in
                                ("start_step", "end_step", "status", "error_type", "wall_seconds")}
                               for segment in right],
        "baseline_resources": [s["resources"] for s in left],
        "optimized_resources": [s["resources"] for s in right],
        "baseline_storage_bytes": [left[0]["state_storage_start_bytes"], left[-1]["state_storage_end_bytes"]],
        "optimized_storage_bytes": [right[0]["state_storage_start_bytes"], right[-1]["state_storage_end_bytes"]],
        "wall_scope": "first segment start through final segment end, including restart downtime",
        "scope": "structured extractive external-memory retrieval, not model inference or model context",
        "limitations": "service provenance and environment equivalence are not independently attested; "
                       "full-snapshot rollback requires an independent monotonic anchor; differing interruption "
                       "boundaries prevent a fair 20x qualification",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for side in ("baseline", "optimized"):
        parser.add_argument(f"--{side}-state", type=Path, required=True)
        parser.add_argument(f"--{side}-output", type=Path, required=True)
        parser.add_argument(f"--{side}-key-file", type=Path, required=True)
    args = parser.parse_args()
    baseline = read_run(args.baseline_state, args.baseline_output, read_checkpoint_key(args.baseline_key_file))
    optimized = read_run(args.optimized_state, args.optimized_output, read_checkpoint_key(args.optimized_key_file))
    print(json.dumps(compare(baseline, optimized), indent=2))


if __name__ == "__main__":
    main()

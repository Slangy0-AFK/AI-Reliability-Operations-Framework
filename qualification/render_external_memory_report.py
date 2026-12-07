#!/usr/bin/env python3
"""Render completed external-memory comparison evidence as a Markdown report."""

import argparse
import json
import shlex
import sys
from pathlib import Path


def _read(path: Path) -> dict:
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise ValueError(f"{path} does not contain a JSON object")
    return value


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render(comparison: dict, baseline: dict, indexed: dict, root: Path) -> str:
    runs = (("Baseline", "baseline", baseline), ("Indexed", "indexed", indexed))
    target = comparison["target_20x_achieved"]
    target_status = "BLOCKED" if target is None else ("PASS" if target else "FAIL")
    lines = [
        "# External-memory 300,000-action qualification",
        "",
        "This is structured, extractive external-memory retrieval, not model inference or a 300K-token context.",
        "Each run includes 299,910 persistent writes and 90 governed retrievals.",
        "",
        "## Full-workload throughput",
        "",
        f"- Baseline: {comparison['baseline_wall_seconds']:.3f} s, "
        f"{comparison['baseline_operations_per_second']:.6f} actions/s.",
        f"- Indexed: {comparison['optimized_wall_seconds']:.3f} s, "
        f"{comparison['optimized_operations_per_second']:.6f} actions/s.",
        f"- Measured speedup: {comparison['speedup']:.6f}×; "
        f"20× with correctness: {target_status}.",
        f"- Matching checkpoint and interruption boundaries: "
        f"{comparison['matching_checkpoint_and_interruption_boundaries']}.",
        f"- Both runs satisfy the comparison correctness requirements: {comparison['correctness_requirements_passed']}.",
        f"- Measurement boundary: {comparison['wall_scope']}.",
        f"- Limitations: {comparison['limitations']}.",
        "",
        "## Resources and retrieval latency",
        "",
    ]
    for label, side, output in runs:
        key = "baseline" if side == "baseline" else "optimized"
        resources = comparison[f"{key}_resources"]
        timing = comparison[f"{key}_retrieval_timing"]
        samples_path = root / side / "storage-samples.jsonl"
        samples = [json.loads(line) for line in samples_path.read_text().splitlines()]
        volumes = [s["postgresql_volume_bytes"] for s in samples if "postgresql_volume_bytes" in s]
        if not samples or not volumes:
            raise ValueError(f"{side} lacks sampled storage evidence")
        lines.extend([
            f"### {label}",
            f"- Completed actions: {output['completed_step']}; journal head: `{output['head_hash']}`.",
            f"- Peak sampled process-tree RSS: {max(r['peak_tree_rss_bytes'] for r in resources)} bytes.",
            f"- Segment mean CPU, percent of one core: "
            f"{[r['mean_tree_cpu_percent_one_core'] for r in resources]}; "
            f"peak sampled CPU: {max(r['peak_tree_cpu_percent_one_core'] for r in resources)}%.",
            f"- Minimum sampled available host memory: "
            f"{min(r['min_host_available_memory_bytes'] for r in resources)} bytes.",
            f"- Sampled SQLite size: {samples[0]['sqlite_bytes']} to {samples[-1]['sqlite_bytes']} bytes; "
            f"peak PostgreSQL volume size: {max(volumes)} bytes.",
            f"- Client retrieval latency mean/p50/p95/p99: {timing['retrieval_mean_seconds']:.6f}/"
            f"{timing['retrieval_p50_seconds']:.6f}/{timing['retrieval_p95_seconds']:.6f}/"
            f"{timing['retrieval_p99_seconds']:.6f} s; "
            f"{timing['queries_per_workload_second']:.6f} queries per workload second.",
            "- Resource and storage figures are sampled and can miss transient peaks; RSS may double-count shared pages.",
            "",
        ])
    lines.extend(["## Accuracy by category and operation distance", "",
                  "| Run | Category | Distance | Kind | Queries | Correct | Source-validated | Incorrect | "
                  "Outdated | Missing | False | "
                  "Missing rate | False rate | Exact accuracy | Recall | Precision | Mean / p50 / p95 / p99 latency s |",
                  "|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"])
    for label, side, output in runs:
        for group in output["grounded_retrieval_report"]["groups"]:
            latency = group["client_request_latency"]
            duration = (f"{latency['mean_seconds']:.6f} / {latency['p50_seconds']:.6f} / "
                        f"{latency['p95_seconds']:.6f} / {latency['p99_seconds']:.6f}"
                        if latency else "not measured")
            values = (label, group["category"], group["distance_actions"], group["distance_kind"],
                      group["queries"], group["correct"], group["source_validated_correct"],
                      group["incorrect"], group["outdated_answers"], group["missing"],
                      group["false_retrieval"], group["missing_rate"], group["false_retrieval_rate"],
                      group["exact_match_accuracy"], group["content_recall"], group["content_precision"], duration)
            lines.append("| " + " | ".join(_cell(value) for value in values) + " |")
    lines.extend(["", "Anchor distances for updated, conflicting and negative-control questions are not "
                  "distances to the expected current answer.", "",
                  "## Exact results and stored ground truth", "",
                  "| Run | Action | Category | Distance | Query | Expected | Answer | Outcome | Source |",
                  "|---|---:|---|---:|---|---|---|---|---|"])
    for label, side, output in runs:
        for item in output["grounded_retrieval_report"]["retrievals"]:
            values = (label, item["action"], item["category"], item["distance_actions"], item["query"],
                      json.dumps(item["expected"], ensure_ascii=True), item["answer"], item["outcome"],
                      "audit recovery" if item.get("recovered_from_audit") else "live extractive backend")
            lines.append("| " + " | ".join(_cell(value) for value in values) + " |")
    lines.extend(["", "## Recovery and component scope", ""])
    for label, side, output in runs:
        folder = root / side
        drop = _read(folder / "http-drop-check.json")
        duplicate = _read(folder / "duplicate-audit-check.json")
        log = (folder / "rag.log").read_text()
        restarted = log.count("Started server process") >= 2 and "Shutting down" in log
        lines.extend([
            f"- {label}: HTTP drop {drop['status']} (auxiliary request, audit recovered, not counted as a "
            f"workload action); duplicate audit {duplicate['status']} "
            f"({duplicate['matching_postgresql_audit_rows']} row); "
            f"RAG restart log {'observed' if restarted else 'not verified'}.",
            f"- {label}: MathMesh full-chain audit {output['mathmesh_full_audit']['status']}; "
            f"authenticated segmented checkpoint/resume covers {output['completed_step']} actions.",
            f"- {label} measurement segments: "
            f"`{json.dumps(comparison['baseline_segments' if side == 'baseline' else 'optimized_segments'])}`.",
        ])
    lines.extend([
        "- Framework/Recall/RAG/MathMesh: exercised through persistent memory, governed HTTP retrieval "
        "and per-action audit delivery. Stability: actual advisory preflight, not native event propagation.",
        "- Model-backed retrieval and its 20× result: BLOCKED; this run does not execute Zeta/DeepTrace inference.",
        "- Full-system qualification and its 20× result: BLOCKED; external-memory retrieval does not qualify "
        "the unresolved model controls or native event propagation to every component.",
        "- HTTP-drop recovery above is an auxiliary request, not the original client delivery; "
        "segment pauses and resource stops are not hard-kill recovery tests.",
        "- An independently retained monotonic anchor is required to detect restoration of an older complete snapshot.",
        "",
        "## Revisions and evidence",
        "",
    ])
    for label, side, _ in runs:
        settings = _read(root / side / "settings.json")
        lines.append(f"- {label} repository revisions: "
                     + ", ".join(f"{name} `{revision}`" for name, revision in settings["revisions"].items()) + ".")
        lines.append(f"- {label} state, checkpoint key, service logs, storage samples and segment outputs: "
                     f"`{root / side}`.")
    lines.extend([
        "- The verifier and resource-supervisor worktree changes are preserved in "
        "`baseline/verifier-source.patch` and `baseline/supervisor-source.patch` respectively. "
        "The listed revisions alone do not include those patches.",
        "- Exact answers, latency, hashes and source precision/recall are also retained in the authenticated "
        "grounded reports in the final segment outputs.",
        "",
    ])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--baseline-output", type=Path, required=True)
    parser.add_argument("--indexed-output", type=Path, required=True)
    parser.add_argument("--comparison", type=Path, required=True)
    args = parser.parse_args()
    report = render(_read(args.comparison), _read(args.baseline_output), _read(args.indexed_output), args.root)
    parent = args.root.parent
    environment = "PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1"
    commands = []
    for side in ("baseline", "indexed"):
        command = [
            sys.executable, "-m", "qualification.run_external_memory_300k", "--root", str(args.root),
            "--side", side, "--rag-repository", str(parent / "rag-inspection"),
            "--recall-repository", str(parent / "Recall-qualification"),
            "--mathmesh-repository", str(parent / "mathmesh-inspection"),
            "--mathmesh-node-modules", str(parent / "ecosystem-readiness/mathmesh-deps/node_modules"),
            "--stability-repository", str(parent / "System-Stability-Toolkit"),
        ]
        commands.append(environment + " " + shlex.join(command))
    comparison_command = [
        sys.executable, "-m", "qualification.compare_external_memory",
        "--baseline-state", str(args.root / "baseline"), "--baseline-output", str(args.baseline_output),
        "--baseline-key-file", str(args.root / "baseline/checkpoint.key"),
        "--optimized-state", str(args.root / "indexed"), "--optimized-output", str(args.indexed_output),
        "--optimized-key-file", str(args.root / "indexed/checkpoint.key"),
    ]
    commands.append(environment + " " + shlex.join(comparison_command))
    print(report + "\n## Commands\n\n```sh\n" + "\n".join(commands) + "\n```")


if __name__ == "__main__":
    main()

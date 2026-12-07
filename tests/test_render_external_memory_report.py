import json
import tempfile
import unittest
from pathlib import Path

from qualification.render_external_memory_report import render


class RenderExternalMemoryReportTests(unittest.TestCase):
    def test_report_separates_model_and_reports_ground_truth_and_resource_evidence(self):
        resource = {"peak_tree_rss_bytes": 100, "mean_tree_cpu_percent_one_core": 10.0,
                    "peak_tree_cpu_percent_one_core": 20.0, "min_host_available_memory_bytes": 200}
        timing = {"retrieval_mean_seconds": 0.1, "retrieval_p50_seconds": 0.1,
                  "retrieval_p95_seconds": 0.1, "retrieval_p99_seconds": 0.1,
                  "queries_per_workload_second": 0.01}
        comparison = {
            "baseline_wall_seconds": 100, "optimized_wall_seconds": 50,
            "baseline_operations_per_second": 2, "optimized_operations_per_second": 4,
            "speedup": 2, "target_20x_achieved": False, "correctness_requirements_passed": True,
            "matching_checkpoint_and_interruption_boundaries": True,
            "wall_scope": "including restart", "limitations": "no external anchor",
            "baseline_resources": [resource], "optimized_resources": [resource],
            "baseline_retrieval_timing": timing, "optimized_retrieval_timing": timing,
            "baseline_segments": [], "optimized_segments": [],
        }
        group = {"category": "exact", "distance_actions": 1000, "distance_kind": "target",
                 "queries": 1, "correct": 1, "incorrect": 0, "missing": 0, "false_retrieval": 0,
                 "source_validated_correct": 1, "outdated_answers": 0,
                 "missing_rate": 0, "false_retrieval_rate": None,
                 "exact_match_accuracy": 1, "content_recall": 1, "content_precision": 1,
                 "client_request_latency": {"mean_seconds": 0.1, "p50_seconds": 0.1,
                                            "p95_seconds": 0.1, "p99_seconds": 0.1}}
        item = {"action": 1001, "category": "exact", "distance_actions": 1000, "query": "retrieve x",
                "expected": ["stored fact"], "answer": "stored fact", "outcome": "correct"}
        output = {"completed_step": 300000, "head_hash": "abc",
                  "mathmesh_full_audit": {"status": "PASS"},
                  "grounded_retrieval_report": {"groups": [group], "retrievals": [item]}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for side in ("baseline", "indexed"):
                folder = root / side
                folder.mkdir()
                (folder / "storage-samples.jsonl").write_text(json.dumps(
                    {"sqlite_bytes": 10, "postgresql_volume_bytes": 20}) + "\n")
                (folder / "http-drop-check.json").write_text(json.dumps({"status": "PASS"}))
                (folder / "duplicate-audit-check.json").write_text(json.dumps(
                    {"status": "PASS", "matching_postgresql_audit_rows": 1}))
                (folder / "settings.json").write_text(json.dumps(
                    {"revisions": {"framework": "revision"}, "operator_key": "do-not-report"}))
                (folder / "rag.log").write_text("Started server process\nShutting down\nStarted server process")
            report = render(comparison, output, output, root)
        self.assertIn("2.000000×; 20× with correctness: FAIL", report)
        self.assertIn("stored fact", report)
        self.assertIn("peak PostgreSQL volume size: 20 bytes", report)
        self.assertIn("Model-backed retrieval and its 20× result: BLOCKED", report)
        self.assertNotIn("do-not-report", report)


if __name__ == "__main__":
    unittest.main()

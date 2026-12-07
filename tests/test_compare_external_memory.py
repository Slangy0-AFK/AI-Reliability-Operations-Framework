import copy
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from ai_reliability.memory import MemoryStore
from ai_reliability.qualification_journal import QualificationJournal
from qualification.compare_external_memory import compare, read_run
from qualification.compare_integrated_workloads import _digest


class CompareExternalMemoryTests(unittest.TestCase):
    def run_evidence(self, elapsed, outcome="correct"):
        item = {
            "action": 2, "distance_actions": 1, "category": "exact",
            "query": "retrieve memory item-1", "expected": ["stored"], "distance_kind": "target",
            "outcome": outcome, "answer": "stored", "released": True,
            "execution": {"retrieval": "backend", "generation": "backend"},
            "retrieval_evidence": {"content_recall": 1, "content_precision": 1}, "retrieval_latency_seconds": 0.1,
        }
        segment = {
            "machine": {"boot_id": "test"}, "measurement_controls": {"full_audit": True},
            "start_step": 0, "end_step": 300_000, "status": "returned", "error_type": None,
            "resources": {}, "state_storage_start_bytes": 1, "state_storage_end_bytes": 2,
        }
        return {
            "segments": [segment], "config": {"steps": 299_910},
            "report": {"run_id": "test", "retrievals": [item], "groups": []},
            "journal": "test.sqlite", "elapsed": elapsed,
        }

    @patch("qualification.compare_external_memory._compare_journals")
    @patch("qualification.compare_external_memory.grounded_300k_plan",
           return_value=(((2, 1),), ("exact",)))
    def test_speedup_requires_correctness(self, plan, journals):
        baseline = self.run_evidence(200)
        optimized = self.run_evidence(10)
        result = compare(baseline, optimized)
        self.assertEqual(result["speedup"], 20)
        self.assertTrue(result["target_20x_achieved"])
        optimized["report"]["retrievals"][0]["outcome"] = "incorrect"
        result = compare(baseline, optimized)
        self.assertFalse(result["correctness_requirements_passed"])
        self.assertFalse(result["target_20x_achieved"])
        optimized["report"]["retrievals"][0]["outcome"] = "correct"
        optimized["report"]["retrievals"][0]["retrieval_evidence"]["content_precision"] = 0.5
        self.assertFalse(compare(baseline, optimized)["target_20x_achieved"])

    @patch("qualification.compare_external_memory._compare_journals")
    @patch("qualification.compare_external_memory.grounded_300k_plan",
           return_value=(((2, 1),), ("exact",)))
    def test_cached_answer_is_not_live_external_retrieval(self, plan, journals):
        baseline = self.run_evidence(200)
        optimized = copy.deepcopy(baseline)
        optimized["report"]["retrievals"][0]["execution"]["generation"] = "answer_cache"
        with self.assertRaisesRegex(ValueError, "live external-memory evidence"):
            compare(baseline, optimized)

    @patch("qualification.compare_external_memory._compare_journals")
    @patch("qualification.compare_external_memory.grounded_300k_plan",
           return_value=(((2, 1),), ("exact",)))
    def test_unmatched_interruption_reports_candidate_without_qualifying_speed(self, plan, journals):
        baseline = self.run_evidence(200)
        optimized = self.run_evidence(10)
        baseline["segments"][0]["error_type"] = "ResourceStop"
        result = compare(baseline, optimized)
        self.assertEqual(result["speedup"], 20)
        self.assertFalse(result["matching_checkpoint_and_interruption_boundaries"])
        self.assertEqual(result["comparison_status"], "BLOCKED")
        self.assertIsNone(result["target_20x_achieved"])

    def test_signed_run_rejects_modified_report(self):
        key = b"k" * 32
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            memory = MemoryStore(root / "memory.sqlite3", checkpoint_authentication_key=key)
            config = {
                "steps": 299_910, "synthetic_dataset": "structured",
                "retrieval_plan": [[2, 1]], "retrieval_categories": ["exact"],
                "event_schema_version": 1, "require_backend_execution": True,
                "require_retrieval_evidence": True, "integration_audit_identity": "test",
                "stability_identity": "/test:" + "c" * 64,
            }
            journal = QualificationJournal(root / "journal.sqlite3", "run", config, authentication_key=key)
            for step in (1, 2):
                journal.run_step(step, "framework", "memory", "write", {"step": step}, lambda: "ok")
            state = journal.verify()
            segment_id = str(uuid.uuid4())
            prefix = f"qualification:run:measurement:{segment_id}"
            stability_name = "qualification:run:stability:" + str(uuid.uuid4())
            start = {
                "run_id": "run", "segment_id": segment_id, "started_at": "start",
                "start_step": 0, "start_head_hash": "0" * 64, "monotonic_start_seconds": 1.0,
                "machine": {"boot_id": "test"}, "run_config": config,
                "measurement_controls": {"full_audit": True, "verify_grounded": True},
                "state_storage_start_bytes": 100, "preflight_checkpoint": stability_name,
            }
            report = {"run_id": "run", "complete": True, "completed_step": 2,
                      "head_hash": state["head_hash"], "retrievals": []}
            audit = {"status": "PASS", "response": {"scope": "full_snapshot", "ok": True,
                     "integrationRun": {"runId": "run", "count": 2}}}
            end = {**start, "end_step": 2, "end_head_hash": state["head_hash"],
                   "monotonic_end_seconds": 3.0, "wall_seconds": 2.0, "status": "returned",
                   "resources": {"sample_count": 1}, "state_storage_end_bytes": 200,
                   "grounded_report_sha256": _digest(report), "mathmesh_full_audit": audit}
            memory.checkpoint(prefix + ":start", start)
            memory.checkpoint(prefix + ":end", end)
            memory.checkpoint(stability_name, {"run_id": "run", "status": "PASS", "advice_applied": False,
                                               "toolkit_script_sha256": "c" * 64})
            output = {**state, "complete": True, "all_journaled_actions_passed": True,
                      "recovered_failed_actions": 0, "measurement_segment": end,
                      "grounded_retrieval_report": report}
            output_path = root / "output.json"
            output_path.write_text(json.dumps(output))
            with patch("qualification.compare_external_memory.TOTAL", 2), \
                 patch("qualification.compare_integrated_workloads.TOTAL", 2), \
                 patch("qualification.compare_external_memory.grounded_300k_plan",
                       return_value=(((2, 1),), ("exact",))):
                self.assertEqual(read_run(root, output_path, key)["elapsed"], 2.0)
                output["grounded_retrieval_report"]["retrievals"].append({"answer": "tampered"})
                output_path.write_text(json.dumps(output))
                with self.assertRaisesRegex(ValueError, "does not match"):
                    read_run(root, output_path, key)


if __name__ == "__main__":
    unittest.main()

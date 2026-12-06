import copy
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from ai_reliability.memory import MemoryStore
from ai_reliability.qualification_journal import QualificationJournal
from qualification.compare_integrated_workloads import _compare_retrievals, _digest, _read_run, _segments, compare
from qualification.grounded_questions import grounded_300k_plan


def report(mode):
    plan, categories = grounded_300k_plan()
    retrievals = []
    for (action, distance), category in zip(plan, categories):
        negative = category == "negative-control"
        answer = "I cannot answer from the supplied sources." if negative else f"fact-{action}"
        retrievals.append({
            "action": action, "distance_actions": distance, "category": category,
            "outcome": "correct", "released": True, "query": f"query-{action}",
            "expected": [] if negative else [answer], "answer": answer,
            "distance_kind": ("anchor" if category in {"negative-control", "updated-fact", "conflicting-fact"}
                              else "target"),
            "execution": {"retrieval": "backend", "generation": "backend"},
            "conflict_sources_verified": True,
            "retrieval_evidence": {"chunk_sha256": [] if negative else ["a" * 64],
                                   "content_recall": None if negative else 1},
            "retrieval_latency_seconds": 0.1,
            "model_execution": {
                "backend": "zeta-pretrained", "decode_mode": mode, "model_id": "test/model",
                "model_revision": "a", "tokenizer_id": "test/model", "tokenizer_revision": "a",
                "zeta_revision": "b", "precision": "float32", "input_tokens": 20, "output_tokens": 10,
                "model_execution_seconds": 0.05,
            },
        })
    return {"run_id": mode, "retrievals": retrievals}


class CompareIntegratedWorkloadsTests(unittest.TestCase):
    def test_matched_results_require_live_correct_answers_and_same_sources(self):
        baseline, optimized = report("replay-equivalent"), report("cached")
        self.assertEqual(_compare_retrievals(baseline, optimized), 90)
        for field, value in (("answer", "wrong"), ("released", False), ("recovered_from_audit", True)):
            altered = copy.deepcopy(optimized)
            altered["retrievals"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                _compare_retrievals(baseline, altered)
        altered = copy.deepcopy(optimized)
        altered["retrievals"][0]["retrieval_evidence"]["chunk_sha256"] = ["b" * 64]
        with self.assertRaisesRegex(ValueError, "different sources"):
            _compare_retrievals(baseline, altered)
        altered = copy.deepcopy(optimized)
        altered["retrievals"][0]["model_execution"]["decode_mode"] = "replay-equivalent"
        with self.assertRaisesRegex(ValueError, "model or source"):
            _compare_retrievals(baseline, altered)

    def test_segments_include_restart_downtime_and_reject_missing_end(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryStore(Path(directory) / "memory.sqlite3", checkpoint_authentication_key=b"k" * 32)
            for start_step, end_step, start_time, end_time, start_head, end_head in (
                (0, 100, 1.0, 2.0, "0" * 64, "a" * 64),
                (100, 300_000, 5.0, 7.0, "a" * 64, "b" * 64),
            ):
                segment_id = str(uuid.uuid4())
                prefix = f"qualification:run:measurement:{segment_id}"
                start = {
                    "run_id": "run", "segment_id": segment_id, "started_at": "start",
                    "start_step": start_step, "start_head_hash": start_head,
                    "monotonic_start_seconds": start_time, "machine": {"boot_id": "test"},
                    "run_config": {"steps": 299_910}, "measurement_controls": {"test": True},
                    "state_storage_start_bytes": 100,
                }
                end = {**start, "end_step": end_step, "end_head_hash": end_head,
                       "monotonic_end_seconds": end_time, "wall_seconds": end_time - start_time,
                       "status": "returned", "resources": {"sample_count": 1}, "state_storage_end_bytes": 200}
                memory.checkpoint(prefix + ":start", start)
                memory.checkpoint(prefix + ":end", end)
            segments = _segments(memory, "run")
            self.assertEqual(segments[-1]["monotonic_end_seconds"] - segments[0]["monotonic_start_seconds"], 6)
            memory.checkpoint(f"qualification:run:measurement:{uuid.uuid4()}:start", {})
            with self.assertRaisesRegex(ValueError, "incomplete"):
                _segments(memory, "run")

    def test_candidate_speed_does_not_claim_qualification_without_attestation(self):
        segment = {"machine": {"boot_id": "test"}, "measurement_controls": {"test": True},
                   "start_step": 0, "end_step": 300_000, "status": "returned", "error_type": None,
                   "resources": {"sample_count": 1}, "state_storage_start_bytes": 100,
                   "state_storage_end_bytes": 200}
        baseline = {"segments": [segment], "config": {}, "report": report("replay-equivalent"),
                    "journal": Path("baseline"), "elapsed": 200.0}
        optimized = {"segments": [segment], "config": {}, "report": report("cached"),
                     "journal": Path("optimized"), "elapsed": 5.0}
        with patch("qualification.compare_integrated_workloads._compare_journals"):
            result = compare(baseline, optimized)
        self.assertEqual(result["candidate_speedup"], 40)
        self.assertEqual(result["qualification_status"], "BLOCKED")
        self.assertIsNone(result["target_20x_achieved"])

    def test_comparison_reads_signed_journal_and_rejects_modified_report(self):
        key = b"k" * 32
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            memory = MemoryStore(root / "memory.sqlite3", checkpoint_authentication_key=key)
            config = {
                "steps": 299_910, "synthetic_dataset": "structured",
                "retrieval_plan": [[2, 1]], "retrieval_categories": ["exact"],
                "event_schema_version": 1, "require_backend_execution": True,
                "require_retrieval_evidence": True, "require_model_evidence": True,
                "integration_audit_identity": "test", "stability_identity": "/test:" + "c" * 64,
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
                "state_storage_start_bytes": 100,
                "preflight_checkpoint": stability_name,
            }
            report_data = {"run_id": "run", "complete": True, "completed_step": 2,
                           "head_hash": state["head_hash"], "retrievals": []}
            audit = {"status": "PASS", "response": {"scope": "full_snapshot", "ok": True,
                     "integrationRun": {"runId": "run", "count": 2}}}
            end = {**start, "end_step": 2, "end_head_hash": state["head_hash"],
                   "monotonic_end_seconds": 3.0, "wall_seconds": 2.0, "status": "returned",
                   "resources": {"sample_count": 1}, "state_storage_end_bytes": 200,
                   "grounded_report_sha256": _digest(report_data), "mathmesh_full_audit": audit}
            memory.checkpoint(prefix + ":start", start)
            memory.checkpoint(prefix + ":end", end)
            stability = {"run_id": "run", "status": "PASS", "advice_applied": False,
                         "toolkit_script_sha256": "c" * 64}
            memory.checkpoint(stability_name, stability)
            output = {**state, "complete": True, "all_journaled_actions_passed": True,
                      "recovered_failed_actions": 0, "measurement_segment": end,
                      "grounded_retrieval_report": report_data,
                      "stability_preflight": {"checkpoint": stability_name, **stability}}
            output_path = root / "output.json"
            output_path.write_text(json.dumps(output))
            with patch("qualification.compare_integrated_workloads.TOTAL", 2), \
                 patch("qualification.compare_integrated_workloads.grounded_300k_plan",
                       return_value=(((2, 1),), ("exact",))):
                self.assertEqual(_read_run(root, output_path, key)["elapsed"], 2.0)
                output["grounded_retrieval_report"]["retrievals"].append({"answer": "tampered"})
                output_path.write_text(json.dumps(output))
                with self.assertRaisesRegex(ValueError, "does not match"):
                    _read_run(root, output_path, key)


if __name__ == "__main__":
    unittest.main()

import sqlite3
import hashlib
import os
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from ai_reliability.memory import MemoryStore
from ai_reliability.errors import IntegrityError, IntegrationError
from ai_reliability.resource_supervisor import ResourceSupervisor
from qualification.grounded_questions import build_question, grounded_300k_plan
from qualification.integrated_memory_workload import IntegratedMemoryWorkload, SQLiteRagAudit
from qualification.run_integrated_memory import measured_workload, read_checkpoint_key, stability_preflight


class FakeService:
    def __init__(self, path, *, interrupt=False):
        self.store = MemoryStore(path, retention_days=None)
        self.rows = {}
        self.execution = None
        self.executions = {}
        self.interrupt = interrupt
        self.interrupt_after_write = False
        self.fail_after_write = False

    def health(self):
        return {"status": "PASS"}

    def govern_query(self, agent_id, query, experiment_id, **kwargs):
        if self.interrupt:
            raise KeyboardInterrupt()
        answer = self.store.get(query.removeprefix("retrieve memory ")).value
        event = kwargs.get("event")
        self.rows[experiment_id] = (agent_id, answer, event)
        self.executions[experiment_id] = self.execution
        if self.interrupt_after_write:
            raise KeyboardInterrupt()
        if self.fail_after_write:
            raise ConnectionError("controlled response loss")
        result = {"status": "PASS", "response_metadata": {"released": True}, "answer": answer}
        if self.execution is not None:
            result["response_metadata"]["execution"] = self.execution
        if event is not None:
            result["event"] = event
        return result

    def verify_release(self, request_id, agent_id, answer, event=None, execution=None):
        if (self.rows.get(request_id) != (agent_id, answer, event)
                or (execution is not None and self.executions.get(request_id) != execution)):
            raise RuntimeError("audit mismatch")

    def wait_for_capacity(self, agent_id, timeout_seconds, supervisor):
        return None


class FakeGroundedService(FakeService):
    def __init__(self, path):
        super().__init__(path)
        self.digests = None
        self.compare_latest = False
        self.model_evidence = None

    def govern_query(self, agent_id, query, experiment_id, **kwargs):
        event = kwargs["event"]
        if query == "retrieve memory item-1":
            answer = self.store.get("item-1").value
        elif query.startswith("What is"):
            answer = "incorrect answer"
        elif query.startswith(("Which asset", "When was")) or "not asset" in query:
            answer = self.store.get("item-1").value
        elif query.startswith("Compare memory current version"):
            answer = (self.store.get("current").value if self.compare_latest
                      else self.store.get_version("current", 1).value)
        elif query.startswith("Give"):
            answer = None
        elif query == "retrieve memory current":
            answer = self.store.get("current").value
        else:
            answer = "invented answer"
        decision = {
            "released": answer is not None, "answer": answer,
            "reason": "rag" if answer is not None else "citation_check",
            "execution": {"retrieval": "backend", "generation": "backend"},
        }
        if self.digests is not None:
            decision["synthetic_retrieval_sha256"] = self.digests
        if self.model_evidence is not None:
            decision["synthetic_model_execution"] = self.model_evidence
        self.rows[experiment_id] = (agent_id, decision, event)
        if self.interrupt_after_write:
            raise KeyboardInterrupt()
        return {
            "status": "PASS", "event": event, "answer": answer,
            "response_metadata": {key: value for key, value in decision.items()
                                  if key not in {"answer", "synthetic_retrieval_sha256",
                                                 "synthetic_model_execution"}},
        }

    def read_decision(self, request_id, agent_id, event):
        row = self.rows.get(request_id)
        if row is None or row[0] != agent_id or row[2] != event:
            raise RuntimeError("audit mismatch")
        return row[1]


class IntegratedMemoryWorkloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.service = FakeService(self.root / "memory.sqlite3")

    def workload(self, **overrides):
        options = {
            "steps": 5, "retrieval_interval": 2, "distance_steps": 1,
            "agent_id": "test", "service_identity": "test-service",
            "retriever": self.service, "audit": self.service,
        }
        options.update(overrides)
        return IntegratedMemoryWorkload(self.root, "run-1", **options)

    def test_write_retrieve_resume_and_verify(self):
        first = self.workload().run(max_actions=3)
        self.assertEqual(first["completed_step"], 3)
        self.assertFalse(first["complete"])
        last = self.workload().run()
        self.assertTrue(last["complete"])
        self.assertEqual(last["completed_step"], 7)
        self.assertEqual(len(self.service.rows), 2)
        checkpoint = self.service.store.restore("qualification:run-1:result:3")
        self.assertGreaterEqual(checkpoint["loop_wait_seconds"], 0)
        self.assertEqual([1, 2, 3, 4, 5], [
            record.version for record in self.service.store.versions("current")
        ])
        self.assertEqual("Synthetic marker 5 contains blue marbles.", self.service.store.get("current").value)
        self.assertEqual(self.workload().run()["head_hash"], last["head_hash"])
        with self.assertRaisesRegex(ValueError, "configuration"):
            self.workload(steps=6)

    def test_scheduled_distances_use_actual_positions_across_resume(self):
        options = {"retrieval_distances": (0, 3), "record_action_distances": True}
        self.workload(**options).run(max_actions=3)
        self.assertTrue(self.workload(**options).run()["complete"])
        first = self.service.store.restore("qualification:run-1:result:3")
        second = self.service.store.restore("qualification:run-1:result:6")
        self.assertEqual((first["key"], first["distance_steps"]), ("current", 0))
        self.assertEqual((second["key"], second["distance_steps"], second["target_step"]),
                         ("item-1", 3, 1))
        self.assertEqual((first["distance_actions"], second["distance_actions"]), (1, 5))
        with self.assertRaisesRegex(ValueError, "configuration"):
            self.workload(retrieval_distances=(0, 2))

    def test_scheduled_distance_never_clamps_to_shorter_history(self):
        with self.assertRaisesRegex(ValueError, "exceeds available history"):
            self.workload(retrieval_distances=(2,))
        with self.assertRaisesRegex(ValueError, "never be exercised"):
            self.workload(retrieval_distances=(0, 0, 0))
        self.assertFalse((self.root / "journal.sqlite3").exists())
        self.assertFalse(self.service.rows)

    def test_exact_action_distance_targets_writes_not_intervening_queries(self):
        options = {"retrieval_action_distances": (2, 5)}
        self.workload(**options).run(max_actions=3)
        self.assertTrue(self.workload(**options).run()["complete"])
        first = self.service.store.restore("qualification:run-1:result:3")
        second = self.service.store.restore("qualification:run-1:result:6")
        self.assertEqual((first["key"], first["distance_actions"]), ("item-1", 2))
        self.assertEqual((second["key"], second["distance_actions"]), ("item-1", 5))

    def test_action_distance_schedule_rejects_queries_and_unavailable_history(self):
        for schedule in ((3,), (2, 3), (2, 0), (2, True)):
            with self.subTest(schedule=schedule), self.assertRaises(ValueError):
                self.workload(retrieval_action_distances=schedule)
        with self.assertRaises(ValueError):
            self.workload(retrieval_distances=(0,), retrieval_action_distances=(1,))

    def test_explicit_retrieval_plan_supports_adjacent_queries_and_resume(self):
        options = {"retrieval_plan": ((3, 2), (4, 3), (7, 6))}
        self.assertEqual(self.workload(**options).run(max_actions=3)["completed_step"], 3)
        self.service.interrupt_after_write = True
        with self.assertRaises(KeyboardInterrupt):
            self.workload(**options).run(max_actions=1)
        self.service.interrupt_after_write = False
        recovered = self.workload(**options).reconcile_pending_retrieval()
        self.assertEqual((recovered["key"], recovered["distance_actions"]), ("item-1", 3))
        completed = self.workload(**options).run()
        self.assertEqual((completed["completed_step"], completed["total_actions"]), (8, 8))
        self.assertTrue(completed["complete"])
        last = self.service.store.restore("qualification:run-1:result:7")
        self.assertEqual((last["key"], last["distance_actions"]), ("item-1", 6))
        self.assertEqual(len(self.service.rows), 3)

    def test_grounded_questions_score_audited_decisions_and_survive_resume(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        options = {
            "steps": 4, "retrieval_plan": ((3, 2), (4, 3), (7, 6), (8, 7), (9, 8)),
            "retrieval_categories": ("exact", "paraphrased", "multi-fact", "updated-fact", "negative-control"),
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True,
        }
        self.workload(**options).run(max_actions=3)
        self.assertTrue(self.workload(**options).run()["complete"])
        results = [self.workload(**options).memory.restore(f"qualification:run-1:result:{n}")
                   for n in (3, 4, 7, 8, 9)]
        self.assertEqual([result["outcome"] for result in results],
                         ["correct", "incorrect", "missing", "correct", "false_retrieval"])
        self.assertEqual([result["distance_kind"] for result in results],
                         ["target", "target", "target", "anchor", "anchor"])
        self.assertTrue(all(result["retrieval_latency_seconds"] >= 0 for result in results))
        report = self.workload(**options).retrieval_report()
        self.assertTrue(report["complete"])
        self.assertEqual(len(report["retrievals"]), 5)
        groups = {item["category"]: item for item in report["groups"]}
        self.assertEqual(groups["exact"]["exact_match_accuracy"], 1)
        self.assertEqual(groups["paraphrased"]["incorrect"], 1)
        self.assertEqual(groups["multi-fact"]["missing"], 1)
        self.assertEqual(groups["negative-control"]["false_retrieval_rate"], 1)
        self.assertEqual(groups["exact"]["client_request_latency"]["samples"], 1)
        self.assertTrue(self.workload(**options).run()["complete"])
        self.service.rows[results[0]["request_id"]][1]["answer"] = "tampered"
        with self.assertRaisesRegex(RuntimeError, "corrupt"):
            self.workload(**options).run()

    def test_grounded_interrupted_retrieval_is_recovered_from_audit(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        options = {
            "steps": 2, "retrieval_plan": ((3, 2),), "retrieval_categories": ("exact",),
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True,
        }
        self.workload(**options).run(max_actions=2)
        self.service.interrupt_after_write = True
        with self.assertRaises(KeyboardInterrupt):
            self.workload(**options).run()
        self.service.interrupt_after_write = False
        result = self.workload(**options).reconcile_pending_retrieval()
        self.assertEqual(result["outcome"], "correct")
        self.assertTrue(result["recovered_from_audit"])
        self.assertIsNone(result["retrieval_latency_seconds"])
        self.assertTrue(self.workload(**options).run()["complete"])
        group = self.workload(**options).retrieval_report()["groups"][0]
        self.assertEqual(group["response_source"], "audit_recovery")
        self.assertIsNone(group["client_request_latency"])
        self.assertEqual(len(self.service.rows), 1)

    def test_grounded_retrieval_content_metrics_include_missing_and_distractor(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        self.service.digests = [
            hashlib.sha256(f"Synthetic marker {n} contains blue marbles.".encode()).hexdigest()
            for n in (1, 3)
        ]
        options = {
            "steps": 3, "retrieval_plan": ((4, 3),), "retrieval_categories": ("multi-fact",),
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True, "require_retrieval_evidence": True,
        }
        self.assertTrue(self.workload(**options).run()["complete"])
        group = self.workload(**options).retrieval_report()["groups"][0]
        self.assertEqual((group["content_precision"], group["content_recall"]), (0.5, 0.5))
        self.assertEqual((group["retrieval_evidence_samples"], group["missing"]), (1, 1))

    def test_required_grounded_retrieval_evidence_cannot_be_omitted(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        options = {
            "steps": 2, "retrieval_plan": ((3, 2),), "retrieval_categories": ("exact",),
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True, "require_retrieval_evidence": True,
        }
        with self.assertRaisesRegex(RuntimeError, "lacks required synthetic retrieval evidence"):
            self.workload(**options).run()

    def test_required_model_evidence_is_reported_by_decode_mode(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        self.service.model_evidence = {
            "backend": "zeta-pretrained", "decode_mode": "cached", "model_id": "test/model",
            "model_revision": "a" * 40, "tokenizer_id": "test/model", "tokenizer_revision": "a" * 40,
            "zeta_revision": "b" * 40, "precision": "float32", "input_tokens": 10, "output_tokens": 4,
            "model_execution_seconds": 0.1,
        }
        options = {
            "steps": 2, "retrieval_plan": ((3, 2),), "retrieval_categories": ("exact",),
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True, "require_model_evidence": True,
        }
        self.assertTrue(self.workload(**options).run()["complete"])
        report = self.workload(**options).retrieval_report()
        self.assertEqual(report["groups"][0]["model_execution_by_decode_mode"]["cached"],
                         {"samples": 1, "mean_seconds": 0.1})
        self.assertEqual(report["retrievals"][0]["model_execution"], self.service.model_evidence)

    def test_required_model_evidence_cannot_be_omitted(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        options = {
            "steps": 2, "retrieval_plan": ((3, 2),), "retrieval_categories": ("exact",),
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True, "require_model_evidence": True,
        }
        with self.assertRaisesRegex(RuntimeError, "lacks required synthetic model execution evidence"):
            self.workload(**options).run()

    def test_structured_questions_use_persisted_relationships_dates_and_distractors(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        options = {
            "steps": 3, "retrieval_plan": ((4, 3), (5, 4), (6, 5)),
            "retrieval_categories": ("relationship", "date", "distractor"),
            "synthetic_dataset": "structured",
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True, "require_retrieval_evidence": True,
        }
        workload = self.workload(**options)
        self.service.digests = [hashlib.sha256(workload._recorded_fact(n).encode()).hexdigest() for n in (1, 2)]
        self.assertTrue(workload.run()["complete"])
        self.assertIn("group group-1 on 2021-02-02", workload.memory.get("item-1").value)
        report = self.workload(**options).retrieval_report()
        groups = {item["category"]: item for item in report["groups"]}
        self.assertEqual(set(groups), {"relationship", "date", "distractor"})
        self.assertTrue(all(group["correct"] == 1 for group in groups.values()))
        self.assertEqual(groups["distractor"]["content_precision"], 0.5)
        self.assertEqual(groups["distractor"]["content_recall"], 1)
        with self.assertRaisesRegex(ValueError, "structured"):
            self.workload(**{**options, "synthetic_dataset": "markers"})

    def test_conflicting_versions_record_outdated_model_answers(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        options = {
            "steps": 3, "retrieval_plan": ((4, 3),), "retrieval_categories": ("conflicting-fact",),
            "synthetic_dataset": "structured",
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True, "require_retrieval_evidence": True,
        }
        workload = self.workload(**options)
        self.service.digests = [hashlib.sha256(workload._recorded_fact(n).encode()).hexdigest() for n in (1, 3)]
        self.assertTrue(workload.run()["complete"])
        group = self.workload(**options).retrieval_report()["groups"][0]
        self.assertEqual((group["incorrect"], group["outdated_answers"], group["distance_kind"]), (1, 1, "anchor"))
        self.assertEqual((group["content_precision"], group["content_recall"]), (1, 1))
        self.assertTrue(self.workload(**options).retrieval_report()["retrievals"][0]["conflict_sources_verified"])

    def test_conflict_answer_without_both_versions_is_not_qualified(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        self.service.compare_latest = True
        options = {
            "steps": 3, "retrieval_plan": ((4, 3),), "retrieval_categories": ("conflicting-fact",),
            "synthetic_dataset": "structured",
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True, "require_retrieval_evidence": True,
        }
        workload = self.workload(**options)
        self.service.digests = [hashlib.sha256(workload._recorded_fact(3).encode()).hexdigest()]
        self.assertTrue(workload.run()["complete"])
        report = self.workload(**options).retrieval_report()
        self.assertFalse(report["retrievals"][0]["conflict_sources_verified"])
        group = report["groups"][0]
        self.assertEqual((group["correct"], group["source_validated_correct"], group["exact_match_accuracy"]), (1, 0, 0))
        self.assertEqual((group["content_precision"], group["content_recall"]), (1, 0.5))

    def test_grounded_saved_response_survives_interruption_before_journaling(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        options = {
            "steps": 2, "retrieval_plan": ((3, 2),), "retrieval_categories": ("exact",),
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True,
        }
        workload = self.workload(**options)
        workload.run(max_actions=2)
        original = workload._retrieve(3, 2, 0)
        recovered = self.workload(**options).reconcile_pending_retrieval()
        self.assertEqual(recovered, original)
        self.assertGreaterEqual(recovered["retrieval_latency_seconds"], 0)
        self.assertTrue(self.workload(**options).run()["complete"])
        self.assertEqual(len(self.service.rows), 1)

    def test_grounded_legacy_checkpoint_without_latency_remains_resumable(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        options = {
            "steps": 2, "retrieval_plan": ((3, 2),), "retrieval_categories": ("exact",),
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "require_backend_execution": True,
        }
        workload = self.workload(**options)
        workload.run(max_actions=2)
        result = workload._retrieve(3, 2, 0)
        del result["retrieval_latency_seconds"]
        workload.memory.checkpoint("qualification:run-1:result:3", result)
        self.assertEqual(self.workload(**options).reconcile_pending_retrieval(), result)
        report = self.workload(**options).retrieval_report()
        self.assertTrue(report["complete"])
        self.assertIsNone(report["groups"][0]["client_request_latency"])

    def test_explicit_retrieval_plan_rejects_bad_targets_and_order(self):
        for plan in (((1, 1),), ((3, 2), (4, 1)), ((4, 3), (3, 2)),
                     ((3, 2), (3, 1)), ((8, 1),), ((3, True),)):
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                self.workload(retrieval_plan=plan)
        with self.assertRaises(ValueError):
            self.workload(retrieval_plan=((3, 1),), retrieval_distances=(0,))

    def test_explicit_plan_represents_300k_actions_and_requested_distances(self):
        distances = (1000, 4000, 8000, 16000, 32000, 64000, 100000, 200000, 299000)
        plan = tuple((299956 + index, distance)
                     for index, distance in enumerate(distance for distance in distances for _ in range(5)))
        workload = self.workload(steps=299955, retrieval_plan=plan)
        self.assertEqual(workload._total_actions(), 300000)
        for action, distance in plan:
            operation, memory_step = workload._action(action)
            key, target = workload._retrieval_target(action, memory_step)
            self.assertEqual(operation, "retrieve")
            self.assertEqual(workload._action(action - distance), ("write", target))
            self.assertEqual(key, f"item-{target}")
            self.assertEqual(workload._distance_evidence(action, target)["distance_actions"], distance)

    def test_grounded_300k_plan_is_accepted_by_workload(self):
        plan, categories = grounded_300k_plan()
        workload = self.workload(
            steps=299910, retrieval_plan=plan, retrieval_categories=categories, synthetic_dataset="structured",
            checkpoint_authentication_key=b"k" * 32, propagate_events=True, require_backend_execution=True,
        )
        self.assertEqual(workload._total_actions(), 300000)
        for (action, distance), category in zip(plan, categories):
            operation, current = workload._action(action)
            _, target = workload._retrieval_target(action, current)
            self.assertEqual(operation, "retrieve")
            self.assertEqual(workload._action(action - distance), ("write", target))
            self.assertEqual(build_question(category, target, current, workload._recorded_fact).category, category)

    def test_authenticated_workload_resumes_and_rejects_rewritten_checkpoint(self):
        key = b"k" * 32
        workload = self.workload(checkpoint_authentication_key=key)
        workload.run(max_actions=3)
        with self.assertRaisesRegex(ValueError, "requires"):
            self.workload()
        resumed = self.workload(checkpoint_authentication_key=key)
        self.assertEqual(resumed.journal.verify()["completed_step"], 3)
        self.assertIsNotNone(resumed.memory.restore("qualification:run-1:result:3"))
        with self.assertRaises(IntegrityError):
            self.service.store.restore("qualification:run-1:result:3")
        with sqlite3.connect(self.root / "memory.sqlite3") as db:
            db.execute("UPDATE checkpoints SET payload='{}' WHERE name='qualification:run-1:result:3'")
        with self.assertRaises(IntegrityError):
            resumed.run()

    def test_measurement_segments_persist_timing_and_resource_samples(self):
        workload = self.workload(checkpoint_authentication_key=b"k" * 32)
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            result = measured_workload(workload, supervisor, max_actions=3)
        segment = result["measurement_segment"]
        prefix = f"qualification:run-1:measurement:{segment['segment_id']}"
        self.assertEqual(workload.memory.restore(f"{prefix}:end"), segment)
        self.assertEqual(workload.memory.restore(f"{prefix}:start")["start_step"], 0)
        self.assertEqual((segment["status"], segment["end_step"]), ("returned", 3))
        self.assertGreater(segment["wall_seconds"], 0)
        self.assertGreaterEqual(segment["resources"]["sample_count"], 1)

    def test_measurement_requires_authenticated_checkpoints(self):
        workload = self.workload()
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            with self.assertRaisesRegex(ValueError, "authenticated checkpoints"):
                measured_workload(workload, supervisor, max_actions=1)
        self.assertEqual(workload.journal.verify()["completed_step"], 0)

    def test_measurement_includes_full_audit_only_after_completion(self):
        workload = self.workload(checkpoint_authentication_key=b"k" * 32)
        commitment = {"runId": "run-1", "count": 7, "sha256": "a" * 64}
        workload.audit_receipt_commitment = Mock(return_value=commitment)
        audit = Mock(return_value={"status": "PASS", "response": {
            "checked": 7, "integrationRun": commitment,
        }})
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            partial = measured_workload(workload, supervisor, max_actions=3, full_audit=audit)
        self.assertFalse(partial["complete"])
        audit.assert_not_called()
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            result = measured_workload(workload, supervisor, max_actions=None, full_audit=audit)
        self.assertTrue(result["complete"])
        audit.assert_called_once_with()
        self.assertEqual(result["measurement_segment"]["mathmesh_full_audit"], audit.return_value)

    def test_measurement_records_audit_failure_as_exception(self):
        workload = self.workload(checkpoint_authentication_key=b"k" * 32)
        workload.audit_receipt_commitment = Mock(return_value={})
        audit = Mock(side_effect=RuntimeError("audit failed"))
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            with self.assertRaisesRegex(RuntimeError, "audit failed"):
                measured_workload(workload, supervisor, max_actions=None, full_audit=audit)
        with sqlite3.connect(workload.memory.path) as db:
            name = db.execute(
                "SELECT name FROM checkpoints WHERE name LIKE 'qualification:run-1:measurement:%:end'"
            ).fetchone()[0]
        segment = workload.memory.restore(name)
        self.assertEqual((segment["status"], segment["error_type"]), ("exception", "RuntimeError"))
        self.assertNotIn("mathmesh_full_audit", segment)

    def test_measurement_rejects_complete_but_incomplete_mathmesh_ledger(self):
        workload = self.workload(checkpoint_authentication_key=b"k" * 32)
        workload.audit_receipt_commitment = Mock(return_value={})
        audit = Mock(return_value={"status": "PASS", "response": {"checked": 6}})
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            with self.assertRaisesRegex(RuntimeError, "fewer rows"):
                measured_workload(workload, supervisor, max_actions=None, full_audit=audit)

    def test_measurement_rejects_different_mathmesh_receipt_commitment(self):
        workload = self.workload(checkpoint_authentication_key=b"k" * 32)
        workload.audit_receipt_commitment = Mock(return_value={"runId": "run-1", "count": 7, "sha256": "a" * 64})
        audit = Mock(return_value={"status": "PASS", "response": {
            "checked": 7, "integrationRun": {"runId": "run-1", "count": 7, "sha256": "b" * 64},
        }})
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            with self.assertRaisesRegex(RuntimeError, "does not match"):
                measured_workload(workload, supervisor, max_actions=None, full_audit=audit)

    def test_measurement_verifies_grounded_report_and_authenticates_its_digest(self):
        self.service = FakeGroundedService(self.root / "memory.sqlite3")
        workload = self.workload(
            steps=2, retrieval_plan=((3, 2),), retrieval_categories=("exact",),
            checkpoint_authentication_key=b"k" * 32, propagate_events=True, require_backend_execution=True,
        )
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            result = measured_workload(workload, supervisor, max_actions=None, verify_grounded=True)
        report = result["grounded_retrieval_report"]
        digest = hashlib.sha256(json.dumps(report, sort_keys=True, separators=(",", ":"),
                                           allow_nan=False).encode()).hexdigest()
        self.assertEqual(report["groups"][0]["correct"], 1)
        self.assertEqual(result["measurement_segment"]["grounded_report_sha256"], digest)

    def test_interrupted_measurement_is_recorded_without_fabricated_completion(self):
        workload = self.workload(checkpoint_authentication_key=b"k" * 32)
        self.service.interrupt = True
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            with self.assertRaises(KeyboardInterrupt):
                measured_workload(workload, supervisor, max_actions=None)
        with sqlite3.connect(workload.memory.path) as db:
            names = [row[0] for row in db.execute(
                "SELECT name FROM checkpoints WHERE name LIKE 'qualification:run-1:measurement:%:end'"
            )]
        self.assertEqual(len(names), 1)
        segment = workload.memory.restore(names[0])
        self.assertEqual((segment["status"], segment["error_type"], segment["end_step"]),
                         ("exception", "KeyboardInterrupt", 2))

    @unittest.skipUnless(os.environ.get("TEST_STABILITY_TOOLKIT_REPO"), "real toolkit checkout not configured")
    def test_real_stability_advice_is_checkpointed_and_bound_to_run(self):
        repository = Path(os.environ["TEST_STABILITY_TOOLKIT_REPO"]).resolve(strict=True)
        digest = hashlib.sha256((repository / "crash_fix.py").read_bytes()).hexdigest()
        options = {
            "checkpoint_authentication_key": b"k" * 32,
            "stability_identity": f"{repository}:{digest}",
        }
        workload = self.workload(**options)
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            result = stability_preflight(workload, repository, supervisor,
                                         min_free_bytes=0, min_available_memory_bytes=0)
        checkpoint = result.pop("checkpoint")
        self.assertEqual(workload.memory.restore(checkpoint), result)
        self.assertFalse(result["advice_applied"])
        self.assertGreater(result["recommendation"]["parallel_tasks"], 0)
        self.assertEqual([event["name"] for event in result["events"]],
                         ["host.resources.sampled", "stability.advisory.completed"])
        self.assertTrue(all(event["trace_id"] == result["correlation_id"] for event in result["events"]))
        self.assertTrue(any(item["name"] == "stability.recommended.parallel_tasks"
                            for item in result["measurements"]))
        with self.assertRaisesRegex(ValueError, "configuration"):
            self.workload(checkpoint_authentication_key=b"k" * 32)

    def test_failed_stability_advice_is_checkpointed_without_admitting_actions(self):
        repository = self.root / "bad-toolkit"
        repository.mkdir()
        script = repository / "crash_fix.py"
        script.write_text("print('invalid json')\n")
        digest = hashlib.sha256(script.read_bytes()).hexdigest()
        workload = self.workload(checkpoint_authentication_key=b"k" * 32,
                                 stability_identity=f"{repository}:{digest}")
        with ResourceSupervisor([os.getpid()], disk_limits={self.root: 0},
                                max_tree_rss_bytes=1024**3) as supervisor:
            with self.assertRaises(IntegrationError):
                stability_preflight(workload, repository, supervisor,
                                    min_free_bytes=0, min_available_memory_bytes=0)
        with sqlite3.connect(workload.memory.path) as db:
            names = [row[0] for row in db.execute(
                "SELECT name FROM checkpoints WHERE name LIKE 'qualification:run-1:stability:%'"
            )]
        self.assertEqual(len(names), 1)
        evidence = workload.memory.restore(names[0])
        self.assertEqual((evidence["status"], evidence["error_type"]), ("FAIL", "IntegrationError"))
        self.assertEqual(evidence["events"][-1]["trace_id"], evidence["correlation_id"])
        self.assertEqual(workload.journal.verify()["completed_step"], 0)

    def test_mathmesh_outbox_retries_completed_action_before_resuming(self):
        stored = {}
        attempts = []

        def audit(event, details):
            event_id = event["event_id"]
            previous = stored.get(event_id)
            stored[event_id] = (dict(event), details)
            attempts.append(event_id)
            if len(attempts) == 1:
                raise ConnectionError("controlled response loss")
            return {"status": "PASS", "response": {
                "ok": True, "protocol": "mathmesh-integration-audit-v1",
                "event_id": event_id, "seq": len(stored),
                "rowHash": "b" * 64, "replayed": previous is not None,
            }}

        options = {
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "integration_audit": audit, "integration_audit_identity": "test-service",
        }
        with self.assertRaises(ConnectionError):
            self.workload(**options).run(max_actions=1)
        self.assertEqual(self.workload(**options).journal.verify()["completed_step"], 1)
        result = self.workload(**options).run()
        self.assertTrue(result["complete"])
        self.assertEqual(len(stored), 7)
        self.assertEqual(attempts[0], attempts[1])
        rag_events = [record[2] for record in self.service.rows.values()]
        self.assertTrue(all(stored[event["event_id"]][0] == event for event in rag_events))
        with self.assertRaisesRegex(ValueError, "configuration"):
            self.workload(**{**options, "integration_audit_identity": "different"})
        with sqlite3.connect(self.root / "integration-outbox.sqlite3") as db:
            db.execute("DELETE FROM integration_outbox WHERE event_id=?", (attempts[0],))
        with self.assertRaisesRegex(RuntimeError, "missing completed actions"):
            self.workload(**options).run()

    def test_checkpoint_key_file_rejects_unsafe_permissions_and_symlinks(self):
        path = self.root / "key"
        path.write_bytes(b"k" * 32)
        os.chmod(path, 0o600)
        self.assertEqual(read_checkpoint_key(path), b"k" * 32)
        os.chmod(path, 0o644)
        with self.assertRaises(PermissionError):
            read_checkpoint_key(path)
        os.chmod(path, 0o600)
        link = self.root / "link"
        link.symlink_to(path)
        with self.assertRaises(OSError):
            read_checkpoint_key(link)
        path.write_bytes(b"short")
        with self.assertRaises(ValueError):
            read_checkpoint_key(path)

    def test_resume_rejects_lost_memory_and_missing_audit(self):
        self.workload().run(max_actions=3)
        self.service.rows.clear()
        with self.assertRaisesRegex(RuntimeError, "audit mismatch"):
            self.workload().run()
        with sqlite3.connect(self.root / "memory.sqlite3") as db:
            db.execute("DELETE FROM memories WHERE key='item-1'")
        with self.assertRaisesRegex(RuntimeError, "incomplete or corrupted"):
            self.workload().run()

    def test_resume_rejects_duplicate_memory_records_even_if_schema_is_modified(self):
        workload = self.workload()
        workload.run(max_actions=2)
        with sqlite3.connect(workload.memory.path) as db:
            db.execute("CREATE TABLE copied_memories AS SELECT * FROM memories")
            db.execute("DROP TABLE memories")
            db.execute("ALTER TABLE copied_memories RENAME TO memories")
            db.execute("DELETE FROM memories WHERE key='item-2'")
            db.execute("INSERT INTO memories SELECT * FROM memories WHERE key='item-1'")
        with self.assertRaisesRegex(RuntimeError, "incomplete or corrupted"):
            workload.run()

    def test_resume_rejects_duplicate_authenticated_outbox_events(self):
        def audit(event, details):
            number = json.loads(details)["action_number"]
            return {"status": "PASS", "response": {
                "ok": True, "protocol": "mathmesh-integration-audit-v1",
                "event_id": event["event_id"], "seq": number,
                "rowHash": "b" * 64, "replayed": False,
            }}

        workload = self.workload(checkpoint_authentication_key=b"k" * 32, propagate_events=True,
                                 integration_audit=audit, integration_audit_identity="test-service")
        workload.run(max_actions=2)
        with sqlite3.connect(workload.outbox.path) as db:
            db.execute("CREATE TABLE copied_outbox AS SELECT * FROM integration_outbox")
            db.execute("DROP TABLE integration_outbox")
            db.execute("ALTER TABLE copied_outbox RENAME TO integration_outbox")
            db.execute("DELETE FROM integration_outbox WHERE rowid=(SELECT max(rowid) FROM integration_outbox)")
            db.execute("INSERT INTO integration_outbox SELECT * FROM integration_outbox LIMIT 1")
        with self.assertRaisesRegex(RuntimeError, "invalid event"):
            workload.run()

    def test_event_is_checked_against_audit_after_resume(self):
        self.workload(propagate_events=True).run(max_actions=3)
        checkpoint = self.service.store.restore("qualification:run-1:result:3")
        event = checkpoint["event"]
        self.assertEqual(event["correlation_id"], checkpoint["request_id"])
        self.assertEqual(event["schema_version"], 1)
        self.workload(propagate_events=True).run()
        request_id = checkpoint["request_id"]
        agent, answer, _ = self.service.rows[request_id]
        self.service.rows[request_id] = (agent, answer, {**event, "action": "wrong"})
        with self.assertRaisesRegex(RuntimeError, "audit mismatch"):
            self.workload(propagate_events=True).run()

    def test_backend_execution_is_required_and_audited(self):
        self.service.execution = {"retrieval": "backend", "generation": "backend"}
        options = {"propagate_events": True, "require_backend_execution": True}
        self.workload(**options).run(max_actions=3)
        request_id = next(iter(self.service.rows))
        checkpoint = self.service.store.restore("qualification:run-1:result:3")
        self.assertEqual(checkpoint["execution"], self.service.execution)
        self.service.executions[request_id] = {"retrieval": "retrieval_cache", "generation": "backend"}
        with self.assertRaisesRegex(RuntimeError, "audit mismatch"):
            self.workload(**options).run()

    def test_cached_or_missing_execution_is_not_accepted(self):
        for execution in (None, {"retrieval": "not_run", "generation": "answer_cache"},
                          {"retrieval": "retrieval_cache", "generation": "backend"}):
            with self.subTest(execution=execution), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                service = FakeService(root / "memory.sqlite3")
                service.execution = execution
                workload = IntegratedMemoryWorkload(
                    root, "run", steps=2, retrieval_interval=2, distance_steps=1, agent_id="test",
                    service_identity="test", retriever=service, audit=service, propagate_events=True,
                    require_backend_execution=True,
                )
                with self.assertRaisesRegex(RuntimeError, "correctness or correlation"):
                    workload.run()

    def test_reconciliation_checks_backend_execution_in_audit(self):
        options = {"propagate_events": True, "require_backend_execution": True}
        self.service.execution = {"retrieval": "backend", "generation": "backend"}
        self.service.interrupt_after_write = True
        with self.assertRaises(KeyboardInterrupt):
            self.workload(**options).run(max_actions=3)
        self.service.interrupt_after_write = False
        request_id = next(iter(self.service.rows))
        self.service.executions[request_id] = {"retrieval": "not_run", "generation": "answer_cache"}
        with self.assertRaisesRegex(RuntimeError, "audit mismatch"):
            self.workload(**options).reconcile_pending_retrieval()
        self.assertEqual(self.workload(**options).journal.verify()["completed_step"], 2)
        self.service.executions[request_id] = self.service.execution
        result = self.workload(**options).reconcile_pending_retrieval()
        self.assertEqual(result["execution"], self.service.execution)
        self.assertTrue(result["recovered_from_audit"])

    def test_interrupted_remote_call_requires_reconciliation(self):
        self.service.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.workload().run(max_actions=3)
        self.service.interrupt = False
        with self.assertRaisesRegex(RuntimeError, "unresolved request intent"):
            self.workload().run()
        with self.assertRaisesRegex(RuntimeError, "failed action"):
            self.workload().run()
        self.assertEqual(self.service.rows, {})

    def test_journaled_response_loss_recovers_without_rewriting_failure_or_resending(self):
        audited = {}

        def audit(event, details):
            audited[event["event_id"]] = (event, details)
            return {"status": "PASS", "response": {
                "ok": True, "protocol": "mathmesh-integration-audit-v1",
                "event_id": event["event_id"], "seq": len(audited),
                "rowHash": "b" * 64, "replayed": False,
            }}

        options = {
            "propagate_events": True, "checkpoint_authentication_key": b"k" * 32,
            "integration_audit": audit, "integration_audit_identity": "test-service",
        }
        self.service.fail_after_write = True
        with self.assertRaises(ConnectionError):
            self.workload(**options).run(max_actions=3)
        self.service.fail_after_write = False
        workload = self.workload(**options)
        with self.assertRaisesRegex(RuntimeError, "failed action"):
            workload.run()
        request_id = next(iter(self.service.rows))
        original = self.service.rows.pop(request_id)
        with self.assertRaisesRegex(RuntimeError, "audit mismatch"):
            workload.reconcile_failed_retrieval()
        self.service.rows[request_id] = original
        recovered = workload.reconcile_failed_retrieval()
        self.assertEqual((recovered["action"], recovered["error_type"]), (3, "ConnectionError"))
        self.assertIn(original[2]["event_id"], audited)
        with sqlite3.connect(workload.journal.path) as db:
            payload = json.loads(db.execute(
                "SELECT payload FROM qualification_actions WHERE step=3"
            ).fetchone()[0])
        self.assertEqual((payload["status"], payload["error_type"]), ("FAIL", "ConnectionError"))
        self.assertEqual(len(self.service.rows), 1)
        completed = self.workload(**options).run()
        self.assertTrue(completed["complete"])
        self.assertEqual(completed["recovered_failed_actions"], 1)
        self.assertFalse(completed["all_journaled_actions_passed"])
        self.assertEqual(len(self.service.rows), 2)

    def test_failed_retrieval_recovery_requires_authentication_and_detects_tampering(self):
        self.service.fail_after_write = True
        with self.assertRaises(ConnectionError):
            self.workload(propagate_events=True).run(max_actions=3)
        with self.assertRaisesRegex(RuntimeError, "authenticated checkpoints"):
            self.workload(propagate_events=True).reconcile_failed_retrieval()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = FakeService(root / "memory.sqlite3")
            service.fail_after_write = True
            workload = IntegratedMemoryWorkload(
                root, "run", steps=2, retrieval_interval=2, distance_steps=1, agent_id="test",
                service_identity="test", retriever=service, audit=service, propagate_events=True,
                checkpoint_authentication_key=b"k" * 32,
            )
            with self.assertRaises(ConnectionError):
                workload.run()
            workload.reconcile_failed_retrieval()
            with sqlite3.connect(root / "memory.sqlite3") as db:
                db.execute("UPDATE checkpoints SET payload='{}' WHERE name='qualification:run:failure-recovery:3'")
            with self.assertRaises(IntegrityError):
                workload.run()

    def test_reconcile_committed_remote_action_without_resending(self):
        self.service.interrupt_after_write = True
        with self.assertRaises(KeyboardInterrupt):
            self.workload(propagate_events=True).run(max_actions=3)
        self.service.interrupt_after_write = False
        workload = self.workload(propagate_events=True)
        recovered = workload.reconcile_pending_retrieval()
        self.assertTrue(recovered["recovered_from_audit"])
        self.assertEqual(len(self.service.rows), 1)
        with sqlite3.connect(workload.journal.path) as db:
            payload = json.loads(db.execute(
                "SELECT payload FROM qualification_actions WHERE step=3"
            ).fetchone()[0])
        self.assertEqual(payload["action"], "reconcile_retrieve")
        self.assertTrue(self.workload(propagate_events=True).run()["complete"])
        self.assertEqual(len(self.service.rows), 2)

    def test_action_distance_survives_retrieval_reconciliation(self):
        options = {"retrieval_distances": (0, 3), "record_action_distances": True}
        self.service.interrupt_after_write = True
        with self.assertRaises(KeyboardInterrupt):
            self.workload(**options).run(max_actions=3)
        self.service.interrupt_after_write = False
        recovered = self.workload(**options).reconcile_pending_retrieval()
        self.assertEqual(recovered["distance_actions"], 1)
        self.assertTrue(self.workload(**options).run()["complete"])

    def test_reconciliation_requires_original_outbox_event_before_journaling(self):
        def audit(event, details):
            return {"status": "PASS", "response": {
                "ok": True, "protocol": "mathmesh-integration-audit-v1",
                "event_id": event["event_id"], "seq": 1,
                "rowHash": "b" * 64, "replayed": False,
            }}

        options = {
            "checkpoint_authentication_key": b"k" * 32, "propagate_events": True,
            "integration_audit": audit, "integration_audit_identity": "test-service",
        }
        self.service.interrupt_after_write = True
        with self.assertRaises(KeyboardInterrupt):
            self.workload(**options).run(max_actions=3)
        workload = self.workload(**options)
        intent = workload.memory.restore("qualification:run-1:intent:3")
        event_id = intent["event"]["event_id"]
        pending = workload.outbox.get(event_id)
        with sqlite3.connect(workload.outbox.path) as db:
            db.execute("DELETE FROM integration_outbox WHERE event_id=?", (event_id,))
        with self.assertRaisesRegex(RuntimeError, "differs from integration audit intent"):
            workload.reconcile_pending_retrieval()
        self.assertEqual(workload.journal.verify()["completed_step"], 2)
        workload.outbox.enqueue(pending["event"], pending["details"])
        self.assertTrue(workload.reconcile_pending_retrieval()["recovered_from_audit"])

    def test_reconciliation_missing_audit_does_not_advance_or_retry(self):
        self.service.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.workload().run(max_actions=3)
        self.service.interrupt = False
        workload = self.workload()
        with self.assertRaisesRegex(RuntimeError, "audit mismatch"):
            workload.reconcile_pending_retrieval()
        self.assertEqual(workload.journal.verify()["completed_step"], 2)
        self.assertEqual(self.service.rows, {})

    def test_reconcile_after_result_checkpoint_but_before_journal_commit(self):
        workload = self.workload(propagate_events=True)
        checkpoint = workload.memory.checkpoint

        def interrupt_after_result(name, state):
            checkpoint(name, state)
            if name.endswith(":result:3"):
                raise KeyboardInterrupt()

        workload.memory.checkpoint = interrupt_after_result
        with self.assertRaises(KeyboardInterrupt):
            workload.run(max_actions=3)
        recovered = self.workload(propagate_events=True).reconcile_pending_retrieval()
        self.assertNotIn("recovered_from_audit", recovered)
        self.assertEqual(len(self.service.rows), 1)
        self.assertTrue(self.workload(propagate_events=True).run()["complete"])

    def test_reconciliation_rejects_unhealthy_chain_and_corrupt_audit(self):
        self.service.interrupt_after_write = True
        with self.assertRaises(KeyboardInterrupt):
            self.workload(propagate_events=True).run(max_actions=3)
        self.service.interrupt_after_write = False
        self.service.health = lambda: {"status": "FAIL"}
        workload = self.workload(propagate_events=True)
        with self.assertRaisesRegex(RuntimeError, "chain health"):
            workload.reconcile_pending_retrieval()
        self.service.health = lambda: {"status": "PASS"}
        request_id = next(iter(self.service.rows))
        agent, answer, event = self.service.rows[request_id]
        self.service.rows[request_id] = (agent, answer, {**event, "action": "wrong"})
        with self.assertRaisesRegex(RuntimeError, "audit mismatch"):
            workload.reconcile_pending_retrieval()
        self.assertEqual(workload.journal.verify()["completed_step"], 2)

    def test_interrupted_memory_write_replays_without_duplicate_versions(self):
        workload = self.workload()
        original_put_many = workload.memory.put_many

        def interrupt_after_commit(*args, **kwargs):
            original_put_many(*args, **kwargs)
            raise KeyboardInterrupt()

        workload.memory.put_many = interrupt_after_commit
        with self.assertRaises(KeyboardInterrupt):
            workload.run(max_actions=1)
        self.assertEqual(self.workload().run(max_actions=1)["completed_step"], 1)
        self.assertEqual([1], [record.version for record in self.service.store.versions("item-1")])
        self.assertEqual([1], [record.version for record in self.service.store.versions("current")])

    def test_stop_check_prevents_admission_and_preserves_resume(self):
        class Stop:
            def check(self):
                raise RuntimeError("resource stop")

        with self.assertRaisesRegex(RuntimeError, "resource stop"):
            self.workload().run(supervisor=Stop())
        self.assertEqual(self.workload().run(max_actions=1)["completed_step"], 1)

    def test_sqlite_audit_requires_single_matching_release(self):
        path = self.root / "audit.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE log(request_id, agent_id, decision, payload)")
            db.execute("INSERT INTO log VALUES (?, ?, ?, ?)", ("id", "agent", "release", '{"answer":"fact"}'))
        audit = SQLiteRagAudit(path)
        audit.verify_release("id", "agent", "fact")
        with self.assertRaisesRegex(RuntimeError, "matching release"):
            audit.verify_release("id", "agent", "different")
        with self.assertRaisesRegex(RuntimeError, "matching release"):
            audit.verify_release("id", "agent", "fact", {"schema_version": 1})
        with sqlite3.connect(path) as db:
            db.execute("INSERT INTO log VALUES (?, ?, ?, ?)", ("id", "agent", "release", '{"answer":"fact"}'))
        with self.assertRaisesRegex(RuntimeError, "matching release"):
            audit.verify_release("id", "agent", "fact")

    def test_loop_gate_waits_without_bypassing_limit(self):
        path = self.root / "loops.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE loops(agent_id, created_at)")
            db.executemany("INSERT INTO loops VALUES (?, ?)", [("agent", time.time())] * 3)
        audit = SQLiteRagAudit(path)
        with self.assertRaisesRegex(TimeoutError, "loop-gate"):
            audit.wait_for_capacity("agent", 0.02, None)
        audit.wait_for_capacity("other-agent", 0.02, None)


if __name__ == "__main__":
    unittest.main()

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from ai_reliability.memory import MemoryStore
from qualification.integrated_memory_workload import IntegratedMemoryWorkload, SQLiteRagAudit


class FakeService:
    def __init__(self, path, *, interrupt=False):
        self.store = MemoryStore(path, retention_days=None)
        self.rows = {}
        self.interrupt = interrupt

    def govern_query(self, agent_id, query, experiment_id, **kwargs):
        if self.interrupt:
            raise KeyboardInterrupt()
        answer = self.store.get(query.removeprefix("retrieve memory ")).value
        event = kwargs.get("event")
        self.rows[experiment_id] = (agent_id, answer, event)
        result = {"status": "PASS", "response_metadata": {"released": True}, "answer": answer}
        if event is not None:
            result["event"] = event
        return result

    def verify_release(self, request_id, agent_id, answer, event=None):
        if self.rows.get(request_id) != (agent_id, answer, event):
            raise RuntimeError("audit mismatch")

    def wait_for_capacity(self, agent_id, timeout_seconds, supervisor):
        return None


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

    def test_resume_rejects_lost_memory_and_missing_audit(self):
        self.workload().run(max_actions=3)
        self.service.rows.clear()
        with self.assertRaisesRegex(RuntimeError, "audit mismatch"):
            self.workload().run()
        with sqlite3.connect(self.root / "memory.sqlite3") as db:
            db.execute("DELETE FROM memories WHERE key='item-1'")
        with self.assertRaisesRegex(RuntimeError, "incomplete or corrupted"):
            self.workload().run()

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

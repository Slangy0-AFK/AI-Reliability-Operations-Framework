import os
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_reliability.events import EventBus
from ai_reliability.memory import MemoryStore
from ai_reliability.observability import Metrics
from ai_reliability.qualification_journal import QualificationJournal


class QualificationJournalTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "actions.sqlite3"

    def test_resume_hashes_and_shared_observability(self):
        metrics = Metrics()
        events = EventBus()
        observed = []
        events.subscribe("qualification.action", observed.append)
        journal = QualificationJournal(self.path, "run-1", {"version": 1}, metrics=metrics, events=events)
        self.assertEqual(journal.run_step(1, "zeta", "cache", "check", {"secret": "sensitive_value_marker"},
                                          lambda: {"result": "sensitive_value_marker"}), {"result": "sensitive_value_marker"})
        reopened = QualificationJournal(self.path, "run-1", {"version": 1})
        self.assertEqual(reopened.verify()["completed_step"], 1)
        with self.assertRaises(ValueError):
            reopened.run_step(1, "zeta", "cache", "check", {}, lambda: None)
        with self.assertRaises(ValueError):
            QualificationJournal(self.path, "run-1", {"version": 2})
        self.assertEqual(metrics.snapshot()["qualification.action.success"], 1)
        self.assertEqual(observed[0].trace_id, "run-1")
        self.assertNotIn("sensitive_value_marker", self.path.read_bytes().decode("latin1"))

    def test_failed_action_is_recorded_and_propagated_without_error_message(self):
        journal = QualificationJournal(self.path, "run-1", {})

        def fail():
            raise RuntimeError("sensitive_value_marker")

        with self.assertRaisesRegex(RuntimeError, "sensitive_value_marker"):
            journal.run_step(1, "framework", "failure", "inject", {}, fail)
        self.assertEqual(journal.verify()["completed_step"], 1)
        with sqlite3.connect(self.path) as db:
            payload = db.execute("SELECT payload FROM qualification_actions").fetchone()[0]
        self.assertIn('"status":"FAIL"', payload)
        self.assertIn('"error_type":"RuntimeError"', payload)
        self.assertNotIn("sensitive_value_marker", payload)

    def test_resource_samples_are_persisted_and_sampler_failure_is_recorded(self):
        journal = QualificationJournal(self.path, "run-1", {})
        journal.run_step(1, "framework", "memory", "write", {}, lambda: 1,
                         resource_sampler=lambda: {"tree_rss_bytes": 123})
        with sqlite3.connect(self.path) as db:
            payload = json.loads(db.execute("SELECT payload FROM qualification_actions WHERE step=1").fetchone()[0])
        self.assertEqual(payload["resources"]["sampled_process_tree"]["tree_rss_bytes"], 123)
        with self.assertRaises(TypeError):
            journal.run_step(2, "framework", "memory", "write", {}, lambda: 2,
                             resource_sampler=lambda: ["invalid"])
        self.assertEqual(journal.verify()["completed_step"], 2)
        with sqlite3.connect(self.path) as db:
            payload = json.loads(db.execute("SELECT payload FROM qualification_actions WHERE step=2").fetchone()[0])
        self.assertEqual(payload["status"], "FAIL")

    def test_corruption_and_disk_guard_fail_closed(self):
        journal = QualificationJournal(self.path, "run-1", {})
        journal.run_step(1, "framework", "math", "check", {}, lambda: 1)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE qualification_actions SET payload = ? WHERE step = 1", ('{"modified":true}',))
        with self.assertRaises(ValueError):
            journal.verify()
        other = QualificationJournal(Path(self.directory.name) / "guard.sqlite3", "run-2", {},
                                     min_free_bytes=10**30)
        with self.assertRaisesRegex(RuntimeError, "free-space"):
            other.run_step(1, "framework", "math", "check", {}, lambda: 1)
        self.assertEqual(other.verify()["completed_step"], 0)

    def test_authenticated_checkpoint_rejects_rewritten_chain_and_missing_keys(self):
        key = b"k" * 32
        journal = QualificationJournal(self.path, "authenticated", {"workload": 1}, authentication_key=key)
        journal.run_step(1, "framework", "memory", "write", {}, lambda: 1)
        self.assertEqual(QualificationJournal(
            self.path, "authenticated", {"workload": 1}, authentication_key=key
        ).verify()["completed_step"], 1)
        for supplied in (None, b"x" * 32):
            with self.subTest(key_present=supplied is not None), self.assertRaises(ValueError):
                QualificationJournal(self.path, "authenticated", {"workload": 1}, authentication_key=supplied)
        with sqlite3.connect(self.path) as db:
            previous, payload = db.execute(
                "SELECT previous_hash, payload FROM qualification_actions WHERE run_id='authenticated' AND step=1"
            ).fetchone()
            payload = payload.replace('"status":"PASS"', '"status":"FAIL"')
            forged_hash = hashlib.sha256((previous + payload).encode()).hexdigest()
            db.execute("UPDATE qualification_actions SET payload=?, row_hash=? WHERE run_id='authenticated'",
                       (payload, forged_hash))
            db.execute("UPDATE qualification_runs SET head_hash=? WHERE run_id='authenticated'", (forged_hash,))
        with self.assertRaisesRegex(ValueError, "authentication"):
            journal.verify()
        with self.assertRaisesRegex(ValueError, "authentication"):
            journal.run_step(2, "framework", "memory", "write", {}, lambda: self.fail("unsafe execution"))

    def test_authenticated_journal_does_not_upgrade_unsigned_runs_or_ignore_missing_tags(self):
        key = b"k" * 32
        QualificationJournal(self.path, "unsigned", {})
        with self.assertRaisesRegex(ValueError, "not configured"):
            QualificationJournal(self.path, "unsigned", {}, authentication_key=key)
        QualificationJournal(self.path, "signed", {}, authentication_key=key)
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM qualification_authenticated_heads WHERE run_id='signed'")
        with self.assertRaisesRegex(ValueError, "requires"):
            QualificationJournal(self.path, "signed", {})
        with self.assertRaisesRegex(ValueError, "no authenticated checkpoint"):
            QualificationJournal(self.path, "signed", {}, authentication_key=key)
        with self.assertRaises(ValueError):
            QualificationJournal(self.path, "new", {}, authentication_key=b"short")

    def test_interrupted_transaction_does_not_skip_or_duplicate_step(self):
        journal = QualificationJournal(self.path, "run-1", {})
        journal.run_step(1, "framework", "math", "first", {}, lambda: 1)
        code = (
            "import os,sys; from ai_reliability.qualification_journal import QualificationJournal; "
            "j=QualificationJournal(sys.argv[1], 'run-1', {}); "
            "j.run_step(2, 'framework', 'math', 'interrupt', {}, lambda: os._exit(23))"
        )
        result = subprocess.run([sys.executable, "-c", code, str(self.path)],
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, check=False)
        self.assertEqual(result.returncode, 23)
        resumed = QualificationJournal(self.path, "run-1", {})
        self.assertEqual(resumed.verify()["completed_step"], 1)
        resumed.run_step(2, "framework", "math", "resume", {}, lambda: 2)
        self.assertEqual(resumed.verify()["completed_step"], 2)

    def test_replay_after_memory_commit_and_journal_interruption_is_idempotent(self):
        memory_path = Path(self.directory.name) / "memory.sqlite3"
        QualificationJournal(self.path, "run-1", {})
        code = (
            "import os,sys; from ai_reliability.qualification_journal import QualificationJournal; "
            "from ai_reliability.memory import MemoryStore; "
            "j=QualificationJournal(sys.argv[1], 'run-1', {}); "
            "m=MemoryStore(sys.argv[2]); "
            "def_op=lambda: (m.put_many([('a','one','test'),('a','two','test')], "
            "idempotency_key='run-1:1'), os._exit(23)); "
            "j.run_step(1, 'framework', 'memory', 'batch', {}, def_op)"
        )
        process = subprocess.run(
            [sys.executable, "-c", code, str(self.path), str(memory_path)],
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, check=False,
        )
        self.assertEqual(process.returncode, 23)
        journal = QualificationJournal(self.path, "run-1", {})
        self.assertEqual(journal.verify()["completed_step"], 0)
        store = MemoryStore(memory_path)
        records = journal.run_step(
            1, "framework", "memory", "batch", {},
            lambda: [record.version for record in store.put_many(
                [("a", "one", "test"), ("a", "two", "test")], idempotency_key="run-1:1"
            )],
        )
        self.assertEqual(records, [1, 2])
        self.assertEqual([1, 2], [record.version for record in store.versions("a")])
        self.assertEqual(journal.verify()["completed_step"], 1)


if __name__ == "__main__":
    unittest.main()

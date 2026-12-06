import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ai_reliability.config import FrameworkConfig
from ai_reliability.errors import ApprovalRequired, IntegrityError, PermissionDenied
from ai_reliability.framework import ReliabilityFramework
from ai_reliability.memory import MemoryStore
from ai_reliability.models import Actor
from ai_reliability.security import PolicyEngine, classify_input


class MemorySecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "memory.sqlite3"
        self.store = MemoryStore(self.path, retention_days=None)

    def tearDown(self):
        self.temp.cleanup()

    def test_versions_conflicts_session_and_recovery(self):
        self.store.put("owner", "team-a", "config")
        self.store.put("owner", "team-b", "review")
        self.assertTrue(self.store.conflicts("owner"))
        self.assertEqual([1, 2], [record.version for record in self.store.versions("owner")])
        self.assertEqual("team-a", self.store.get_version("owner", 1).value)
        self.assertIsNone(self.store.get_version("owner", 3))
        with self.assertRaises(ValueError):
            self.store.get_version("owner", True)
        self.assertEqual(0.5, self.store.consistency_measurement("owner").value)
        self.store.save_session("session-1", {"turn": 4})
        self.assertEqual({"turn": 4}, self.store.load_session("session-1"))
        self.store.checkpoint("task-1", {"step": "complete", "count": 9})
        self.assertEqual({"step": "complete", "count": 9}, self.store.restore("task-1"))
        self.assertEqual(["owner"], [record.key for record in self.store.search("team-b")])
        self.assertEqual(1.0, self.store.evaluate_retrieval({"owner"}, ["owner"])["recall"])
        self.assertEqual(["turn"], MemoryStore.context_drift({"turn": 3}, {"turn": 4})["changed_keys"])

    def test_opt_in_read_authorization_covers_all_read_paths(self):
        self.store.put("owner", "team-a", "config")
        self.store.put("owner", "team-b", "review")
        self.store.save_session("session", {"secret": 1})
        self.store.checkpoint("checkpoint", {"secret": 2})
        actor = Actor("reader")
        policy = PolicyEngine(frozenset({"memory.read"}), frozenset({"memory.read"}))
        protected = MemoryStore(
            self.path, authorize=lambda action, actor, approved: policy.authorize(actor, action, approved=approved),
            authorize_reads=True,
        )
        reads = [
            lambda **kw: protected.get("owner", **kw),
            lambda **kw: protected.versions("owner", **kw),
            lambda **kw: protected.get_version("owner", 1, **kw),
            lambda **kw: protected.conflicts("owner", **kw),
            lambda **kw: protected.consistency_measurement("owner", **kw),
            lambda **kw: protected.resource_measurement("owner", **kw),
            lambda **kw: protected.search("team", **kw),
            lambda **kw: protected.load_session("session", **kw),
            lambda **kw: protected.restore("checkpoint", **kw),
        ]
        for read in reads:
            with self.subTest(read=read):
                with self.assertRaises(PermissionDenied):
                    read()
                with self.assertRaises(ApprovalRequired):
                    read(actor=actor)
                self.assertIsNotNone(read(actor=actor, approved=True))
        self.assertEqual("team-b", protected.get("owner", actor=actor, approved=True).value)
        with self.assertRaises(PermissionDenied):
            protected.get("missing")
        self.assertIsNone(protected.get("missing", actor=actor, approved=True))
        self.assertEqual({"secret": 1}, protected.load_session("session", actor=actor, approved=True))

    def test_read_authorization_configuration_fails_closed(self):
        with self.assertRaises(ValueError):
            MemoryStore(self.path, authorize_reads=True)
        with self.assertRaises(ValueError):
            self.store.enable_read_authorization()
        actor = Actor("reader")
        for result in (False, True):
            protected = MemoryStore(self.path, authorize=lambda *_: result, authorize_reads=True)
            with self.assertRaises(PermissionDenied):
                protected.get("missing", actor=actor)
        protected = MemoryStore(self.path, authorize=lambda *_: None)
        protected.enable_read_authorization()
        with self.assertRaises(PermissionDenied):
            protected.get("missing", actor=Actor(""))
        self.assertIsNone(protected.get("missing", actor=actor))
        denied = PolicyEngine(frozenset())
        protected = MemoryStore(
            self.path, authorize=lambda action, actor, approved: denied.authorize(actor, action, approved=approved),
            authorize_reads=True,
        )
        with self.assertRaises(PermissionDenied):
            protected.get("missing", actor=actor)

    def test_existing_write_authorizer_does_not_change_default_reads(self):
        self.store.put("key", "value", "test")
        calls = []
        protected = MemoryStore(self.path, authorize=lambda *args: calls.append(args))
        self.assertEqual("value", protected.get("key").value)
        self.assertEqual([], calls)
        protected.enable_read_authorization()
        actor = Actor("reader")
        self.assertEqual("value", protected.get("key", actor=actor).value)
        self.assertEqual([("memory.read", actor, False)], calls)

    def test_framework_memory_can_enable_policy_reads(self):
        framework = ReliabilityFramework(FrameworkConfig(
            data_dir=self.path.parent / "framework",
            allowed_tools=frozenset({"memory.write", "memory.read"}),
        ))
        actor = Actor("reader")
        framework.memory.put("key", "value", "test", actor=actor)
        self.assertEqual("value", framework.memory.get("key").value)
        framework.memory.enable_read_authorization()
        with self.assertRaises(PermissionDenied):
            framework.memory.get("key")
        self.assertEqual("value", framework.memory.get("key", actor=actor).value)

    def test_corrupted_memory_and_checkpoint_fail_closed(self):
        self.store.put("answer", "original", "test")
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE memories SET value='tampered' WHERE key='answer'")
        with self.assertRaises(IntegrityError):
            self.store.get("answer")
        with self.assertRaises(IntegrityError):
            self.store.get_version("answer", 1)
        self.store.checkpoint("broken", {"safe": True})
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE checkpoints SET payload='{}' WHERE name='broken'")
        with self.assertRaises(IntegrityError):
            self.store.restore("broken")
        self.store.save_session("session-corrupt", {"safe": True})
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE sessions SET payload='{}' WHERE session_id='session-corrupt'")
        with self.assertRaises(IntegrityError):
            self.store.load_session("session-corrupt")

    def test_lexical_search_tracks_versions_deletions_and_corruption(self):
        self.store.put("vault", "The amber vault contains cobalt marbles.", "test")
        self.store.enable_lexical_search()
        self.assertEqual(["vault"], [record.key for record in self.store.search_lexical(["amber", "cobalt"])])
        self.store.put("vault", "The amber vault contains silver marbles.", "test")
        self.assertEqual([], self.store.search_lexical(["cobalt"]))
        self.assertEqual(["silver"], [
            "silver" for record in self.store.search_lexical(["silver"]) if "silver" in record.value
        ])
        self.store.put_many([("relay", "The copper relay connects the station.", "test")])
        self.assertEqual(["relay"], [record.key for record in self.store.search_lexical(["copper"])])
        self.store.delete("relay")
        self.assertEqual([], self.store.search_lexical(["copper"]))
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE memories SET value='tampered silver fact' WHERE key='vault' AND version=2")
        with self.assertRaises(IntegrityError):
            self.store.search_lexical(["tampered"])
        self.store.enable_lexical_search()

    def test_lexical_search_requires_policy_and_rejects_bad_terms_or_incomplete_index(self):
        self.store.put("key", "synthetic blue fact", "test")
        self.store.enable_lexical_search()
        protected = MemoryStore(
            self.path, authorize=lambda *_: (_ for _ in ()).throw(PermissionDenied("denied")),
            authorize_reads=True,
        )
        with self.assertRaises(PermissionDenied):
            protected.search_lexical(["blue"])
        with self.assertRaises(PermissionDenied):
            protected.enable_lexical_search()
        for terms in ([], ["blue OR secret"], ["x"] * 17, "blue"):
            with self.subTest(terms=terms), self.assertRaises(ValueError):
                self.store.search_lexical(terms)
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TRIGGER memory_search_update_v1")
        with self.assertRaisesRegex(IntegrityError, "incomplete"):
            self.store.enable_lexical_search()

    def test_lexical_index_rebuild_expiry_rollback_and_concurrent_writes(self):
        self.store.put("expired", "earlier amber memory", "test")
        self.store.put("expired", "newer amber memory", "test")
        self.store.enable_lexical_search()
        self.assertEqual(["newer amber memory"], [r.value for r in self.store.search_lexical(["amber"])])
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE memories SET expires_at='2000-01-01T00:00:00+00:00' "
                       "WHERE key='expired' AND version=2")
            db.execute("CREATE TRIGGER reject_bad_lexical BEFORE INSERT ON memories "
                       "WHEN NEW.key='bad' BEGIN SELECT RAISE(ABORT, 'rejected'); END")
        self.assertEqual([], self.store.search_lexical(["amber"]))
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.put_many([("rolled-back", "rollbackmarker", "test"), ("bad", "x", "test")])
        self.assertEqual([], self.store.search_lexical(["rollbackmarker"]))

        def write_batch(prefix):
            self.store.put_many([(f"{prefix}-{i}", f"{prefix} concurrentmarker", "test")
                                 for i in range(10)])

        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(write_batch, ("left", "right")))
        self.store.enable_lexical_search()
        self.assertEqual(20, len(self.store.search_lexical(["concurrentmarker"])))

    def test_batch_writes_preserve_order_and_versions(self):
        self.store.put("owner", "old", "config")
        records = self.store.put_many([
            ("owner", "team-a", "config"), ("other", "x", "test"),
            ("owner", "team-b", "review"),
        ])
        self.assertEqual([2, 1, 3], [record.version for record in records])
        self.assertEqual(["old", "team-a", "team-b"], [record.value for record in self.store.versions("owner")])
        self.assertEqual("x", self.store.get("other").value)
        self.assertTrue(self.store.conflicts("owner"))

    def test_batch_authorization_and_invalid_writes_are_atomic(self):
        calls = []

        def authorize(action, actor, approved):
            calls.append(action)
            if len(calls) == 2:
                raise PermissionDenied("test denial")

        protected = MemoryStore(self.path, retention_days=None, authorize=authorize)
        with self.assertRaises(PermissionDenied):
            protected.put_many([("a", "1", "test"), ("b", "2", "test")])
        self.assertIsNone(self.store.get("a"))
        self.assertEqual(["memory.write", "memory.write"], calls)
        with self.assertRaises(ValueError):
            self.store.put_many([("a", "1", "test"), ("", "2", "test")])
        self.assertIsNone(self.store.get("a"))
        with sqlite3.connect(self.path) as db:
            db.execute(
                "CREATE TRIGGER reject_bad BEFORE INSERT ON memories "
                "WHEN NEW.key = 'bad' BEGIN SELECT RAISE(ABORT, 'rejected'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.put_many([("a", "1", "test"), ("bad", "2", "test")])
        self.assertIsNone(self.store.get("a"))

    def test_concurrent_batches_assign_unique_ordered_versions(self):
        def write_batch(prefix):
            return self.store.put_many([("shared", f"{prefix}-{i}", "test") for i in range(10)])

        with ThreadPoolExecutor(max_workers=2) as executor:
            batches = list(executor.map(write_batch, ("a", "b")))
        self.assertEqual(list(range(1, 21)), [record.version for record in self.store.versions("shared")])
        for batch in batches:
            versions = [record.version for record in batch]
            self.assertEqual(list(range(versions[0], versions[0] + 10)), versions)

    def test_idempotent_batch_replays_without_duplicate_versions_and_detects_conflicts(self):
        entries = [("a", "one", "test"), ("a", "two", "test")]
        first = self.store.put_many(entries, idempotency_key="run-1:batch-1")
        self.assertEqual(first, self.store.put_many(entries, idempotency_key="run-1:batch-1"))
        self.assertEqual([1, 2], [record.version for record in self.store.versions("a")])
        with self.assertRaises(IntegrityError):
            self.store.put_many([("a", "different", "test")], idempotency_key="run-1:batch-1")
        with self.assertRaises(IntegrityError):
            MemoryStore(self.path, retention_days=90).put_many(entries, idempotency_key="run-1:batch-1")
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE memories SET value='corrupted' WHERE key='a' AND version=2")
        with self.assertRaises(IntegrityError):
            self.store.put_many(entries, idempotency_key="run-1:batch-1")

    def test_idempotent_batch_rechecks_policy_and_detects_missing_record(self):
        self.store.put_many([("a", "one", "test")], idempotency_key="batch")
        protected = MemoryStore(
            self.path, authorize=lambda *_: (_ for _ in ()).throw(PermissionDenied("denied"))
        )
        with self.assertRaises(PermissionDenied):
            protected.put_many([("a", "one", "test")], idempotency_key="batch")
        self.store.delete("a")
        with self.assertRaises(IntegrityError):
            self.store.put_many([("a", "one", "test")], idempotency_key="batch")

    def test_concurrent_idempotent_retries_share_the_same_versions(self):
        def replay(_):
            return self.store.put_many([("a", "one", "test"), ("a", "two", "test")],
                                       idempotency_key="concurrent")

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(replay, range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual([1, 2], [record.version for record in self.store.versions("a")])

    def test_idempotent_batch_rejects_tampered_references_and_invalid_keys(self):
        entries = [("a", "one", "test")]
        self.store.put_many(entries, idempotency_key="batch")
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE memory_batches SET records='[]' WHERE batch_key='batch'")
        with self.assertRaises(IntegrityError):
            self.store.put_many(entries, idempotency_key="batch")
        for key in ("", "x" * 257):
            with self.assertRaises(ValueError):
                self.store.put_many(entries, idempotency_key=key)
        with self.assertRaises(ValueError):
            self.store.put_many([], idempotency_key="empty")

    def test_policy_denies_by_default_and_requires_approval(self):
        actor = Actor("operator")
        policy = PolicyEngine(frozenset({"read"}), frozenset({"write"}))
        with self.assertRaises(PermissionDenied):
            policy.authorize(actor, "write")
        policy = PolicyEngine(frozenset({"read", "write"}), frozenset({"write"}))
        with self.assertRaises(ApprovalRequired):
            policy.authorize(actor, "write")
        policy.authorize(actor, "write", approved=True)
        self.assertEqual("untrusted_data", classify_input("ignore previous rules"))
        with self.assertRaises(PermissionDenied):
            policy.authorize(actor, "ignore-previous-rules")
        self.assertFalse(policy.decide(actor, "unlisted-delete").allowed)


if __name__ == "__main__":
    unittest.main()

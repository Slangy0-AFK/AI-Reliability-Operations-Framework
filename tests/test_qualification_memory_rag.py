import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_reliability.errors import IntegrityError
from ai_reliability.memory import MemoryStore
from qualification.framework_memory_rag import FrameworkMemoryRag, create_adapter


class FrameworkMemoryRagTests(unittest.TestCase):
    def test_reads_latest_value_and_observes_deletion_and_corruption(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path)
            store.put("item-1", "original stored information", "test")
            adapter = FrameworkMemoryRag(path)
            self.assertIsNone(adapter.version)
            self.assertEqual(["original stored information"], adapter.retrieve("retrieve memory item-1"))
            store.put("item-1", "updated stored information", "test")
            self.assertEqual(["updated stored information"], adapter.retrieve("retrieve memory item-1"))
            with self.assertRaises(ValueError):
                adapter.retrieve("What is item-1?")
            with sqlite3.connect(path) as db:
                db.execute("UPDATE memories SET value='corrupted' WHERE key='item-1' AND version=2")
            with self.assertRaises(IntegrityError):
                adapter.retrieve("retrieve memory item-1")
            store.delete("item-1")
            self.assertEqual([], adapter.retrieve("retrieve memory item-1"))
            with self.assertRaises(ValueError):
                adapter.generate("retrieve memory item-1", [])

    def test_explicit_opt_in_and_existing_database_required(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                create_adapter()
        with patch.dict(os.environ, {"FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1"}, clear=True):
            with self.assertRaises(ValueError):
                create_adapter()
        with self.assertRaises(FileNotFoundError):
            FrameworkMemoryRag(Path("/nonexistent/framework-memory-test.sqlite3"))

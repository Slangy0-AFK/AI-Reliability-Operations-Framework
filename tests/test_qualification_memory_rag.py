import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from ai_reliability.errors import IntegrityError, PermissionDenied
from ai_reliability.memory import MemoryStore
from qualification.framework_memory_rag import FrameworkMemoryRag, create_adapter
from qualification.pretrained_memory_rag import PretrainedMemoryRag, create_adapter as create_pretrained_adapter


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

    def test_test_only_rag_cannot_read_a_protected_store_without_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            MemoryStore(path).put("key", "secret", "test")
            adapter = FrameworkMemoryRag(path)
            adapter.store = MemoryStore(path, authorize=lambda *_: None, authorize_reads=True)
            with self.assertRaises(PermissionDenied):
                adapter.retrieve("retrieve memory key")
            model_adapter = PretrainedMemoryRag(adapter, object())
            with self.assertRaises(PermissionDenied):
                model_adapter.retrieve("retrieve memory key")

    def test_pretrained_generator_uses_model_tokens_and_enforces_context_limit(self):
        class Tokenizer:
            eos_token_id = 0

            def decode(self, tokens, skip_special_tokens):
                return " ".join(str(token) for token in tokens)

            def apply_chat_template(self, messages, tokenize, add_generation_prompt):
                return [7, 8]

        class Runner:
            tokenizer = Tokenizer()
            max_tokens = 5

            def __init__(self):
                self.calls = []

            def generate_tokens(self, tokens, *, max_new_tokens, eos_token_id):
                self.calls.append(tokens)
                return {"token_ids": [5]}

            def generate_tokens_replay(self, tokens, *, max_new_tokens, eos_token_id):
                self.calls.append(tokens)
                return {"token_ids": [6]}

            def generate_tokens_replay_equivalent(self, tokens, *, max_new_tokens, eos_token_id):
                self.calls.append(tokens)
                return {"token_ids": [7]}

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            MemoryStore(path).put("key", "stored fact", "test")
            runner = Runner()
            adapter = PretrainedMemoryRag(FrameworkMemoryRag(path), runner, max_new_tokens=2)
            self.assertEqual("5", adapter.generate("retrieve memory key", adapter.retrieve("retrieve memory key")))
            self.assertEqual([[7, 8]], runner.calls)
            replay = PretrainedMemoryRag(FrameworkMemoryRag(path), runner, max_new_tokens=2,
                                         decode_mode="replay")
            self.assertEqual("6", replay.generate("retrieve memory key", ["stored fact"]))
            equivalent = PretrainedMemoryRag(FrameworkMemoryRag(path), runner, max_new_tokens=2,
                                             decode_mode="replay-equivalent")
            self.assertEqual("7", equivalent.generate("retrieve memory key", ["stored fact"]))
            with self.assertRaisesRegex(ValueError, "decode_mode"):
                PretrainedMemoryRag(FrameworkMemoryRag(path), runner, decode_mode="invalid")
            runner.max_tokens = 3
            with self.assertRaisesRegex(ValueError, "context"):
                adapter.generate("retrieve memory key", ["stored fact"])
            with self.assertRaisesRegex(ValueError, "tokenizer input"):
                adapter.generate("retrieve memory key", ["x" * 97])

    def test_pretrained_configuration_is_checked_before_model_initialization(self):
        module = ModuleType("adapters.zeta_pretrained_runner")
        module.MODEL_ID, module.MODEL_REVISION = "test", "revision"

        class Runner:
            def __init__(self, path, **limits):
                self.limits = limits

            def initialize(self, **kwargs):
                pass

        module.PretrainedZetaRunner = Runner
        env = {
            "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1",
            "FRAMEWORK_MEMORY_RAG_PATH": "unused",
            "FRAMEWORK_RAG_MODEL_DIRECTORY": "unused",
            "FRAMEWORK_RAG_MAX_TOKENS": "200",
            "FRAMEWORK_RAG_MAX_NEW_TOKENS": "24",
            "FRAMEWORK_RAG_MAX_REQUEST_BYTES": "1000",
            "FRAMEWORK_RAG_MAX_ATTENTION_WORK": "2000",
        }
        with patch.dict(os.environ, env, clear=True), \
             patch.dict("sys.modules", {"adapters.zeta_pretrained_runner": module}), \
             patch("qualification.pretrained_memory_rag.FrameworkMemoryRag", return_value=object()):
            adapter = create_pretrained_adapter()
            self.assertEqual(adapter.max_new_tokens, 24)
            self.assertEqual(adapter.runner.limits, {
                "max_tokens": 200, "max_request_bytes": 1000, "max_attention_work": 2000,
            })
            for name, value in (("FRAMEWORK_RAG_MAX_TOKENS", "8193"),
                                ("FRAMEWORK_RAG_MAX_NEW_TOKENS", "200"),
                                ("FRAMEWORK_RAG_MAX_REQUEST_BYTES", "536870913"),
                                ("FRAMEWORK_RAG_MAX_ATTENTION_WORK", "-1")):
                with self.subTest(name=name), patch.dict(os.environ, {name: value}), \
                     patch.object(module, "PretrainedZetaRunner", side_effect=AssertionError("loaded")):
                    with self.assertRaises(ValueError):
                        create_pretrained_adapter()

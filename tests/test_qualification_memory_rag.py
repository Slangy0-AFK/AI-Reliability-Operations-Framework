import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from ai_reliability.errors import IntegrityError, PermissionDenied
from ai_reliability.memory import MemoryStore
from qualification.framework_memory_rag import (
    FrameworkMemoryHybridRag, FrameworkMemoryRag, FrameworkMemorySearchRag, StructuredQualificationRag,
    create_adapter,
)
from qualification.pretrained_memory_rag import PretrainedMemoryRag, create_adapter as create_pretrained_adapter
from qualification.grounded_questions import build_question
from qualification.supervised_small_model_probe import main as supervised_model_probe


class FrameworkMemoryRagTests(unittest.TestCase):
    def test_supervised_probe_stops_on_low_host_memory_and_preserves_output(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "evidence.json"
            args = ["supervised_small_model_probe", "--kind", "zeta",
                    "--recall-repository", directory, "--zeta-repository", directory,
                    "--model-directory", directory, "--output", str(output)]
            with patch("sys.argv", args), \
                 patch("qualification.supervised_small_model_probe._read_kib", return_value=0), \
                 patch("qualification.supervised_small_model_probe.subprocess.Popen") as launch:
                with self.assertRaises(SystemExit):
                    supervised_model_probe()
                launch.assert_not_called()
                self.assertIn('"execution_status": "BLOCKED"', output.read_text())
                with self.assertRaises(FileExistsError):
                    supervised_model_probe()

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

    def test_lexical_backend_retrieves_actual_current_facts_and_deletions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, retention_days=None)
            store.put("vault", "The amber vault contains cobalt marbles.", "test")
            store.put("relay", "The copper relay connects the north station.", "test")
            adapter = FrameworkMemorySearchRag(path)
            self.assertIn("The amber vault contains cobalt marbles.",
                          adapter.retrieve("What is inside the amber vault?"))
            self.assertEqual(["The copper relay connects the north station."],
                             adapter.retrieve("Where does the copper relay connect?"))
            self.assertEqual([], adapter.retrieve("What happened to the zircon?"))
            store.put("vault", "The amber vault contains silver marbles.", "test")
            self.assertEqual([], adapter.retrieve("Find cobalt."))
            store.delete("relay")
            self.assertEqual([], adapter.retrieve("Find copper."))
            adapter.store = MemoryStore(path, authorize=lambda *_: None, authorize_reads=True)
            with self.assertRaises(PermissionDenied):
                adapter.retrieve("Find silver.")
            with self.assertRaises(ValueError):
                FrameworkMemorySearchRag(path).retrieve("the and or")

    def test_hybrid_backend_reads_current_key_and_searches_multiple_facts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, retention_days=None)
            store.put("current", "The amber vault contains cobalt marbles.", "test")
            store.put("current", "The amber vault contains silver marbles.", "test")
            store.put("relay", "The copper relay connects the north station.", "test")
            adapter = FrameworkMemoryHybridRag(path)
            self.assertEqual(adapter.retrieve("retrieve memory current"),
                             ["The amber vault contains silver marbles."])
            question = build_question("conflicting-fact", 1, 2, lambda n: str(n))
            self.assertEqual(adapter.retrieve(question.query),
                             ["The amber vault contains cobalt marbles.",
                              "The amber vault contains silver marbles."])
            with self.assertRaises(ValueError):
                adapter.retrieve(build_question("conflicting-fact", 2, 3, lambda n: str(n)).query)
            with sqlite3.connect(path) as db:
                db.execute("UPDATE memories SET expires_at=? WHERE key='current' AND version=1",
                           ("2000-01-01T00:00:00+00:00",))
            with self.assertRaises(ValueError):
                adapter.retrieve(question.query)
            self.assertEqual(adapter.retrieve("retrieve memory missing"), [])
            results = adapter.retrieve("What connects the amber vault and copper relay?")
            self.assertIn("The amber vault contains silver marbles.", results)
            self.assertIn("The copper relay connects the north station.", results)
            self.assertNotIn("The amber vault contains cobalt marbles.", results)
            store.delete("current")
            self.assertEqual(adapter.retrieve("retrieve memory current"), [])
            with self.assertRaises(ValueError):
                adapter.retrieve("retrieve memory " + "x" * 1025)

    def test_hybrid_search_retrieves_structured_questions_from_real_memory(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, retention_days=None)
            facts = {
                step: (f"Synthetic marker {step}: asset asset-{step} is assigned to group group-{step} "
                       f"on 2021-02-02, with identifier record-{step}.")
                for step in (1, 2)
            }
            for step, fact in facts.items():
                store.put(f"item-{step}", fact, "test")
            adapter = FrameworkMemoryHybridRag(path)
            for category in ("relationship", "date", "distractor"):
                with self.subTest(category=category):
                    question = build_question(category, 1, 2, facts.__getitem__)
                    self.assertIn(facts[1], adapter.retrieve(question.query))
            self.assertIn(facts[2], adapter.retrieve(build_question("distractor", 1, 2, facts.__getitem__).query))

    def test_structured_qualification_extracts_stored_sources_in_both_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite3"
            store = MemoryStore(path, retention_days=None)
            facts = {
                step: (f"Synthetic marker {step}: asset asset-{step} is assigned to group group-{step} "
                       f"on 2021-02-02, with identifier record-{step}.")
                for step in (11, 12, 13)
            }
            for step, fact in facts.items():
                store.put(f"item-{step}", fact, "test")
                store.put("current", fact, "test")
            for mode in ("baseline", "indexed"):
                adapter = StructuredQualificationRag(path, mode=mode)
                for category in ("exact", "paraphrased", "multi-fact", "relationship", "date", "distractor"):
                    with self.subTest(mode=mode, category=category):
                        question = build_question(category, 11, 13, facts.__getitem__)
                        chunks = adapter.retrieve(question.query)
                        self.assertIn(adapter.generate(question.query, chunks), question.expected)
                query = "retrieve memory absent-11"
                self.assertEqual(adapter.retrieve(query), [])
                self.assertEqual(adapter.generate(query, []), "I cannot answer from the supplied sources.")
                with self.assertRaises(ValueError):
                    adapter.generate("What is synthetic marker 99?", [facts[11]])

    def test_question_generation_receives_the_question_and_real_sources(self):
        class Tokenizer:
            eos_token_id = 0

            def __init__(self):
                self.messages = None

            def apply_chat_template(self, messages, tokenize, add_generation_prompt):
                self.messages = messages
                return [1, 2]

            def decode(self, tokens, skip_special_tokens):
                return "generated"

        class Runner:
            tokenizer = Tokenizer()
            max_tokens = 128
            provenance = {
                "model_id": "test/model", "model_revision": "a" * 40,
                "tokenizer_id": "test/model", "tokenizer_revision": "a" * 40,
                "repository_commit": "b" * 40, "precision": "float32",
            }

            def generate_tokens(self, tokens, *, max_new_tokens, eos_token_id):
                return {"token_ids": [1]}

        adapter = PretrainedMemoryRag(object(), Runner(), answer_mode="question")
        self.assertEqual("generated", adapter.generate(
            "Which vault is linked to the relay?", ["The amber vault exists.", "The relay links the amber vault."]
        ))
        prompt = adapter.runner.tokenizer.messages[0]["content"]
        self.assertIn("Question: Which vault is linked to the relay?", prompt)
        self.assertIn("The amber vault exists.", prompt)
        self.assertIn("The relay links the amber vault.", prompt)
        self.assertEqual("generated", adapter.generate("Where is zircon?", []))
        answer, evidence = adapter.generate_with_evidence("Where is zircon?", [])
        self.assertEqual((answer, evidence["backend"], evidence["decode_mode"]), ("generated", "zeta-pretrained", "cached"))
        self.assertEqual((evidence["input_tokens"], evidence["output_tokens"]), (2, 1))
        self.assertGreaterEqual(evidence["model_execution_seconds"], 0)
        with self.assertRaisesRegex(ValueError, "answer_mode"):
            PretrainedMemoryRag(object(), Runner(), answer_mode="invalid")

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
        module.SMALL_MODEL_ID, module.SMALL_MODEL_REVISION = "small", "small-revision"

        class Runner:
            def __init__(self, path, **limits):
                self.limits = limits

            def initialize(self, **kwargs):
                self.initialization = kwargs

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
            self.assertEqual(adapter.runner.initialization["model_id"], "test")
            with patch.dict(os.environ, {"FRAMEWORK_RAG_MODEL_SIZE": "135m"}):
                adapter = create_pretrained_adapter()
                self.assertEqual(adapter.runner.initialization, {
                    "model_id": "small", "revision": "small-revision", "precision": "float32",
                })
            with patch.dict(os.environ, {"FRAMEWORK_RAG_RETRIEVAL_MODE": "hybrid"}), \
                 patch("qualification.pretrained_memory_rag.FrameworkMemoryHybridRag", return_value=object()):
                adapter = create_pretrained_adapter()
                self.assertEqual(adapter.answer_mode, "question")
            for name, value in (("FRAMEWORK_RAG_MAX_TOKENS", "8193"),
                                ("FRAMEWORK_RAG_MAX_NEW_TOKENS", "200"),
                                ("FRAMEWORK_RAG_MAX_REQUEST_BYTES", "536870913"),
                                ("FRAMEWORK_RAG_MAX_ATTENTION_WORK", "-1"),
                                ("FRAMEWORK_RAG_MODEL_SIZE", "unknown")):
                with self.subTest(name=name), patch.dict(os.environ, {name: value}), \
                     patch.object(module, "PretrainedZetaRunner", side_effect=AssertionError("loaded")):
                    with self.assertRaises(ValueError):
                        create_pretrained_adapter()

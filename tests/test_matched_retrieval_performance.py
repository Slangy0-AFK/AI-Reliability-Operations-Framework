import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from unittest.mock import patch

from qualification.llm_matched_rag import LocalModelClient
from qualification.run_matched_retrieval_test import (
    ABSTENTION_ANSWER,
    RUN_ID,
    _result_from_audit,
    _execute_side,
    _make_event,
    _fact_statements,
    _copy_report_checkpoints,
    _run_focused_tests,
    _atomic_json,
    _settings_path,
    compare_results,
)


class MatchedRetrievalPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.queries = [
            {
                "action": action,
                "query": f"query {action}",
                "expected": [
                    f"Synthetic marker {action}: asset asset-{action} has recorded fact {action}.",
                ],
                "expected_facts": [
                    *_fact_statements(
                        f"Synthetic marker {action}: asset asset-{action} has recorded fact {action}.",
                    ),
                ],
                "category": "exact",
                "distance_actions": action,
                "distance_kind": "target",
            }
            for action in (60002, 60800, 63200)
        ]
        self.progress = {"items": {}}
        for query in self.queries:
            action = str(query["action"])
            self.progress["items"][action] = {
                "query": query["query"],
                "expected": query["expected"],
                "complete": True,
                "category": query["category"],
                "distance_actions": query["distance_actions"],
                "distance_kind": query["distance_kind"],
                "baseline": {"result": self.result(query, "baseline", 0.4, 0.5)},
                "indexed": {"result": self.result(query, "indexed", 0.02, 0.025)},
            }

    @staticmethod
    def result(query, mode, latency, cpu):
        return {
            "mode": mode,
            "action": query["action"],
            "query": query["query"],
            "expected": query["expected"],
            "answer": query["expected"][0],
            "released": True,
            "execution": {"retrieval": "backend", "generation": "backend"},
            "content_recall": 1.0,
            "content_precision": 1.0,
            "latency_seconds": latency,
            "cpu_seconds": cpu,
            "rss_before_bytes": 100,
            "rss_after_bytes": 120,
            "recovered_from_audit": False,
            "model_execution": {
                "backend": "zeta-pretrained",
                "decode_mode": "cached",
                "model_id": "HuggingFaceTB/SmolLM2-135M-Instruct",
                "model_revision": "12fd25f77366fa6b3b4b768ec3050bf629380bac",
                "tokenizer_id": "HuggingFaceTB/SmolLM2-135M-Instruct",
                "tokenizer_revision": "12fd25f77366fa6b3b4b768ec3050bf629380bac",
                "zeta_revision": "e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c",
                "precision": "float32",
                "input_tokens": 64,
                "output_tokens": 16,
                "model_execution_seconds": latency / 2,
            },
        }

    def test_speedup_requires_matching_answers_and_non_regressed_precision(self):
        result = compare_results(self.queries, self.progress)
        self.assertAlmostEqual(result["speedup"], 20.0)
        self.assertTrue(result["correctness_passed"])
        self.assertTrue(result["indexed_precision_not_lower"])
        self.assertEqual(result["paired_sign_test"]["indexed_faster"], 3)
        self.assertAlmostEqual(result["paired_bootstrap_speedup_95_ci"]["lower"], 20.0)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["model_provenance"]["request_count"], 6)

        self.progress["items"]["60800"]["indexed"]["result"]["answer"] = "wrong"
        result = compare_results(self.queries, self.progress)
        self.assertFalse(result["correctness_passed"])
        self.assertFalse(result["target_20x_achieved"])
        self.assertEqual(result["status"], "FAIL")

        self.progress["items"]["60800"]["indexed"]["result"]["answer"] = "fact 60800"
        self.progress["items"]["60800"]["indexed"]["result"]["content_precision"] = 0.5
        result = compare_results(self.queries, self.progress)
        self.assertFalse(result["indexed_precision_not_lower"])
        self.assertFalse(result["target_20x_achieved"])

    def test_multifact_recall_and_expected_abstention_are_measured(self):
        first = self.queries[0]["expected"][0]
        second = "Synthetic marker 70000: asset asset-70000 has recorded fact 70000."
        unrelated = "Synthetic marker 70001: asset asset-70001 has recorded fact 70001."
        payload = {
            "answer": first,
            "released": True,
            "execution": {"retrieval": "backend", "generation": "backend"},
            "synthetic_retrieval_sha256": [
                hashlib.sha256(first.encode()).hexdigest(),
                hashlib.sha256(unrelated.encode()).hexdigest(),
            ],
        }
        measured = _result_from_audit(payload, [first + " " + second, second + " " + first])
        self.assertEqual(measured["content_precision"], 0.5)
        self.assertEqual(measured["content_recall"], 0.5)
        self.assertFalse(measured["answer_correct"])
        self.assertEqual(measured["answer_status"], "incorrect_or_unsupported")

        payload["answer"] = first + " " + second
        measured = _result_from_audit(payload, [first + " " + second, second + " " + first])
        self.assertFalse(measured["answer_correct"])
        self.assertEqual(measured["answer_status"], "unsupported")

        payload["answer"] = ABSTENTION_ANSWER
        payload["synthetic_retrieval_sha256"] = []
        measured = _result_from_audit(payload, [])
        self.assertTrue(measured["answer_correct"])
        self.assertEqual(measured["answer_status"], "correct_abstention")
        self.assertIsNone(measured["content_precision"])
        self.assertIsNone(measured["content_recall"])

        payload["answer"] = "Unsupported answer."
        measured = _result_from_audit(payload, [])
        self.assertFalse(measured["answer_correct"])
        self.assertEqual(measured["answer_status"], "unsupported")

    def test_paired_results_require_the_same_pinned_model_provenance(self):
        result = self.progress["items"]["60800"]["indexed"]["result"]
        result["model_execution"]["zeta_revision"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "provenance changed"):
            compare_results(self.queries, self.progress)

    def test_completed_pair_checkpoints_are_idempotent_and_chained(self):
        progress = {"items": self.progress["items"]}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            _copy_report_checkpoints(progress, output)
            _copy_report_checkpoints(progress, output)
            path = output / "checkpoints.jsonl"
            records = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(len(records), 3)
            self.assertEqual(records[0]["previous_sha256"], "0" * 64)
            self.assertEqual(records[1]["previous_sha256"], records[0]["checkpoint_sha256"])
            self.assertEqual(records[2]["previous_sha256"], records[1]["checkpoint_sha256"])

            records[0]["answers_match"] = False
            path.write_text("\n".join(json.dumps(item) for item in records) + "\n")
            with self.assertRaisesRegex(RuntimeError, "checksum failed"):
                _copy_report_checkpoints(progress, output)

    def test_settings_migration_adds_one_shared_model_endpoint(self):
        revisions = {"framework": "pinned"}
        legacy = {
            "schema_version": 1,
            "revisions": revisions,
            "db_port": 31001,
            "math_port": 31002,
            "rag_ports": {"baseline": 31003, "indexed": 31004},
            "auth_secret": "preserve-this-value",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            _atomic_json(path, legacy)
            settings, returned_path = _settings_path(Path(directory), revisions)
            self.assertEqual(returned_path, path)
            self.assertEqual(settings["schema_version"], 2)
            self.assertEqual(settings["auth_secret"], legacy["auth_secret"])
            self.assertTrue(settings["llm_service_token"])
            self.assertNotIn(settings["llm_port"], {
                legacy["db_port"], legacy["math_port"], *legacy["rag_ports"].values(),
            })

    def test_focused_test_log_is_additive_and_preserves_prior_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            original_log = output / "focused-tests.log"
            original_log.write_text("previous completed test log\n")
            completed = type("Completed", (), {
                "returncode": 0, "stdout": "8 passed in 0.1s\n", "stderr": "",
            })()
            with patch("qualification.run_matched_retrieval_test.subprocess.run",
                       return_value=completed):
                result = _run_focused_tests(output)
                _run_focused_tests(output)
            self.assertEqual(original_log.read_text(), "previous completed test log\n")
            saved_log = output / result["log"]
            self.assertEqual(saved_log.name, "focused-tests-shared-model.log")
            self.assertEqual(saved_log.read_text().count("8 passed"), 2)

    def test_local_model_client_returns_answer_and_evidence_with_bearer_auth(self):
        evidence = {
            "backend": "zeta-pretrained",
            "decode_mode": "cached",
            "model_id": "HuggingFaceTB/SmolLM2-135M-Instruct",
            "model_revision": "12fd25f77366fa6b3b4b768ec3050bf629380bac",
            "tokenizer_id": "HuggingFaceTB/SmolLM2-135M-Instruct",
            "tokenizer_revision": "12fd25f77366fa6b3b4b768ec3050bf629380bac",
            "zeta_revision": "e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c",
            "precision": "float32",
            "input_tokens": 64,
            "output_tokens": 16,
            "model_execution_seconds": 0.1,
        }
        payload = {"answer": "grounded answer", "evidence": evidence}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            @staticmethod
            def read():
                return json.dumps(payload).encode()

        with patch("qualification.llm_matched_rag.urlopen", return_value=Response()) as urlopen:
            result = LocalModelClient("http://127.0.0.1:31005", "secret-token").generate_with_evidence(
                "query", ["source"],
            )
        self.assertEqual(result, ("grounded answer", evidence))
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-token")
        self.assertEqual(json.loads(request.data), {"query": "query", "chunks": ["source"]})
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 180)

    def test_local_model_client_rejects_missing_generation_evidence(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            @staticmethod
            def read():
                return b'{"answer":"answer"}'

        with patch("qualification.llm_matched_rag.urlopen", return_value=Response()):
            with self.assertRaisesRegex(RuntimeError, "invalid generation evidence"):
                LocalModelClient("http://127.0.0.1:31005", "secret-token").generate_with_evidence(
                    "query", ["source"],
                )

    def test_local_model_client_rejects_extra_governor_evidence_fields(self):
        evidence = {
            "backend": "zeta-pretrained",
            "decode_mode": "cached",
            "model_id": "HuggingFaceTB/SmolLM2-135M-Instruct",
            "model_revision": "12fd25f77366fa6b3b4b768ec3050bf629380bac",
            "tokenizer_id": "HuggingFaceTB/SmolLM2-135M-Instruct",
            "tokenizer_revision": "12fd25f77366fa6b3b4b768ec3050bf629380bac",
            "zeta_revision": "e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c",
            "precision": "float32",
            "input_tokens": 64,
            "output_tokens": 16,
            "model_execution_seconds": 0.1,
            "max_context_tokens": 512,
        }

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            @staticmethod
            def read():
                return json.dumps({"answer": "answer", "evidence": evidence}).encode()

        with patch("qualification.llm_matched_rag.urlopen", return_value=Response()):
            with self.assertRaisesRegex(RuntimeError, "invalid generation evidence"):
                LocalModelClient("http://127.0.0.1:31005", "secret-token").generate_with_evidence(
                    "query", ["source"],
                )

    def test_restart_retries_only_an_unmeasured_audited_request(self):
        query = self.queries[0]
        old_request = "request-before-interruption"
        old_event = _make_event("baseline", query["action"], old_request)
        side = {
            "intent": {"request_id": old_request, "event": old_event},
            "result": {"latency_seconds": None},
        }
        progress = {"items": {str(query["action"]): {"baseline": side}}}
        expected_digest = hashlib.sha256(query["expected"][0].encode()).hexdigest()
        calls = []

        def audit(state_dir, mode, request_id, agent_id, event):
            calls.append(request_id)
            if len(calls) == 1:
                return {"orphaned": True}
            if len(calls) == 2:
                return None
            return {
                "answer": query["expected"][0],
                "released": True,
                "execution": {"retrieval": "backend", "generation": "backend"},
                "synthetic_retrieval_sha256": [expected_digest],
                "synthetic_model_execution": {
                    "backend": "zeta-pretrained",
                    "decode_mode": "cached",
                    "model_id": "HuggingFaceTB/SmolLM2-135M-Instruct",
                    "model_revision": "12fd25f77366fa6b3b4b768ec3050bf629380bac",
                    "tokenizer_id": "HuggingFaceTB/SmolLM2-135M-Instruct",
                    "tokenizer_revision": "12fd25f77366fa6b3b4b768ec3050bf629380bac",
                    "zeta_revision": "e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c",
                    "precision": "float32",
                    "input_tokens": 64,
                    "output_tokens": 16,
                    "model_execution_seconds": 0.1,
                },
                "event": event,
                "reason": "rag",
            }

        class Adapter:
            @staticmethod
            def health():
                return {"status": "PASS"}

            @staticmethod
            def govern_query(*args, **kwargs):
                return {
                    "answer": query["expected"][0],
                    "response_metadata": {"released": True},
                }

        class MathMesh:
            @staticmethod
            def record_integration_event(event, _description):
                return {
                    "status": "PASS",
                    "response": {
                        "ok": True, "event_id": event["event_id"], "seq": 1,
                        "rowHash": "a" * 64, "replayed": False,
                    },
                }

        class Sampler:
            breach = None

        usage_patch = patch(
            "qualification.run_matched_retrieval_test._proc_usage",
            side_effect=(
                {"cpu_microseconds": 1, "rss_bytes": 100},
                {"cpu_microseconds": 3, "rss_bytes": 120},
            ),
        )
        with tempfile.TemporaryDirectory() as directory, \
             patch("qualification.run_matched_retrieval_test._audit_decision", side_effect=audit), \
             patch("qualification.run_matched_retrieval_test._check_capacity"), \
             usage_patch as usage_mock, \
             patch.dict(os.environ, {}, clear=True):
            result = _execute_side(
                mode="baseline", action=query["action"], query=query, progress=progress,
                key=b"k" * 48, progress_path=Path(directory) / "progress.json",
                state_dir=Path(directory), adapter=Adapter(), mathmesh=MathMesh(),
                mathmesh_url="http://127.0.0.1", mathmesh_token="token",
                service_pid=123, sampler=Sampler(), additional_service_pids=(456,),
            )

        self.assertEqual(len(side["unmeasured_attempts"]), 1)
        self.assertEqual(side["unmeasured_attempts"][0], old_request)
        expected_request = str(uuid5(
            NAMESPACE_URL, f"{RUN_ID}:baseline:{query['action']}:request:1",
        ))
        self.assertEqual(result["request_id"], expected_request)
        self.assertEqual(result["request_id"], calls[-1])
        self.assertGreaterEqual(result["latency_seconds"], 0)
        self.assertEqual(result["mathmesh"]["status"], "PASS")
        self.assertEqual([call.args[0] for call in usage_mock.call_args_list], [
            [123, 456], [123, 456],
        ])


if __name__ == "__main__":
    unittest.main()

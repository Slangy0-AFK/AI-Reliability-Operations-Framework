import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

from ai_reliability.memory import MemoryStore
from ai_reliability.resource_supervisor import ResourceSupervisor
from qualification.integrated_memory_workload import IntegratedMemoryWorkload, SQLiteRagAudit
from qualification.live_services import _environment, _port, _ready, _request, _stop


@contextmanager
def disconnecting_proxy(upstream):
    class Proxy(BaseHTTPRequestHandler):
        dropped = False

        def log_message(self, format, *args):
            pass

        def do_GET(self):
            if self.path != "/health":
                self.send_error(404)
                return
            with urlopen(upstream + "/health", timeout=5) as response:
                body = response.read()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != "/govern":
                self.send_error(404)
                return
            body = self.rfile.read(int(self.headers["Content-Length"]))
            request = Request(upstream + "/govern", data=body, method="POST",
                              headers={"Content-Type": "application/json",
                                       "Authorization": self.headers["Authorization"]})
            with urlopen(request, timeout=30) as response:
                result = response.read()
            if not Proxy.dropped:
                Proxy.dropped = True
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            self.wfile.write(result)

    server = HTTPServer(("127.0.0.1", 0), Proxy)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@unittest.skipUnless(os.environ.get("TEST_RAG_REPO"), "actual RAG checkout is not configured")
class RagWorkloadIntegrationTests(unittest.TestCase):
    def test_structured_external_memory_uses_real_governed_sources(self):
        from adapters.rag_adapter import DeterministicRAGAdapter

        repository = Path(os.environ["TEST_RAG_REPO"]).resolve(strict=True)
        framework = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="rag-structured-test-") as directory:
            root = Path(directory)
            memory, database = root / "memory.sqlite3", root / "rag.sqlite3"
            MemoryStore(memory, retention_days=None)
            key, token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            env = {
                "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": os.pathsep.join((str(framework), str(repository))),
                "GOVERNOR_DB": str(database), "GOVERNOR_OPERATOR_KEY": key,
                "GOVERNOR_AGENT_TOKENS": json.dumps({"test-agent": token}),
                "GOVERNOR_RAG_ADAPTER": "qualification.framework_memory_rag:create_structured_qualification_adapter",
                "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1", "FRAMEWORK_MEMORY_RAG_PATH": str(memory),
                "FRAMEWORK_MEMORY_SEARCH_MODE": "indexed", "GOVERNOR_SYNTHETIC_RETRIEVAL_DIGESTS": "1",
            }
            base = f"http://127.0.0.1:{_port()}"
            log_path = root / "server.log"
            with log_path.open("w+") as log:
                process = subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", "governor:app",
                     "--host", "127.0.0.1", "--port", base.rsplit(":", 1)[1], "--no-access-log"],
                    cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                )
                try:
                    _ready(process, base + "/health", log_path, (key, token))
                    headers = {"X-Operator-Key": key}
                    _request(base + "/admin/agent", data={"agent_id": "test-agent"}, headers=headers)
                    _request(base + "/admin/agent/credit",
                             data={"agent_id": "test-agent", "amount": 3}, headers=headers)
                    with _environment({"RECALL_ALLOW_RAG_GOVERN": "1"}):
                        workload = IntegratedMemoryWorkload(
                            root, "real-rag-structured", steps=3, retrieval_interval=1, distance_steps=1,
                            agent_id="test-agent", service_identity=base,
                            retriever=DeterministicRAGAdapter(base, bearer_token=token),
                            audit=SQLiteRagAudit(database), propagate_events=True, require_backend_execution=True,
                            checkpoint_authentication_key=b"test-only-checkpoint-key-32-bytes",
                            retrieval_plan=((4, 3), (5, 4), (6, 5)),
                            retrieval_categories=("exact", "multi-fact", "negative-control"),
                            require_retrieval_evidence=True, synthetic_dataset="structured",
                        )
                        self.assertTrue(workload.run()["complete"])
                        results = workload.retrieval_report()["retrievals"]
                        self.assertEqual([item["outcome"] for item in results], ["correct"] * 3)
                        self.assertEqual(results[1]["retrieval_evidence"]["content_recall"], 1)
                        self.assertEqual(results[2]["retrieval_evidence"]["chunk_sha256"], [])
                finally:
                    _stop(process)

    def test_grounded_decisions_use_actual_rag_audit(self):
        from adapters.rag_adapter import DeterministicRAGAdapter

        repository = Path(os.environ["TEST_RAG_REPO"]).resolve(strict=True)
        framework = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="rag-grounded-test-") as directory:
            root = Path(directory)
            memory, database = root / "memory.sqlite3", root / "rag.sqlite3"
            MemoryStore(memory, retention_days=None)
            key, token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            env = {
                "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": os.pathsep.join((str(framework), str(repository))),
                "GOVERNOR_DB": str(database), "GOVERNOR_OPERATOR_KEY": key,
                "GOVERNOR_AGENT_TOKENS": json.dumps({"test-agent": token}),
                "GOVERNOR_RAG_ADAPTER": "qualification.framework_memory_rag:create_adapter",
                "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1", "FRAMEWORK_MEMORY_RAG_PATH": str(memory),
                "GOVERNOR_SYNTHETIC_RETRIEVAL_DIGESTS": "1",
            }
            base = f"http://127.0.0.1:{_port()}"
            log_path = root / "server.log"
            with log_path.open("w+") as log:
                process = subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", "governor:app",
                     "--host", "127.0.0.1", "--port", base.rsplit(":", 1)[1], "--no-access-log"],
                    cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                )
                try:
                    _ready(process, base + "/health", log_path, (key, token))
                    headers = {"X-Operator-Key": key}
                    _request(base + "/admin/agent", data={"agent_id": "test-agent"}, headers=headers)
                    _request(base + "/admin/agent/credit",
                             data={"agent_id": "test-agent", "amount": 2}, headers=headers)
                    with _environment({"RECALL_ALLOW_RAG_GOVERN": "1"}):
                        workload = IntegratedMemoryWorkload(
                            root, "real-rag-grounded", steps=2, retrieval_interval=2, distance_steps=1,
                            agent_id="test-agent", service_identity=base,
                            retriever=DeterministicRAGAdapter(base, bearer_token=token),
                            audit=SQLiteRagAudit(database), propagate_events=True, require_backend_execution=True,
                            checkpoint_authentication_key=b"test-only-checkpoint-key-32-bytes",
                            retrieval_plan=((3, 2), (4, 3)),
                            retrieval_categories=("exact", "negative-control"),
                            require_retrieval_evidence=True,
                        )
                        with ResourceSupervisor(
                            [os.getpid(), process.pid], disk_limits={root: 1024**3},
                            min_available_memory_bytes=1024**3, max_tree_rss_bytes=512 * 1024**2,
                        ) as supervisor:
                            self.assertTrue(workload.run(supervisor=supervisor)["complete"])
                            self.assertTrue(workload.run(supervisor=supervisor)["complete"])
                        positive = workload.memory.restore("qualification:real-rag-grounded:result:3")
                        negative = workload.memory.restore("qualification:real-rag-grounded:result:4")
                        self.assertEqual(positive["outcome"], "correct")
                        self.assertEqual((negative["outcome"], negative["reason"]), ("missing", "generation_error"))
                        self.assertEqual((positive["retrieval_evidence"]["content_recall"],
                                          positive["retrieval_evidence"]["content_precision"]), (1, 1))
                        self.assertEqual(negative["retrieval_evidence"]["retrieved_content_count"], 0)
                        groups = {item["category"]: item for item in workload.retrieval_report()["groups"]}
                        self.assertEqual(groups["exact"]["content_recall"], 1)
                        self.assertEqual(groups["exact"]["content_precision"], 1)
                finally:
                    _stop(process)

    def test_backend_execution_is_verified_through_real_rag_and_recall(self):
        from adapters.rag_adapter import DeterministicRAGAdapter, RAGRequestOutcomeUnknown

        repository = Path(os.environ["TEST_RAG_REPO"]).resolve(strict=True)
        framework = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="rag-workload-test-") as directory:
            root = Path(directory)
            memory, database = root / "memory.sqlite3", root / "rag.sqlite3"
            MemoryStore(memory, retention_days=None)
            key, token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            env = {
                "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": os.pathsep.join((str(framework), str(repository))),
                "GOVERNOR_DB": str(database), "GOVERNOR_OPERATOR_KEY": key,
                "GOVERNOR_AGENT_TOKENS": json.dumps({"test-agent": token}),
                "GOVERNOR_RAG_ADAPTER": "qualification.framework_memory_rag:create_adapter",
                "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1", "FRAMEWORK_MEMORY_RAG_PATH": str(memory),
            }
            base = f"http://127.0.0.1:{_port()}"
            log_path = root / "server.log"
            with log_path.open("w+") as log:
                def start_service():
                    return subprocess.Popen(
                        [sys.executable, "-m", "uvicorn", "governor:app",
                         "--host", "127.0.0.1", "--port", base.rsplit(":", 1)[1], "--no-access-log"],
                        cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                    )

                process = start_service()
                try:
                    _ready(process, base + "/health", log_path, (key, token))
                    headers = {"X-Operator-Key": key}
                    _request(base + "/admin/agent", data={"agent_id": "test-agent"}, headers=headers)
                    _request(base + "/admin/agent/credit",
                             data={"agent_id": "test-agent", "amount": 1}, headers=headers)
                    with disconnecting_proxy(base) as proxy, _environment({"RECALL_ALLOW_RAG_GOVERN": "1"}):
                        adapter = DeterministicRAGAdapter(proxy, bearer_token=token)
                        workload = IntegratedMemoryWorkload(
                            root, "real-rag-integration", steps=2, retrieval_interval=2, distance_steps=1,
                            agent_id="test-agent", service_identity=proxy, retriever=adapter,
                            audit=SQLiteRagAudit(database), propagate_events=True, require_backend_execution=True,
                            checkpoint_authentication_key=b"test-only-checkpoint-key-32-bytes",
                        )
                        with ResourceSupervisor(
                            [os.getpid(), process.pid], disk_limits={root: 1024**3},
                            min_available_memory_bytes=1024**3, max_tree_rss_bytes=512 * 1024**2,
                        ) as supervisor:
                            with self.assertRaises(RAGRequestOutcomeUnknown):
                                workload.run(supervisor=supervisor)
                        _stop(process)
                        process = start_service()
                        _ready(process, base + "/health", log_path, (key, token))
                        with ResourceSupervisor(
                            [os.getpid(), process.pid], disk_limits={root: 1024**3},
                            min_available_memory_bytes=1024**3, max_tree_rss_bytes=512 * 1024**2,
                        ) as supervisor:
                            recovery = workload.reconcile_failed_retrieval(supervisor=supervisor)
                            self.assertEqual(recovery["error_type"], "RAGRequestOutcomeUnknown")
                            self.assertTrue(workload.run(supervisor=supervisor)["complete"])
                            self.assertTrue(workload.run(supervisor=supervisor)["complete"])
                        checkpoint = workload.memory.restore("qualification:real-rag-integration:result:3")
                        self.assertEqual(checkpoint["execution"], {"retrieval": "backend", "generation": "backend"})
                        self.assertTrue(adapter.health()["response"]["chain_valid"])
                        with sqlite3.connect(database) as db:
                            self.assertEqual(db.execute(
                                "SELECT COUNT(*) FROM log WHERE request_id=?", (checkpoint["request_id"],)
                            ).fetchone()[0], 1)
                finally:
                    _stop(process)

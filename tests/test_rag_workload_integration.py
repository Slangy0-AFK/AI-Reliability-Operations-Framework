import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_reliability.memory import MemoryStore
from ai_reliability.resource_supervisor import ResourceSupervisor
from qualification.integrated_memory_workload import IntegratedMemoryWorkload, SQLiteRagAudit
from qualification.live_services import _environment, _port, _ready, _request, _stop


@unittest.skipUnless(os.environ.get("TEST_RAG_REPO"), "actual RAG checkout is not configured")
class RagWorkloadIntegrationTests(unittest.TestCase):
    def test_backend_execution_is_verified_through_real_rag_and_recall(self):
        from adapters.rag_adapter import DeterministicRAGAdapter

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
                             data={"agent_id": "test-agent", "amount": 1}, headers=headers)
                    adapter = DeterministicRAGAdapter(base, bearer_token=token)
                    workload = IntegratedMemoryWorkload(
                        root, "real-rag-integration", steps=2, retrieval_interval=2, distance_steps=1,
                        agent_id="test-agent", service_identity=base, retriever=adapter,
                        audit=SQLiteRagAudit(database), propagate_events=True, require_backend_execution=True,
                        checkpoint_authentication_key=b"test-only-checkpoint-key-32-bytes",
                    )
                    with ResourceSupervisor(
                        [os.getpid(), process.pid], disk_limits={root: 1024**3},
                        min_available_memory_bytes=1024**3, max_tree_rss_bytes=512 * 1024**2,
                    ) as supervisor, _environment({"RECALL_ALLOW_RAG_GOVERN": "1"}):
                        governed_query = adapter.govern_query

                        def discard_response(*args, **kwargs):
                            governed_query(*args, **kwargs)
                            raise ConnectionError("controlled response loss")

                        with patch.object(adapter, "govern_query", side_effect=discard_response):
                            with self.assertRaises(ConnectionError):
                                workload.run(supervisor=supervisor)
                        recovery = workload.reconcile_failed_retrieval(supervisor=supervisor)
                        self.assertEqual(recovery["error_type"], "ConnectionError")
                        self.assertTrue(workload.run(supervisor=supervisor)["complete"])
                        self.assertTrue(workload.run(supervisor=supervisor)["complete"])
                    checkpoint = workload.memory.restore("qualification:real-rag-integration:result:3")
                    self.assertEqual(checkpoint["execution"], {"retrieval": "backend", "generation": "backend"})
                    self.assertTrue(adapter.health()["response"]["chain_valid"])
                finally:
                    _stop(process)

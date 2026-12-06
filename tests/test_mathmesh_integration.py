import os
import subprocess
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import RemoteDisconnected
from pathlib import Path
from unittest.mock import patch
from urllib.request import build_opener

from ai_reliability.host_monitor import HostMonitor
from ai_reliability.integration_outbox import IntegrationOutbox
from ai_reliability.resource_supervisor import ResourceSupervisor
from qualification.integrated_memory_workload import IntegratedMemoryWorkload
from qualification.live_services import _environment, _request, isolated_mathmesh


@unittest.skipUnless(os.environ.get("TEST_MATHMESH_REPO"), "actual MathMesh checkout is not configured")
class MathMeshIntegrationTests(unittest.TestCase):
    def test_retry_after_committed_response_loss_and_concurrent_duplicate(self):
        from adapters.mathmesh_adapter import IntegrationAuditOutcomeUnknown, MathMeshAdapter

        repository = Path(os.environ["TEST_MATHMESH_REPO"]).resolve(strict=True)
        node_modules = Path(os.environ["TEST_MATHMESH_NODE_MODULES"]).resolve(strict=True)
        source_ref = os.environ.get("TEST_MATHMESH_SOURCE_REF", "HEAD")
        if not HostMonitor(repository, min_free_disk_bytes=2 * 1024**3,
                           min_available_memory_bytes=3 * 1024**3).sample()["within_limits"]:
            self.fail("Insufficient host resources for actual MathMesh integration test")
        with isolated_mathmesh(repository, node_modules, source_ref=source_ref) as service, \
             ResourceSupervisor([os.getpid(), service["process"].pid],
                                disk_limits={repository: 2 * 1024**3},
                                min_available_memory_bytes=2 * 1024**3,
                                max_tree_rss_bytes=512 * 1024**2) as guard:
            base, token = service["base"], service["token"]
            postgres_test = subprocess.run(
                ["node", "--import", "./tests/register-test-env.js", "--test", "tests/auditChainPostgres.test.js"],
                cwd=service["source"], env={
                    "PATH": os.environ.get("PATH", ""),
                    "TOKEN_LEDGER_TEST_DATABASE_URL": service["database_url"],
                    "NODE_OPTIONS": "--max-old-space-size=128",
                }, capture_output=True, text=True, timeout=60, check=False,
            )
            self.assertEqual(postgres_test.returncode, 0, postgres_test.stdout + postgres_test.stderr)
            self.assertIn("pass 1", postgres_test.stdout)
            env = {"RECALL_MATHMESH_BASE_URL": base, "RECALL_MATHMESH_ADMIN_TOKEN": token,
                   "RECALL_ALLOW_REMOTE_AUDIT_WRITES": "1"}
            event = {
                "schema_version": 1, "event_id": str(uuid.uuid4()), "correlation_id": str(uuid.uuid4()),
                "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "source": "framework", "action": "memory.write",
            }
            _request(base + "/api/functions/recordIntegrationAudit", data={"event": event, "details": "test"},
                     expected=401)
            actual_opener = build_opener()

            class LoseFirstResponse:
                lost = False

                def open(self, request, timeout):
                    response = actual_opener.open(request, timeout=timeout)
                    if not self.lost:
                        self.lost = True
                        response.read()
                        response.close()
                        raise RemoteDisconnected("controlled response loss")
                    return response

            adapter = MathMeshAdapter(repository)
            with _environment(env):
                with patch("adapters.mathmesh_adapter.build_opener", return_value=LoseFirstResponse()):
                    recovered = adapter.record_integration_event(event, "synthetic")
                self.assertTrue(recovered["response"]["replayed"])
                with ThreadPoolExecutor(max_workers=4) as executor:
                    results = list(executor.map(lambda _: adapter.record_integration_event(event, "synthetic"), range(8)))
                self.assertTrue(all(result["response"]["replayed"] for result in results))
                self.assertTrue(all(result["response"]["rowHash"] == recovered["response"]["rowHash"]
                                    for result in results))
                with self.assertRaisesRegex(RuntimeError, "409"):
                    adapter.record_integration_event(event, "different")
                outbox_event = {**event, "event_id": str(uuid.uuid4())}
                with tempfile.TemporaryDirectory(prefix="mathmesh-outbox-") as directory:
                    path, key = Path(directory) / "outbox.sqlite3", b"test-only-key" * 3
                    outbox = IntegrationOutbox(path, key)
                    outbox.enqueue(outbox_event, "synthetic")

                    class LoseAllResponses:
                        first = True

                        def open(self, request, timeout):
                            if self.first:
                                self.first = False
                                with actual_opener.open(request, timeout=timeout) as response:
                                    response.read()
                            raise RemoteDisconnected("controlled response loss")

                    with patch("adapters.mathmesh_adapter.build_opener", return_value=LoseAllResponses()), \
                         patch("adapters.mathmesh_adapter.time.sleep"):
                        with self.assertRaises(IntegrationAuditOutcomeUnknown):
                            outbox.deliver(outbox_event["event_id"], adapter.record_integration_event)
                    resumed = IntegrationOutbox(path, key)
                    receipt = resumed.deliver(outbox_event["event_id"], adapter.record_integration_event)
                    self.assertEqual(receipt["event_id"], outbox_event["event_id"])
                    with patch.object(adapter, "record_integration_event", side_effect=AssertionError("resent")):
                        self.assertEqual(resumed.deliver(outbox_event["event_id"], adapter.record_integration_event),
                                         receipt)
                with tempfile.TemporaryDirectory(prefix="mathmesh-workload-") as directory:
                    class NoRetrieval:
                        def __getattr__(self, _name):
                            raise AssertionError("this test configures no RAG retrieval")

                    no_retrieval = NoRetrieval()
                    options = {
                        "steps": 2, "retrieval_interval": 3, "distance_steps": 1,
                        "agent_id": "unused", "service_identity": "no-rag-queries",
                        "retriever": no_retrieval, "audit": no_retrieval, "propagate_events": True,
                        "checkpoint_authentication_key": b"test-only-key" * 3,
                        "integration_audit": adapter.record_integration_event,
                        "integration_audit_identity": base,
                    }
                    workload = IntegratedMemoryWorkload(Path(directory), "live-mathmesh", **options)
                    with patch("adapters.mathmesh_adapter.build_opener", return_value=LoseAllResponses()), \
                         patch("adapters.mathmesh_adapter.time.sleep"):
                        with self.assertRaises(IntegrationAuditOutcomeUnknown):
                            workload.run()
                    self.assertEqual(workload.journal.verify()["completed_step"], 1)
                    result = IntegratedMemoryWorkload(Path(directory), "live-mathmesh", **options).run()
                    self.assertTrue(result["complete"])
                    self.assertEqual(result["completed_step"], 2)
                    local = workload.audit_receipt_commitment(2, guard)
                    remote = adapter.verify_full_audit(run_id="live-mathmesh")["response"]["integrationRun"]
                    self.assertEqual(remote, local)
            headers = {"Authorization": f"Bearer {token}"}
            rows = _request(base + "/api/entities/AuditLog/filter", headers=headers,
                            data={"criteria": {"event_nonce": f"integration:{event['event_id']}"}})
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["session_nonce"], event["correlation_id"])
            chain = _request(base + "/api/functions/verifyAuditChain", headers=headers, data={})
            self.assertTrue(chain["ok"])
            self.assertEqual(chain["checked"], 4)
            full_chain = _request(base + "/api/functions/verifyAuditChain", headers=headers,
                                  data={"full": True, "page_size": 2})
            self.assertTrue(full_chain["ok"])
            self.assertEqual((full_chain["scope"], full_chain["checked"]), ("full_snapshot", 4))
            with _environment(env):
                self.assertEqual(adapter.verify_full_audit()["response"]["checked"], 4)
            _request(base + "/api/entities/AuditLog/delete", headers=headers, data={"id": rows[0]["id"]})
            with _environment(env), self.assertRaisesRegex(RuntimeError, "verification found"):
                adapter.verify_full_audit()
            with _environment(env), self.assertRaises(IntegrationAuditOutcomeUnknown):
                adapter.record_integration_event(event, "synthetic")
            rows = _request(base + "/api/entities/AuditLog/filter", headers=headers,
                            data={"criteria": {"event_nonce": f"integration:{event['event_id']}"}})
            self.assertEqual(rows, [])
            guard.check()

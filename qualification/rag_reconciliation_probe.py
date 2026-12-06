#!/usr/bin/env python3
"""Reconcile a deliberately lost response from an actual disposable RAG service."""

import argparse
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from ai_reliability.host_monitor import HostMonitor
from ai_reliability.memory import MemoryStore
from qualification.integrated_memory_workload import IntegratedMemoryWorkload, SQLiteRagAudit
from live_services import _environment, _port, _ready, _request, _stop


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rag-repository", type=Path, required=True)
    parser.add_argument("--recall-repository", type=Path, required=True)
    args = parser.parse_args()
    rag = args.rag_repository.resolve(strict=True)
    sys.path.insert(0, str(args.recall_repository.resolve(strict=True)))
    from adapters.rag_adapter import DeterministicRAGAdapter

    with tempfile.TemporaryDirectory(prefix="rag-reconcile-probe-") as directory:
        root = Path(directory)
        if not HostMonitor(root, min_free_disk_bytes=2 * 1024**3,
                           min_available_memory_bytes=1024**3).sample()["within_limits"]:
            raise RuntimeError("probe requires 1 GiB available memory and 2 GiB free disk")
        key, token, agent, port = secrets.token_urlsafe(32), secrets.token_urlsafe(32), "audit-probe", _port()
        framework = Path(__file__).resolve().parent.parent
        base = f"http://127.0.0.1:{port}"
        audit_path = root / "rag.sqlite3"
        env = {
            "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1", "PYTHONPATH": os.pathsep.join((str(framework), str(rag))),
            "GOVERNOR_DB": str(audit_path), "GOVERNOR_OPERATOR_KEY": key,
            "GOVERNOR_RAG_ADAPTER": "qualification.framework_memory_rag:create_adapter",
            "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1", "FRAMEWORK_MEMORY_RAG_PATH": str(root / "memory.sqlite3"),
            "GOVERNOR_AGENT_TOKENS": json.dumps({agent: token}),
        }
        command = [sys.executable, "-m", "uvicorn", "governor:app",
                   "--host", "127.0.0.1", "--port", str(port), "--no-access-log"]
        log_path = root / "server.log"
        MemoryStore(root / "memory.sqlite3", retention_days=None)
        with log_path.open("w+") as log:
            process = subprocess.Popen(command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                _ready(process, base + "/health", log_path, (key, token))
                headers = {"X-Operator-Key": key}
                _request(base + "/admin/agent", data={"agent_id": agent}, headers=headers)
                _request(base + "/admin/agent/credit", data={"agent_id": agent, "amount": 1}, headers=headers)
                adapter = DeterministicRAGAdapter(base, bearer_token=token)
                audit = SQLiteRagAudit(audit_path)

                class LostResponse:
                    def health(self):
                        return adapter.health()

                    def govern_query(self, *args, **kwargs):
                        adapter.govern_query(*args, **kwargs)
                        raise KeyboardInterrupt("controlled response loss after delivery")

                options = {
                    "steps": 2, "retrieval_interval": 2, "distance_steps": 1,
                    "agent_id": agent, "service_identity": f"{base}|{audit.path}",
                    "audit": audit, "propagate_events": True,
                }
                with _environment({"RECALL_ALLOW_RAG_GOVERN": "1"}):
                    workload = IntegratedMemoryWorkload(root, "probe", retriever=LostResponse(), **options)
                    try:
                        workload.run()
                    except KeyboardInterrupt:
                        pass
                    else:
                        raise RuntimeError("controlled response loss was not observed")
                    if workload.journal.verify()["completed_step"] != 2:
                        raise RuntimeError("interrupted retrieval unexpectedly advanced the journal")
                    recovered = IntegratedMemoryWorkload(root, "probe", retriever=adapter, **options)
                    evidence = recovered.reconcile_pending_retrieval()
                    if evidence.get("recovered_from_audit") is not True:
                        raise RuntimeError("retrieval was not marked as audit-recovered")
                    _stop(process)
                    process = subprocess.Popen(command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
                    _ready(process, base + "/health", log_path, (key, token))
                    final = IntegratedMemoryWorkload(root, "probe", retriever=adapter, **options).run()
                    with sqlite3.connect(audit_path) as db:
                        count = db.execute("SELECT COUNT(*) FROM log WHERE request_id=?",
                                           (evidence["request_id"],)).fetchone()[0]
                    with sqlite3.connect(root / "journal.sqlite3") as db:
                        action = json.loads(db.execute(
                            "SELECT payload FROM qualification_actions WHERE run_id=? AND step=?",
                            ("probe", 3),
                        ).fetchone()[0])["action"]
                    if (not final["complete"] or count != 1 or action != "reconcile_retrieve"
                            or adapter.health()["status"] != "PASS"):
                        raise RuntimeError("audit recovery or restart verification failed")
                    print(json.dumps({
                        "status": "PASS", "backend": "extractive", "memory_writes": 2,
                        "recovered_audit_rows": count, "journal_actions": final["completed_step"],
                        "head_hash": final["head_hash"], "event_verified": True,
                        "journal_action": action,
                        "service_restarted": True, "request_reissued": False,
                        "fault": "client-side response loss after receiving server response",
                        "limitations": "not a mid-write network disconnect or exactly-once proof",
                    }, indent=2))
            finally:
                _stop(process)


if __name__ == "__main__":
    main()

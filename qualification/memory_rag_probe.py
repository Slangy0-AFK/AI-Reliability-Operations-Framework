#!/usr/bin/env python3
"""Exercise framework memory through the actual RAG service and Recall adapter."""

import argparse
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from ai_reliability.events import EventBus
from ai_reliability.memory import MemoryStore
from ai_reliability.models import Event
from live_services import _environment, _port, _ready, _request, _stop


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rag-repository", type=Path, required=True)
    parser.add_argument("--recall-repository", type=Path, required=True)
    args = parser.parse_args()
    rag = args.rag_repository.resolve(strict=True)
    recall = args.recall_repository.resolve(strict=True)
    sys.path.insert(0, str(recall))
    from adapters.rag_adapter import DeterministicRAGAdapter

    with tempfile.TemporaryDirectory(prefix="framework-memory-rag-") as directory:
        root = Path(directory)
        path, audit_path = root / "memory.sqlite3", root / "audit.sqlite3"
        store = MemoryStore(path, retention_days=None)
        store.put("item-1", "The first synthetic memory value.", "probe")
        key, port = secrets.token_urlsafe(32), _port()
        framework_root = Path(__file__).resolve().parent.parent
        env = {
            "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": os.pathsep.join((str(framework_root), str(framework_root / "qualification"), str(rag))),
            "GOVERNOR_DB": str(audit_path), "GOVERNOR_OPERATOR_KEY": key,
            "GOVERNOR_RAG_ADAPTER": "framework_memory_rag:create_adapter",
            "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1", "FRAMEWORK_MEMORY_RAG_PATH": str(path),
        }
        base = f"http://127.0.0.1:{port}"
        with (root / "server.log").open("w+") as log:
            command = [sys.executable, "-m", "uvicorn", "governor:app",
                       "--host", "127.0.0.1", "--port", str(port), "--no-access-log"]
            process = subprocess.Popen(command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                _ready(process, base + "/health", root / "server.log", (key,))
                _request(base + "/admin/agent", data={"agent_id": "test"}, expected=403)
                for agent in ("test", "recall"):
                    _request(base + "/admin/agent", data={"agent_id": agent}, headers={"X-Operator-Key": key})
                    _request(base + "/admin/agent/credit", data={"agent_id": agent, "amount": 5},
                             headers={"X-Operator-Key": key})
                correlation = str(uuid.uuid4())
                bus = EventBus()
                observed = []
                bus.subscribe("qualification.memory_rag", observed.append)
                event = Event("qualification.memory_rag", trace_id=correlation)
                bus.publish(event)
                if len(observed) != 1 or observed[0].trace_id != correlation:
                    raise AssertionError("framework event lost correlation")

                def query(agent: str, request_id: str) -> dict:
                    return _request(base + "/govern", data={
                        "agent_id": agent, "query": "retrieve memory item-1", "request_id": request_id,
                    })

                denied = query("unregistered", str(uuid.uuid4()))
                if denied.get("reason") != "identity":
                    raise AssertionError("unregistered agent was not denied")
                first = query("test", str(uuid.uuid4()))
                if first.get("answer") != "The first synthetic memory value.":
                    raise AssertionError(f"initial value mismatch: {first}")
                store.put("item-1", "The updated synthetic memory value.", "probe")
                updated = query("test", str(uuid.uuid4()))
                if updated.get("answer") != "The updated synthetic memory value.":
                    raise AssertionError(f"updated value mismatch: {updated}")
                store.delete("item-1")
                deleted = query("test", str(uuid.uuid4()))
                if deleted.get("released") is not False or deleted.get("reason") != "generation_error":
                    raise AssertionError(f"deleted value was not held: {deleted}")
                store.put("item-1", "The restored synthetic memory value.", "probe")
                adapter = DeterministicRAGAdapter(base)
                with _environment({"RECALL_ALLOW_RAG_GOVERN": "1"}):
                    result = adapter.govern_query(
                        "recall", "retrieve memory item-1", correlation, include_answer=True
                    )
                if (result["response_metadata"].get("released") is not True
                        or result.get("answer") != "The restored synthetic memory value."):
                    raise AssertionError(f"Recall request returned the wrong answer: {result}")
                with sqlite3.connect(audit_path) as db:
                    audit = db.execute(
                        "SELECT payload FROM log WHERE request_id=? AND decision='release'", (correlation,)
                    ).fetchall()
                if len(audit) != 1 or json.loads(audit[0][0]).get("answer") != "The restored synthetic memory value.":
                    raise AssertionError("correlated Recall result or audit is incorrect")
                with sqlite3.connect(path) as db:
                    db.execute("UPDATE memories SET value='corrupted' WHERE key='item-1'")
                corrupted = query("recall", str(uuid.uuid4()))
                if corrupted.get("released") is not False or corrupted.get("reason") != "retrieval_error":
                    raise AssertionError(f"corrupted value was not held: {corrupted}")
                store.put("item-1", "The recovered synthetic memory value.", "probe")
                _stop(process)
                try:
                    adapter.health()
                except RuntimeError:
                    pass
                else:
                    raise AssertionError("stopped service did not report failure")
                process = subprocess.Popen(command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
                _ready(process, base + "/health", root / "server.log", (key,))
                recovered = query("recall", str(uuid.uuid4()))
                if recovered.get("answer") != "The recovered synthetic memory value.":
                    raise AssertionError(f"recovered value mismatch: {recovered}")
                print(json.dumps({
                    "status": "PASS", "framework_event_id": event.event_id, "correlation_id": correlation,
                    "initial_and_updated_values_match": True, "deleted_value_held": True,
                    "recall_correlated_restored_value_verified": True,
                    "corrupted_value_held": True, "service_interruption_reported": True,
                    "service_restart_and_memory_recovery": True,
                    "unauthorized_admin_status": 403, "unregistered_agent_denied": True,
                    "backend": "test-only exact-key framework memory and extractive response; not an LLM",
                    "limitations": "no semantic retrieval, model context or production read authorization",
                }, indent=2))
            finally:
                _stop(process)


if __name__ == "__main__":
    main()

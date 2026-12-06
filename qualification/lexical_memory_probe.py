#!/usr/bin/env python3
"""Exercise indexed framework memory through an actual disposable RAG service."""

import argparse
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ai_reliability.host_monitor import HostMonitor
from ai_reliability.memory import MemoryStore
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

    with tempfile.TemporaryDirectory(prefix="lexical-memory-probe-") as directory:
        root = Path(directory)
        if not HostMonitor(root, min_free_disk_bytes=2 * 1024**3,
                           min_available_memory_bytes=1024**3).sample()["within_limits"]:
            raise RuntimeError("probe requires 1 GiB available memory and 2 GiB free disk")
        memory_path, audit_path = root / "memory.sqlite3", root / "rag.sqlite3"
        store = MemoryStore(memory_path, retention_days=None)
        original = "The amber vault contains cobalt marbles."
        updated = "The amber vault contains silver marbles."
        store.put("vault", original, "synthetic")
        store.put("distractor", "The jade locker contains obsidian stones.", "synthetic")
        key, token, agent, port = secrets.token_urlsafe(32), secrets.token_urlsafe(32), "lexical-probe", _port()
        framework = Path(__file__).resolve().parent.parent
        base = f"http://127.0.0.1:{port}"
        env = {
            "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1", "PYTHONPATH": os.pathsep.join((str(framework), str(rag))),
            "GOVERNOR_DB": str(audit_path), "GOVERNOR_OPERATOR_KEY": key,
            "GOVERNOR_RAG_ADAPTER": "qualification.framework_memory_rag:create_search_adapter",
            "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1", "FRAMEWORK_MEMORY_RAG_PATH": str(memory_path),
            "GOVERNOR_AGENT_TOKENS": json.dumps({agent: token}),
        }
        command = [sys.executable, "-m", "uvicorn", "governor:app",
                   "--host", "127.0.0.1", "--port", str(port), "--no-access-log"]
        log_path = root / "server.log"
        with log_path.open("w+") as log:
            process = subprocess.Popen(command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                _ready(process, base + "/health", log_path, (key, token))
                headers = {"X-Operator-Key": key}
                _request(base + "/admin/agent", data={"agent_id": agent}, headers=headers)
                _request(base + "/admin/agent/credit", data={"agent_id": agent, "amount": 3}, headers=headers)
                adapter = DeterministicRAGAdapter(base, bearer_token=token)
                observed = []

                def query(question: str) -> dict:
                    correlation = str(uuid.uuid4())
                    event = {
                        "schema_version": 1, "event_id": str(uuid.uuid4()), "correlation_id": correlation,
                        "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                        "source": "framework", "action": "memory.search",
                    }
                    result = adapter.govern_query(agent, question, correlation, include_answer=True, event=event)
                    observed.append((correlation, event, result))
                    return result

                with _environment({"RECALL_ALLOW_RAG_GOVERN": "1"}):
                    first = query("What is inside the amber vault?")
                    store.put("vault", updated, "synthetic")
                    second = query("Which contents are in the amber vault?")
                    store.delete("vault")
                    third = query("What is inside the amber vault?")
                if (first.get("answer") != original or second.get("answer") != updated
                        or third["response_metadata"].get("released") is not False
                        or third["response_metadata"].get("reason") != "generation_error"
                        or "answer" in third):
                    raise RuntimeError("lexical retrieval, update, or deletion check failed")
                with sqlite3.connect(audit_path) as db:
                    for correlation, event, result in observed:
                        rows = db.execute(
                            "SELECT decision, payload FROM log WHERE request_id=?", (correlation,)
                        ).fetchall()
                        expected = "release" if result["response_metadata"]["released"] else "hold"
                        if len(rows) != 1 or rows[0][0] != expected or json.loads(rows[0][1]).get("event") != event:
                            raise RuntimeError("RAG audit event verification failed")
                if adapter.health()["status"] != "PASS":
                    raise RuntimeError("RAG audit chain check failed")
                print(json.dumps({
                    "status": "PASS", "retrieval": "SQLite FTS lexical", "generation": "extractive",
                    "initial_correct": True, "updated_correct": True, "deleted_fact_held": True,
                    "audited_requests": len(observed), "versioned_events_verified": len(observed),
                    "limitations": "three short synthetic queries; not semantic, model-backed, long-distance, or a benchmark",
                }, indent=2))
            finally:
                _stop(process)


if __name__ == "__main__":
    main()

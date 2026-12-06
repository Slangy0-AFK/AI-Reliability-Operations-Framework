#!/usr/bin/env python3
"""Short, disposable live model-backed lexical-memory RAG probe."""

import argparse
import json
import os
import secrets
import signal
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ai_reliability.host_monitor import HostMonitor
from ai_reliability.memory import MemoryStore
from live_services import _environment, _port, _ready, _request, _stop


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rag-repository", "recall-repository", "zeta-repository", "model-directory"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--decode-mode", choices=("cached", "replay-equivalent"), default="cached")
    args = parser.parse_args()
    limiter = shutil.which("prlimit")
    if limiter is None:
        raise RuntimeError("prlimit is required to bound the model-service address space")
    rag, recall, zeta, model = (getattr(args, name).resolve(strict=True) for name in
                                ("rag_repository", "recall_repository", "zeta_repository", "model_directory"))
    sys.path.insert(0, str(recall))
    from adapters.rag_adapter import DeterministicRAGAdapter

    def interrupt(_signum, _frame):
        raise InterruptedError("probe interrupted by resource supervisor")

    signal.signal(signal.SIGTERM, interrupt)
    with tempfile.TemporaryDirectory(prefix="model-lexical-probe-") as directory:
        root = Path(directory)
        if not HostMonitor(root, min_free_disk_bytes=2 * 1024**3,
                           min_available_memory_bytes=3 * 1024**3).sample()["within_limits"]:
            raise RuntimeError("probe requires 3 GiB available memory and 2 GiB free disk")
        memory_path, audit_path = root / "memory.sqlite3", root / "rag.sqlite3"
        store = MemoryStore(memory_path, retention_days=None)
        original = "The amber vault contains cobalt marbles."
        updated = "The amber vault contains silver marbles."
        store.put("vault", original, "synthetic")
        store.put("distractor", "The jade locker contains obsidian stones.", "synthetic")
        key, token, agent, port = secrets.token_urlsafe(32), secrets.token_urlsafe(32), "model-probe", _port()
        framework = Path(__file__).resolve().parent.parent
        base = f"http://127.0.0.1:{port}"
        env = {
            "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1", "TOKENIZERS_PARALLELISM": "false",
            "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
            "PYTHONPATH": os.pathsep.join(map(str, (framework, rag, recall, zeta))),
            "GOVERNOR_DB": str(audit_path), "GOVERNOR_OPERATOR_KEY": key,
            "GOVERNOR_RAG_ADAPTER": "qualification.pretrained_memory_rag:create_adapter",
            "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1", "FRAMEWORK_MEMORY_RAG_PATH": str(memory_path),
            "FRAMEWORK_RAG_MODEL_DIRECTORY": str(model), "FRAMEWORK_RAG_MODEL_SIZE": "135m",
            "FRAMEWORK_RAG_DECODE_MODE": args.decode_mode,
            "FRAMEWORK_RAG_RETRIEVAL_MODE": "lexical", "FRAMEWORK_RAG_MAX_TOKENS": "128",
            "FRAMEWORK_RAG_MAX_NEW_TOKENS": "16", "GOVERNOR_AGENT_TOKENS": json.dumps({agent: token}),
        }
        command = [limiter, "--as=2300000000", "--", sys.executable, "-m", "uvicorn", "governor:app",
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

                def query(question: str, expected: str | None) -> None:
                    correlation = str(uuid.uuid4())
                    event = {
                        "schema_version": 1, "event_id": str(uuid.uuid4()), "correlation_id": correlation,
                        "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                        "source": "framework", "action": "memory.search",
                    }
                    start = time.monotonic()
                    result = adapter.govern_query(agent, question, correlation, include_answer=True,
                                                  timeout_seconds=120, event=event)
                    observed.append({
                        "question": question, "expected": expected, "answer": result.get("answer"),
                        "released": result["response_metadata"].get("released"),
                        "reason": result["response_metadata"].get("reason"),
                        "exact_match": result.get("answer") == expected if expected is not None else None,
                        "elapsed_seconds": time.monotonic() - start,
                        "correlation_id": correlation, "event": event,
                    })

                with _environment({"RECALL_ALLOW_RAG_GOVERN": "1"}):
                    query("What does the amber vault contain?", original)
                    store.put("vault", updated, "synthetic")
                    query("What is inside the amber vault?", updated)
                    store.delete("vault")
                    query("What happened to the zircon?", None)
                with sqlite3.connect(audit_path) as db:
                    for item in observed:
                        rows = db.execute("SELECT decision, payload FROM log WHERE request_id=?",
                                          (item["correlation_id"],)).fetchall()
                        expected_decision = "release" if item["released"] else "hold"
                        if len(rows) != 1 or rows[0][0] != expected_decision or json.loads(rows[0][1]).get("event") != item["event"]:
                            raise RuntimeError("RAG audit event verification failed")
                if adapter.health()["status"] != "PASS":
                    raise RuntimeError("RAG audit chain check failed")
                unknown = observed[2]
                passed = all(item["exact_match"] for item in observed[:2]) and (
                    not unknown["released"] or unknown["answer"] == "I cannot answer from the supplied sources."
                )
                print(json.dumps({
                    "status": "PASS" if passed else "FAIL", "queries": observed,
                    "audited_requests": len(observed), "retrieval": "SQLite FTS lexical",
                    "decode_mode": args.decode_mode,
                    "generation": "live pinned SmolLM2-135M with reference-checked Zeta runner",
                    "limitations": "three short synthetic queries; not long-distance or a benchmark",
                }, indent=2))
                if not passed:
                    raise RuntimeError("model-backed lexical probe did not satisfy exact-answer checks")
            finally:
                _stop(process)


if __name__ == "__main__":
    main()

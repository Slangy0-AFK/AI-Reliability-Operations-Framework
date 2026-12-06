#!/usr/bin/env python3
"""Exercise a bounded real pretrained model through framework memory and RAG."""

import argparse
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from ai_reliability.events import EventBus
from ai_reliability.host_monitor import HostMonitor
from ai_reliability.memory import MemoryStore
from ai_reliability.models import Event
from live_services import _environment, _port, _ready, _request, _stop


def _process_sample(pid: int) -> dict:
    status = Path(f"/proc/{pid}/status").read_text().splitlines()
    fields = {line.split(":", 1)[0]: line.split(":", 1)[1].strip()
              for line in status if ":" in line}
    stat = Path(f"/proc/{pid}/stat").read_text()
    values = stat[stat.rfind(")") + 2:].split()
    return {
        "rss_bytes": int(fields["VmRSS"].split()[0]) * 1024,
        "peak_rss_bytes": int(fields["VmHWM"].split()[0]) * 1024,
        "cpu_seconds": (int(values[11]) + int(values[12])) / os.sysconf("SC_CLK_TCK"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rag-repository", "recall-repository", "zeta-repository", "model-directory"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--decode-mode", choices=("cached", "replay", "replay-equivalent"), default="cached")
    args = parser.parse_args()
    limiter = shutil.which("prlimit")
    if limiter is None:
        raise RuntimeError("prlimit is required to bound the model-service address space")
    rag = args.rag_repository.resolve(strict=True)
    recall = args.recall_repository.resolve(strict=True)
    zeta = args.zeta_repository.resolve(strict=True)
    model = args.model_directory.resolve(strict=True)
    sys.path.insert(0, str(recall))
    from adapters.rag_adapter import DeterministicRAGAdapter

    with tempfile.TemporaryDirectory(prefix="pretrained-memory-rag-") as directory:
        root = Path(directory)
        if not HostMonitor(root, min_free_disk_bytes=2 * 1024**3,
                           min_available_memory_bytes=4 * 1024**3).sample()["within_limits"]:
            raise RuntimeError("model pilot requires at least 4 GiB available memory and 2 GiB free disk")
        memory_path, audit_path = root / "memory.sqlite3", root / "audit.sqlite3"
        fact = "The synthetic vault contains blue marbles."
        MemoryStore(memory_path, retention_days=None).put("item-1", fact, "synthetic-pilot")
        key, port = secrets.token_urlsafe(32), _port()
        framework_root = Path(__file__).resolve().parent.parent
        env = {
            "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
            "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
            "PYTHONPATH": os.pathsep.join((str(framework_root), str(rag), str(recall), str(zeta))),
            "GOVERNOR_DB": str(audit_path), "GOVERNOR_OPERATOR_KEY": key,
            "GOVERNOR_RAG_ADAPTER": "qualification.pretrained_memory_rag:create_adapter",
            "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1", "FRAMEWORK_MEMORY_RAG_PATH": str(memory_path),
            "FRAMEWORK_RAG_MODEL_DIRECTORY": str(model),
            "FRAMEWORK_RAG_DECODE_MODE": args.decode_mode,
        }
        base = f"http://127.0.0.1:{port}"
        with (root / "server.log").open("w+") as log:
            process = subprocess.Popen(
                [limiter, "--as=3276800000", "--", sys.executable, "-m", "uvicorn", "governor:app",
                 "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
                cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
            )
            try:
                _ready(process, base + "/health", root / "server.log", (key,))
                agent = "pretrained-pilot"
                _request(base + "/admin/agent", data={"agent_id": agent}, expected=403)
                _request(base + "/admin/agent", data={"agent_id": agent}, headers={"X-Operator-Key": key})
                _request(base + "/admin/agent/credit", data={"agent_id": agent, "amount": 1},
                         headers={"X-Operator-Key": key})
                correlation = str(uuid.uuid4())
                bus = EventBus()
                observed = []
                bus.subscribe("qualification.pretrained_memory", observed.append)
                event = Event("qualification.pretrained_memory", trace_id=correlation)
                bus.publish(event)
                if len(observed) != 1 or observed[0].trace_id != correlation:
                    raise AssertionError("framework event lost correlation")
                before = _process_sample(process.pid)
                started = time.monotonic()
                with _environment({"RECALL_ALLOW_RAG_GOVERN": "1"}):
                    result = DeterministicRAGAdapter(base).govern_query(
                        agent, "retrieve memory item-1", correlation,
                        include_answer=True, timeout_seconds=120,
                    )
                elapsed = time.monotonic() - started
                after = _process_sample(process.pid)
                with sqlite3.connect(audit_path) as db:
                    rows = db.execute(
                        "SELECT decision, payload FROM log WHERE request_id=?", (correlation,)
                    ).fetchall()
                if len(rows) != 1:
                    raise AssertionError("correlated RAG audit row is missing")
                payload = json.loads(rows[0][1])
                answer = result.get("answer")
                released = result["response_metadata"].get("released") is True
                if released and (rows[0][0] != "release" or payload.get("answer") != answer):
                    raise AssertionError("Recall response and correlated RAG audit differ")
                if not released and rows[0][0] != "hold":
                    raise AssertionError("held response was not audited")
                print(json.dumps({
                    "status": "PASS" if released and answer == fact else "FAIL",
                    "correlation_id": correlation, "framework_event_id": event.event_id,
                    "released": released, "reason": result["response_metadata"].get("reason"),
                    "answer": answer, "expected": fact, "exact_match": answer == fact,
                    "elapsed_seconds": elapsed, "correlated_audit_rows": len(rows),
                    "service_process_cpu_seconds": after["cpu_seconds"] - before["cpu_seconds"],
                    "service_rss_bytes_after": after["rss_bytes"],
                    "service_lifetime_peak_rss_bytes": after["peak_rss_bytes"],
                    "decode_mode": args.decode_mode,
                    "unauthorized_admin_status": 403,
                    "scope": "one synthetic exact-key fact; not long-context qualification",
                }, indent=2))
                if not released or answer != fact:
                    raise RuntimeError("model did not produce the exact stored fact")
            finally:
                _stop(process)


if __name__ == "__main__":
    main()

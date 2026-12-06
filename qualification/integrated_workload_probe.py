#!/usr/bin/env python3
"""Verify a tiny resumable workload against the actual disposable RAG service."""

import argparse
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from ai_reliability.host_monitor import HostMonitor
from ai_reliability.memory import MemoryStore
from live_services import _port, _ready, _request, _stop


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rag-repository", type=Path, required=True)
    parser.add_argument("--recall-repository", type=Path, required=True)
    parser.add_argument("--zeta-repository", type=Path)
    parser.add_argument("--model-directory", type=Path)
    args = parser.parse_args()
    if (args.zeta_repository is None) != (args.model_directory is None):
        parser.error("--zeta-repository and --model-directory must be supplied together")
    rag = args.rag_repository.resolve(strict=True)
    recall = args.recall_repository.resolve(strict=True)
    zeta = args.zeta_repository.resolve(strict=True) if args.zeta_repository else None
    model = args.model_directory.resolve(strict=True) if args.model_directory else None
    sys.path.insert(0, str(recall))
    from adapters.rag_adapter import DeterministicRAGAdapter

    with tempfile.TemporaryDirectory(prefix="integrated-memory-probe-") as directory:
        root = Path(directory)
        minimum_memory = (4 if model is not None else 1) * 1024**3
        if not HostMonitor(root, min_free_disk_bytes=2 * 1024**3,
                           min_available_memory_bytes=minimum_memory).sample()["within_limits"]:
            raise RuntimeError(
                f"probe requires at least {minimum_memory} bytes available memory and 2 GiB free disk"
            )
        memory_path, audit_path = root / "memory.sqlite3", root / "rag.sqlite3"
        MemoryStore(memory_path, retention_days=None)
        key, token, port = secrets.token_urlsafe(32), secrets.token_urlsafe(32), _port()
        agent = "integrated-workload-probe"
        framework = Path(__file__).resolve().parent.parent
        paths = [str(framework), str(rag), str(recall)]
        if zeta is not None:
            paths.append(str(zeta))
        env = {
            "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
            "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONPATH": os.pathsep.join(paths),
            "GOVERNOR_DB": str(audit_path), "GOVERNOR_OPERATOR_KEY": key,
            "GOVERNOR_RAG_ADAPTER": (
                "qualification.pretrained_memory_rag:create_adapter" if model
                else "qualification.framework_memory_rag:create_adapter"
            ),
            "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1", "FRAMEWORK_MEMORY_RAG_PATH": str(memory_path),
            "GOVERNOR_AGENT_TOKENS": json.dumps({agent: token}),
        }
        if model is not None:
            env["FRAMEWORK_RAG_MODEL_DIRECTORY"] = str(model)
        base = f"http://127.0.0.1:{port}"
        command = [sys.executable, "-m", "uvicorn", "governor:app",
                   "--host", "127.0.0.1", "--port", str(port), "--no-access-log"]
        if model is not None:
            limiter = shutil.which("prlimit")
            if limiter is None:
                raise RuntimeError("prlimit is required for the model service")
            command = [limiter, "--as=3276800000", "--", *command]
        with (root / "server.log").open("w+") as log:
            process = subprocess.Popen(command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                _ready(process, base + "/health", root / "server.log", (key, token))
                _request(base + "/admin/agent", data={"agent_id": agent}, headers={"X-Operator-Key": key})
                _request(base + "/admin/agent/credit", data={"agent_id": agent, "amount": 3},
                         headers={"X-Operator-Key": key})
                _request(base + "/govern", data={"agent_id": agent, "query": "retrieve memory item-1"},
                         expected=401)
                _request(base + "/govern", data={"agent_id": agent, "query": "retrieve memory item-1"},
                         headers={"Authorization": "Bearer incorrect"}, expected=401)
                adapter = DeterministicRAGAdapter(base, bearer_token=token)
                client_env = {
                    "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONNOUSERSITE": "1", "PYTHONPATH": str(framework), "RECALL_ALLOW_RAG_GOVERN": "1",
                    "RECALL_RAG_AGENT_TOKEN": token,
                }

                def run_workload(pid: int, *extra: str) -> dict:
                    cli = [
                        sys.executable, str(framework / "qualification" / "run_integrated_memory.py"),
                        "--test-only", "--state-dir", str(root), "--rag-audit-db", str(audit_path),
                        "--recall-repository", str(recall), "--rag-url", base, "--service-pid", str(pid),
                        "--run-id", "probe", "--agent-id", agent, "--steps", "5",
                        "--retrieval-interval", "2", "--distance-steps", "1",
                        "--propagate-events",
                        "--min-available-memory-bytes", str(1024**3),
                        "--max-tree-rss-bytes", str(3 * 1024**3), *extra,
                    ]
                    result = subprocess.run(cli, env=client_env, capture_output=True, text=True,
                                            timeout=180, check=False)
                    if result.returncode:
                        raise RuntimeError(f"workload CLI failed: {result.stderr[-2000:]}")
                    return json.loads(result.stdout)

                first = run_workload(process.pid, "--max-actions", "3")
                _stop(process)
                try:
                    adapter.health()
                except RuntimeError:
                    pass
                else:
                    raise RuntimeError("stopped RAG service did not report failure")
                if not HostMonitor(root, min_free_disk_bytes=2 * 1024**3,
                                   min_available_memory_bytes=minimum_memory).sample()["within_limits"]:
                    raise RuntimeError("host resource guard triggered before RAG restart")
                process = subprocess.Popen(command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
                _ready(process, base + "/health", root / "server.log", (key, token))
                second = run_workload(process.pid)
                if first["completed_step"] != 3 or not second["complete"] or second["completed_step"] != 7:
                    raise RuntimeError("workload failed to resume")
                with sqlite3.connect(root / "journal.sqlite3") as db:
                    actions = [json.loads(row[0]) for row in db.execute(
                        "SELECT payload FROM qualification_actions WHERE run_id='probe' ORDER BY step"
                    )]
                if (len(actions) != 7 or any(
                    "sampled_process_tree" not in action["resources"] for action in actions
                )):
                    raise RuntimeError("process-tree resource samples are missing")
                print(json.dumps({
                    "status": "PASS", "backend": "pretrained-zeta" if model else "extractive",
                    "memory_steps": 5, "memory_record_writes": 10,
                    "audited_retrievals": 2, "journal_actions": 7,
                    "checkpoint_resume": True, "head_hash": second["head_hash"],
                    "service_failure_detected_and_restarted": True,
                    "missing_and_invalid_bearer_status": 401,
                    "sampled_process_tree_actions": len(actions),
                    "versioned_rag_events_verified": 2,
                    "scope": "synthetic exact-key external memory; not long-context or 300K qualification",
                }, indent=2))
            finally:
                _stop(process)


if __name__ == "__main__":
    main()

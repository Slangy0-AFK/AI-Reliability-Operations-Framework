#!/usr/bin/env python3
"""Exercise a bounded synthetic task through real ecosystem interfaces."""

import argparse
import http.client
import json
import os
import subprocess
import sys
import uuid
from dataclasses import asdict
from pathlib import Path

from ai_reliability.events import EventBus
from ai_reliability.host_monitor import HostMonitor
from ai_reliability.models import to_jsonable
from ai_reliability.observability import Metrics
from ai_reliability.stability import StabilityToolkitAdapter
from live_services import _environment, _request, isolated_mathmesh


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rag-repository", "recall-repository", "zeta-repository", "model-directory",
                 "mathmesh-repository", "node-modules", "stability-repository"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    paths = {name: getattr(args, name).resolve(strict=True) for name in vars(args)}
    sys.path.insert(0, str(paths["recall_repository"]))
    from adapters.mathmesh_adapter import MathMeshAdapter

    metrics, events = Metrics(), EventBus()
    monitor = HostMonitor(
        Path.cwd(), min_free_disk_bytes=2 * 1024**3,
        min_available_memory_bytes=4 * 1024**3, metrics=metrics, events=events,
    )
    toolkit = StabilityToolkitAdapter(paths["stability_repository"], metrics=metrics, events=events)
    advice = monitor.stability_advice(8, toolkit)
    with isolated_mathmesh(paths["mathmesh_repository"], paths["node_modules"]) as service:
        base, token, container = service["base"], service["token"], service["container"]
        _request(base + "/api/functions/recordAudit",
                 data={"event_type": "PIPELINE_COMPLETE"}, expected=401)
        adapter = MathMeshAdapter(paths["mathmesh_repository"])
        if adapter.health(base)["status"] != "PASS":
            raise RuntimeError("Recall MathMesh health check failed")
        if not monitor.sample()["within_limits"]:
            raise RuntimeError("host resource guard triggered before model load")
        command = [
            sys.executable, str(Path(__file__).with_name("pretrained_memory_probe.py")),
            "--rag-repository", str(paths["rag_repository"]),
            "--recall-repository", str(paths["recall_repository"]),
            "--zeta-repository", str(paths["zeta_repository"]),
            "--model-directory", str(paths["model_directory"]),
        ]
        env = {
            "PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""),
            "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
            "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
        }
        process = subprocess.run(command, env=env, capture_output=True, text=True, timeout=180, check=False)
        if process.returncode:
            raise RuntimeError(
                f"pretrained memory probe failed: {process.stdout[-2000:]} {process.stderr[-2000:]}"
            )
        probe = json.loads(process.stdout)
        correlation = str(uuid.UUID(probe["correlation_id"]))
        if probe.get("status") != "PASS" or not probe.get("exact_match"):
            raise RuntimeError("pretrained memory answer did not match")
        with _environment({
            "RECALL_MATHMESH_BASE_URL": base,
            "RECALL_MATHMESH_ADMIN_TOKEN": token,
            "RECALL_ALLOW_REMOTE_AUDIT_WRITES": "1",
        }):
            try:
                written = adapter.record_observation("pretrained_memory", correlation, "synthetic exact-match pilot")
            except (OSError, RuntimeError, http.client.HTTPException) as error:
                raise RuntimeError(
                    f"MathMesh observation failed; server exit={service['process'].poll()}; "
                    f"log={service['diagnostic']()}"
                ) from error
        if written["response"].get("ok") is not True:
            raise RuntimeError("MathMesh observation was not recorded")
        checked = _request(
            base + "/api/functions/verifyAuditChain",
            headers={"Authorization": f"Bearer {token}"}, data={},
        )
        if checked.get("ok") is not True or checked.get("checked") != 1:
            raise RuntimeError("MathMesh audit chain validation failed")
        count = int(subprocess.check_output([
            "docker", "exec", container, "psql", "-U", "postgres", "-d", "postgres",
            "-t", "-A", "-v", "ON_ERROR_STOP=1", "-c",
            "SELECT count(*) FROM app_records WHERE entity='AuditLog' "
            f"AND data->>'session_nonce'='{correlation}'",
        ], text=True).strip())
        if count != 1:
            raise RuntimeError("MathMesh correlated observation is missing")
        print(json.dumps({
            "status": "PASS", "correlation_id": correlation,
            "framework_event_id": probe["framework_event_id"],
            "framework_memory_recall_rag_zeta": probe,
            "mathmesh_correlated_rows": count, "mathmesh_chain_checked": checked["checked"],
            "mathmesh_unauthorized_status": 401,
            "stability_advice": asdict(advice), "stability_advice_applied": False,
            "metrics_counters": metrics.snapshot(),
            "measurements": to_jsonable(metrics.measurements()),
            "limitations": "one synthetic exact-key fact; explicit ID propagation; host samples exclude subprocesses",
        }, indent=2))


if __name__ == "__main__":
    main()

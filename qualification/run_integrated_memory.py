#!/usr/bin/env python3
"""Run a bounded synthetic workload against an already-running local RAG service."""

import argparse
import hashlib
import json
import os
import platform
import stat
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ai_reliability.errors import IntegrationError
from ai_reliability.events import EventBus
from ai_reliability.host_monitor import HostMonitor
from ai_reliability.models import to_jsonable
from ai_reliability.observability import Metrics
from ai_reliability.resource_supervisor import ResourceSupervisor
from ai_reliability.stability import StabilityToolkitAdapter
from qualification.grounded_questions import grounded_300k_plan
from qualification.integrated_memory_workload import IntegratedMemoryWorkload, SQLiteRagAudit


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def stability_preflight(
    workload: IntegratedMemoryWorkload, repository: Path, supervisor: ResourceSupervisor,
    *, min_free_bytes: int, min_available_memory_bytes: int,
) -> dict:
    script = repository / "crash_fix.py"
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    if workload.stability_identity != f"{repository}:{digest}":
        raise RuntimeError("Stability toolkit identity changed")
    supervisor.check()
    metrics, events = Metrics(), EventBus()
    observed = []
    events.subscribe("host.resources.sampled", observed.append)
    events.subscribe("stability.advisory.completed", observed.append)
    events.subscribe("stability.advisory.failed", observed.append)
    monitor = HostMonitor(
        workload.directory, min_free_disk_bytes=min_free_bytes,
        min_available_memory_bytes=min_available_memory_bytes, metrics=metrics, events=events,
    )
    adapter = StabilityToolkitAdapter(repository, metrics=metrics, events=events)
    correlation_id = str(uuid.uuid4())

    def persist(status: str, **details: object) -> dict:
        name = f"qualification:{workload.run_id}:stability:{uuid.uuid4()}"
        evidence = {
            "run_id": workload.run_id, "correlation_id": correlation_id, "toolkit_script_sha256": digest,
            "status": status, "advice_applied": False, **details,
            "events": to_jsonable(observed), "measurements": to_jsonable(metrics.measurements()),
        }
        workload.memory.checkpoint(name, evidence)
        if workload.memory.restore(name) != evidence:
            raise RuntimeError("Stability preflight checkpoint verification failed")
        return {"checkpoint": name, **evidence}

    try:
        recommendation = monitor.stability_advice(workload.steps, adapter, trace_id=correlation_id)
        supervisor.check()
        if hashlib.sha256(script.read_bytes()).hexdigest() != digest:
            raise RuntimeError("Stability toolkit changed during preflight")
    except (IntegrationError, OSError, RuntimeError, ValueError) as error:
        persist("FAIL", error_type=type(error).__name__)
        raise
    return persist("PASS", recommendation=asdict(recommendation))


def read_checkpoint_key(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("checkpoint key must be an owner-only regular file owned by the current user")
        key = os.read(fd, 4097)
        if not 32 <= len(key) <= 4096:
            raise ValueError("checkpoint key must contain 32 to 4096 bytes")
        return key
    finally:
        os.close(fd)


def verify_full_audit(
    workload: IntegratedMemoryWorkload, result: dict,
    supervisor: ResourceSupervisor, full_audit: Callable[[], dict],
) -> dict:
    supervisor.check()
    commitment = workload.audit_receipt_commitment(result["completed_step"], supervisor)
    audit = full_audit()
    response = audit.get("response") if isinstance(audit, dict) else None
    if (not isinstance(audit, dict) or audit.get("status") != "PASS" or not isinstance(response, dict)
            or type(response.get("checked")) is not int):
        raise RuntimeError("MathMesh full audit result is invalid")
    if response["checked"] < result["completed_step"]:
        raise RuntimeError("MathMesh full audit has fewer rows than completed workload actions")
    if response.get("integrationRun") != commitment:
        raise RuntimeError("MathMesh audit does not match the authenticated workload receipts")
    supervisor.check()
    return audit


def state_storage_bytes(directory: Path) -> int:
    total = 0
    for name in ("memory.sqlite3", "journal.sqlite3", "integration-outbox.sqlite3"):
        for suffix in ("", "-wal", "-shm"):
            path = directory / (name + suffix)
            if path.exists():
                total += path.stat().st_size
    return total


def measured_workload(
    workload: IntegratedMemoryWorkload, supervisor: ResourceSupervisor, *, max_actions: int | None,
    full_audit: Callable[[], dict] | None = None, verify_grounded: bool = False,
    measurement_controls: dict | None = None, preflight_checkpoint: str | None = None,
) -> dict:
    if not workload.authenticated:
        raise ValueError("measured workload segments require authenticated checkpoints")
    if verify_grounded and workload.retrieval_categories is None:
        raise ValueError("grounded result verification requires grounded questions")
    initial = workload.journal.verify()
    machine = {
        "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "system": platform.system(), "machine": platform.machine(), "kernel": platform.release(),
        "cpu_affinity": sorted(os.sched_getaffinity(0)), "python_version": platform.python_version(),
        "storage_device": workload.directory.stat().st_dev,
        "thread_settings": {name: os.environ.get(name) for name in (
            "OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "TOKENIZERS_PARALLELISM",
        )},
    }
    segment_id = str(uuid.uuid4())
    prefix = f"qualification:{workload.run_id}:measurement:{segment_id}"
    started_at = datetime.now(timezone.utc).isoformat()
    started = time.monotonic()
    initial_storage = state_storage_bytes(workload.directory)
    start_evidence = {
        "run_id": workload.run_id, "segment_id": segment_id, "started_at": started_at,
        "start_step": initial["completed_step"], "start_head_hash": initial["head_hash"],
        "monotonic_start_seconds": started, "machine": machine, "run_config": workload.measurement_config,
        "measurement_controls": measurement_controls,
        "state_storage_start_bytes": initial_storage,
        "preflight_checkpoint": preflight_checkpoint,
    }
    workload.memory.checkpoint(f"{prefix}:start", start_evidence)
    if workload.memory.restore(f"{prefix}:start") != start_evidence:
        raise RuntimeError("workload measurement start checkpoint verification failed")
    returned = False
    audit_result = None
    grounded_report_hash = None
    try:
        result = workload.run(max_actions=max_actions, supervisor=supervisor)
        if verify_grounded and result["complete"]:
            supervisor.check()
            report = workload.retrieval_report()
            grounded_report_hash = hashlib.sha256(json.dumps(
                report, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()).hexdigest()
            result["grounded_retrieval_report"] = report
            supervisor.check()
        if full_audit is not None and result["complete"]:
            audit_result = verify_full_audit(workload, result, supervisor, full_audit)
            result["mathmesh_full_audit"] = audit_result
        returned = True
    finally:
        error = sys.exc_info()[1]
        final = workload.journal.verify()
        ended = time.monotonic()
        evidence = {
            "run_id": workload.run_id, "segment_id": segment_id, "started_at": started_at,
            "ended_at": datetime.now(timezone.utc).isoformat(),
            "wall_seconds": ended - started,
            "monotonic_start_seconds": started, "monotonic_end_seconds": ended,
            "machine": machine, "run_config": workload.measurement_config,
            "measurement_controls": measurement_controls,
            "state_storage_start_bytes": initial_storage,
            "state_storage_end_bytes": state_storage_bytes(workload.directory),
            "preflight_checkpoint": preflight_checkpoint,
            "start_step": initial["completed_step"], "start_head_hash": initial["head_hash"],
            "end_step": final["completed_step"], "end_head_hash": final["head_hash"],
            "status": "returned" if returned else "exception",
            "error_type": type(error).__name__ if error is not None else None,
            "resources": supervisor.summary(),
            "boundary": "workload run including validation, gate waits, integration audit delivery and "
                        "requested result and audit verification; excludes service setup and preflight",
            "resource_boundary": "supervisor lifetime, including preflight; sampled selected process trees",
        }
        if audit_result is not None:
            evidence["mathmesh_full_audit"] = audit_result
        if grounded_report_hash is not None:
            evidence["grounded_report_sha256"] = grounded_report_hash
        workload.memory.checkpoint(f"{prefix}:end", evidence)
        if workload.memory.restore(f"{prefix}:end") != evidence:
            raise RuntimeError("workload measurement checkpoint verification failed")
    result["measurement_segment"] = evidence
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-only", action="store_true", required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--rag-audit-db", type=Path, required=True)
    parser.add_argument("--recall-repository", type=Path, required=True)
    parser.add_argument("--rag-url", required=True)
    parser.add_argument("--service-pid", type=int, required=True)
    parser.add_argument("--mathmesh-service-pid", type=int,
                        help="include the local MathMesh service in the monitored audit path")
    parser.add_argument("--verify-mathmesh-full-chain", action="store_true",
                        help="verify the complete MathMesh audit snapshot after a completed workload")
    parser.add_argument("--stability-repository", type=Path,
                        help="run the actual toolkit advisory and persist a preflight checkpoint")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--agent-id", required=True)
    parser.add_argument("--agent-token-env", default="RECALL_RAG_AGENT_TOKEN")
    parser.add_argument("--steps", type=int, required=True)
    parser.add_argument("--retrieval-interval", type=int, required=True)
    parser.add_argument("--distance-steps", type=int, required=True)
    distances = parser.add_mutually_exclusive_group()
    distances.add_argument("--retrieval-distances", type=int, nargs="+",
                           help="cycle retrieval distances in memory writes; zero retrieves the current value")
    distances.add_argument("--retrieval-action-distances", type=int, nargs="+",
                           help="cycle exact journal-action distances to stored write actions")
    distances.add_argument("--retrieval-plan", type=Path,
                           help="JSON array of [retrieval action, action distance] pairs")
    distances.add_argument("--grounded-300k-plan", action="store_true",
                           help="schedule nine synthetic question types at ten distances over 300,000 actions")
    parser.add_argument("--retrieval-categories", nargs="+",
                        choices=("exact", "paraphrased", "multi-fact", "relationship", "date",
                                 "distractor", "updated-fact", "conflicting-fact", "negative-control"),
                        help="one grounded question category per explicit retrieval-plan entry")
    parser.add_argument("--synthetic-dataset", choices=("markers", "structured"), default="markers",
                        help="synthetic fact dataset; structured includes relationships, dates and identifiers")
    parser.add_argument("--record-action-distances", action="store_true",
                        help="also record retrieval distance in journal actions")
    parser.add_argument("--max-actions", type=int)
    parser.add_argument("--measure-run", action="store_true",
                        help="persist an authenticated wall-time and sampled-resource segment")
    parser.add_argument("--verify-grounded-results", action="store_true",
                        help="verify and report grounded retrieval results after a completed measured workload")
    parser.add_argument("--checkpoint-key-file", type=Path,
                        help="owner-only file containing at least 32 bytes for checkpoint authentication")
    parser.add_argument("--propagate-events", action="store_true")
    parser.add_argument("--require-backend-execution", action="store_true",
                        help="reject retrieval or generation cache hits using RAG execution evidence")
    parser.add_argument("--require-retrieval-evidence", action="store_true",
                        help="require audited synthetic chunk hashes when retrieval runs")
    parser.add_argument("--require-model-evidence", action="store_true",
                        help="require audited backend-reported model execution when generation runs")
    reconciliation = parser.add_mutually_exclusive_group()
    reconciliation.add_argument("--reconcile-pending-retrieval", action="store_true",
                                help="check an unjournaled lost response against the audit; do not resend it")
    reconciliation.add_argument("--reconcile-failed-retrieval", action="store_true",
                                help="authenticate recovery of a journaled failed retrieval without resending")
    reconciliation.add_argument("--retrieval-report", action="store_true",
                                help="verify and report grounded retrieval results without running new actions")
    parser.add_argument("--loop-wait-timeout-seconds", type=float, default=330)
    parser.add_argument("--min-free-bytes", type=int, default=2 * 1024**3)
    parser.add_argument("--min-available-memory-bytes", type=int, default=4 * 1024**3)
    parser.add_argument("--max-tree-rss-bytes", type=int, required=True)
    parser.add_argument("--additional-service-pid", type=int, action="append", default=[],
                        help="include an additional local service or database process in resource monitoring")
    args = parser.parse_args()
    url = urlsplit(args.rag_url)
    if (url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port
            or url.username is not None or url.password is not None
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("the synthetic test service must use a loopback HTTP URL with a port")
    recall = args.recall_repository.resolve(strict=True)
    sys.path.insert(0, str(recall))
    from adapters.rag_adapter import DeterministicRAGAdapter

    token = os.environ.get(args.agent_token_env)
    if not token:
        raise RuntimeError(f"agent credential environment variable {args.agent_token_env!r} is required")
    adapter = DeterministicRAGAdapter(args.rag_url, bearer_token=token)
    if os.environ.get("RECALL_ALLOW_RAG_GOVERN") != "1":
        raise RuntimeError("RECALL_ALLOW_RAG_GOVERN=1 is required for governed service writes")
    key = read_checkpoint_key(args.checkpoint_key_file) if args.checkpoint_key_file is not None else None
    if args.measure_run and (
        key is None or args.reconcile_pending_retrieval or args.reconcile_failed_retrieval or args.retrieval_report
    ):
        parser.error("--measure-run requires a checkpoint key and cannot be used with reconciliation or reporting")
    if args.verify_grounded_results and not args.measure_run:
        parser.error("--verify-grounded-results requires --measure-run")
    if args.verify_mathmesh_full_chain and (
        args.mathmesh_service_pid is None or args.reconcile_pending_retrieval
        or args.reconcile_failed_retrieval or args.retrieval_report
    ):
        parser.error("--verify-mathmesh-full-chain requires MathMesh and a workload execution")
    stability = args.stability_repository.resolve(strict=True) if args.stability_repository is not None else None
    stability_identity = (f"{stability}:{hashlib.sha256((stability / 'crash_fix.py').read_bytes()).hexdigest()}"
                          if stability is not None else None)
    plan = None
    categories = tuple(args.retrieval_categories) if args.retrieval_categories is not None else None
    if args.grounded_300k_plan:
        if args.steps != 299910 or categories is not None or args.synthetic_dataset != "structured":
            parser.error("--grounded-300k-plan requires --steps 299910, --synthetic-dataset structured "
                         "and no --retrieval-categories")
        plan, categories = grounded_300k_plan()
    if args.retrieval_plan is not None:
        with args.retrieval_plan.open("rb") as file:
            raw = file.read(262145)
        if len(raw) > 262144:
            raise ValueError("retrieval plan exceeds 256 KiB")
        parsed = json.loads(raw)
        if (not isinstance(parsed, list) or any(
            not isinstance(item, list) or len(item) != 2 or any(type(value) is not int for value in item)
            for item in parsed
        )):
            raise ValueError("retrieval plan must be a JSON array of action-distance pairs")
        plan = tuple((item[0], item[1]) for item in parsed)
    if args.verify_grounded_results and categories is None:
        parser.error("--verify-grounded-results requires grounded retrieval categories")
    mathmesh = None
    mathmesh_url = None
    if args.mathmesh_service_pid is not None:
        if key is None or not args.propagate_events:
            raise ValueError("MathMesh integration requires --checkpoint-key-file and --propagate-events")
        mathmesh_url = os.environ.get("RECALL_MATHMESH_BASE_URL", "").rstrip("/")
        endpoint = urlsplit(mathmesh_url)
        if (endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or not endpoint.port
                or endpoint.username is not None or endpoint.password is not None
                or endpoint.path not in ("", "/") or endpoint.query or endpoint.fragment):
            raise ValueError("MathMesh test service must use a loopback HTTP URL with a port")
        if not os.environ.get("RECALL_MATHMESH_ADMIN_TOKEN") or os.environ.get("RECALL_ALLOW_REMOTE_AUDIT_WRITES") != "1":
            raise RuntimeError("MathMesh admin token and remote audit write opt-in are required")
        from adapters.mathmesh_adapter import MathMeshAdapter
        mathmesh = MathMeshAdapter(None)
    args.state_dir.mkdir(parents=True, exist_ok=True)
    audit = SQLiteRagAudit(args.rag_audit_db)
    workload = IntegratedMemoryWorkload(
        args.state_dir, args.run_id, steps=args.steps, retrieval_interval=args.retrieval_interval,
        distance_steps=args.distance_steps, agent_id=args.agent_id,
        service_identity=f"{args.rag_url.rstrip('/')}|{audit.path}", retriever=adapter, audit=audit,
        min_free_bytes=args.min_free_bytes, loop_wait_timeout_seconds=args.loop_wait_timeout_seconds,
        propagate_events=args.propagate_events,
        checkpoint_authentication_key=key,
        integration_audit=mathmesh.record_integration_event if mathmesh is not None else None,
        integration_audit_identity=mathmesh_url,
        retrieval_distances=tuple(args.retrieval_distances) if args.retrieval_distances is not None else None,
        retrieval_action_distances=(tuple(args.retrieval_action_distances)
                                    if args.retrieval_action_distances is not None else None),
        retrieval_plan=plan,
        retrieval_categories=categories,
        record_action_distances=args.record_action_distances,
        require_backend_execution=args.require_backend_execution,
        require_retrieval_evidence=args.require_retrieval_evidence,
        synthetic_dataset=args.synthetic_dataset,
        stability_identity=stability_identity,
        require_model_evidence=args.require_model_evidence,
    )
    roots = [os.getpid(), args.service_pid]
    if args.mathmesh_service_pid is not None:
        roots.append(args.mathmesh_service_pid)
    roots.extend(args.additional_service_pid)
    with ResourceSupervisor(
        roots, disk_limits={args.state_dir: args.min_free_bytes, audit.path: args.min_free_bytes},
        min_available_memory_bytes=args.min_available_memory_bytes,
        max_tree_rss_bytes=args.max_tree_rss_bytes,
    ) as supervisor:
        adapter.health()
        if adapter.readiness()["status"] != "PASS":
            raise RuntimeError("RAG service is not ready")
        if mathmesh is not None and mathmesh.health()["status"] != "PASS":
            raise RuntimeError("MathMesh service is not ready")
        unauthorized = Request(
            args.rag_url.rstrip("/") + "/govern",
            data=json.dumps({"agent_id": "qualification-auth-probe",
                             "query": "retrieve memory authorization-probe"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with build_opener(_NoRedirect()).open(unauthorized, timeout=5):
                raise RuntimeError("RAG service did not require agent authentication")
        except HTTPError as error:
            if error.code != 401:
                raise RuntimeError(f"RAG authentication probe returned HTTP {error.code}, expected 401") from error
        except (URLError, TimeoutError) as error:
            raise RuntimeError("RAG authentication probe failed") from error
        advice = None
        if stability is not None and not args.retrieval_report:
            advice = stability_preflight(
                workload, stability, supervisor, min_free_bytes=args.min_free_bytes,
                min_available_memory_bytes=args.min_available_memory_bytes,
            )
        if args.reconcile_pending_retrieval:
            result = workload.reconcile_pending_retrieval(supervisor=supervisor)
        elif args.reconcile_failed_retrieval:
            result = workload.reconcile_failed_retrieval(supervisor=supervisor)
        elif args.retrieval_report:
            result = workload.retrieval_report()
        else:
            full_audit = None
            if args.verify_mathmesh_full_chain:
                if mathmesh is None:
                    raise RuntimeError("MathMesh full audit is not configured")
                full_audit = lambda: mathmesh.verify_full_audit(run_id=workload.run_id)
            result = (measured_workload(workload, supervisor, max_actions=args.max_actions, full_audit=full_audit,
                                        verify_grounded=args.verify_grounded_results,
                                        measurement_controls={
                                            "min_free_bytes": args.min_free_bytes,
                                            "min_available_memory_bytes": args.min_available_memory_bytes,
                                            "max_tree_rss_bytes": args.max_tree_rss_bytes,
                                            "loop_wait_timeout_seconds": args.loop_wait_timeout_seconds,
                                            "full_audit": args.verify_mathmesh_full_chain,
                                            "verify_grounded": args.verify_grounded_results,
                                            "additional_service_count": len(args.additional_service_pid),
                                        }, preflight_checkpoint=advice["checkpoint"] if advice is not None else None)
                      if args.measure_run else workload.run(max_actions=args.max_actions, supervisor=supervisor))
            if not args.measure_run and full_audit is not None and result["complete"]:
                result["mathmesh_full_audit"] = verify_full_audit(workload, result, supervisor, full_audit)
        if advice is not None:
            result["stability_preflight"] = advice
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

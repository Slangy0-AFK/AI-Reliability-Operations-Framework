#!/usr/bin/env python3
"""Run a bounded synthetic workload against an already-running local RAG service."""

import argparse
import json
import os
import stat
import sys
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ai_reliability.resource_supervisor import ResourceSupervisor
from qualification.grounded_questions import grounded_300k_plan
from qualification.integrated_memory_workload import IntegratedMemoryWorkload, SQLiteRagAudit


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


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
    parser.add_argument("--checkpoint-key-file", type=Path,
                        help="owner-only file containing at least 32 bytes for checkpoint authentication")
    parser.add_argument("--propagate-events", action="store_true")
    parser.add_argument("--require-backend-execution", action="store_true",
                        help="reject retrieval or generation cache hits using RAG execution evidence")
    parser.add_argument("--require-retrieval-evidence", action="store_true",
                        help="require audited synthetic chunk hashes when retrieval runs")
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
    )
    roots = [os.getpid(), args.service_pid]
    if args.mathmesh_service_pid is not None:
        roots.append(args.mathmesh_service_pid)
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
        if args.reconcile_pending_retrieval:
            print(json.dumps(workload.reconcile_pending_retrieval(supervisor=supervisor), indent=2))
        elif args.reconcile_failed_retrieval:
            print(json.dumps(workload.reconcile_failed_retrieval(supervisor=supervisor), indent=2))
        elif args.retrieval_report:
            print(json.dumps(workload.retrieval_report(), indent=2))
        else:
            print(json.dumps(workload.run(max_actions=args.max_actions, supervisor=supervisor), indent=2))


if __name__ == "__main__":
    main()

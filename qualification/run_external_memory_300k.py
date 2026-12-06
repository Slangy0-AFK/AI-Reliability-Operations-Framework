#!/usr/bin/env python3
"""Run one persistent 300K external-memory qualification on local services."""

import argparse
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tarfile
import time
from pathlib import Path

from ai_reliability.memory import MemoryStore
from qualification.live_services import POSTGRES_IMAGE, _port, _ready, _request, _revision, _stop


TOTAL = 300_000
SEGMENT = 25_000


def private_file(path: Path, contents: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(contents)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--side", choices=("baseline", "indexed"), required=True)
    parser.add_argument("--rag-repository", type=Path, required=True)
    parser.add_argument("--recall-repository", type=Path, required=True)
    parser.add_argument("--mathmesh-repository", type=Path, required=True)
    parser.add_argument("--mathmesh-node-modules", type=Path, required=True)
    parser.add_argument("--stability-repository", type=Path, required=True)
    args = parser.parse_args()
    framework = Path(__file__).resolve().parent.parent
    rag = args.rag_repository.resolve(strict=True)
    recall = args.recall_repository.resolve(strict=True)
    mathmesh = args.mathmesh_repository.resolve(strict=True)
    modules = args.mathmesh_node_modules.resolve(strict=True)
    stability = args.stability_repository.resolve(strict=True)
    root = args.root.resolve() / args.side
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077:
        raise PermissionError("qualification directory must be owner-only")
    identities = {name: _revision(path) for name, path in (
        ("framework", framework), ("rag", rag), ("recall", recall),
        ("mathmesh", mathmesh), ("stability", stability),
    )}
    settings_path = root / "settings.json"
    if not settings_path.exists():
        rag_port, math_port, db_port = _port(), _port(), _port()
        while len({rag_port, math_port, db_port}) != 3:
            rag_port, math_port, db_port = _port(), _port(), _port()
        suffix = secrets.token_hex(8)
        settings = {
            "revisions": identities, "rag_port": rag_port, "math_port": math_port, "db_port": db_port,
            "container": "external-memory-qualification-" + suffix,
            "volume": "external-memory-qualification-" + suffix,
            "operator_key": secrets.token_urlsafe(32), "agent_token": secrets.token_urlsafe(32),
            "database_password": secrets.token_urlsafe(24), "admin_password": secrets.token_urlsafe(24),
            "auth_secret": secrets.token_urlsafe(32), "signing_secret": secrets.token_urlsafe(32),
        }
        private_file(settings_path, json.dumps(settings, indent=2).encode())
        private_file(root / "checkpoint.key", secrets.token_bytes(48))
    else:
        if settings_path.stat().st_mode & 0o077:
            raise PermissionError("service credentials must be owner-only")
        settings = json.loads(settings_path.read_text())
        if settings["revisions"] != identities:
            raise RuntimeError("repository revisions changed; resume requires the original revisions")

    source = root / "mathmesh-source"
    if not source.exists():
        source.mkdir()
        archive = root / "mathmesh-source.tar"
        with archive.open("wb") as stream:
            subprocess.run(["git", "-C", str(mathmesh), "archive", identities["mathmesh"]],
                           stdout=stream, check=True)
        with tarfile.open(archive) as tar:
            tar.extractall(source, filter="data")
        (source / "node_modules").symlink_to(modules, target_is_directory=True)

    memory = root / "memory.sqlite3"
    MemoryStore(memory, retention_days=None)
    agent = "external-memory-qualification"
    rag_url = f"http://127.0.0.1:{settings['rag_port']}"
    math_url = f"http://127.0.0.1:{settings['math_port']}"
    common = {
        "PATH": os.environ.get("PATH", ""), "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1", "PYTHONPATH": os.pathsep.join(map(str, (framework, recall, rag))),
    }
    rag_env = {
        **common, "GOVERNOR_DB": str(root / "rag.sqlite3"), "GOVERNOR_OPERATOR_KEY": settings["operator_key"],
        "GOVERNOR_AGENT_TOKENS": json.dumps({agent: settings["agent_token"]}),
        "GOVERNOR_RAG_ADAPTER": "qualification.framework_memory_rag:create_structured_qualification_adapter",
        "GOVERNOR_SYNTHETIC_RETRIEVAL_DIGESTS": "1", "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1",
        "FRAMEWORK_MEMORY_RAG_PATH": str(memory), "FRAMEWORK_MEMORY_SEARCH_MODE": args.side,
    }
    db_env = {**os.environ, "POSTGRES_PASSWORD": settings["database_password"]}
    container = settings["container"]
    exists = subprocess.run(["docker", "inspect", container], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL).returncode == 0
    if exists:
        subprocess.run(["docker", "start", container], check=True, stdout=subprocess.DEVNULL)
    else:
        subprocess.run([
            "docker", "run", "-d", "--name", container, "--memory=256m", "--cpus=1",
            "-p", f"127.0.0.1:{settings['db_port']}:5432",
            "-v", f"{settings['volume']}:/var/lib/postgresql/data",
            "-e", "POSTGRES_PASSWORD", POSTGRES_IMAGE,
        ], env=db_env, check=True, stdout=subprocess.DEVNULL)
    math_process = rag_process = None
    try:
        deadline = time.monotonic() + 60
        while subprocess.run(["docker", "exec", container, "pg_isready", "-U", "postgres"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            if time.monotonic() >= deadline:
                raise TimeoutError("PostgreSQL did not become ready")
            time.sleep(0.25)
        postgres_pid = int(subprocess.check_output(
            ["docker", "inspect", "--format", "{{.State.Pid}}", container], text=True
        ).strip())
        math_env = {
            **common, "HOST": "127.0.0.1", "API_PORT": str(settings["math_port"]),
            "NODE_OPTIONS": "--max-old-space-size=256",
            "DATABASE_URL": f"postgresql://postgres:{settings['database_password']}@127.0.0.1:{settings['db_port']}/postgres",
            "INITIAL_ADMIN_EMAIL": "qualification@example.invalid",
            "INITIAL_ADMIN_PASSWORD": settings["admin_password"], "AUTH_SECRET": settings["auth_secret"],
            "HARNESS_SIGNING_SECRET": settings["signing_secret"],
        }
        with (root / "mathmesh.log").open("a") as math_log, (root / "rag.log").open("a") as rag_log:
            math_process = subprocess.Popen(["node", "--import", "tsx", "server/index.js"],
                                            cwd=source, env=math_env, stdout=math_log, stderr=subprocess.STDOUT)
            _ready(math_process, math_url + "/api/health", root / "mathmesh.log", (
                settings["database_password"], settings["admin_password"],
                settings["auth_secret"], settings["signing_secret"],
            ))

            def start_rag():
                process = subprocess.Popen([
                    sys.executable, "-m", "uvicorn", "governor:app", "--host", "127.0.0.1",
                    "--port", str(settings["rag_port"]), "--no-access-log",
                ], cwd=root, env=rag_env, stdout=rag_log, stderr=subprocess.STDOUT)
                _ready(process, rag_url + "/health", root / "rag.log",
                       (settings["operator_key"], settings["agent_token"]))
                return process

            rag_process = start_rag()
            headers = {"X-Operator-Key": settings["operator_key"]}
            _request(rag_url + "/admin/agent", data={"agent_id": agent}, headers=headers)
            with sqlite3.connect(root / "rag.sqlite3") as db:
                balance = db.execute("SELECT balance FROM agents WHERE agent_id=?", (agent,)).fetchone()[0]
            if balance < 100:
                _request(rag_url + "/admin/agent/credit",
                         data={"agent_id": agent, "amount": 100 - balance}, headers=headers)
            journal_path = root / "journal.sqlite3"
            while True:
                if journal_path.exists():
                    with sqlite3.connect(journal_path) as db:
                        row = db.execute("SELECT last_step FROM qualification_runs WHERE run_id=?",
                                         ("external-" + args.side,)).fetchone()
                    completed = row[0] if row else 0
                else:
                    completed = 0
                if completed == TOTAL:
                    break
                login = _request(math_url + "/api/auth/login", data={
                    "email": "qualification@example.invalid", "password": settings["admin_password"],
                })
                env = {
                    **common, "RECALL_ALLOW_RAG_GOVERN": "1", "RECALL_RAG_AGENT_TOKEN": settings["agent_token"],
                    "RECALL_MATHMESH_BASE_URL": math_url, "RECALL_MATHMESH_ADMIN_TOKEN": login["access_token"],
                    "RECALL_ALLOW_REMOTE_AUDIT_WRITES": "1",
                }
                next_boundary = min(TOTAL, (completed // SEGMENT + 1) * SEGMENT)
                command = [
                    sys.executable, str(framework / "qualification/run_integrated_memory.py"),
                    "--test-only", "--state-dir", str(root), "--rag-audit-db", str(root / "rag.sqlite3"),
                    "--recall-repository", str(recall), "--rag-url", rag_url,
                    "--service-pid", str(rag_process.pid), "--mathmesh-service-pid", str(math_process.pid),
                    "--additional-service-pid", str(postgres_pid), "--verify-mathmesh-full-chain",
                    "--stability-repository", str(stability), "--run-id", "external-" + args.side,
                    "--agent-id", agent, "--steps", "299910", "--retrieval-interval", "1",
                    "--distance-steps", "1", "--grounded-300k-plan", "--synthetic-dataset", "structured",
                    "--checkpoint-key-file", str(root / "checkpoint.key"), "--propagate-events",
                    "--require-backend-execution", "--require-retrieval-evidence", "--measure-run",
                    "--verify-grounded-results", "--min-free-bytes", str(2 * 1024**3),
                    "--min-available-memory-bytes", str(2 * 1024**3),
                    "--max-tree-rss-bytes", str(1536 * 1024**2),
                    "--max-actions", str(next_boundary - completed),
                ]
                output = root / f"segment-{completed:06d}-{time.time_ns()}.json"
                with output.open("x") as result, (root / "workload.log").open("a") as log:
                    print(f"{args.side}: running from action {completed}", flush=True)
                    subprocess.run(command, env=env, stdout=result, stderr=log, check=True)
                with output.open() as stream:
                    segment = json.load(stream)
                if segment["completed_step"] != next_boundary:
                    raise RuntimeError("segment did not reach its expected checkpoint")
                if segment["completed_step"] == 150_000:
                    _stop(rag_process)
                    rag_process = start_rag()
                    print(f"{args.side}: RAG restarted after verified action 150000", flush=True)
                if segment["complete"]:
                    print(f"{args.side}: completed {TOTAL} actions", flush=True)
                    break
    finally:
        if rag_process is not None:
            _stop(rag_process)
        if math_process is not None:
            _stop(math_process)
        subprocess.run(["docker", "stop", container], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()

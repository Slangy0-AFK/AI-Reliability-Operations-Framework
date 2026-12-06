#!/usr/bin/env python3
"""Exercise the actual RAG or MathMesh HTTP service in a disposable sandbox."""

import argparse
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path

if __package__:
    from .synthetic_rag import DOCUMENTS
else:
    from synthetic_rag import DOCUMENTS

HERE = Path(__file__).resolve().parent
POSTGRES_IMAGE = "postgres@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d"


def _request(url, *, data=None, headers=None, expected=200):
    request = urllib.request.Request(
        url, data=None if data is None else json.dumps(data).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="GET" if data is None else "POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, body = error.code, error.read()
    if status != expected:
        raise RuntimeError(f"HTTP {status}, expected {expected} for {request.method} {url}")
    return json.loads(body)


def _port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _ready(process, url, log, sensitive=()):
    def diagnostic():
        text = log.read_text(errors="replace")[-4000:]
        for secret in sensitive:
            text = text.replace(secret, "[REDACTED]")
        return text

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"service exited {process.returncode}: {diagnostic()}")
        try:
            return _request(url)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(0.2)
    raise TimeoutError(f"service did not become ready: {diagnostic()}")


def _stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def _revision(repository):
    return subprocess.check_output(
        ["git", "-C", str(repository), "rev-parse", "HEAD"], text=True
    ).strip()


@contextmanager
def _environment(values):
    previous = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def rag(repository, python, recall_repository):
    with tempfile.TemporaryDirectory(prefix="rag-readiness-") as directory:
        root = Path(directory)
        database = root / "rag.sqlite3"
        key = secrets.token_urlsafe(32)
        port = _port()
        log_path = root / "server.log"
        env = {
            "PATH": os.environ.get("PATH", ""), "HOME": str(root),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": os.pathsep.join((str(HERE), str(repository))),
            "GOVERNOR_DB": str(database), "GOVERNOR_OPERATOR_KEY": key,
            "GOVERNOR_RAG_ADAPTER": "synthetic_rag:create_adapter",
        }
        with log_path.open("w+") as log:
            process = subprocess.Popen(
                [str(python), "-m", "uvicorn", "governor:app",
                 "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
                cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
            )
            try:
                base = f"http://127.0.0.1:{port}"
                health = _ready(process, base + "/health", log_path, (key,))
                ready = _request(base + "/ready")
                agent = "synthetic-readiness-agent"
                _request(base + "/admin/agent", data={"agent_id": agent}, expected=403)
                headers = {"X-Operator-Key": key}
                _request(base + "/admin/agent", data={"agent_id": agent}, headers=headers)
                _request(base + "/admin/agent/credit",
                         data={"agent_id": agent, "amount": 2}, headers=headers)
                correlation = str(uuid.uuid4())
                result = _request(base + "/govern", data={
                    "agent_id": agent, "request_id": correlation,
                    "query": "Which synthetic control records every request?",
                })
                if not result.get("released") or result.get("reason") != "rag":
                    raise RuntimeError(f"governed synthetic retrieval was not released: {result}")
                if result.get("answer") != DOCUMENTS[0]:
                    raise RuntimeError("governed synthetic answer did not match its source")
                with sqlite3.connect(database) as db:
                    audit = db.execute(
                        "SELECT COUNT(*) FROM log WHERE request_id = ? AND decision = 'release'",
                        (correlation,),
                    ).fetchone()[0]
                if audit != 1 or not _request(base + "/health")["chain_valid"]:
                    raise RuntimeError("RAG audit correlation or chain validation failed")
                recall_result = None
                if recall_repository:
                    sys.path.insert(0, str(recall_repository))
                    from adapters.rag_adapter import DeterministicRAGAdapter

                    adapter = DeterministicRAGAdapter(base)
                    if adapter.health()["status"] != "PASS" or adapter.readiness()["status"] != "PASS":
                        raise RuntimeError("Recall RAG adapter health or readiness failed")
                    second_id = str(uuid.uuid4())
                    with _environment({"RECALL_ALLOW_RAG_GOVERN": "1"}):
                        recall_result = adapter.govern_query(
                            agent, "How does synthetic storage restore checkpoints?", second_id
                        )
                    if recall_result["response_metadata"].get("released") is not True:
                        raise RuntimeError("Recall RAG request was not released")
                    with sqlite3.connect(database) as db:
                        second_count = db.execute(
                            "SELECT COUNT(*) FROM log WHERE request_id = ? AND decision = 'release'",
                            (second_id,),
                        ).fetchone()[0]
                    if second_count != 1:
                        raise RuntimeError("Recall RAG audit correlation failed")
                return {"service": "rag", "repository_commit": _revision(repository),
                        "status": "PASS", "health": health, "ready": ready,
                        "unauthorized_admin_status": 403, "govern_reason": result["reason"],
                        "correlation_id": correlation, "correlated_audit_rows": audit,
                        "answer_matches_synthetic_source": True,
                        "recall_adapter": recall_result,
                        "backend": "synthetic lexical retrieval and extractive generation; not an LLM",
                        "database": "temporary SQLite"}
            finally:
                _stop(process)


@contextmanager
def isolated_mathmesh(repository, node_modules, *, source_ref="HEAD"):
    with tempfile.TemporaryDirectory(prefix="mathmesh-readiness-") as directory:
        root = Path(directory)
        source = root / "source"
        source.mkdir()
        archive = root / "source.tar"
        with archive.open("wb") as file:
            subprocess.run(["git", "-C", str(repository), "archive", source_ref],
                           stdout=file, check=True)
        with tarfile.open(archive) as tar:
            tar.extractall(source, filter="data")
        (source / "node_modules").symlink_to(node_modules.resolve(), target_is_directory=True)
        password = secrets.token_urlsafe(24)
        admin_password = secrets.token_urlsafe(24)
        auth_secret = secrets.token_urlsafe(32)
        signing_secret = secrets.token_urlsafe(32)
        container = None
        process = None
        try:
            container = subprocess.check_output([
                "docker", "run", "--rm", "-d", "--memory=256m", "--cpus=1",
                "-p", "127.0.0.1::5432", "-e", f"POSTGRES_PASSWORD={password}",
                POSTGRES_IMAGE,
            ], text=True).strip()
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                ready = subprocess.run(["docker", "exec", container, "pg_isready", "-U", "postgres"],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if ready.returncode == 0:
                    break
                time.sleep(0.25)
            else:
                raise TimeoutError("temporary PostgreSQL did not become ready")
            mapping = subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True).strip()
            if not mapping.startswith("127.0.0.1:"):
                raise RuntimeError("PostgreSQL port is not restricted to loopback")
            db_port = int(mapping.rsplit(":", 1)[1])
            port = _port()
            log_path = root / "server.log"
            env = {
                "PATH": os.environ.get("PATH", ""), "HOME": str(root), "HOST": "127.0.0.1",
                "NODE_OPTIONS": "--max-old-space-size=256",
                "API_PORT": str(port), "DATABASE_URL": f"postgresql://postgres:{password}@127.0.0.1:{db_port}/postgres",
                "INITIAL_ADMIN_EMAIL": "synthetic@example.invalid", "INITIAL_ADMIN_PASSWORD": admin_password,
                "AUTH_SECRET": auth_secret, "HARNESS_SIGNING_SECRET": signing_secret,
            }
            with log_path.open("w+") as log:
                process = subprocess.Popen(["node", "--import", "tsx", "server/index.js"],
                                           cwd=source, env=env, stdout=log, stderr=subprocess.STDOUT)
                base = f"http://127.0.0.1:{port}"
                health = _ready(process, base + "/api/health", log_path,
                                (password, admin_password, auth_secret, signing_secret))
                login = _request(base + "/api/auth/login", data={
                    "email": "synthetic@example.invalid", "password": admin_password,
                })

                def diagnostic():
                    text = log_path.read_text(errors="replace")[-4000:]
                    for secret in (password, admin_password, auth_secret, signing_secret, login["access_token"]):
                        text = text.replace(secret, "[REDACTED]")
                    return text

                yield {"base": base, "health": health, "token": login["access_token"],
                       "container": container, "process": process, "diagnostic": diagnostic,
                       "database_url": env["DATABASE_URL"], "source": source}
        finally:
            if process is not None:
                _stop(process)
            if container is not None:
                subprocess.run(["docker", "stop", container], check=True, stdout=subprocess.DEVNULL)


def mathmesh(repository, node_modules, recall_repository):
    with isolated_mathmesh(repository, node_modules) as service:
        base, token, container = service["base"], service["token"], service["container"]
        _request(base + "/api/functions/recordAudit",
                 data={"event_type": "PIPELINE_COMPLETE"}, expected=401)
        headers = {"Authorization": f"Bearer {token}"}
        correlation = str(uuid.uuid4())
        recall_health = None
        if recall_repository:
            sys.path.insert(0, str(recall_repository))
            from adapters.mathmesh_adapter import MathMeshAdapter

            adapter = MathMeshAdapter(repository)
            recall_health = adapter.health(base)
            with _environment({
                "RECALL_MATHMESH_BASE_URL": base,
                "RECALL_MATHMESH_ADMIN_TOKEN": token,
                "RECALL_ALLOW_REMOTE_AUDIT_WRITES": "1",
            }):
                written = adapter.record_observation("readiness_probe", correlation, "synthetic")
            written = written["response"]
        else:
            written = _request(base + "/api/functions/recordAudit", headers=headers, data={
                "event_type": "PIPELINE_COMPLETE", "agent_id": "synthetic-readiness-agent",
                "session_nonce": correlation, "action": "readiness_probe",
            })
        checked = _request(base + "/api/functions/verifyAuditChain", headers=headers, data={})
        if not written.get("ok") or written.get("seq") != 1 or not checked.get("ok") or checked.get("checked") != 1:
            raise RuntimeError("MathMesh audit write or chain verification failed")
        count = subprocess.check_output([
            "docker", "exec", container, "psql", "-U", "postgres", "-d", "postgres",
            "-t", "-A", "-v", "ON_ERROR_STOP=1", "-c",
            "SELECT count(*) FROM app_records WHERE entity = 'AuditLog' "
            f"AND data->>'session_nonce' = '{correlation}'",
        ], text=True).strip()
        if count != "1":
            raise RuntimeError("MathMesh correlated audit row was not persisted")
        return {"service": "mathmesh", "repository_commit": _revision(repository), "status": "PASS",
                "health": service["health"], "unauthorized_audit_status": 401, "audit_sequence": written["seq"],
                "audit_row_hash": written["rowHash"], "chain_checked": checked["checked"],
                "recall_adapter_health": recall_health,
                "correlation_id": correlation, "correlated_audit_rows": int(count),
                "database": "temporary PostgreSQL container"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=("rag", "mathmesh"))
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--node-modules", type=Path)
    parser.add_argument("--recall-repository", type=Path)
    args = parser.parse_args()
    recall_repository = args.recall_repository.resolve(strict=True) if args.recall_repository else None
    if args.service == "mathmesh":
        if args.node_modules is None or not args.node_modules.is_dir():
            parser.error("--node-modules must identify the isolated locked dependency directory")
        result = mathmesh(args.repository.resolve(strict=True), args.node_modules, recall_repository)
    else:
        if not args.python.is_file():
            parser.error("--python must identify an existing interpreter")
        result = rag(args.repository.resolve(strict=True), args.python.absolute(), recall_repository)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

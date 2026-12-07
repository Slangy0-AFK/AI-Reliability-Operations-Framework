#!/usr/bin/env python3
"""Run a restartable, retrieval-only comparison on the saved 300K memory snapshot."""

import argparse
import fcntl
import hashlib
import hmac
import json
import os
import platform
import secrets
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


POSTGRES_IMAGE = "postgres@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d"
QUERY_ACTIONS = (60002, 60800, 63200)
MIN_FREE_BYTES = 2 * 1024**3
MIN_AVAILABLE_BYTES = 2 * 1024**3
MAX_TREE_RSS_BYTES = 1536 * 1024**2
RUN_ID = "matched-retrieval-20x-20261207"
ZERO_HASH = "0" * 64


def _encoded(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atomic_json(path: Path, value: Any, *, mode: int = 0o600) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except BaseException:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
        raise


def _private_bytes(path: Path, *, length: int) -> bytes:
    if path.exists():
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise PermissionError(f"private key must be owner-only: {path.name}")
            data = os.read(fd, length + 1)
        finally:
            os.close(fd)
        if len(data) != length:
            raise ValueError(f"private key has invalid length: {path.name}")
        return data
    data = secrets.token_bytes(length)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return data


def _read_private_json(path: Path) -> dict[str, Any]:
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError(f"private settings must be owner-only: {path.name}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"invalid private settings: {path.name}")
    return value


def _write_private_file(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _memory_available_bytes() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    raise RuntimeError("MemAvailable is unavailable")


def _check_capacity(path: Path) -> None:
    if _memory_available_bytes() < MIN_AVAILABLE_BYTES:
        raise RuntimeError("available-memory safety threshold reached")
    if shutil.disk_usage(path).free < MIN_FREE_BYTES:
        raise RuntimeError("free-disk safety threshold reached")


def _proc_usage(roots: list[int]) -> dict[str, int]:
    processes: dict[int, tuple[int, int, int]] = {}
    page_size = os.sysconf("SC_PAGE_SIZE")
    ticks = os.sysconf("SC_CLK_TCK")
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "stat").read_text()
            fields = raw[raw.rfind(")") + 2:].split()
            pid = int(entry.name)
            parent = int(fields[1])
            cpu_ticks = int(fields[11]) + int(fields[12])
            rss_pages = max(0, int(fields[21]))
            processes[pid] = parent, cpu_ticks, rss_pages
        except (OSError, ValueError, IndexError):
            continue
    descendants = set(roots)
    changed = True
    while changed:
        changed = False
        for pid, (parent, _, _) in processes.items():
            if parent in descendants and pid not in descendants:
                descendants.add(pid)
                changed = True
    cpu_ticks = sum(processes[pid][1] for pid in descendants if pid in processes)
    rss_pages = sum(processes[pid][2] for pid in descendants if pid in processes)
    return {
        "cpu_microseconds": int(cpu_ticks * 1_000_000 / ticks),
        "rss_bytes": rss_pages * page_size,
    }


class ResourceSampler:
    def __init__(self, state_dir: Path, roots: list[int]) -> None:
        self.state_dir = state_dir
        self.roots = roots
        self.samples: list[dict[str, int]] = []
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._sample, daemon=True)
        self.breach: str | None = None

    def _sample(self) -> None:
        while not self.stop_event.is_set():
            try:
                available = _memory_available_bytes()
                free = shutil.disk_usage(self.state_dir).free
                usage = _proc_usage(self.roots)
                sample = {
                    "timestamp_ns": time.time_ns(),
                    "host_available_bytes": available,
                    "disk_free_bytes": free,
                    "tree_rss_bytes": usage["rss_bytes"],
                    "tree_cpu_microseconds": usage["cpu_microseconds"],
                }
                self.samples.append(sample)
                if available < MIN_AVAILABLE_BYTES:
                    self.breach = "available-memory safety threshold reached"
                elif free < MIN_FREE_BYTES:
                    self.breach = "free-disk safety threshold reached"
                elif usage["rss_bytes"] > MAX_TREE_RSS_BYTES:
                    self.breach = "sampled process-tree RSS safety threshold reached"
            except (OSError, RuntimeError) as error:
                self.breach = type(error).__name__
            self.stop_event.wait(0.2)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> dict[str, Any]:
        self.stop_event.set()
        self.thread.join(timeout=3)
        if not self.samples:
            return {"sample_count": 0}
        return {
            "sample_count": len(self.samples),
            "minimum_host_available_bytes": min(x["host_available_bytes"] for x in self.samples),
            "minimum_disk_free_bytes": min(x["disk_free_bytes"] for x in self.samples),
            "peak_process_tree_rss_bytes": max(x["tree_rss_bytes"] for x in self.samples),
            "process_tree_cpu_seconds": (
                max(x["tree_cpu_microseconds"] for x in self.samples)
                - min(x["tree_cpu_microseconds"] for x in self.samples)
            ) / 1_000_000,
            "sample_interval_seconds": 0.2,
            "limits_are_sampled_not_hard_host_isolation": True,
            "breach": self.breach,
        }


def _http_json(url: str, *, data: dict[str, Any] | None = None,
               headers: dict[str, str] | None = None, timeout: float = 5) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=None if data is None else json.dumps(data).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="GET" if data is None else "POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
            if response.status != 200 or not isinstance(body, dict):
                raise RuntimeError("service returned an invalid response")
            return body
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"HTTP {error.code} from local service") from None


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run(command: list[str], *, env: dict[str, str] | None = None,
         stdout: Any = subprocess.PIPE) -> str:
    result = subprocess.run(
        command, env=env, stdout=stdout, stderr=subprocess.PIPE, text=True, check=True,
    )
    return result.stdout.strip() if isinstance(result.stdout, str) else ""


def _revision(repository: Path) -> str:
    return _run(["git", "-C", str(repository), "rev-parse", "HEAD"])


def _tar_revision(repository: Path, revision: str, destination: Path) -> None:
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(destination.iterdir()):
        marker = destination / ".source-revision"
        if marker.is_file() and marker.read_text().strip() == revision:
            return
        raise RuntimeError(f"pinned source directory is not empty: {destination.name}")
    process = subprocess.Popen(
        ["git", "-C", str(repository), "archive", revision],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            archive.extractall(destination, filter="data")
        stderr = process.stderr.read().decode("utf-8", errors="replace")
        if process.wait() != 0:
            raise RuntimeError(f"could not archive pinned source: {stderr[:500]}")
        _write_private_file(destination / ".source-revision", (revision + "\n").encode())
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def _semantic_memory_digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    uri = path.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise RuntimeError(f"memory database integrity check failed: {path.name}")
        count = 0
        for row in db.execute(
            "SELECT key, version, value, source, kind, created_at, expires_at, checksum "
            "FROM memories ORDER BY key, version"
        ):
            digest.update(_encoded(row).encode("utf-8"))
            digest.update(b"\n")
            count += 1
        if count == 0:
            raise RuntimeError("baseline memory database is empty")
        return digest.hexdigest(), count


def _copy_memory_database(source: Path, destination: Path, state_dir: Path) -> tuple[str, int]:
    if not destination.exists():
        _check_capacity(state_dir)
        temp = destination.with_name(destination.name + ".copying")
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
        source_uri = source.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(source_uri, uri=True) as src, sqlite3.connect(temp) as dst:
            src.backup(dst, pages=2048, sleep=0.01)
            dst.execute("DROP TABLE IF EXISTS checkpoints")
            dst.execute("DROP TABLE IF EXISTS sessions")
            dst.execute("DROP TABLE IF EXISTS memory_batches")
            dst.commit()
        os.chmod(temp, 0o600)
        os.replace(temp, destination)
    return _semantic_memory_digest(destination)


def _check_checkpoint_mac(key: bytes, name: str, payload: str, checksum: str) -> None:
    message = b"framework-memory-checkpoint-v1\0" + json.dumps(
        [name, payload], separators=(",", ":"), ensure_ascii=True,
    ).encode("utf-8")
    expected = "hmac-sha256:" + hmac.new(key, message, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, checksum):
        raise RuntimeError(f"authenticated baseline checkpoint failed: {name}")


def _read_key(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("baseline checkpoint key must be an owner-only regular file")
        key = os.read(fd, 4097)
    finally:
        os.close(fd)
    if not 32 <= len(key) <= 4096:
        raise ValueError("baseline checkpoint key has an invalid length")
    return key


def _verify_baseline_journal(state: Path, output: dict[str, Any]) -> dict[str, Any]:
    key = _read_key(state / "checkpoint.key")
    config = output["measurement_segment"]["run_config"]
    config_digest = hashlib.sha256(_encoded(config).encode("utf-8")).hexdigest()
    run_id = output["run_id"]
    uri = (state / "journal.sqlite3").resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise RuntimeError("baseline qualification journal failed SQLite integrity_check")
        run = db.execute(
            "SELECT config_digest,last_step,head_hash,authentication_required "
            "FROM qualification_runs WHERE run_id=?", (run_id,),
        ).fetchone()
        if run is None or run[0] != config_digest or run[1] != 300_000 or run[3] != 1:
            raise RuntimeError("stored baseline journal is not a complete authenticated 300K run")
        payload = _encoded({
            "version": 1, "run_id": run_id, "config_digest": config_digest,
            "last_step": run[1], "head_hash": run[2],
        }).encode("utf-8")
        head = db.execute(
            "SELECT tag FROM qualification_authenticated_heads WHERE run_id=?", (run_id,),
        ).fetchone()
        if head is None or not hmac.compare_digest(
            head[0], hmac.new(key, payload, hashlib.sha256).hexdigest(),
        ):
            raise RuntimeError("stored baseline journal authentication failed")
        previous, count = "0" * 64, 0
        for step, raw, prior, row_hash in db.execute(
            "SELECT step,payload,previous_hash,row_hash FROM qualification_actions "
            "WHERE run_id=? ORDER BY step", (run_id,),
        ):
            count += 1
            record = json.loads(raw)
            if (step != count or prior != previous or record.get("run_id") != run_id
                    or record.get("step") != step or record.get("status") != "PASS"
                    or hashlib.sha256((prior + raw).encode("utf-8")).hexdigest() != row_hash):
                raise RuntimeError(f"stored baseline journal verification failed at action {step}")
            previous = row_hash
        if count != 300_000 or previous != run[2] or previous != output["head_hash"]:
            raise RuntimeError("stored baseline journal head does not match the completed report")
    mem_uri = (state / "memory.sqlite3").resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(mem_uri, uri=True) as db:
        if db.execute("SELECT COUNT(*) FROM memories").fetchone()[0] != 599_820:
            raise RuntimeError("stored baseline memory record count is unexpected")
        if db.execute("SELECT COUNT(*) FROM memory_search_fts_v1").fetchone()[0] != 599_820:
            raise RuntimeError("stored baseline FTS index is incomplete")
    for action in QUERY_ACTIONS:
        name = f"qualification:{run_id}:result:{action}"
        with sqlite3.connect(mem_uri, uri=True) as db:
            row = db.execute("SELECT payload,checksum FROM checkpoints WHERE name=?", (name,)).fetchone()
        if row is None:
            raise RuntimeError(f"baseline retrieval checkpoint is missing for action {action}")
        _check_checkpoint_mac(key, name, row[0], row[1])
    return {
        "run_id": run_id, "completed_actions": count, "head_hash": previous,
        "journal_sha256": _sha256_file(state / "journal.sqlite3"),
        "memory_sha256": _sha256_file(state / "memory.sqlite3"),
    }


def _load_baseline_queries(output_path: Path, state: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    raw = output_path.read_bytes()
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("baseline output exceeds the allowed size")
    output = json.loads(raw)
    report = output.get("grounded_retrieval_report")
    if (output.get("complete") is not True or output.get("completed_step") != 300_000
            or output.get("all_journaled_actions_passed") is not True
            or output.get("recovered_failed_actions") != 0
            or not isinstance(report, dict) or report.get("complete") is not True
            or report.get("latency_scope") !=
            "client governed request only; excludes capacity wait, verification and audit delivery"):
        raise RuntimeError("the saved baseline is not a complete successful retrieval measurement")
    journal = _verify_baseline_journal(state, output)
    records = {item.get("action"): item for item in report.get("retrievals", [])}
    if len(records) != 90:
        raise RuntimeError("the saved baseline retrieval trace must contain all 90 planned queries")
    queries = []
    with sqlite3.connect((state / "memory.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        for action in QUERY_ACTIONS:
            item = records.get(action)
            if (not isinstance(item, dict) or item.get("category") != "paraphrased"
                    or item.get("outcome") != "correct" or item.get("released") is not True
                    or item.get("execution") != {"retrieval": "backend", "generation": "backend"}
                    or item.get("distance_actions") not in (2, 1000, 4000)
                    or not isinstance(item.get("expected"), list) or len(item["expected"]) != 1
                    or item.get("answer") != item["expected"][0]):
                raise RuntimeError(f"saved baseline query {action} is not a valid single-fact sample")
            target = item.get("target_step")
            if type(target) is not int:
                raise RuntimeError(f"saved baseline query {action} has no target record")
            row = db.execute(
                "SELECT value,checksum FROM memories WHERE key=? AND version=1",
                (f"item-{target}",),
            ).fetchone()
            if (row is None or row[0] != item["expected"][0]
                    or hashlib.sha256(row[0].encode("utf-8")).hexdigest() != row[1]):
                raise RuntimeError(f"saved baseline query {action} does not match stored memory")
            queries.append({
                key: item[key] for key in (
                    "action", "category", "distance_actions", "distance_steps", "distance_kind",
                    "query", "expected", "answer", "retrieval_latency_seconds", "retrieval_evidence",
                )
            } | {"target_step": target})
    return output, queries


def _semantic_checkpoint(key: bytes, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "payload": payload,
        "hmac_sha256": hmac.new(key, _encoded(payload).encode("utf-8"), hashlib.sha256).hexdigest(),
    }


def _load_progress(path: Path, key: bytes, revisions: dict[str, str],
                   dataset_digest: str) -> dict[str, Any]:
    if not path.exists():
        return {
            "schema_version": 1, "run_id": RUN_ID, "revisions": revisions,
            "dataset_sha256": dataset_digest, "items": {},
        }
    wrapped = json.loads(path.read_text(encoding="utf-8"))
    payload = wrapped.get("payload")
    expected = hmac.new(key, _encoded(payload).encode("utf-8"), hashlib.sha256).hexdigest()
    if (not isinstance(payload, dict) or not hmac.compare_digest(wrapped.get("hmac_sha256", ""), expected)
            or payload.get("schema_version") != 1 or payload.get("run_id") != RUN_ID
            or payload.get("revisions") != revisions or payload.get("dataset_sha256") != dataset_digest
            or not isinstance(payload.get("items"), dict)):
        raise RuntimeError("private retrieval checkpoint authentication or configuration failed")
    return payload


def _persist_progress(path: Path, key: bytes, progress: dict[str, Any]) -> None:
    _atomic_json(path, _semantic_checkpoint(key, progress))


def _copy_report_checkpoints(progress: dict[str, Any], output_dir: Path) -> None:
    path = output_dir / "checkpoints.jsonl"
    existing: dict[int, dict[str, Any]] = {}
    previous = ZERO_HASH
    if path.exists():
        with path.open(encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, 1):
                record = json.loads(line)
                actual = record.pop("checkpoint_sha256", None)
                recorded_previous = record.pop("previous_sha256", None)
                if recorded_previous != previous:
                    raise RuntimeError(f"public checkpoint chain broken at line {line_number}")
                digest = hashlib.sha256((previous + _encoded(record)).encode("utf-8")).hexdigest()
                if actual != digest:
                    raise RuntimeError(f"public checkpoint checksum failed at line {line_number}")
                previous = actual
                existing[record["action"]] = {**record, "previous_sha256": recorded_previous,
                                              "checkpoint_sha256": actual}
    for action, item in sorted(progress["items"].items(), key=lambda pair: int(pair[0])):
        if item.get("complete") is not True or int(action) in existing:
            continue
        payload = {
            "schema_version": 1, "sequence": len(existing) + 1, "action": int(action),
            "query": item["query"], "expected": item["expected"],
            "baseline": item["baseline"]["result"], "indexed": item["indexed"]["result"],
            "answers_match": item["baseline"]["result"]["answer"] == item["indexed"]["result"]["answer"],
        }
        digest = hashlib.sha256((previous + _encoded(payload)).encode("utf-8")).hexdigest()
        record = {**payload, "previous_sha256": previous, "checkpoint_sha256": digest}
        encoded = _encoded(record) + "\n"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        with os.fdopen(fd, "a", encoding="utf-8") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        previous = digest
        existing[int(action)] = record


def _settings_path(state_dir: Path, revisions: dict[str, str]) -> tuple[dict[str, Any], Path]:
    path = state_dir / "settings.json"
    if path.exists():
        settings = _read_private_json(path)
        if settings.get("schema_version") != 1 or settings.get("revisions") != revisions:
            raise RuntimeError("test settings do not match the pinned repositories")
        return settings, path
    suffix = secrets.token_hex(6)
    ports = set()
    while len(ports) < 4:
        ports.add(_port())
    db_port, math_port, baseline_port, indexed_port = sorted(ports)
    settings = {
        "schema_version": 1, "revisions": revisions,
        "container": "retrieval20x-" + suffix, "volume": "retrieval20x-" + suffix,
        "db_port": db_port, "math_port": math_port,
        "rag_ports": {"baseline": baseline_port, "indexed": indexed_port},
        "database_password": secrets.token_urlsafe(24),
        "admin_password": secrets.token_urlsafe(24),
        "auth_secret": secrets.token_urlsafe(32),
        "signing_secret": secrets.token_urlsafe(32),
        "operator_keys": {mode: secrets.token_urlsafe(32) for mode in ("baseline", "indexed")},
        "agent_tokens": {mode: secrets.token_urlsafe(32) for mode in ("baseline", "indexed")},
    }
    _atomic_json(path, settings)
    return settings, path


def _ensure_framework_source(repository: Path, revision: str, state_dir: Path) -> Path:
    destination = state_dir / f"framework-{revision[:12]}"
    if destination.exists():
        marker = destination / ".source-revision"
        if marker.is_file() and marker.read_text().strip() == revision:
            return destination
        raise RuntimeError("framework source snapshot exists without the expected revision marker")
    try:
        subprocess.run(["git", "-C", str(repository), "cat-file", "-e", f"{revision}^{{commit}}"], check=True)
    except subprocess.CalledProcessError:
        raise RuntimeError(f"pinned Framework revision {revision} is unavailable locally") from None
    _tar_revision(repository, revision, destination)
    return destination


def _verify_revisions(expected: dict[str, str], repositories: dict[str, Path]) -> None:
    actual = {name: _revision(path) for name, path in repositories.items() if name != "framework"}
    pinned = {name: revision for name, revision in expected.items() if name != "framework"}
    if actual != pinned:
        mismatches = [name for name in pinned if actual.get(name) != pinned[name]]
        raise RuntimeError("pinned repository revision mismatch: " + ", ".join(sorted(mismatches)))


def _log(path: Path, message: str) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(f"{datetime.now(timezone.utc).isoformat()} {message}\n")
        stream.flush()
        os.fsync(stream.fileno())


def _prepare_mathmesh_source(repository: Path, node_modules: Path, revision: str,
                             state_dir: Path) -> Path:
    source = state_dir / "mathmesh-source"
    _tar_revision(repository, revision, source)
    modules_link = source / "node_modules"
    if not modules_link.exists():
        modules_link.symlink_to(node_modules.resolve(), target_is_directory=True)
    if not modules_link.is_dir():
        raise RuntimeError("MathMesh node_modules link is unavailable")
    for package in ("tsx", "pg"):
        if not (modules_link / package / "package.json").is_file():
            raise RuntimeError(f"pinned MathMesh dependency is missing: {package}")
    return source


def _start_postgres(settings: dict[str, Any], log_path: Path) -> int:
    inspect = subprocess.run(["docker", "inspect", settings["container"]],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    env = {**os.environ, "POSTGRES_PASSWORD": settings["database_password"]}
    if inspect.returncode == 0:
        running = _run(["docker", "inspect", "--format", "{{.State.Running}}", settings["container"]])
        if running != "true":
            _run(["docker", "start", settings["container"]])
    else:
        _run(["docker", "volume", "create", settings["volume"]])
        _run([
            "docker", "run", "-d", "--name", settings["container"], "--memory=256m", "--cpus=1",
            "-p", f"127.0.0.1:{settings['db_port']}:5432",
            "-v", f"{settings['volume']}:/var/lib/postgresql/data",
            "-e", "POSTGRES_PASSWORD", POSTGRES_IMAGE,
        ], env=env)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if subprocess.run(
            ["docker", "exec", settings["container"], "pg_isready", "-U", "postgres"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0:
            break
        time.sleep(0.25)
    else:
        raise TimeoutError("pinned PostgreSQL service did not become ready")
    pid = int(_run([
        "docker", "inspect", "--format", "{{.State.Pid}}", settings["container"],
    ]))
    if pid <= 0:
        raise RuntimeError("PostgreSQL container has no host process")
    _log(log_path, "postgres ready")
    return pid


def _start_mathmesh(settings: dict[str, Any], source: Path,
                    state_dir: Path) -> tuple[subprocess.Popen, Any, int, str]:
    environment = {
        **os.environ,
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(state_dir),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "NODE_OPTIONS": "--max-old-space-size=256",
        "HOST": "127.0.0.1",
        "API_PORT": str(settings["math_port"]),
        "DATABASE_URL": (
            f"postgresql://postgres:{settings['database_password']}@127.0.0.1:"
            f"{settings['db_port']}/postgres"
        ),
        "INITIAL_ADMIN_EMAIL": "retrieval20x@example.invalid",
        "INITIAL_ADMIN_PASSWORD": settings["admin_password"],
        "AUTH_SECRET": settings["auth_secret"],
        "HARNESS_SIGNING_SECRET": settings["signing_secret"],
    }
    log_path = state_dir / "mathmesh.log"
    log = log_path.open("a", encoding="utf-8")
    process = subprocess.Popen(
        ["node", "--import", "tsx", "server/index.js"],
        cwd=source, env=environment, stdout=log, stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{settings['math_port']}"
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("pinned MathMesh service exited during startup")
            try:
                health = _http_json(url + "/api/health")
                if health:
                    break
            except (OSError, RuntimeError, urllib.error.URLError):
                time.sleep(0.2)
        else:
            raise TimeoutError("pinned MathMesh service did not become ready")
        login = _http_json(url + "/api/auth/login", data={
            "email": "retrieval20x@example.invalid",
            "password": settings["admin_password"],
        })
        token = login.get("access_token")
        if not isinstance(token, str) or not token:
            raise RuntimeError("MathMesh did not return an admin access token")
        _log(state_dir / "test.log", "MathMesh ready")
        return process, log, process.pid, token
    except BaseException:
        process.terminate()
        process.wait(timeout=10)
        log.close()
        raise


def _start_rag(mode: str, settings: dict[str, Any], state_dir: Path,
               memory_copy: Path, python: Path, framework: Path,
               recall: Path, rag: Path) -> tuple[subprocess.Popen, Any, Any]:
    port = settings["rag_ports"][mode]
    environment = {
        **os.environ,
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(state_dir / mode),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "PYTHONPATH": os.pathsep.join(map(str, (framework, recall, rag))),
        "GOVERNOR_DB": str(state_dir / f"rag-{mode}.sqlite3"),
        "GOVERNOR_OPERATOR_KEY": settings["operator_keys"][mode],
        "GOVERNOR_AGENT_TOKENS": json.dumps({f"retrieval20x-{mode}": settings["agent_tokens"][mode]}),
        "GOVERNOR_RAG_ADAPTER": (
            "qualification.framework_memory_rag:create_structured_qualification_adapter"
        ),
        "GOVERNOR_SYNTHETIC_RETRIEVAL_DIGESTS": "1",
        "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1",
        "FRAMEWORK_MEMORY_RAG_PATH": str(memory_copy),
        "FRAMEWORK_MEMORY_SEARCH_MODE": mode,
    }
    (state_dir / mode).mkdir(mode=0o700, exist_ok=True)
    log_path = state_dir / f"rag-{mode}.log"
    log = log_path.open("a", encoding="utf-8")
    process = subprocess.Popen(
        [str(python), "-m", "uvicorn", "governor:app", "--host", "127.0.0.1",
         "--port", str(port), "--no-access-log"],
        cwd=state_dir / mode, env=environment, stdout=log, stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"pinned RAG service ({mode}) exited during startup")
            try:
                health = _http_json(base + "/health")
                ready = _http_json(base + "/ready")
                if health.get("chain_valid") is True and ready.get("ready") is True:
                    break
            except (OSError, RuntimeError, urllib.error.URLError):
                time.sleep(0.2)
        else:
            raise TimeoutError(f"pinned RAG service ({mode}) did not become ready")
        headers = {"X-Operator-Key": settings["operator_keys"][mode]}
        agent = f"retrieval20x-{mode}"
        _http_json(base + "/admin/agent", data={"agent_id": agent}, headers=headers)
        with sqlite3.connect(state_dir / f"rag-{mode}.sqlite3") as db:
            row = db.execute("SELECT balance FROM agents WHERE agent_id=?", (agent,)).fetchone()
        balance = int(row[0]) if row else 0
        if balance < 3:
            _http_json(base + "/admin/agent/credit",
                       data={"agent_id": agent, "amount": 3 - balance}, headers=headers)
        sys.path.insert(0, str(recall))
        from adapters.rag_adapter import DeterministicRAGAdapter

        adapter = DeterministicRAGAdapter(base, bearer_token=settings["agent_tokens"][mode])
        if adapter.health().get("status") != "PASS" or adapter.readiness().get("status") != "PASS":
            raise RuntimeError(f"pinned RAG service ({mode}) failed Recall readiness")
        return process, log, adapter
    except BaseException:
        process.terminate()
        process.wait(timeout=10)
        log.close()
        raise


def _audit_decision(state_dir: Path, mode: str, request_id: str, agent_id: str,
                    event: dict[str, Any]) -> dict[str, Any] | None:
    path = state_dir / f"rag-{mode}.sqlite3"
    if not path.is_file():
        return None
    uri = path.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        rows = db.execute(
            "SELECT agent_id,decision,payload FROM log WHERE request_id=?", (request_id,),
        ).fetchall()
    if not rows:
        return None
    if len(rows) != 1 or rows[0][0] != agent_id:
        raise RuntimeError("RAG audit contains duplicate or mismatched request rows")
    payload = json.loads(rows[0][2])
    released = payload.get("released")
    execution = payload.get("execution")
    digests = payload.get("synthetic_retrieval_sha256")
    if (type(released) is not bool or rows[0][1] != ("release" if released else "hold")
            or payload.get("event") != event or not isinstance(execution, dict)
            or execution != {"retrieval": "backend", "generation": "backend"}
            or not isinstance(digests, list) or not digests
            or any(not isinstance(item, str) or len(item) != 64 for item in digests)):
        raise RuntimeError("RAG audit row does not contain matching live execution evidence")
    return payload


def _result_from_audit(payload: dict[str, Any], expected: str) -> dict[str, Any]:
    answer = payload.get("answer")
    digest = hashlib.sha256(expected.encode("utf-8")).hexdigest()
    digests = payload["synthetic_retrieval_sha256"]
    hits = sum(value == digest for value in digests)
    return {
        "answer": answer, "released": payload["released"], "reason": payload.get("reason"),
        "execution": payload["execution"], "retrieved_sha256": digests,
        "content_recall": 1.0 if hits else 0.0,
        "content_precision": hits / len(digests),
        "retrieval_audit_rows": 1,
        "routed_event": payload.get("event"),
    }


def _make_event(mode: str, action: int, request_id: str) -> dict[str, Any]:
    event_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{RUN_ID}:{mode}:{action}:{request_id}:event"))
    return {
        "schema_version": 1, "event_id": event_id, "correlation_id": request_id,
        "occurred_at": datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "source": "framework", "action": "memory.search",
    }


def _read_progress_item(progress: dict[str, Any], action: int) -> dict[str, Any]:
    return progress.setdefault("items", {}).setdefault(str(action), {})


def _execute_side(
    *, mode: str, action: int, query: dict[str, Any], progress: dict[str, Any], key: bytes,
    progress_path: Path, state_dir: Path, adapter: Any, mathmesh: Any, mathmesh_url: str,
    mathmesh_token: str, service_pid: int, sampler: ResourceSampler,
) -> dict[str, Any]:
    record = _read_progress_item(progress, action)
    side = record.setdefault(mode, {})
    if side.get("result") is not None and side["result"].get("latency_seconds") is not None:
        return side["result"]
    agent_id = f"retrieval20x-{mode}"
    intent = side.get("intent")
    measurement = side.get("measurement")
    if intent is not None and measurement is None:
        prior_audit = _audit_decision(
            state_dir, mode, intent["request_id"], agent_id, intent["event"],
        )
        if prior_audit is not None:
            side.setdefault("unmeasured_attempts", []).append(intent["request_id"])
            side["attempt"] = int(side.get("attempt", 0)) + 1
            side.pop("intent")
            side.pop("result", None)
            _persist_progress(progress_path, key, progress)
            intent = None
    if intent is None:
        attempt = int(side.get("attempt", 0))
        request_id = str(uuid.uuid5(
            uuid.NAMESPACE_URL, f"{RUN_ID}:{mode}:{action}:request:{attempt}",
        ))
        intent = {
            "request_id": request_id, "event": _make_event(mode, action, request_id),
            "query_sha256": hashlib.sha256(query["query"].encode("utf-8")).hexdigest(),
        }
        side["intent"] = intent
        _persist_progress(progress_path, key, progress)
    request_id = intent["request_id"]
    if intent.get("request_id") != request_id or intent.get("query_sha256") != hashlib.sha256(
        query["query"].encode("utf-8")
    ).hexdigest():
        raise RuntimeError("saved retrieval intent does not match the fixed query trace")
    event = intent["event"]
    recovered = False
    if measurement is not None:
        if (measurement.get("request_id") != request_id
                or measurement.get("event_id") != event["event_id"]):
            raise RuntimeError("saved retrieval measurement does not match its durable request")
        verified = measurement["verified"]
        latency = measurement["latency_seconds"]
        cpu_seconds = measurement["cpu_seconds"]
        rss_before = measurement["rss_before_bytes"]
        rss_after = measurement["rss_after_bytes"]
    else:
        audit = _audit_decision(state_dir, mode, request_id, agent_id, event)
        if audit is not None:
            raise RuntimeError("retrieval audit exists without a recoverable timing checkpoint")
        if sampler.breach:
            raise RuntimeError(sampler.breach)
        _check_capacity(state_dir)
        health = adapter.health()
        if health.get("status") != "PASS":
            raise RuntimeError(f"RAG audit chain is unhealthy ({mode})")
        before = _proc_usage([service_pid])
        started = time.perf_counter()
        try:
            response = adapter.govern_query(
                agent_id, query["query"], request_id, include_answer=True, event=event,
            )
        except Exception:
            side["request_outcome_unknown"] = True
            _persist_progress(progress_path, key, progress)
            raise
        latency = time.perf_counter() - started
        after = _proc_usage([service_pid])
        cpu_seconds = max(0, after["cpu_microseconds"] - before["cpu_microseconds"]) / 1_000_000
        rss_before, rss_after = before["rss_bytes"], after["rss_bytes"]
        audit = _audit_decision(state_dir, mode, request_id, agent_id, event)
        if audit is None:
            raise RuntimeError("RAG returned a result without a durable audit row")
        verified = _result_from_audit(audit, query["expected"][0])
        if response.get("answer") != verified["answer"] or response.get("response_metadata", {}).get(
            "released"
        ) != verified["released"]:
            raise RuntimeError("Recall response differs from the durable RAG audit")
        side["measurement"] = {
            "request_id": request_id, "event_id": event["event_id"],
            "verified": verified, "latency_seconds": latency, "cpu_seconds": cpu_seconds,
            "rss_before_bytes": rss_before, "rss_after_bytes": rss_after,
        }
        _persist_progress(progress_path, key, progress)
    if (verified["answer"] != query["expected"][0] or verified["released"] is not True
            or verified["content_recall"] != 1.0):
        raise RuntimeError(f"{mode} retrieval did not return the exact expected stored fact")
    event_status = None
    receipts = side.setdefault("mathmesh_by_request", {})
    mathmesh_result = receipts.get(request_id)
    if mathmesh_result is None:
        if not os.environ.get("RECALL_MATHMESH_BASE_URL"):
            os.environ["RECALL_MATHMESH_BASE_URL"] = mathmesh_url
            os.environ["RECALL_MATHMESH_ADMIN_TOKEN"] = mathmesh_token
            os.environ["RECALL_ALLOW_REMOTE_AUDIT_WRITES"] = "1"
        event_status = mathmesh.record_integration_event(
            event, f"retrieval20x:{mode}:{action}",
        )
        response = event_status.get("response", {})
        if (event_status.get("status") != "PASS" or response.get("ok") is not True
                or response.get("event_id") != event["event_id"]):
            raise RuntimeError("MathMesh did not persist the matched retrieval event")
        mathmesh_result = {
            "status": "PASS", "sequence": response["seq"], "row_hash": response["rowHash"],
            "replayed": response["replayed"],
        }
        receipts[request_id] = mathmesh_result
        _persist_progress(progress_path, key, progress)
    result = {
        **verified,
        "mode": mode, "action": action, "request_id": request_id,
        "query": query["query"], "expected": query["expected"],
        "event_id": event["event_id"], "latency_seconds": latency,
        "cpu_seconds": cpu_seconds, "rss_before_bytes": rss_before,
        "rss_after_bytes": rss_after, "recovered_from_audit": recovered,
        "mathmesh": mathmesh_result,
    }
    side["result"] = result
    side.pop("request_outcome_unknown", None)
    _persist_progress(progress_path, key, progress)
    return result


def _query_statistics(results: list[dict[str, Any]]) -> dict[str, Any]:
    latencies = sorted(item["latency_seconds"] for item in results)
    if not latencies or any(value is None for value in latencies):
        raise ValueError("all matched requests need live measured latency")
    cpu = [item["cpu_seconds"] for item in results if item["cpu_seconds"] is not None]
    rss = [value for item in results for value in (item["rss_before_bytes"], item["rss_after_bytes"])
           if value is not None]
    return {
        "query_count": len(results),
        "total_request_seconds": sum(latencies),
        "queries_per_request_second": len(latencies) / sum(latencies),
        "mean_latency_seconds": sum(latencies) / len(latencies),
        "p50_latency_seconds": latencies[(len(latencies) - 1) // 2],
        "p95_latency_seconds": latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))],
        "p99_latency_seconds": latencies[min(len(latencies) - 1, int(0.99 * len(latencies)))],
        "rag_service_cpu_seconds": sum(cpu),
        "sampled_rag_rss_peak_bytes": max(rss) if rss else None,
    }


def compare_results(queries: list[dict[str, Any]], progress: dict[str, Any]) -> dict[str, Any]:
    baseline, indexed = [], []
    correctness = True
    precision_ok = True
    for query in queries:
        item = progress["items"][str(query["action"])]
        left, right = item["baseline"]["result"], item["indexed"]["result"]
        if (left.get("recovered_from_audit") or right.get("recovered_from_audit")
                or left.get("latency_seconds") is None or right.get("latency_seconds") is None):
            raise ValueError(f"action {query['action']} lacks a live matched timing")
        for result in (left, right):
            if (result.get("query") != query["query"] or result.get("expected") != query["expected"]
                    or result.get("answer") != query["expected"][0] or result.get("released") is not True
                    or result.get("execution") != {"retrieval": "backend", "generation": "backend"}
                    or result.get("content_recall") != 1.0):
                correctness = False
        if left.get("answer") != right.get("answer"):
            correctness = False
        if right.get("content_precision", 0) < left.get("content_precision", 0):
            precision_ok = False
        baseline.append(left)
        indexed.append(right)
    baseline_stats, indexed_stats = _query_statistics(baseline), _query_statistics(indexed)
    speedup = baseline_stats["total_request_seconds"] / indexed_stats["total_request_seconds"]
    return {
        "status": "PASS" if speedup >= 20 and correctness and precision_ok else "FAIL",
        "target_speedup": 20.0, "speedup": speedup,
        "target_20x_achieved": speedup >= 20 and correctness and precision_ok,
        "correctness_passed": correctness,
        "indexed_precision_not_lower": precision_ok,
        "baseline": baseline_stats, "indexed": indexed_stats,
        "measurement_boundary": (
            "Recall governed request wall time, including local HTTP transport, RAG retrieval, "
            "extractive generation, citation decision and RAG audit; excludes setup, capacity wait "
            "and MathMesh audit delivery"
        ),
        "scope": "three real paraphrased synthetic fact retrievals against the saved 300K memory snapshot",
    }


def _render_report(result: dict[str, Any], metadata: dict[str, Any]) -> str:
    speedup = result["speedup"]
    status = result["status"]
    rows = []
    for query in metadata["queries"]:
        action = query["action"]
        pair = metadata["progress"]["items"][str(action)]
        before, after = pair["baseline"]["result"], pair["indexed"]["result"]
        rows.append(
            f"| {action} | {query['distance_actions']} | {before['latency_seconds']:.6f} | "
            f"{after['latency_seconds']:.6f} | {before['content_precision']:.3f} | "
            f"{after['content_precision']:.3f} | "
            f"{'PASS' if before['answer'] == after['answer'] == query['expected'][0] else 'FAIL'} |"
        )
    return f"""# Matched retrieval performance test

**{status}: 20× target {'achieved' if result['target_20x_achieved'] else 'not achieved'}.**

This is a three-query retrieval-only comparison over the already-completed
300,000-action baseline's stored memory. It did not repeat the baseline or run
an endurance workload. The actual RAG and Recall services were used in both
modes, with the same three query strings and identical memory records. The
baseline and indexed services used separate copies of that one verified
snapshot; dataset semantic digests matched.

## Result

- Baseline governed-request runtime: **{result['baseline']['total_request_seconds']:.6f} s**
  ({result['baseline']['queries_per_request_second']:.3f} requests/s)
- Indexed governed-request runtime: **{result['indexed']['total_request_seconds']:.6f} s**
  ({result['indexed']['queries_per_request_second']:.3f} requests/s)
- Speedup (baseline runtime ÷ indexed runtime): **{speedup:.3f}×**
- Correct matching answers: **{'PASS' if result['correctness_passed'] else 'FAIL'}**
- Indexed source precision not lower: **{'PASS' if result['indexed_precision_not_lower'] else 'FAIL'}**
- Measurement: {result['measurement_boundary']}.
- Matching hardware descriptor: **{'PASS' if result.get('same_hardware_descriptor') else 'FAIL'}**
  (boot identity recorded separately as `{result.get('same_boot_id')}`).

| Action | Distance (writes) | Baseline latency (s) | Indexed latency (s) | Baseline precision | Indexed precision | Correct |
|---:|---:|---:|---:|---:|---:|---|
{chr(10).join(rows)}

## Resources and connected components

- Baseline RAG service CPU: {result['baseline']['rag_service_cpu_seconds']:.6f} s;
  sampled RAG RSS peak: {result['baseline']['sampled_rag_rss_peak_bytes']} bytes.
- Indexed RAG service CPU: {result['indexed']['rag_service_cpu_seconds']:.6f} s;
  sampled RAG RSS peak: {result['indexed']['sampled_rag_rss_peak_bytes']} bytes.
- Whole-test monitor: {metadata['resource_summary']}.
- Framework / RAG / Recall / MathMesh / Stability revisions:
  `{json.dumps(metadata['revisions'], sort_keys=True)}`.
- Stability ran as an advisory only; MathMesh accepted and verified the paired
  event receipts. Neither component's startup or audit latency is included in
  the retrieval timing boundary.

## Limits

This short sample measures the actual lexical/extractive path, not semantic
retrieval or model inference. It is not a 300K qualification. Host monitoring
is sampled and cooperative; the shared host had no swap and this test does not
claim hard host isolation. A result below 20× is a **FAIL** against the target,
not evidence that the full ecosystem reaches it.
"""


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-state", type=Path, required=True)
    parser.add_argument("--baseline-output", type=Path, required=True)
    parser.add_argument("--framework-repository", type=Path, required=True)
    parser.add_argument("--rag-repository", type=Path, required=True)
    parser.add_argument("--recall-repository", type=Path, required=True)
    parser.add_argument("--mathmesh-repository", type=Path, required=True)
    parser.add_argument("--mathmesh-node-modules", type=Path, required=True)
    parser.add_argument("--stability-repository", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    baseline_state = args.baseline_state.resolve(strict=True)
    baseline_output = args.baseline_output.resolve(strict=True)
    state_dir = args.state_dir.resolve()
    output_dir = args.output_dir.resolve()
    if baseline_state == state_dir or baseline_state in state_dir.parents:
        raise ValueError("test state must not be written inside the preserved 300K baseline")
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    if state_dir.stat().st_mode & 0o077:
        raise PermissionError("test state directory must be owner-only")
    lock_fd = os.open(state_dir / "run.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock_fd)
        raise RuntimeError("another matched retrieval test process holds the state lock") from None
    _check_capacity(state_dir)
    log_path = output_dir / "test.log"
    _log(log_path, "preflight started; bounded retrieval-only test")

    baseline, queries = _load_baseline_queries(baseline_output, baseline_state)
    baseline_settings = _read_private_json(baseline_state / "settings.json")
    revisions = baseline_settings["revisions"]
    repositories = {
        "framework": args.framework_repository.resolve(strict=True),
        "rag": args.rag_repository.resolve(strict=True),
        "recall": args.recall_repository.resolve(strict=True),
        "mathmesh": args.mathmesh_repository.resolve(strict=True),
        "stability": args.stability_repository.resolve(strict=True),
    }
    _verify_revisions(revisions, repositories)
    node_modules = args.mathmesh_node_modules.resolve(strict=True)
    python = args.python.absolute()
    if not python.is_file() or not os.access(python, os.X_OK):
        raise FileNotFoundError("pinned Python interpreter is not executable")
    if not node_modules.is_dir() or not (node_modules / "tsx" / "package.json").is_file():
        raise FileNotFoundError("locked MathMesh node_modules are unavailable")
    if _run([str(python), "--version"]) != "Python 3.12.3":
        raise RuntimeError("the matched test requires the baseline's Python 3.12.3 runtime")
    if platform.python_version() != "3.12.3":
        raise RuntimeError("invoke this runner with the baseline's pinned Python 3.12.3 interpreter")

    framework = _ensure_framework_source(repositories["framework"], revisions["framework"], state_dir)
    source = _prepare_mathmesh_source(
        repositories["mathmesh"], node_modules, revisions["mathmesh"], state_dir,
    )

    source_memory = baseline_state / "memory.sqlite3"
    baseline_copy = state_dir / "baseline-memory.sqlite3"
    indexed_copy = state_dir / "indexed-memory.sqlite3"
    baseline_digest, record_count = _semantic_memory_digest(source_memory)
    left_digest, left_count = _copy_memory_database(source_memory, baseline_copy, state_dir)
    right_digest, right_count = _copy_memory_database(source_memory, indexed_copy, state_dir)
    if (left_digest != baseline_digest or right_digest != baseline_digest
            or left_count != record_count or right_count != record_count):
        raise RuntimeError("retrieval mode snapshots are not identical to the saved baseline")

    settings, _ = _settings_path(state_dir, revisions)
    progress_key = _private_bytes(state_dir / "progress.key", length=48)
    progress_path = state_dir / "progress.json"
    progress = _load_progress(progress_path, progress_key, revisions, baseline_digest)
    progress.setdefault("items", {})
    _persist_progress(progress_path, progress_key, progress)
    _copy_report_checkpoints(progress, output_dir)

    # Load adapters only after putting the baseline-pinned Framework first.
    sys.path.insert(0, str(framework))
    sys.path.insert(0, str(repositories["recall"]))
    from adapters.mathmesh_adapter import MathMeshAdapter
    from ai_reliability.stability import StabilityToolkitAdapter

    stability_script = repositories["stability"] / "crash_fix.py"
    stability_digest = _sha256_file(stability_script)
    stability = progress.get("stability")
    if stability is None:
        recommendation = StabilityToolkitAdapter(
            repositories["stability"], python_executable=str(python),
        ).recommend(scale=len(queries), cpu_cores=len(os.sched_getaffinity(0)),
                    memory_mb=_memory_available_bytes() / (1024 * 1024))
        stability = {
            "status": "PASS", "advice_applied": False,
            "script_sha256": stability_digest,
            "recommendation": {
                "buffer_window": recommendation.buffer_window,
                "parallel_tasks": recommendation.parallel_tasks,
                "task_size": recommendation.task_size,
            },
        }
        progress["stability"] = stability
        _persist_progress(progress_path, progress_key, progress)
    elif stability.get("status") != "PASS" or stability.get("script_sha256") != stability_digest:
        raise RuntimeError("saved Stability advisory does not match the pinned script")
    _log(log_path, "pinned repositories and saved baseline verified; Stability advisory passed")

    previous_threads = {name: os.environ.get(name) for name in (
        "OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "TOKENIZERS_PARALLELISM",
    )}
    os.environ.update({
        "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
        "RECALL_ALLOW_RAG_GOVERN": "1",
    })
    os.environ.pop("TOKENIZERS_PARALLELISM", None)
    processes: list[subprocess.Popen] = []
    logs: list[Any] = []
    container_started = False
    monitor: ResourceSampler | None = None
    try:
        container_started = True
        pg_pid = _start_postgres(settings, log_path)
        math_process, math_log, math_pid, math_token = _start_mathmesh(settings, source, state_dir)
        processes.append(math_process)
        logs.append(math_log)
        math_url = f"http://127.0.0.1:{settings['math_port']}"
        math_health = _http_json(math_url + "/api/health")
        if not math_health:
            raise RuntimeError("pinned MathMesh health check failed")
        os.environ["RECALL_MATHMESH_BASE_URL"] = math_url
        os.environ["RECALL_MATHMESH_ADMIN_TOKEN"] = math_token
        os.environ["RECALL_ALLOW_REMOTE_AUDIT_WRITES"] = "1"
        mathmesh = MathMeshAdapter(repositories["mathmesh"])

        services: dict[str, tuple[int, Any, Any]] = {}
        for mode, data_copy in (("baseline", baseline_copy), ("indexed", indexed_copy)):
            process, log, adapter = _start_rag(
                mode, settings, state_dir, data_copy, python, framework,
                repositories["recall"], repositories["rag"],
            )
            processes.append(process)
            logs.append(log)
            services[mode] = process.pid, log, adapter

        monitor = ResourceSampler(state_dir, [pg_pid, math_pid] + [item[0] for item in services.values()])
        monitor.start()
        call_order = (
            ("baseline", "indexed"),
            ("indexed", "baseline"),
            ("baseline", "indexed"),
        )
        for query, order in zip(queries, call_order):
            _check_capacity(state_dir)
            if monitor.breach:
                raise RuntimeError(monitor.breach)
            action = query["action"]
            pair = _read_progress_item(progress, action)
            pair.update({"query": query["query"], "expected": query["expected"]})
            _persist_progress(progress_path, progress_key, progress)
            for mode in order:
                if pair.get(mode, {}).get("result") is not None:
                    continue
                pid, _, adapter = services[mode]
                _execute_side(
                    mode=mode, action=action, query=query, progress=progress, key=progress_key,
                    progress_path=progress_path, state_dir=state_dir, adapter=adapter,
                    mathmesh=mathmesh, mathmesh_url=math_url, mathmesh_token=math_token,
                    service_pid=pid, sampler=monitor,
                )
                _log(log_path, f"action {action} {mode} request verified")
            pair["complete"] = all(
                isinstance(pair.get(mode, {}).get("result"), dict)
                and pair[mode]["result"].get("latency_seconds") is not None
                for mode in ("baseline", "indexed")
            )
            _persist_progress(progress_path, progress_key, progress)
            if pair["complete"]:
                _copy_report_checkpoints(progress, output_dir)
                _log(log_path, f"action {action} matched checkpoint persisted")
        math_audit = _http_json(
            math_url + "/api/functions/verifyAuditChain",
            data={}, headers={"Authorization": f"Bearer {math_token}"},
        )
        if math_audit.get("ok") is not True or math_audit.get("checked", 0) < 6:
            raise RuntimeError("MathMesh full audit chain did not verify all test events")
        progress["mathmesh_audit"] = {"status": "PASS", "checked": math_audit["checked"]}
        _persist_progress(progress_path, progress_key, progress)
        for mode, (_, _, adapter) in services.items():
            if adapter.health().get("status") != "PASS":
                raise RuntimeError(f"RAG audit chain failed after the {mode} run")
        resource_summary = monitor.stop()
        monitor = None
        if resource_summary.get("sample_count", 0) < 1:
            raise RuntimeError("resource monitor did not collect samples")
        if any(result.get("recovered_from_audit") for item in progress["items"].values()
               for result in (item.get("baseline", {}).get("result"), item.get("indexed", {}).get("result"))
               if isinstance(result, dict)):
            raise RuntimeError("an audit-recovered request cannot be used as a live timing sample")
        result = compare_results(queries, progress)
        result["mathmesh_audit"] = progress["mathmesh_audit"]
        result["stability"] = stability
        result["resource_summary"] = resource_summary
        result["baseline_run"] = {
            "run_id": baseline["run_id"], "completed_actions": baseline["completed_step"],
            "memory_semantic_sha256": baseline_digest, "memory_records": record_count,
            "journal_sha256": _verify_baseline_journal(baseline_state, baseline)["journal_sha256"],
        }
        machine_baseline = baseline["measurement_segment"]["machine"]
        machine_current = {
            "system": platform.system(), "machine": platform.machine(), "kernel": platform.release(),
            "cpu_affinity": sorted(os.sched_getaffinity(0)), "python_version": platform.python_version(),
            "storage_device": state_dir.stat().st_dev,
            "thread_settings": {
                "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS"),
                "MKL_NUM_THREADS": os.environ.get("MKL_NUM_THREADS"),
                "OPENBLAS_NUM_THREADS": os.environ.get("OPENBLAS_NUM_THREADS"),
                "TOKENIZERS_PARALLELISM": os.environ.get("TOKENIZERS_PARALLELISM"),
            },
        }
        machine_keys = ("system", "machine", "kernel", "cpu_affinity", "python_version",
                        "storage_device", "thread_settings")
        result["same_hardware_descriptor"] = all(
            machine_current[key] == machine_baseline[key] for key in machine_keys
        )
        result["same_boot_id"] = (
            Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            == machine_baseline["boot_id"]
        )
        result["revisions"] = revisions
        result["baseline_output_sha256"] = _sha256_file(baseline_output)
        result["queries"] = [
            {
                "action": query["action"], "category": query["category"],
                "distance_actions": query["distance_actions"], "query": query["query"],
                "expected": query["expected"][0],
                "baseline": progress["items"][str(query["action"])]["baseline"]["result"],
                "indexed": progress["items"][str(query["action"])]["indexed"]["result"],
            }
            for query in queries
        ]
        if not result["same_hardware_descriptor"] or resource_summary.get("breach") is not None:
            result["status"] = "FAIL"
            result["target_20x_achieved"] = False
        _atomic_json(output_dir / "results.json", result, mode=0o644)
        metadata = {
            "queries": queries, "progress": progress,
            "revisions": revisions, "resource_summary": resource_summary,
        }
        report_path = output_dir / "REPORT.md"
        report_path.write_text(_render_report(result, metadata), encoding="utf-8")
        _log(log_path, f"comparison completed; speedup {result['speedup']:.6f}x; target {result['status']}")
        print(json.dumps({
            "status": result["status"], "speedup": result["speedup"],
            "target_20x_achieved": result["target_20x_achieved"],
            "correctness_passed": result["correctness_passed"],
            "same_hardware_descriptor": result["same_hardware_descriptor"],
            "query_count": result["baseline"]["query_count"],
            "report": str(report_path),
        }, indent=2))
        if result["status"] != "PASS":
            raise SystemExit(2)
    finally:
        if monitor is not None:
            monitor.stop()
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
        for log in logs:
            log.close()
        if container_started:
            subprocess.run(
                ["docker", "stop", settings["container"]],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        for name, value in previous_threads.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


if __name__ == "__main__":
    main()

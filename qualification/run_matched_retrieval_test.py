#!/usr/bin/env python3
"""Run a restartable, retrieval-only comparison on the saved 300K memory snapshot."""

import argparse
import fcntl
import hashlib
import hmac
import json
import math
import os
import platform
import random
import re
import secrets
import shutil
import socket
import sqlite3
import stat
import statistics
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


POSTGRES_IMAGE = "postgres@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d"
QUERY_COUNT = 90
QUERY_CATEGORIES = (
    "exact", "paraphrased", "multi-fact", "relationship", "date",
    "distractor", "updated-fact", "conflicting-fact", "negative-control",
)
QUERY_DISTANCES = (2, 1000, 4000, 8000, 16000, 32000, 64000, 100000, 200000, 299000)
ABSTENTION_ANSWER = "I cannot answer from the supplied sources."
MIN_FREE_BYTES = 2 * 1024**3
MIN_AVAILABLE_BYTES = 2 * 1024**3
MAX_TREE_RSS_BYTES = 1536 * 1024**2
RUN_ID = "matched-retrieval-expanded-90-llm-20261207"
MODEL_ID = "HuggingFaceTB/SmolLM2-135M-Instruct"
MODEL_REVISION = "12fd25f77366fa6b3b4b768ec3050bf629380bac"
ZETA_REVISION = "e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c"
MODEL_CONTEXT_TOKENS = 512
MODEL_NEW_TOKENS = 64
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
        self.roots_lock = threading.Lock()
        self.samples: list[dict[str, int]] = []
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._sample, daemon=True)
        self.breach: str | None = None
        self.guard_events: list[dict[str, Any]] = []

    def add_root(self, pid: int) -> None:
        with self.roots_lock:
            if pid not in self.roots:
                self.roots.append(pid)

    def _sample(self) -> None:
        while not self.stop_event.is_set():
            try:
                available = _memory_available_bytes()
                free = shutil.disk_usage(self.state_dir).free
                with self.roots_lock:
                    roots = list(self.roots)
                usage = _proc_usage(roots)
                sample = {
                    "timestamp_ns": time.time_ns(),
                    "host_available_bytes": available,
                    "disk_free_bytes": free,
                    "tree_rss_bytes": usage["rss_bytes"],
                    "tree_cpu_microseconds": usage["cpu_microseconds"],
                }
                self.samples.append(sample)
                if available < MIN_AVAILABLE_BYTES:
                    reason = "available-memory safety threshold reached"
                elif free < MIN_FREE_BYTES:
                    reason = "free-disk safety threshold reached"
                elif usage["rss_bytes"] > MAX_TREE_RSS_BYTES:
                    reason = "sampled process-tree RSS safety threshold reached"
                else:
                    reason = None
                if reason is not None and reason != self.breach:
                    self.guard_events.append({"timestamp_ns": sample["timestamp_ns"], "reason": reason})
                    self.breach = reason
            except (OSError, RuntimeError) as error:
                reason = type(error).__name__
                if reason != self.breach:
                    self.guard_events.append({"timestamp_ns": time.time_ns(), "reason": reason})
                    self.breach = reason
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
            "guard_events": self.guard_events,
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
    retrievals = output["grounded_retrieval_report"]["retrievals"]
    if len(retrievals) != QUERY_COUNT:
        raise RuntimeError("baseline journal must authenticate all 90 retrieval trace entries")
    for action in (item["action"] for item in retrievals):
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


def _fact_statements(value: str) -> list[str]:
    statements = [part.strip() for part in re.split(
        r"(?<=\.)\s+(?=Synthetic marker \d+:)", value.strip(),
    ) if part.strip()]
    if not statements or any(not re.fullmatch(r"Synthetic marker \d+: .+\.", part)
                             for part in statements):
        raise ValueError("expected fact text does not match the stored synthetic record format")
    return statements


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
    _verify_baseline_journal(state, output)
    rows = report.get("retrievals", [])
    records = {item.get("action"): item for item in rows}
    if len(records) != QUERY_COUNT or len(rows) != QUERY_COUNT:
        raise RuntimeError("saved baseline must contain all 90 distinct retrieval queries")
    categories = Counter(item.get("category") for item in rows)
    distances = Counter(item.get("distance_actions") for item in rows)
    category_distances = {(item.get("category"), item.get("distance_actions")) for item in rows}
    if (categories != Counter({category: 10 for category in QUERY_CATEGORIES})
            or distances != Counter({distance: 9 for distance in QUERY_DISTANCES})
            or len(category_distances) != QUERY_COUNT):
        raise RuntimeError("saved trace does not cover the expected category/distance matrix")

    queries = []
    memory_uri = (state / "memory.sqlite3").resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(memory_uri, uri=True) as db:
        for item in sorted(rows, key=lambda value: value["action"]):
            action = item["action"]
            expected = item.get("expected")
            evidence = item.get("retrieval_evidence")
            if (type(action) is not int or item.get("outcome") != "correct"
                    or item.get("released") is not True
                    or item.get("execution") != {"retrieval": "backend", "generation": "backend"}
                    or type(item.get("distance_actions")) is not int
                    or item.get("distance_kind") not in ("target", "anchor")
                    or not isinstance(item.get("query"), str)
                    or not isinstance(expected, list)
                    or not all(isinstance(value, str) for value in expected)
                    or not isinstance(evidence, dict)):
                raise RuntimeError(f"saved baseline query {action} has invalid retrieval metadata")
            if expected:
                fact_variants = [_fact_statements(value) for value in expected]
                if (item.get("answer") not in expected
                        or len({frozenset(variant) for variant in fact_variants}) != 1):
                    raise RuntimeError(f"saved baseline query {action} has inconsistent answer facts")
                for fact in fact_variants[0]:
                    marker = re.match(r"Synthetic marker (\d+):", fact)
                    if marker is None:
                        raise RuntimeError(f"saved baseline query {action} has an invalid fact marker")
                    row = db.execute(
                        "SELECT value,checksum FROM memories WHERE key=? AND value=? "
                        "ORDER BY version DESC LIMIT 1",
                        (f"item-{marker.group(1)}", fact),
                    ).fetchone()
                    if (row is None or hashlib.sha256(row[0].encode("utf-8")).hexdigest() != row[1]):
                        raise RuntimeError(f"saved baseline query {action} fact is absent or corrupt")
                expected_facts = fact_variants[0]
                expected_retrieval = sorted({
                    hashlib.sha256(fact.encode("utf-8")).hexdigest()
                    for fact in expected_facts
                })
                if item["category"] == "conflicting-fact":
                    baseline_chunks = evidence.get("chunk_sha256")
                    relevant_count = evidence.get("relevant_content_count")
                    if (not isinstance(baseline_chunks, list)
                            or len(set(baseline_chunks)) != relevant_count
                            or evidence.get("matching_content_count") != relevant_count):
                        raise RuntimeError(
                            f"saved conflict query {action} lacks verified source-set evidence"
                        )
                    expected_retrieval = sorted(set(baseline_chunks))
            else:
                absent = re.search(r"\babsent-(\d+)\b", item["query"])
                if (item.get("category") != "negative-control" or absent is None
                        or item.get("answer") != ABSTENTION_ANSWER
                        or evidence.get("chunk_sha256") != []):
                    raise RuntimeError(f"saved baseline negative control {action} lacks an abstention")
                expected_facts = []
                expected_retrieval = []
            baseline_chunks = set(evidence.get("chunk_sha256", []))
            relevant_chunks = set(expected_retrieval)
            calculated_precision = (
                len(baseline_chunks & relevant_chunks) / len(baseline_chunks)
                if baseline_chunks else (0.0 if relevant_chunks else None)
            )
            calculated_recall = (
                len(baseline_chunks & relevant_chunks) / len(relevant_chunks)
                if relevant_chunks else None
            )
            if (evidence.get("content_precision") != calculated_precision
                    or evidence.get("content_recall") != calculated_recall):
                raise RuntimeError(f"saved baseline query {action} retrieval metrics do not reconcile")
            queries.append({
                "action": action,
                "category": item["category"],
                "distance_actions": item["distance_actions"],
                "distance_steps": item.get("distance_steps"),
                "distance_kind": item["distance_kind"],
                "query": item["query"],
                "expected": expected,
                "expected_facts": expected_facts,
                "expected_retrieval_sha256": expected_retrieval,
                "relevant_content_count": len(expected_retrieval),
                "answer": item["answer"],
                "answer_kind": "expected_abstention" if not expected else "supported",
                "retrieval_latency_seconds": item.get("retrieval_latency_seconds"),
                "retrieval_evidence": evidence,
                "target_step": item.get("target_step"),
                "outdated_answer": item.get("outdated_answer"),
            })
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


def _answer_is_correct(answer: Any, expected: list[str], released: bool,
                       content_recall: float | None) -> bool:
    if not released or not isinstance(answer, str):
        return False
    if expected:
        return answer in expected and content_recall == 1.0
    return answer == ABSTENTION_ANSWER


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
        baseline_result = item["baseline"]["result"]
        indexed_result = item["indexed"]["result"]
        answers_match = baseline_result["answer"] == indexed_result["answer"]
        if item["expected"]:
            try:
                answers_match = (
                    frozenset(_fact_statements(baseline_result["answer"]))
                    == frozenset(_fact_statements(indexed_result["answer"]))
                )
            except (TypeError, ValueError):
                answers_match = False
        payload = {
            "schema_version": 1, "sequence": len(existing) + 1, "action": int(action),
            "category": item["category"], "distance_actions": item["distance_actions"],
            "distance_kind": item["distance_kind"], "query": item["query"],
            "expected": item["expected"],
            "baseline": baseline_result, "indexed": indexed_result,
            "baseline_answer_correct": baseline_result.get(
                "answer_correct",
                _answer_is_correct(
                    baseline_result.get("answer"), item["expected"],
                    baseline_result.get("released") is True,
                    baseline_result.get("content_recall"),
                ),
            ),
            "indexed_answer_correct": indexed_result.get(
                "answer_correct",
                _answer_is_correct(
                    indexed_result.get("answer"), item["expected"],
                    indexed_result.get("released") is True,
                    indexed_result.get("content_recall"),
                ),
            ),
            "answers_match": answers_match,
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
        if settings.get("revisions") != revisions:
            raise RuntimeError("test settings do not match the pinned repositories")
        if settings.get("schema_version") == 1:
            used_ports = {
                settings["db_port"], settings["math_port"],
                *settings["rag_ports"].values(),
            }
            llm_port = _port()
            while llm_port in used_ports:
                llm_port = _port()
            settings["schema_version"] = 2
            settings["llm_port"] = llm_port
            settings["llm_service_token"] = secrets.token_urlsafe(32)
            _atomic_json(path, settings)
        if (settings.get("schema_version") != 2
                or type(settings.get("llm_port")) is not int
                or not isinstance(settings.get("llm_service_token"), str)
                or not settings["llm_service_token"]):
            raise RuntimeError("test settings do not contain a valid shared-model endpoint")
        return settings, path
    suffix = secrets.token_hex(6)
    ports = set()
    while len(ports) < 5:
        ports.add(_port())
    db_port, math_port, llm_port, baseline_port, indexed_port = sorted(ports)
    settings = {
        "schema_version": 2, "revisions": revisions,
        "container": "retrieval20x-" + suffix, "volume": "retrieval20x-" + suffix,
        "db_port": db_port, "math_port": math_port, "llm_port": llm_port,
        "llm_service_token": secrets.token_urlsafe(32),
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


def _run_focused_tests(output_dir: Path) -> dict[str, Any]:
    repository_root = Path(__file__).resolve().parents[1]
    command = [sys.executable, "-m", "pytest", "-q", "tests/test_matched_retrieval_performance.py"]
    completed = subprocess.run(
        command, cwd=repository_root, capture_output=True, text=True, check=False,
    )
    log_path = output_dir / "focused-tests-shared-model.log"
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write(
            f"\n--- {datetime.now(timezone.utc).isoformat()} ---\n"
            + "$ " + " ".join(command) + "\n"
            + completed.stdout
            + completed.stderr
        )
    match = re.search(r"(\d+) passed(?:,\s*(\d+) skipped)?", completed.stdout)
    if completed.returncode != 0 or match is None:
        raise RuntimeError(f"focused benchmark tests failed; inspect {log_path.name}")
    return {
        "command": "python -m pytest -q tests/test_matched_retrieval_performance.py",
        "returncode": completed.returncode,
        "passed": int(match.group(1)),
        "skipped": int(match.group(2) or 0),
        "log": log_path.name,
    }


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


def _start_model_service(
    settings: dict[str, Any], state_dir: Path, memory_copy: Path, python: Path,
    framework: Path, recall: Path, rag: Path, zeta: Path, model: Path,
    sampler: ResourceSampler,
) -> tuple[subprocess.Popen, Any, int, str]:
    repository_root = Path(__file__).resolve().parent.parent
    environment = {
        **os.environ,
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(state_dir / "llm"),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "PYTHONPATH": os.pathsep.join(map(
            str, (framework, recall, rag, zeta, repository_root, Path(__file__).parent),
        )),
        "FRAMEWORK_MEMORY_RAG_PATH": str(memory_copy),
        "FRAMEWORK_RAG_MODEL_DIRECTORY": str(model),
        "LLM_SERVICE_TOKEN": settings["llm_service_token"],
    }
    service_dir = state_dir / "llm"
    service_dir.mkdir(mode=0o700, exist_ok=True)
    log = (state_dir / "llm-service.log").open("a", encoding="utf-8")
    process = subprocess.Popen(
        [str(python), "-m", "uvicorn", "llm_inference_service:app", "--host",
         "127.0.0.1", "--port", str(settings["llm_port"]), "--no-access-log"],
        cwd=service_dir, env=environment, stdout=log, stderr=subprocess.STDOUT,
    )
    sampler.add_root(process.pid)
    url = f"http://127.0.0.1:{settings['llm_port']}"
    try:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            _check_capacity(state_dir)
            if sampler.breach:
                raise RuntimeError(sampler.breach)
            if process.poll() is not None:
                raise RuntimeError("shared local LLM service exited during startup")
            try:
                health = _http_json(url + "/health")
                if (health.get("ready") is True
                        and health.get("model_id") == MODEL_ID
                        and health.get("model_revision") == MODEL_REVISION
                        and health.get("tokenizer_revision") == MODEL_REVISION
                        and health.get("zeta_revision") == ZETA_REVISION
                        and health.get("precision") == "float32"
                        and health.get("max_context_tokens") == MODEL_CONTEXT_TOKENS
                        and health.get("max_new_tokens") == MODEL_NEW_TOKENS
                        and health.get("decode_mode") == "cached"):
                    _log(
                        state_dir / "test.log",
                        "shared local LLM ready with pinned provenance and "
                        f"{MODEL_CONTEXT_TOKENS}/{MODEL_NEW_TOKENS} context/output token limits",
                    )
                    return process, log, process.pid, url
            except (OSError, RuntimeError, urllib.error.URLError):
                time.sleep(0.2)
        raise TimeoutError("shared local LLM service did not become ready")
    except BaseException:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
        log.close()
        raise


def _start_rag(mode: str, settings: dict[str, Any], state_dir: Path,
               memory_copy: Path, python: Path, framework: Path,
               recall: Path, rag: Path, model_service_url: str,
               model_service_token: str, credit_target: int,
               sampler: ResourceSampler) -> tuple[subprocess.Popen, Any, Any]:
    repository_root = Path(__file__).resolve().parent.parent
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
        "PYTHONPATH": os.pathsep.join(map(
            str, (framework, recall, rag, repository_root, Path(__file__).parent),
        )),
        "GOVERNOR_DB": str(state_dir / f"rag-{mode}.sqlite3"),
        "GOVERNOR_OPERATOR_KEY": settings["operator_keys"][mode],
        "GOVERNOR_AGENT_TOKENS": json.dumps({f"retrieval20x-{mode}": settings["agent_tokens"][mode]}),
        "GOVERNOR_RAG_ADAPTER": "llm_matched_rag:create_adapter",
        "GOVERNOR_SYNTHETIC_MODEL_EVIDENCE": "1",
        "GOVERNOR_SYNTHETIC_RETRIEVAL_DIGESTS": "1",
        "FRAMEWORK_MEMORY_RAG_TEST_ONLY": "1",
        "FRAMEWORK_MEMORY_RAG_PATH": str(memory_copy),
        "FRAMEWORK_MEMORY_SEARCH_MODE": mode,
        "LLM_SERVICE_URL": model_service_url,
        "LLM_SERVICE_TOKEN": model_service_token,
    }
    (state_dir / mode).mkdir(mode=0o700, exist_ok=True)
    log_path = state_dir / f"rag-{mode}.log"
    log = log_path.open("a", encoding="utf-8")
    process = subprocess.Popen(
        [str(python), "-m", "uvicorn", "governor:app", "--host", "127.0.0.1",
         "--port", str(port), "--no-access-log"],
        cwd=state_dir / mode, env=environment, stdout=log, stderr=subprocess.STDOUT,
    )
    sampler.add_root(process.pid)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            _check_capacity(state_dir)
            if sampler.breach:
                raise RuntimeError(sampler.breach)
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
        if balance < credit_target:
            _http_json(base + "/admin/agent/credit",
                       data={"agent_id": agent, "amount": credit_target - balance}, headers=headers)
        sys.path.insert(0, str(recall))
        from adapters.rag_adapter import DeterministicRAGAdapter

        adapter = DeterministicRAGAdapter(base, bearer_token=settings["agent_tokens"][mode])
        if adapter.health().get("status") != "PASS" or adapter.readiness().get("status") != "PASS":
            raise RuntimeError(f"pinned RAG service ({mode}) failed Recall readiness")
        return process, log, adapter
    except BaseException:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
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
            or not isinstance(digests, list)
            or any(not isinstance(item, str) or len(item) != 64 for item in digests)):
        raise RuntimeError("RAG audit row does not contain matching live execution evidence")
    return payload


def _answer_status(answer: Any, expected: list[str], released: bool,
                   content_precision: float | None, content_recall: float | None) -> str:
    if not released:
        return "held"
    if not isinstance(answer, str) or not answer:
        return "missing"
    if expected and answer in expected:
        return "correct" if content_recall == 1.0 else "unsupported"
    if not expected and answer == ABSTENTION_ANSWER:
        return "correct_abstention"
    if not expected or content_precision == 0:
        return "unsupported"
    return "incorrect_or_unsupported"


def _result_from_audit(payload: dict[str, Any], expected: list[str],
                       relevant_sha256: list[str] | None = None) -> dict[str, Any]:
    answer = payload.get("answer")
    digests = payload["synthetic_retrieval_sha256"]
    model_execution = payload.get("synthetic_model_execution")
    if model_execution is not None and not isinstance(model_execution, dict):
        raise ValueError("model execution evidence must be an object")
    expected_facts = _fact_statements(expected[0]) if expected else []
    relevant = (
        set(relevant_sha256) if relevant_sha256 is not None
        else {hashlib.sha256(fact.encode("utf-8")).hexdigest() for fact in expected_facts}
    )
    retrieved = set(digests)
    matching = len(retrieved & relevant)
    precision = matching / len(retrieved) if retrieved else (0.0 if expected else None)
    recall = matching / len(relevant) if relevant else None
    status = _answer_status(answer, expected, payload["released"], precision, recall)
    return {
        "answer": answer, "released": payload["released"], "reason": payload.get("reason"),
        "execution": payload["execution"], "retrieved_sha256": digests,
        "answer_correct": status in ("correct", "correct_abstention"),
        "answer_status": status,
        "content_recall": recall,
        "content_precision": precision,
        "expected_fact_count": len(expected_facts),
        "relevant_content_count": len(relevant),
        "retrieved_content_count": len(retrieved),
        "retrieved_chunk_occurrences": len(digests),
        "matching_content_count": matching,
        "unsupported_retrieved_count": len(retrieved) - matching,
        "retrieval_audit_rows": 1,
        "model_execution": model_execution,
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
    additional_service_pids: tuple[int, ...] = (),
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
        service_roots = [service_pid, *additional_service_pids]
        before = _proc_usage(service_roots)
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
        after = _proc_usage(service_roots)
        cpu_seconds = max(0, after["cpu_microseconds"] - before["cpu_microseconds"]) / 1_000_000
        rss_before, rss_after = before["rss_bytes"], after["rss_bytes"]
        audit = _audit_decision(state_dir, mode, request_id, agent_id, event)
        if audit is None:
            raise RuntimeError("RAG returned a result without a durable audit row")
        verified = _result_from_audit(
            audit, query["expected"], query.get("expected_retrieval_sha256"),
        )
        model_execution = verified.get("model_execution")
        if (not isinstance(model_execution, dict)
                or model_execution.get("backend") != "zeta-pretrained"
                or model_execution.get("decode_mode") != "cached"
                or model_execution.get("model_id") != MODEL_ID
                or model_execution.get("model_revision") != MODEL_REVISION
                or model_execution.get("tokenizer_id") != MODEL_ID
                or model_execution.get("tokenizer_revision") != MODEL_REVISION
                or model_execution.get("zeta_revision") != ZETA_REVISION
                or model_execution.get("precision") != "float32"):
            raise RuntimeError("live RAG audit lacks the required pinned LLM execution evidence")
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
    precisions = [item["content_precision"] for item in results
                  if item["content_precision"] is not None]
    recalls = [item["content_recall"] for item in results
               if item["content_recall"] is not None]
    model_runs = [item["model_execution"] for item in results]
    statuses = Counter(item["answer_status"] for item in results)
    return {
        "query_count": len(results),
        "total_request_seconds": sum(latencies),
        "queries_per_request_second": len(latencies) / sum(latencies),
        "mean_latency_seconds": sum(latencies) / len(latencies),
        "p50_latency_seconds": statistics.median(latencies),
        "p95_latency_seconds": latencies[math.ceil(0.95 * len(latencies)) - 1],
        "p99_latency_seconds": latencies[math.ceil(0.99 * len(latencies)) - 1],
        "rag_and_model_service_cpu_seconds": sum(cpu),
        "sampled_rag_and_model_service_rss_peak_bytes": max(rss) if rss else None,
        "answer_correct_count": sum(item["answer_correct"] for item in results),
        "answer_accuracy": sum(item["answer_correct"] for item in results) / len(results),
        "answer_status_counts": dict(sorted(statuses.items())),
        "mean_content_precision": sum(precisions) / len(precisions) if precisions else None,
        "precision_measured_queries": len(precisions),
        "mean_content_recall": sum(recalls) / len(recalls) if recalls else None,
        "recall_measured_queries": len(recalls),
        "unsupported_retrieved_chunks": sum(item["unsupported_retrieved_count"] for item in results),
        "model_execution_seconds": sum(item["model_execution_seconds"] for item in model_runs),
        "model_input_tokens": sum(item["input_tokens"] for item in model_runs),
        "model_output_tokens": sum(item["output_tokens"] for item in model_runs),
    }


def _paired_bootstrap_speedup_interval(
    baseline: list[dict[str, Any]], indexed: list[dict[str, Any]], *,
    iterations: int = 10_000, seed: int = 20_261_207,
) -> dict[str, Any]:
    if len(baseline) != len(indexed) or not baseline:
        raise ValueError("paired bootstrap requires equal, non-empty samples")
    rng = random.Random(seed)
    sample_count = len(baseline)
    estimates = []
    for _ in range(iterations):
        indexes = [rng.randrange(sample_count) for _ in range(sample_count)]
        denominator = sum(indexed[index]["latency_seconds"] for index in indexes)
        numerator = sum(baseline[index]["latency_seconds"] for index in indexes)
        if denominator > 0:
            estimates.append(numerator / denominator)
    estimates.sort()
    if not estimates:
        raise ValueError("paired bootstrap produced no finite speedup estimates")
    return {
        "method": "paired percentile bootstrap of ratio of summed request runtimes",
        "confidence_level": 0.95,
        "iterations": len(estimates),
        "seed": seed,
        "lower": estimates[int(0.025 * (len(estimates) - 1))],
        "upper": estimates[int(0.975 * (len(estimates) - 1))],
    }


def _paired_sign_test(baseline: list[dict[str, Any]], indexed: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(right["latency_seconds"] < left["latency_seconds"]
               for left, right in zip(baseline, indexed))
    losses = sum(right["latency_seconds"] > left["latency_seconds"]
                 for left, right in zip(baseline, indexed))
    ties = len(baseline) - wins - losses
    non_ties = wins + losses
    if non_ties:
        lower = sum(math.comb(non_ties, value) for value in range(wins + 1)) / (2 ** non_ties)
        upper = sum(math.comb(non_ties, value) for value in range(wins, non_ties + 1)) / (2 ** non_ties)
        p_value = min(1.0, 2 * min(lower, upper))
    else:
        p_value = 1.0
    return {
        "indexed_faster": wins, "indexed_slower": losses, "ties": ties,
        "two_sided_exact_sign_test_p_value": p_value,
    }


def compare_results(queries: list[dict[str, Any]], progress: dict[str, Any]) -> dict[str, Any]:
    baseline, indexed = [], []
    per_query = []
    correctness = True
    precision_ok = True
    recall_ok = True
    model_provenance = None
    model_execution_by_mode: dict[str, list[dict[str, Any]]] = {
        "baseline": [], "indexed": [],
    }
    for query in queries:
        item = progress["items"][str(query["action"])]
        left, right = item["baseline"]["result"], item["indexed"]["result"]
        if (left.get("recovered_from_audit") or right.get("recovered_from_audit")
                or left.get("latency_seconds") is None or right.get("latency_seconds") is None):
            raise ValueError(f"action {query['action']} lacks a live matched timing")
        for result in (left, right):
            evidence = result.get("model_execution")
            evidence_fields = {
                "backend", "decode_mode", "model_id", "model_revision", "tokenizer_id",
                "tokenizer_revision", "zeta_revision", "precision", "input_tokens",
                "output_tokens", "model_execution_seconds",
            }
            if not isinstance(evidence, dict) or set(evidence) != evidence_fields:
                raise ValueError(f"action {query['action']} lacks audited model execution evidence")
            provenance = {
                name: evidence[name] for name in (
                    "backend", "decode_mode", "model_id", "model_revision", "tokenizer_id",
                    "tokenizer_revision", "zeta_revision", "precision",
                )
            }
            if model_provenance is None:
                model_provenance = provenance
            elif provenance != model_provenance:
                raise ValueError("paired model execution provenance changed during the trace")
            if (evidence["model_id"] != MODEL_ID
                    or evidence["model_revision"] != MODEL_REVISION
                    or evidence["tokenizer_id"] != MODEL_ID
                    or evidence["tokenizer_revision"] != MODEL_REVISION
                    or evidence["zeta_revision"] != ZETA_REVISION
                    or evidence["decode_mode"] != "cached"
                    or evidence["precision"] != "float32"
                    or type(evidence["input_tokens"]) is not int
                    or type(evidence["output_tokens"]) is not int
                    or not isinstance(evidence["model_execution_seconds"], (int, float))):
                raise ValueError(f"action {query['action']} used incompatible model evidence")
            model_execution_by_mode[result["mode"]].append(evidence)
            result["answer_correct"] = (
                result.get("answer_correct", _answer_is_correct(
                    result.get("answer"), query["expected"], result.get("released") is True,
                    result.get("content_recall"),
                )) is True
                and result.get("query") == query["query"]
                and result.get("expected") == query["expected"]
                and result.get("execution") == {"retrieval": "backend", "generation": "backend"}
            )
            result.setdefault(
                "answer_status",
                "correct" if result["answer_correct"] else "incorrect_or_unsupported",
            )
            result.setdefault("unsupported_retrieved_count", 0)
        facts_match = left["answer"] == right["answer"]
        if query["expected"]:
            try:
                facts_match = (
                    frozenset(_fact_statements(left["answer"]))
                    == frozenset(_fact_statements(right["answer"]))
                )
            except (TypeError, ValueError):
                facts_match = False
        for result in (left, right):
            if not result["answer_correct"]:
                correctness = False
        if not facts_match or not left["answer_correct"] or not right["answer_correct"]:
            correctness = False
        left_precision, right_precision = left.get("content_precision"), right.get("content_precision")
        if left_precision is not None and right_precision is not None:
            if right_precision < left_precision:
                precision_ok = False
        elif query["expected"] and left_precision != right_precision:
            precision_ok = False
        left_recall, right_recall = left.get("content_recall"), right.get("content_recall")
        if left_recall is not None and right_recall is not None:
            if right_recall < left_recall:
                recall_ok = False
        elif query["expected"] and left_recall != right_recall:
            recall_ok = False
        baseline.append(left)
        indexed.append(right)
        per_query.append({
            "action": query["action"], "category": query["category"],
            "distance_actions": query["distance_actions"],
            "distance_kind": query["distance_kind"], "target_step": query.get("target_step"),
            "query": query["query"], "expected": query["expected"],
            "expected_facts": query["expected_facts"],
            "outdated_answer": query.get("outdated_answer"),
            "answers_match": facts_match,
            "baseline": left, "indexed": right,
            "speedup": left["latency_seconds"] / right["latency_seconds"],
        })
    baseline_stats, indexed_stats = _query_statistics(baseline), _query_statistics(indexed)
    if model_provenance is None:
        raise ValueError("the matched trace contains no LLM execution evidence")
    model_summary = {
        **model_provenance,
        "request_count": sum(len(values) for values in model_execution_by_mode.values()),
        "baseline_execution_seconds": sum(
            item["model_execution_seconds"] for item in model_execution_by_mode["baseline"]
        ),
        "indexed_execution_seconds": sum(
            item["model_execution_seconds"] for item in model_execution_by_mode["indexed"]
        ),
    }
    speedup = baseline_stats["total_request_seconds"] / indexed_stats["total_request_seconds"]
    category_counts = Counter(query["category"] for query in queries)
    distance_counts = Counter(query["distance_actions"] for query in queries)
    return {
        "status": "PASS" if speedup >= 20 and correctness and precision_ok and recall_ok else "FAIL",
        "target_speedup": 20.0, "speedup": speedup,
        "target_20x_achieved": speedup >= 20 and correctness and precision_ok and recall_ok,
        "correctness_passed": correctness,
        "indexed_precision_not_lower": precision_ok,
        "indexed_recall_not_lower": recall_ok,
        "baseline": baseline_stats, "indexed": indexed_stats,
        "model_provenance": model_summary,
        "paired_bootstrap_speedup_95_ci": _paired_bootstrap_speedup_interval(baseline, indexed),
        "paired_sign_test": _paired_sign_test(baseline, indexed),
        "category_counts": dict(sorted(category_counts.items())),
        "distance_action_counts": dict(sorted(distance_counts.items())),
        "per_query": per_query,
        "measurement_boundary": (
            "Recall governed request wall time, including local HTTP transport, RAG retrieval, "
            "pinned local LLM generation, governance decision and RAG audit; excludes model/service "
            "startup, setup, capacity wait and MathMesh audit delivery"
        ),
        "scope": "all 90 queries from the existing categorized retrieval trace against the saved 300K memory snapshot",
    }


def _render_report(result: dict[str, Any], metadata: dict[str, Any]) -> str:
    def metric(value: Any) -> str:
        return "n/a" if value is None else f"{value:.3f}"

    def safe_cell(value: str) -> str:
        return value.replace("|", "\\|").replace("\n", " ")

    rows = []
    issues = []
    for item in result["per_query"]:
        before, after = item["baseline"], item["indexed"]
        rows.append(
            f"| {item['action']} | {item['category']} | {item['distance_actions']:,} | "
            f"{item['distance_kind']}:{item['target_step']} | {safe_cell(item['query'])} | "
            f"{before['latency_seconds']:.6f} | {after['latency_seconds']:.6f} | "
            f"{item['speedup']:.2f}× | {metric(before['content_precision'])} | "
            f"{metric(after['content_precision'])} | {metric(before['content_recall'])} | "
            f"{metric(after['content_recall'])} | "
            f"{before['model_execution']['model_execution_seconds']:.4f} / "
            f"{after['model_execution']['model_execution_seconds']:.4f} | "
            f"{before['answer_status']} / {after['answer_status']} |"
        )
        for mode, side in (("baseline", before), ("indexed", after)):
            if not side["answer_correct"]:
                issues.append(
                    f"| {item['action']} | {item['category']} | {mode} | "
                    f"{side['answer_status']} | {safe_cell(str(side['answer']))} | "
                    f"{safe_cell(json.dumps(item['expected'], ensure_ascii=False))} |"
                )
    ci = result["paired_bootstrap_speedup_95_ci"]
    sign_test = result["paired_sign_test"]
    resource = metadata["resource_summary"]
    guard_events = resource.get("guard_events", [])
    issue_section = (
        "\n".join(issues) if issues else "| None | — | — | No incorrect, missing, held, or unsupported answers | — | — |"
    )
    return f"""# Matched retrieval performance test

**{result['status']}: 20× target {'met' if result['target_20x_achieved'] else 'not met'} on this fixed 90-query trace.**

## Sample and methodology

- **Sample size:** {len(result['per_query'])} paired queries: all entries in the already-verified baseline trace.
- **Focused test suite:** {result['focused_tests']['passed']} passed,
  {result['focused_tests']['skipped']} skipped via
  `{result['focused_tests']['command']}`; log: `{result['focused_tests']['log']}`.
- **Runner commit:** `{result['benchmark_code_commit']}`.
- **Restart state:** resumed `{result['resumed_from_progress']}`; previously
  completed matched pairs: {result['completed_pairs_before_run']}.
- **Coverage:** {json.dumps(result['category_counts'], sort_keys=True)}; distances by action count:
  {json.dumps(result['distance_action_counts'], sort_keys=True)}.
- The trace spans target/anchor locations, ten distances from 2 to 299,000 actions,
  updated and conflicting facts, multi-fact and distractor queries, and 10
  negative controls whose authenticated baseline evidence records abstention
  and zero retrieved chunks.
- Both services used separate, semantically identical copies of the saved
  599,820-record memory database, the same query text, and the same answer
  requirements, model, tokenizer, precision and decode mode. Requests were
  interleaved in alternating baseline/indexed order.
- The authenticated 300K baseline was reused read-only; no 300K write or
  endurance workload was run.
- **Timing boundary:** {result['measurement_boundary']}.
- **LLM:** `{result['model_provenance']['model_id']}` at
  `{result['model_provenance']['model_revision']}`, tokenizer revision
  `{result['model_provenance']['tokenizer_revision']}`, Zeta
  `{result['model_provenance']['zeta_revision']}`, CPU FP32, cached decoding,
  `{result['model_settings']['max_context_tokens']}` context tokens and
  `{result['model_settings']['max_new_tokens']}` maximum output tokens.
  One local loopback model process serves both RAG modes from locally verified
  artifacts; no external hosted model service is used. Each governed-request
  latency includes its loopback model call and generation; audited model
  seconds and token counts are reported separately.
- Precision/recall are not defined for expected-abstention cases and are
  reported as `n/a` there.

## Aggregate results

| Metric | Baseline | Indexed |
|---|---:|---:|
| Completed queries | {result['baseline']['query_count']} | {result['indexed']['query_count']} |
| Total governed-request runtime | {result['baseline']['total_request_seconds']:.6f} s | {result['indexed']['total_request_seconds']:.6f} s |
| Throughput | {result['baseline']['queries_per_request_second']:.3f} requests/s | {result['indexed']['queries_per_request_second']:.3f} requests/s |
| Mean latency | {result['baseline']['mean_latency_seconds']:.6f} s | {result['indexed']['mean_latency_seconds']:.6f} s |
| p50 / p95 / p99 latency | {result['baseline']['p50_latency_seconds']:.6f} / {result['baseline']['p95_latency_seconds']:.6f} / {result['baseline']['p99_latency_seconds']:.6f} s | {result['indexed']['p50_latency_seconds']:.6f} / {result['indexed']['p95_latency_seconds']:.6f} / {result['indexed']['p99_latency_seconds']:.6f} s |
| Correct answers / accuracy | {result['baseline']['answer_correct_count']} / {result['baseline']['answer_accuracy']:.1%} | {result['indexed']['answer_correct_count']} / {result['indexed']['answer_accuracy']:.1%} |
| Mean precision ({result['baseline']['precision_measured_queries']} measurable) | {metric(result['baseline']['mean_content_precision'])} | {metric(result['indexed']['mean_content_precision'])} |
| Mean recall ({result['baseline']['recall_measured_queries']} measurable) | {metric(result['baseline']['mean_content_recall'])} | {metric(result['indexed']['mean_content_recall'])} |
| Audited model execution time | {result['baseline']['model_execution_seconds']:.3f} s | {result['indexed']['model_execution_seconds']:.3f} s |
| Model input / output tokens | {result['baseline']['model_input_tokens']} / {result['baseline']['model_output_tokens']} | {result['indexed']['model_input_tokens']} / {result['indexed']['model_output_tokens']} |
| RAG + shared model service CPU | {result['baseline']['rag_and_model_service_cpu_seconds']:.3f} s | {result['indexed']['rag_and_model_service_cpu_seconds']:.3f} s |
| Sampled RAG + shared model RSS peak | {result['baseline']['sampled_rag_and_model_service_rss_peak_bytes']} bytes | {result['indexed']['sampled_rag_and_model_service_rss_peak_bytes']} bytes |

- **Aggregate speedup:** baseline total runtime ÷ indexed total runtime =
  **{result['speedup']:.3f}×**.
- **Paired 95% bootstrap interval:** {ci['lower']:.3f}×–{ci['upper']:.3f}×
  ({ci['iterations']:,} resamples; {ci['method']}).
- **Paired exact sign test:** indexed faster on {sign_test['indexed_faster']},
  slower on {sign_test['indexed_slower']}, tied on {sign_test['ties']};
  two-sided p = {sign_test['two_sided_exact_sign_test_p_value']:.6g}.
- Answer correctness: **{'PASS' if result['correctness_passed'] else 'FAIL'}**;
  indexed precision not lower: **{'PASS' if result['indexed_precision_not_lower'] else 'FAIL'}**;
  indexed recall not lower: **{'PASS' if result['indexed_recall_not_lower'] else 'FAIL'}**.

## Individual paired results

| Action | Category | Distance | Location (kind:target action) | Query | Baseline s | Indexed s | Speedup | B precision | I precision | B recall | I recall | Model s B/I | B / I answer status |
|---:|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
{chr(10).join(rows)}

### Incorrect, missing, held, or unsupported answers

| Action | Category | Mode | Classification | Actual answer | Expected answers |
|---:|---|---|---|---|---|
{issue_section}

## Resources, guards, and components

- Whole-test monitor: {json.dumps(resource, sort_keys=True)}.
- Service logs: `{result['service_log_directory']}/`.
- Resource guard events: **{len(guard_events)}**; {json.dumps(guard_events, sort_keys=True) if guard_events else "none"}.
- Matching hardware descriptor: **{'PASS' if result['same_hardware_descriptor'] else 'FAIL'}**;
  same boot: `{result['same_boot_id']}`.
- Pinned Framework / RAG / Recall / MathMesh / Stability revisions:
  `{json.dumps(metadata['revisions'], sort_keys=True)}`.
- Pinned model / tokenizer / Zeta provenance:
  `{json.dumps(result['model_provenance'], sort_keys=True)}`.
- Stability ran advisory-only; MathMesh verified at least one receipt per
  baseline/indexed query. Startup and MathMesh delivery are excluded from
  retrieval latency.

## Limits

This is the complete saved 90-case synthetic trace, not a random sample from
production traffic. The bootstrap interval and sign test describe variation
within this fixed trace; they do not justify a general ecosystem speedup claim.
Model answers are judged against the authenticated trace and retrieval evidence;
generation latency may erase retrieval-only speedups. Host monitoring is sampled rather than hard isolation;
the shared host had no swap. No incorrect answer is counted as a speed win.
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
    parser.add_argument("--zeta-repository", type=Path, required=True)
    parser.add_argument("--model-directory", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--benchmark-code-commit", required=True)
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
    python = args.python.absolute()
    if not python.is_file() or not os.access(python, os.X_OK):
        _log(log_path, "preflight blocked: pinned Python interpreter is not executable")
        raise FileNotFoundError("pinned Python interpreter is not executable")
    if (_run([str(python), "--version"]) != "Python 3.12.3"
            or platform.python_version() != "3.12.3"):
        _log(log_path, "preflight blocked: runner and service Python must both be 3.12.3")
        raise RuntimeError("invoke this runner with the baseline's pinned Python 3.12.3 interpreter")
    focused_tests = _run_focused_tests(output_dir)

    baseline, queries = _load_baseline_queries(baseline_output, baseline_state)
    baseline_settings = _read_private_json(baseline_state / "settings.json")
    baseline_revisions = baseline_settings["revisions"]
    repositories = {
        "framework": args.framework_repository.resolve(strict=True),
        "rag": args.rag_repository.resolve(strict=True),
        "recall": args.recall_repository.resolve(strict=True),
        "mathmesh": args.mathmesh_repository.resolve(strict=True),
        "stability": args.stability_repository.resolve(strict=True),
    }
    _verify_revisions(baseline_revisions, repositories)
    zeta = args.zeta_repository.resolve(strict=True)
    zeta_revision = _revision(zeta)
    if zeta_revision != ZETA_REVISION:
        raise RuntimeError(f"pinned Zeta revision mismatch: {zeta_revision}")
    model_directory = args.model_directory.resolve(strict=True)
    if any(not (model_directory / name).is_file()
           for name in ("config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors")):
        raise FileNotFoundError("verified local SmolLM2 model artifacts are incomplete")
    revisions = {
        **baseline_revisions, "zeta": zeta_revision,
        "model": f"{MODEL_ID}@{MODEL_REVISION}",
    }
    node_modules = args.mathmesh_node_modules.resolve(strict=True)
    if not node_modules.is_dir() or not (node_modules / "tsx" / "package.json").is_file():
        raise FileNotFoundError("locked MathMesh node_modules are unavailable")

    framework = _ensure_framework_source(
        repositories["framework"], baseline_revisions["framework"], state_dir,
    )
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
    resumed_from_progress = progress_path.exists()
    progress = _load_progress(progress_path, progress_key, revisions, baseline_digest)
    progress.setdefault("items", {})
    completed_pairs_before_run = sum(
        bool(item.get("complete")) for item in progress["items"].values()
    )
    if resumed_from_progress:
        _log(
            log_path,
            f"resuming persistent state; previously completed matched pairs: {completed_pairs_before_run}",
        )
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
    attempt_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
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

        monitor = ResourceSampler(state_dir, [pg_pid, math_pid])
        monitor.start()
        model_process, model_log, model_pid, model_url = _start_model_service(
            settings, state_dir, baseline_copy, python, framework, repositories["recall"],
            repositories["rag"], zeta, model_directory, monitor,
        )
        processes.append(model_process)
        logs.append(model_log)
        progress["model_settings"] = {
            "model_id": MODEL_ID, "model_revision": MODEL_REVISION,
            "tokenizer_revision": MODEL_REVISION, "zeta_revision": ZETA_REVISION,
            "precision": "float32", "decode_mode": "cached",
            "max_context_tokens": MODEL_CONTEXT_TOKENS,
            "max_new_tokens": MODEL_NEW_TOKENS,
        }
        _persist_progress(progress_path, progress_key, progress)
        services: dict[str, tuple[int, Any, Any]] = {}
        for mode, data_copy in (("baseline", baseline_copy), ("indexed", indexed_copy)):
            process, log, adapter = _start_rag(
                mode, settings, state_dir, data_copy, python, framework,
                repositories["recall"], repositories["rag"], model_url,
                settings["llm_service_token"], len(queries), monitor,
            )
            processes.append(process)
            logs.append(log)
            services[mode] = process.pid, log, adapter

        for index, query in enumerate(queries):
            _check_capacity(state_dir)
            if monitor.breach:
                raise RuntimeError(monitor.breach)
            action = query["action"]
            pair = _read_progress_item(progress, action)
            pair.update({
                "category": query["category"],
                "distance_actions": query["distance_actions"],
                "distance_kind": query["distance_kind"],
                "query": query["query"],
                "expected": query["expected"],
            })
            _persist_progress(progress_path, progress_key, progress)
            order = (("baseline", "indexed") if index % 2 == 0 else ("indexed", "baseline"))
            for mode in order:
                existing = pair.get(mode, {}).get("result")
                if isinstance(existing, dict) and existing.get("latency_seconds") is not None:
                    continue
                pid, _, adapter = services[mode]
                _execute_side(
                    mode=mode, action=action, query=query, progress=progress, key=progress_key,
                    progress_path=progress_path, state_dir=state_dir, adapter=adapter,
                    mathmesh=mathmesh, mathmesh_url=math_url, mathmesh_token=math_token,
                    service_pid=pid, sampler=monitor, additional_service_pids=(model_pid,),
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
        if math_audit.get("ok") is not True or math_audit.get("checked", 0) < 2 * len(queries):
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
        result["model_settings"] = progress["model_settings"]
        result["resource_summary"] = resource_summary
        result["memory_snapshot_semantic_sha256"] = baseline_digest
        result["memory_snapshot_records"] = record_count
        result["matched_snapshot_copies"] = {
            "baseline": left_digest, "indexed": right_digest,
        }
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
        result["hardware_descriptors"] = {
            "baseline": machine_baseline, "expanded_test": machine_current,
        }
        result["benchmark_run_id"] = RUN_ID
        result["service_log_directory"] = f"service-logs/{attempt_id}"
        result["resumed_from_progress"] = resumed_from_progress
        result["completed_pairs_before_run"] = completed_pairs_before_run
        result["revisions"] = revisions
        result["model_artifact_sha256"] = _sha256_file(model_directory / "model.safetensors")
        result["benchmark_code_commit"] = args.benchmark_code_commit
        result["focused_tests"] = focused_tests
        result["baseline_output_sha256"] = _sha256_file(baseline_output)
        result["queries"] = result["per_query"]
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
    except BaseException as error:
        _log(log_path, f"benchmark interrupted: {type(error).__name__}: {error}")
        raise
    finally:
        if monitor is not None:
            resource_summary = monitor.stop()
            progress["last_resource_summary"] = resource_summary
            _persist_progress(progress_path, progress_key, progress)
            _log(log_path, f"resource summary at interruption: {json.dumps(resource_summary, sort_keys=True)}")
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
        service_log_directory = output_dir / "service-logs" / attempt_id
        service_logs = (
            ("llm-service.log", state_dir / "llm-service.log"),
            ("rag-baseline.log", state_dir / "rag-baseline.log"),
            ("rag-indexed.log", state_dir / "rag-indexed.log"),
        )
        available_logs = [(name, source) for name, source in service_logs if source.is_file()]
        if available_logs:
            service_log_directory.mkdir(mode=0o755, parents=True, exist_ok=True)
            for name, source in available_logs:
                shutil.copyfile(source, service_log_directory / name)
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

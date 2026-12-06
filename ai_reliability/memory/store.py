import hashlib
import hmac
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..errors import IntegrityError, PermissionDenied
from ..db import connect
from ..mathematics import Measurement, changed_fraction, retrieval_metrics, serialized_size
from ..models import Actor, MemoryRecord, to_jsonable


class MemoryStore:
    """SQLite-backed versioned memory with checksummed records.

    Reads remain unrestricted by default. To enforce policy per store instance,
    pass ``authorize_reads=True`` and an ``authorize`` callback, or call
    ``enable_read_authorization()`` on an existing store with a callback.
    The callback must return None on success and raise on denial; read callers
    must supply an Actor. For example, a framework's existing store can enable
    this before exposure, then callers use ``get(key, actor=actor)``. Configure
    its policy to allow ``memory.read`` and authenticate actors at the boundary.
    This is not authentication or protection against direct database access,
    another unprotected store instance, or caller-forged identities/approval.
    """

    def __init__(
        self,
        path: Path | str,
        retention_days: int | None = 90,
        *,
        authorize: Callable[[str, Actor | None, bool], None] | None = None,
        authorize_reads: bool = False,
        checkpoint_authentication_key: bytes | None = None,
    ) -> None:
        if not isinstance(authorize_reads, bool):
            raise ValueError("authorize_reads must be a bool")
        if authorize_reads and not callable(authorize):
            raise ValueError("read authorization requires an authorize callback")
        if checkpoint_authentication_key is not None and (
            not isinstance(checkpoint_authentication_key, bytes) or len(checkpoint_authentication_key) < 32
        ):
            raise ValueError("checkpoint_authentication_key must be at least 32 bytes")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if retention_days is not None and retention_days < 0:
            raise ValueError("retention_days must be non-negative or None")
        self.retention_days = retention_days
        self._authorize = authorize
        self._authorize_reads = authorize_reads
        self._checkpoint_authentication_key = checkpoint_authentication_key
        with self._connect() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS memories (
                    key TEXT NOT NULL, version INTEGER NOT NULL, value TEXT NOT NULL,
                    source TEXT NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL,
                    expires_at TEXT, checksum TEXT NOT NULL,
                    PRIMARY KEY (key, version))"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS checkpoints (
                    name TEXT PRIMARY KEY, payload TEXT NOT NULL, checksum TEXT NOT NULL,
                    created_at TEXT NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL,
                    checksum TEXT NOT NULL DEFAULT '')"""
            )
            columns = {row["name"] for row in db.execute("PRAGMA table_info(sessions)")}
            if "checksum" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN checksum TEXT NOT NULL DEFAULT ''")

    def enable_read_authorization(self) -> None:
        """Enable read checks before making this instance available to callers."""
        if not callable(self._authorize):
            raise ValueError("read authorization requires an authorize callback")
        self._authorize_reads = True

    def _check_read(self, actor: Actor | None, approved: bool) -> None:
        if not self._authorize_reads:
            return
        if not isinstance(actor, Actor) or not isinstance(actor.actor_id, str) or not actor.actor_id.strip():
            raise PermissionDenied("Actor identity is required for memory reads")
        if not callable(self._authorize) or self._authorize("memory.read", actor, approved) is not None:
            raise PermissionDenied("Memory read authorization failed")

    def _connect(self) -> sqlite3.Connection:
        db = connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _checksum(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def put(
        self, key: str, value: str, source: str, *, kind: str = "fact",
        actor: Actor | None = None, approved: bool = False,
    ) -> MemoryRecord:
        if self._authorize:
            self._authorize("memory.write", actor, approved)
        if not key or not source or kind not in {"fact", "inference"}:
            raise ValueError("key/source are required and kind must be 'fact' or 'inference'")
        now = datetime.now(timezone.utc)
        expires = now + timedelta(days=self.retention_days) if self.retention_days is not None else None
        with self._connect() as db:
            row = db.execute("SELECT MAX(version) AS version FROM memories WHERE key = ?", (key,)).fetchone()
            version = int(row["version"] or 0) + 1
            db.execute(
                "INSERT INTO memories VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (key, version, value, source, kind, now.isoformat(),
                 expires.isoformat() if expires else None, self._checksum(value)),
            )
        return MemoryRecord(key, value, source, kind, version, now, expires)

    def put_many(
        self, entries: Sequence[tuple[str, str, str]], *, kind: str = "fact",
        actor: Actor | None = None, approved: bool = False, idempotency_key: str | None = None,
    ) -> list[MemoryRecord]:
        """Atomically append ordered (key, value, source) writes in one transaction.

        Each write is authorized separately. Unlike repeated ``put`` calls, a
        database failure rolls back the entire batch. An idempotency key enables
        safe replay of this database operation, not external side effects.
        """
        if idempotency_key is not None and (
            not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 256
        ):
            raise ValueError("idempotency_key must be a non-empty string of at most 256 characters")
        prepared = []
        for key, value, source in entries:
            if self._authorize:
                self._authorize("memory.write", actor, approved)
            if (not all(isinstance(item, str) for item in (key, value, source))
                    or not key or not source or kind not in {"fact", "inference"}):
                raise ValueError("key/value/source must be strings, key/source are required, and kind must be 'fact' or 'inference'")
            now = datetime.now(timezone.utc)
            expires = now + timedelta(days=self.retention_days) if self.retention_days is not None else None
            prepared.append((key, value, source, now, expires, self._checksum(value)))

        if not prepared:
            if idempotency_key is not None:
                raise ValueError("an idempotent batch must not be empty")
            return []
        results = []
        versions: dict[str, int] = {}
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if idempotency_key is not None:
                payload = {
                    "entries": [(key, value, source) for key, value, source, _, _, _ in prepared],
                    "kind": kind,
                    "retention_days": self.retention_days,
                    "actor": None if actor is None else [actor.actor_id, sorted(actor.roles)],
                }
                digest = self._checksum(json.dumps(payload, sort_keys=True, separators=(",", ":")))
                db.execute(
                    """CREATE TABLE IF NOT EXISTS memory_batches (
                        batch_key TEXT PRIMARY KEY, input_checksum TEXT NOT NULL,
                        records TEXT NOT NULL, records_checksum TEXT NOT NULL)"""
                )
                existing = db.execute(
                    "SELECT input_checksum, records, records_checksum FROM memory_batches WHERE batch_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    if existing["input_checksum"] != digest:
                        raise IntegrityError("idempotency key was already used for a different batch")
                    if self._checksum(digest + existing["records"]) != existing["records_checksum"]:
                        raise IntegrityError("idempotent batch references failed checksum validation")
                    try:
                        references = json.loads(existing["records"])
                    except json.JSONDecodeError as error:
                        raise IntegrityError("idempotent batch references are invalid") from error
                    if not isinstance(references, list) or len(references) != len(prepared):
                        raise IntegrityError("idempotent batch references are invalid")
                    for reference, (key, value, source, _, _, _) in zip(references, prepared):
                        if (not isinstance(reference, list) or len(reference) != 4 or reference[0] != key
                                or type(reference[1]) is not int or reference[1] < 1):
                            raise IntegrityError("idempotent batch reference does not match input")
                        row = db.execute(
                            "SELECT * FROM memories WHERE key = ? AND version = ?", reference[:2]
                        ).fetchone()
                        if (row is None or row["value"] != value or row["source"] != source
                                or row["kind"] != kind or row["created_at"] != reference[2]
                                or row["expires_at"] != reference[3]
                                or self._checksum(row["value"]) != row["checksum"]):
                            raise IntegrityError("idempotent batch record is missing or corrupted")
                        results.append(MemoryRecord(
                            row["key"], row["value"], row["source"], row["kind"], row["version"],
                            datetime.fromisoformat(row["created_at"]),
                            datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None,
                        ))
                    return results
            for key, value, source, now, expires, checksum in prepared:
                if key not in versions:
                    row = db.execute("SELECT MAX(version) AS version FROM memories WHERE key = ?", (key,)).fetchone()
                    versions[key] = int(row["version"] or 0)
                versions[key] += 1
                version = versions[key]
                db.execute(
                    "INSERT INTO memories VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (key, version, value, source, kind, now.isoformat(),
                     expires.isoformat() if expires else None, checksum),
                )
                results.append(MemoryRecord(key, value, source, kind, version, now, expires))
            if idempotency_key is not None:
                references = json.dumps([
                    [record.key, record.version, record.created_at.isoformat(),
                     record.expires_at.isoformat() if record.expires_at else None]
                    for record in results
                ], separators=(",", ":"))
                db.execute(
                    "INSERT INTO memory_batches VALUES (?, ?, ?, ?)",
                    (idempotency_key, digest, references, self._checksum(digest + references)),
                )
        return results

    def get(self, key: str, *, actor: Actor | None = None, approved: bool = False) -> MemoryRecord | None:
        self._check_read(actor, approved)
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM memories WHERE key = ? ORDER BY version DESC LIMIT 1", (key,)
            ).fetchone()
        if row is None:
            return None
        if row["expires_at"] and datetime.fromisoformat(row["expires_at"]) <= datetime.now(timezone.utc):
            return None
        if self._checksum(row["value"]) != row["checksum"]:
            raise IntegrityError(f"Memory {key!r} version {row['version']} failed checksum validation")
        return MemoryRecord(
            row["key"], row["value"], row["source"], row["kind"], row["version"],
            datetime.fromisoformat(row["created_at"]),
            datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None,
        )

    def versions(self, key: str, *, actor: Actor | None = None, approved: bool = False) -> list[MemoryRecord]:
        self._check_read(actor, approved)
        with self._connect() as db:
            rows = db.execute("SELECT * FROM memories WHERE key = ? ORDER BY version", (key,)).fetchall()
        records = []
        for row in rows:
            if self._checksum(row["value"]) != row["checksum"]:
                raise IntegrityError(f"Memory {key!r} version {row['version']} failed checksum validation")
            records.append(MemoryRecord(
                row["key"], row["value"], row["source"], row["kind"], row["version"],
                datetime.fromisoformat(row["created_at"]),
                datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None,
            ))
        return records

    def get_version(
        self, key: str, version: int, *, actor: Actor | None = None, approved: bool = False,
    ) -> MemoryRecord | None:
        """Read one historical version with the same authorization and integrity checks as versions()."""
        self._check_read(actor, approved)
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValueError("version must be a positive integer")
        with self._connect() as db:
            row = db.execute("SELECT * FROM memories WHERE key = ? AND version = ?", (key, version)).fetchone()
        if row is None:
            return None
        if self._checksum(row["value"]) != row["checksum"]:
            raise IntegrityError(f"Memory {key!r} version {version} failed checksum validation")
        return MemoryRecord(
            row["key"], row["value"], row["source"], row["kind"], row["version"],
            datetime.fromisoformat(row["created_at"]),
            datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None,
        )

    def conflicts(self, key: str, *, actor: Actor | None = None, approved: bool = False) -> bool:
        values = {record.value for record in self.versions(key, actor=actor, approved=approved)}
        return len(values) > 1

    def consistency_measurement(
        self, key: str, *, actor: Actor | None = None, approved: bool = False,
    ) -> Measurement | None:
        records = self.versions(key, actor=actor, approved=approved)
        if not records:
            return None
        counts = Counter(record.value for record in records)
        score = max(counts.values()) / len(records)
        return Measurement(
            "memory.version_consistency", score, "fraction", f"memory:{key}",
            "most_frequent_literal_value_versions / total_versions",
            inputs=(("largest_value_count", max(counts.values())), ("version_count", len(records))),
            sample_size=len(records),
        )

    def search(
        self, query: str, *, limit: int = 20, actor: Actor | None = None, approved: bool = False,
    ) -> list[MemoryRecord]:
        self._check_read(actor, approved)
        if limit < 1:
            raise ValueError("limit must be positive")
        with self._connect() as db:
            rows = db.execute(
                """SELECT m.* FROM memories m
                   JOIN (SELECT key, MAX(version) AS version FROM memories GROUP BY key) latest
                   ON m.key=latest.key AND m.version=latest.version
                   WHERE (m.value LIKE ? OR m.key LIKE ?)
                   AND (m.expires_at IS NULL OR m.expires_at > ?)
                   ORDER BY m.created_at DESC LIMIT ?""",
                (f"%{query}%", f"%{query}%", datetime.now(timezone.utc).isoformat(), limit),
            ).fetchall()
        results = []
        for row in rows:
            if self._checksum(row["value"]) != row["checksum"]:
                raise IntegrityError(f"Memory {row['key']!r} version {row['version']} failed checksum validation")
            results.append(MemoryRecord(
                row["key"], row["value"], row["source"], row["kind"], row["version"],
                datetime.fromisoformat(row["created_at"]),
                datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None,
            ))
        return results

    def enable_lexical_search(self, *, actor: Actor | None = None, approved: bool = False) -> None:
        """Create or verify an opt-in SQLite FTS index maintained with memory writes."""
        if self._authorize:
            self._authorize("memory.write", actor, approved)
        names = {
            "memory_search_fts_v1", "memory_search_insert_v1",
            "memory_search_delete_v1", "memory_search_update_v1",
        }
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = {
                row["name"] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE name IN (?, ?, ?, ?)", tuple(sorted(names))
                )
            }
            if existing and existing != names:
                raise IntegrityError("memory lexical search index is incomplete")
            if not existing:
                db.execute(
                    "CREATE VIRTUAL TABLE memory_search_fts_v1 USING "
                    "fts5(value, content='memories', content_rowid='rowid')"
                )
                db.execute(
                    "CREATE TRIGGER memory_search_insert_v1 AFTER INSERT ON memories BEGIN "
                    "INSERT INTO memory_search_fts_v1(rowid, value) VALUES (new.rowid, new.value); END"
                )
                db.execute(
                    "CREATE TRIGGER memory_search_delete_v1 AFTER DELETE ON memories BEGIN "
                    "INSERT INTO memory_search_fts_v1(memory_search_fts_v1, rowid, value) "
                    "VALUES ('delete', old.rowid, old.value); END"
                )
                db.execute(
                    "CREATE TRIGGER memory_search_update_v1 AFTER UPDATE ON memories BEGIN "
                    "INSERT INTO memory_search_fts_v1(memory_search_fts_v1, rowid, value) "
                    "VALUES ('delete', old.rowid, old.value); "
                    "INSERT INTO memory_search_fts_v1(rowid, value) VALUES (new.rowid, new.value); END"
                )
                db.execute("INSERT INTO memory_search_fts_v1(memory_search_fts_v1) VALUES ('rebuild')")
            db.execute(
                "INSERT INTO memory_search_fts_v1(memory_search_fts_v1, rank) "
                "VALUES ('integrity-check', 1)"
            )

    def search_lexical(
        self, terms: Sequence[str], *, limit: int = 20,
        actor: Actor | None = None, approved: bool = False,
    ) -> list[MemoryRecord]:
        """Search current versions by literal terms using the explicitly enabled FTS index."""
        self._check_read(actor, approved)
        if (isinstance(terms, (str, bytes)) or not isinstance(terms, Sequence)
                or not 1 <= len(terms) <= 16
                or any(not isinstance(term, str) or re.fullmatch(r"[A-Za-z0-9]{1,128}", term) is None
                       for term in terms)):
            raise ValueError("terms must contain 1 to 16 ASCII alphanumeric words")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100")
        expression = " OR ".join(f'"{term}"' for term in dict.fromkeys(term.lower() for term in terms))
        with self._connect() as db:
            rows = db.execute(
                """SELECT m.* FROM memory_search_fts_v1
                   JOIN memories m ON m.rowid = memory_search_fts_v1.rowid
                   WHERE memory_search_fts_v1 MATCH ?
                   AND m.version = (SELECT MAX(version) FROM memories WHERE key = m.key)
                   AND (m.expires_at IS NULL OR m.expires_at > ?)
                   ORDER BY bm25(memory_search_fts_v1), m.key LIMIT ?""",
                (expression, datetime.now(timezone.utc).isoformat(), limit),
            ).fetchall()
        results = []
        for row in rows:
            if self._checksum(row["value"]) != row["checksum"]:
                raise IntegrityError(f"Memory {row['key']!r} version {row['version']} failed checksum validation")
            results.append(MemoryRecord(
                row["key"], row["value"], row["source"], row["kind"], row["version"],
                datetime.fromisoformat(row["created_at"]),
                datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None,
            ))
        return results

    def save_session(
        self, session_id: str, state: dict[str, Any], *, actor: Actor | None = None,
        approved: bool = False,
    ) -> None:
        if self._authorize:
            self._authorize("memory.write", actor, approved)
        if not session_id:
            raise ValueError("session_id is required")
        with self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO sessions VALUES (?, ?, ?, ?)",
                (session_id, json.dumps(state, sort_keys=True), datetime.now(timezone.utc).isoformat(),
                 self._checksum(json.dumps(state, sort_keys=True))),
            )

    def load_session(
        self, session_id: str, *, actor: Actor | None = None, approved: bool = False,
    ) -> dict[str, Any] | None:
        self._check_read(actor, approved)
        with self._connect() as db:
            row = db.execute("SELECT payload, checksum FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        if row is None:
            return None
        if self._checksum(row["payload"]) != row["checksum"]:
            raise IntegrityError(f"Session {session_id!r} failed checksum validation")
        return json.loads(row["payload"])

    @staticmethod
    def context_drift(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
        """Report changed keys and a simple changed-key ratio; not semantic drift detection."""
        keys = set(previous) | set(current)
        changed = sorted(
            key for key in keys
            if key not in previous or key not in current or previous[key] != current[key]
        )
        ratio = changed_fraction(previous, current)
        return {
            "changed_keys": changed,
            "ratio": ratio,
            "measurement": Measurement(
                "memory.context_drift", ratio, "fraction", "memory.context_drift",
                "changed_top_level_keys / union_of_keys; empty union = 0",
                inputs=(("changed_keys", len(changed)), ("union_keys", len(keys))),
                sample_size=len(keys),
            ),
        }

    @staticmethod
    def evaluate_retrieval(relevant_keys: set[str], retrieved: list[str]) -> dict[str, float | None]:
        return retrieval_metrics(relevant_keys, retrieved)

    def resource_measurement(
        self, key: str, *, actor: Actor | None = None, approved: bool = False,
    ) -> Measurement | None:
        records = self.versions(key, actor=actor, approved=approved)
        if not records:
            return None
        size = serialized_size(to_jsonable(records))
        return Measurement(
            "memory.logical_serialized_size", float(size), "bytes", f"memory:{key}",
            "UTF-8 bytes of canonical JSON version records; excludes SQLite/index overhead",
            inputs=(("logical_bytes", size), ("version_count", len(records))),
            sample_size=len(records),
        )

    def checkpoint(
        self, name: str, state: dict[str, Any], *, actor: Actor | None = None,
        approved: bool = False,
    ) -> None:
        if self._authorize:
            self._authorize("memory.write", actor, approved)
        payload = json.dumps(state, sort_keys=True, separators=(",", ":"))
        checksum = (self._authenticated_checkpoint(name, payload)
                    if self._checkpoint_authentication_key is not None else self._checksum(payload))
        with self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO checkpoints VALUES (?, ?, ?, ?)",
                (name, payload, checksum, datetime.now(timezone.utc).isoformat()),
            )

    def _authenticated_checkpoint(self, name: str, payload: str) -> str:
        if self._checkpoint_authentication_key is None:
            raise ValueError("checkpoint authentication key is not configured")
        message = b"framework-memory-checkpoint-v1\0" + json.dumps(
            [name, payload], separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        return "hmac-sha256:" + hmac.new(self._checkpoint_authentication_key, message, hashlib.sha256).hexdigest()

    def restore(self, name: str, *, actor: Actor | None = None, approved: bool = False) -> dict[str, Any] | None:
        self._check_read(actor, approved)
        with self._connect() as db:
            row = db.execute("SELECT payload, checksum FROM checkpoints WHERE name = ?", (name,)).fetchone()
        if row is None:
            return None
        expected = (self._authenticated_checkpoint(name, row["payload"])
                    if self._checkpoint_authentication_key is not None else self._checksum(row["payload"]))
        checksum = row["checksum"]
        if not isinstance(checksum, str) or not hmac.compare_digest(expected.encode(), checksum.encode()):
            raise IntegrityError(f"Checkpoint {name!r} failed checksum validation")
        return json.loads(row["payload"])

    def delete(self, key: str, *, actor: Actor | None = None, approved: bool = False) -> int:
        if self._authorize:
            self._authorize("memory.delete", actor, approved)
        with self._connect() as db:
            cursor = db.execute("DELETE FROM memories WHERE key = ?", (key,))
            return cursor.rowcount

    def purge_expired(self) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            cursor = db.execute("DELETE FROM memories WHERE expires_at IS NOT NULL AND expires_at <= ?", (now,))
            return cursor.rowcount

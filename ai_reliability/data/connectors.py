import csv
import ipaddress
import json
import math
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler

from ..db import connect
from ..events import EventBus
from ..models import Event, utc_now

from ..mathematics import Measurement, Uncertainty, estimate_proportion, quality_fraction


@dataclass(frozen=True)
class ValidationReport:
    accepted: tuple[dict[str, Any], ...]
    quarantined: tuple[dict[str, Any], ...]
    issues: tuple[str, ...] = ()
    provenance: str = "local"
    quality: Measurement | None = None
    quality_uncertainty: Uncertainty | None = None


class CSVConnector:
    def read(self, path: Path | str) -> list[dict[str, str]]:
        with Path(path).open("r", encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))


class JSONConnector:
    def read(self, path: Path | str) -> list[dict[str, Any]]:
        with Path(path).open("r", encoding="utf-8") as stream:
            value = json.load(stream)
        if isinstance(value, dict):
            return [value]
        if isinstance(value, list) and all(isinstance(item, dict) for item in value):
            return value
        raise ValueError("JSON input must be an object or a list of objects")


class SQLiteConnector:
    """Read bounded result sets from a local SQLite database without write access."""

    def __init__(
        self,
        path: Path | str,
        *,
        max_rows: int = 10_000,
        max_vm_steps: int = 10_000_000,
        timeout_seconds: float = 5.0,
    ) -> None:
        if not isinstance(max_rows, int) or isinstance(max_rows, bool) or max_rows < 1:
            raise ValueError("max_rows must be a positive integer")
        if (
            not isinstance(max_vm_steps, int)
            or isinstance(max_vm_steps, bool)
            or max_vm_steps < 1
        ):
            raise ValueError("max_vm_steps must be a positive integer")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        self.path = Path(path)
        self.max_rows = max_rows
        self.max_vm_steps = max_vm_steps
        self.timeout_seconds = timeout_seconds

    def read(
        self,
        query: str,
        parameters: Sequence[Any] | Mapping[str, Any] = (),
    ) -> list[dict[str, Any]]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty SQL statement")
        database_uri = f"{self.path.resolve().as_uri()}?mode=ro"
        remaining_steps = [self.max_vm_steps]
        with connect(database_uri, uri=True, timeout=self.timeout_seconds) as database:
            database.row_factory = sqlite3.Row
            database.execute("PRAGMA query_only = ON")
            database.set_authorizer(self._authorize_read)

            def enforce_vm_limit() -> int:
                remaining_steps[0] -= 1000
                return int(remaining_steps[0] < 0)

            database.set_progress_handler(enforce_vm_limit, 1000)
            cursor = database.execute(query, parameters)
            if cursor.description is None:
                raise ValueError("query must return rows")
            rows = cursor.fetchmany(self.max_rows + 1)
            if len(rows) > self.max_rows:
                raise ValueError(f"query result exceeds the {self.max_rows}-row limit")
            return [dict(row) for row in rows]

    @staticmethod
    def _authorize_read(action: int, argument1: str | None, argument2: str | None,
                        database: str | None, trigger: str | None) -> int:
        del argument1, database, trigger
        allowed = {
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_READ,
            sqlite3.SQLITE_FUNCTION,
            getattr(sqlite3, "SQLITE_RECURSIVE", -1),
        }
        if action == sqlite3.SQLITE_FUNCTION and (argument2 or "").lower() in {
            "load_extension",
            "readfile",
            "writefile",
        }:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY


class TextDocumentConnector:
    """Read bounded UTF-8 plain-text documents with source metadata."""

    SUPPORTED_SUFFIXES = frozenset({".txt", ".md", ".rst"})

    def __init__(self, *, max_bytes: int = 1_000_000) -> None:
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer")
        self.max_bytes = max_bytes

    def read(self, path: Path | str) -> dict[str, Any]:
        target = Path(path).resolve(strict=True)
        if target.suffix.lower() not in self.SUPPORTED_SUFFIXES:
            raise ValueError(f"unsupported document type: {target.suffix or '(none)'}")
        if target.stat().st_size > self.max_bytes:
            raise ValueError(f"document exceeds the {self.max_bytes}-byte limit")
        with target.open("rb") as stream:
            raw_content = stream.read(self.max_bytes + 1)
        if len(raw_content) > self.max_bytes:
            raise ValueError(f"document exceeds the {self.max_bytes}-byte limit")
        content = raw_content.decode("utf-8")
        size_bytes = len(raw_content)
        return {
            "content": content,
            "source": str(target),
            "media_type": "text/markdown" if target.suffix.lower() == ".md" else "text/plain",
            "size_bytes": size_bytes,
            "encoding": "utf-8",
        }


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class JSONAPIConnector:
    """Fetch JSON over HTTPS from explicitly allow-listed API origins."""

    def __init__(
        self,
        allowed_origins: Iterable[str],
        *,
        headers: Mapping[str, str] | None = None,
        timeout_seconds: float = 5.0,
        max_bytes: int = 2_000_000,
    ) -> None:
        if isinstance(allowed_origins, str):
            raise ValueError("allowed_origins must be an iterable of host[:port] values")
        raw_origins = tuple(allowed_origins)
        if any(not isinstance(origin, str) for origin in raw_origins):
            raise ValueError("allowed_origins values must be strings")
        origins = frozenset(origin.strip().lower() for origin in raw_origins)
        if not origins or any(
            not origin or any(character in origin for character in "/@?#")
            for origin in origins
        ):
            raise ValueError("allowed_origins must contain host[:port] values")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer")
        safe_headers = dict(headers or {})
        forbidden = {"host", "content-length", "transfer-encoding", "connection"}
        if any(not isinstance(key, str) or key.lower() in forbidden for key in safe_headers):
            raise ValueError("headers contain an invalid or transport-controlled field")
        if any(not isinstance(value, str) for value in safe_headers.values()):
            raise ValueError("header values must be strings")
        self.allowed_origins = origins
        self.headers = safe_headers
        self.timeout_seconds = timeout_seconds
        self.max_bytes = max_bytes
        self._opener = urllib.request.build_opener(_NoRedirectHandler)

    def read_json(
        self,
        url: str,
        query: Mapping[str, str | int | float] | None = None,
    ) -> list[dict[str, Any]]:
        parts = urlsplit(url)
        if (
            parts.scheme not in {"https", "http"}
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.fragment
        ):
            raise ValueError("API URL must use HTTPS and must not include user information")
        if parts.scheme == "http" and not self._is_loopback(parts.hostname):
            raise ValueError("unencrypted HTTP is allowed only for loopback API hosts")
        origin = self._origin(parts)
        if origin not in self.allowed_origins:
            raise PermissionError(f"API origin {origin!r} is not allow-listed")
        if query:
            separator = "&" if parts.query else ""
            encoded = urllib.parse.urlencode(query)
            url = urllib.parse.urlunsplit(
                (parts.scheme, parts.netloc, parts.path, parts.query + separator + encoded, "")
            )
        request = urllib.request.Request(url, headers=self.headers, method="GET")
        try:
            with self._opener.open(request, timeout=self.timeout_seconds) as response:
                if response.status != 200:
                    raise RuntimeError(f"API returned HTTP {response.status}")
                body = response.read(self.max_bytes + 1)
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"API returned HTTP {error.code}") from error
        except (urllib.error.URLError, TimeoutError) as error:
            reason = error.reason if isinstance(error, urllib.error.URLError) else error
            raise RuntimeError(f"API request failed: {reason}") from error
        if len(body) > self.max_bytes:
            raise ValueError(f"API response exceeds the {self.max_bytes}-byte limit")
        value = json.loads(body.decode("utf-8"))
        if isinstance(value, dict):
            return [value]
        if isinstance(value, list) and all(isinstance(item, dict) for item in value):
            return value
        raise ValueError("API JSON must be an object or a list of objects")

    @staticmethod
    def _origin(parts: urllib.parse.SplitResult) -> str:
        hostname = (parts.hostname or "").lower()
        host = f"[{hostname}]" if ":" in hostname else hostname
        return f"{host}:{parts.port}" if parts.port else host

    @staticmethod
    def _is_loopback(hostname: str) -> bool:
        if hostname.lower() == "localhost":
            return True
        try:
            return ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            return False


class EventConnector:
    """Validate event records, preserve source metadata, and publish to an EventBus."""

    def read(self, records: Iterable[Mapping[str, Any]], *, source: str) -> list[Event]:
        if not isinstance(source, str) or not source:
            raise ValueError("event source is required")
        events: list[Event] = []
        for index, record in enumerate(records):
            name = record.get("name")
            payload = record.get("payload", {})
            if not isinstance(name, str) or not name:
                raise ValueError(f"event record {index}: name is required")
            if not isinstance(payload, Mapping):
                raise ValueError(f"event record {index}: payload must be an object")
            occurred_at = record.get("occurred_at")
            if occurred_at is None:
                timestamp = utc_now()
            elif isinstance(occurred_at, datetime):
                timestamp = occurred_at
            elif isinstance(occurred_at, str):
                timestamp = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
            else:
                raise ValueError(f"event record {index}: occurred_at must be a timestamp")
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError(f"event record {index}: occurred_at must include a timezone")
            event_id = record.get("event_id")
            task_id = record.get("task_id")
            trace_id = record.get("trace_id")
            if event_id is not None and (not isinstance(event_id, str) or not event_id):
                raise ValueError(f"event record {index}: event_id must be a non-empty string")
            if task_id is not None and not isinstance(task_id, str):
                raise ValueError(f"event record {index}: task_id must be a string")
            if trace_id is not None and not isinstance(trace_id, str):
                raise ValueError(f"event record {index}: trace_id must be a string")
            event_args = {
                "occurred_at": timestamp,
                "task_id": task_id,
                "trace_id": trace_id,
                "source": source,
            }
            if event_id is not None:
                event_args["event_id"] = event_id
            events.append(Event(name, dict(payload), **event_args))
        return events

    def publish(
        self, records: Iterable[Mapping[str, Any]], *, source: str, event_bus: EventBus
    ) -> int:
        events = self.read(records, source=source)
        for event in events:
            event_bus.publish(event)
        return len(events)

@dataclass
class RecordValidator:
    schema: dict[str, type]
    required: frozenset[str] = frozenset()
    unique_by: str | None = None
    freshness_field: str | None = None
    max_age_seconds: float | None = None
    _seen: dict[str, dict[str, Any]] = field(default_factory=dict, init=False)

    def validate(self, records: Iterable[dict[str, Any]], *, provenance: str = "local") -> ValidationReport:
        self._seen.clear()
        accepted: list[dict[str, Any]] = []
        quarantined: list[dict[str, Any]] = []
        issues: list[str] = []
        now = datetime.now(timezone.utc)
        for index, record in enumerate(records):
            problem = None
            missing = self.required - record.keys()
            if missing:
                problem = f"record {index}: missing required fields {sorted(missing)}"
            else:
                for key, expected in self.schema.items():
                    if key in record and not isinstance(record[key], expected):
                        problem = f"record {index}: field {key!r} must be {expected.__name__}"
                        break
            if problem is None and self.freshness_field and self.max_age_seconds is not None:
                raw = record.get(self.freshness_field)
                try:
                    timestamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    if timestamp.tzinfo is None:
                        timestamp = timestamp.replace(tzinfo=timezone.utc)
                    if (now - timestamp).total_seconds() > self.max_age_seconds:
                        problem = f"record {index}: {self.freshness_field!r} is stale"
                except (TypeError, ValueError):
                    problem = f"record {index}: {self.freshness_field!r} is not a valid timestamp"
            if problem is None and self.unique_by and self.unique_by in record:
                identity = str(record[self.unique_by])
                previous = self._seen.get(identity)
                if previous is not None:
                    problem = (
                        f"record {index}: duplicate {self.unique_by!r}"
                        if previous == record else f"record {index}: conflicting {self.unique_by!r} record"
                    )
                else:
                    self._seen[identity] = dict(record)
            if problem is None:
                accepted.append(dict(record))
            else:
                quarantined.append(dict(record))
                issues.append(problem)
        score = quality_fraction(len(accepted), len(accepted) + len(quarantined))
        total = len(accepted) + len(quarantined)
        measurement = Measurement(
            "data.validation_quality", score, "fraction", provenance,
            "accepted_records / examined_records",
            inputs=(("accepted_records", len(accepted)), ("examined_records", total)),
            confidence=0.95 if total else None,
            sample_size=total,
        ) if score is not None else None
        uncertainty = estimate_proportion(len(accepted), total) if total else None
        return ValidationReport(
            tuple(accepted), tuple(quarantined), tuple(issues), provenance, measurement, uncertainty
        )

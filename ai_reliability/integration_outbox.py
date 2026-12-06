"""Authenticated durable intents for idempotent integration audit delivery."""

import hashlib
import hmac
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping
from uuid import UUID

from .errors import IntegrityError


def _encoded(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class IntegrationOutbox:
    """Persist signed requests before delivery to an explicitly idempotent sink.

    The HMAC detects modifications when the external key is supplied. Restoring
    a whole older database cannot be detected without an independent anchor.
    """

    def __init__(self, path: Path | str, authentication_key: bytes) -> None:
        if not isinstance(authentication_key, bytes) or len(authentication_key) < 32:
            raise ValueError("authentication_key must be at least 32 bytes")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._key = authentication_key
        with closing(self._connect()) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS integration_outbox "
                "(event_id TEXT PRIMARY KEY, payload TEXT NOT NULL, receipt TEXT, tag TEXT NOT NULL)"
            )
            db.commit()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=30)

    def _tag(self, event_id: str, payload: str, receipt: str | None) -> str:
        message = b"framework-integration-outbox-v1\0" + _encoded([event_id, payload, receipt]).encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

    def _verified(self, event_id: str, row: tuple[str, str | None, str]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        payload, receipt, tag = row
        if (not isinstance(payload, str) or (receipt is not None and not isinstance(receipt, str))
                or not isinstance(tag, str)
                or not hmac.compare_digest(self._tag(event_id, payload, receipt).encode(), tag.encode())):
            raise IntegrityError(f"Integration event {event_id!r} failed authentication")
        value = json.loads(payload)
        result = json.loads(receipt) if receipt is not None else None
        if not isinstance(value, dict) or not isinstance(value.get("event"), dict) \
                or value["event"].get("event_id") != event_id or not isinstance(value.get("details"), str) \
                or (result is not None and not isinstance(result, dict)):
            raise IntegrityError(f"Integration event {event_id!r} has invalid content")
        return value, result

    def enqueue(self, event: Mapping[str, Any], details: str) -> None:
        if not isinstance(event, Mapping) or not isinstance(details, str):
            raise ValueError("event and details are required")
        event_id = event.get("event_id")
        try:
            if not isinstance(event_id, str) or str(UUID(event_id)) != event_id:
                raise ValueError
        except ValueError:
            raise ValueError("event_id must be a canonical UUID") from None
        payload = _encoded({"event": dict(event), "details": details})
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT payload, receipt, tag FROM integration_outbox WHERE event_id=?", (event_id,)
            ).fetchone()
            if row is None:
                db.execute("INSERT INTO integration_outbox VALUES (?, ?, NULL, ?)",
                           (event_id, payload, self._tag(event_id, payload, None)))
            else:
                self._verified(event_id, row)
                if row[0] != payload:
                    raise IntegrityError("integration event ID is already bound to different content")
            db.commit()

    def get(self, event_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT payload, receipt, tag FROM integration_outbox WHERE event_id=?", (event_id,)
            ).fetchone()
        if row is None:
            return None
        payload, receipt = self._verified(event_id, row)
        return {**payload, "receipt": receipt}

    def entries(self) -> Iterator[dict[str, Any]]:
        with closing(self._connect()) as db:
            for event_id, payload, receipt, tag in db.execute(
                "SELECT event_id, payload, receipt, tag FROM integration_outbox ORDER BY event_id"
            ):
                value, result = self._verified(event_id, (payload, receipt, tag))
                yield {**value, "receipt": result}

    def entries_by_receipt_sequence(self) -> Iterator[dict[str, Any]]:
        """Read authenticated entries in receipt order for audit reconciliation."""
        with closing(self._connect()) as db:
            for event_id, payload, receipt, tag in db.execute(
                "SELECT event_id, payload, receipt, tag FROM integration_outbox "
                "ORDER BY json_extract(receipt, '$.seq'), event_id"
            ):
                value, result = self._verified(event_id, (payload, receipt, tag))
                yield {**value, "receipt": result}

    def deliver(
        self, event_id: str, send: Callable[[Mapping[str, Any], str], dict[str, Any]],
    ) -> dict[str, Any]:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT payload, receipt, tag FROM integration_outbox WHERE event_id=?", (event_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"Integration event {event_id!r} is not in the outbox")
        payload, receipt = self._verified(event_id, row)
        if receipt is not None:
            return receipt
        response = send(payload["event"], payload["details"])
        body = response.get("response") if isinstance(response, dict) and response.get("status") == "PASS" else None
        if (not isinstance(body, dict) or body.get("ok") is not True
                or body.get("protocol") != "mathmesh-integration-audit-v1"
                or body.get("event_id") != event_id or type(body.get("seq")) is not int or body["seq"] < 1
                or not isinstance(body.get("rowHash"), str)
                or re.fullmatch(r"[0-9a-f]{64}", body["rowHash"]) is None
                or type(body.get("replayed")) is not bool):
            raise IntegrityError("integration sink returned an invalid audit receipt")
        receipt = {"event_id": event_id, "seq": body["seq"], "row_hash": body["rowHash"]}
        encoded_receipt = _encoded(receipt)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT payload, receipt, tag FROM integration_outbox WHERE event_id=?", (event_id,)
            ).fetchone()
            if current is None:
                raise IntegrityError("integration event disappeared before receipt persistence")
            _, existing_receipt = self._verified(event_id, current)
            if current[0] != row[0] or (existing_receipt is not None and existing_receipt != receipt):
                raise IntegrityError("integration event or receipt changed during delivery")
            if existing_receipt is None:
                db.execute("UPDATE integration_outbox SET receipt=?, tag=? WHERE event_id=?",
                           (encoded_receipt, self._tag(event_id, current[0], encoded_receipt), event_id))
            db.commit()
        return receipt

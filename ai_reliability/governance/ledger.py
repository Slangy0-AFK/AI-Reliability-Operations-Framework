import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..db import connect
from ..mathematics import Measurement, risk_score


class GovernanceLedger:
    CATEGORIES = frozenset({
        "system_owner", "workflow_owner", "approval", "risk", "incident",
        "deployment_approval", "change",
    })

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with connect(self.path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS governance (
                record_id TEXT PRIMARY KEY, category TEXT NOT NULL, owner TEXT NOT NULL,
                payload TEXT NOT NULL, created_at TEXT NOT NULL)""")

    def record(self, category: str, owner: str, payload: dict[str, Any]) -> str:
        if category not in self.CATEGORIES:
            raise ValueError(f"Unknown governance category: {category}")
        if not owner:
            raise ValueError("owner is required")
        record_payload = dict(payload)
        if category == "risk" and {"likelihood", "impact"} <= record_payload.keys():
            likelihood = float(record_payload["likelihood"])
            impact = float(record_payload["impact"])
            record_payload["score"] = risk_score(likelihood, impact)
        record_id = str(uuid4())
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO governance VALUES (?, ?, ?, ?, ?)",
                (record_id, category, owner, json.dumps(record_payload, sort_keys=True),
                 datetime.now(timezone.utc).isoformat()),
            )
        return record_id

    def report(self) -> list[dict[str, Any]]:
        with connect(self.path) as db:
            rows = db.execute(
                "SELECT record_id, category, owner, payload, created_at FROM governance ORDER BY created_at"
            ).fetchall()
        return [
            {"record_id": row[0], "category": row[1], "owner": row[2],
             "payload": json.loads(row[3]), "created_at": row[4]}
            for row in rows
        ]

    @staticmethod
    def risk_measurement(likelihood: float, impact: float) -> Measurement:
        score = risk_score(likelihood, impact)
        return Measurement(
            "governance.risk_score", score, "normalized_score", "GovernanceLedger",
            "likelihood * impact; reporting only and not an automated decision",
            inputs=(("likelihood", likelihood), ("impact", impact)),
        )

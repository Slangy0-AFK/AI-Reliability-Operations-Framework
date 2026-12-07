import json
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from ai_reliability.data import (
    EventConnector,
    JSONAPIConnector,
    RecordValidator,
    SQLiteConnector,
    TextDocumentConnector,
)
from ai_reliability.events import EventBus


class APIHandler(BaseHTTPRequestHandler):
    observed_authorization = None

    def do_GET(self):
        type(self).observed_authorization = self.headers.get("Authorization")
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "https://example.invalid/")
            self.end_headers()
            return
        body = json.dumps([{"id": 1, "value": "ok"}]).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


class DataConnectorTests(unittest.TestCase):
    def test_sqlite_connector_is_read_only_bounded_and_parameterized(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "records.db"
            with sqlite3.connect(path) as database:
                database.execute("CREATE TABLE records (id INTEGER, value TEXT)")
                database.executemany(
                    "INSERT INTO records VALUES (?, ?)",
                    [(1, "one"), (2, "two")],
                )

            connector = SQLiteConnector(path, max_rows=1)
            self.assertEqual(
                [{"id": 2, "value": "two"}],
                connector.read("SELECT id, value FROM records WHERE id = ?", (2,)),
            )
            with self.assertRaises(ValueError):
                connector.read("SELECT id FROM records")
            with self.assertRaises(sqlite3.DatabaseError):
                connector.read("UPDATE records SET value = 'changed'")
            with self.assertRaises(sqlite3.DatabaseError):
                connector.read("SELECT load_extension('untrusted')")
            with sqlite3.connect(path) as database:
                self.assertEqual("one", database.execute(
                    "SELECT value FROM records WHERE id = 1"
                ).fetchone()[0])

    def test_sqlite_connector_does_not_create_missing_databases(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.db"
            with self.assertRaises(sqlite3.OperationalError):
                SQLiteConnector(path).read("SELECT 1")
            self.assertFalse(path.exists())

    def test_text_documents_are_size_limited_and_attributed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "guide.md"
            path.write_text("# guide\n", encoding="utf-8")
            document = TextDocumentConnector(max_bytes=32).read(path)
            self.assertEqual("# guide\n", document["content"])
            self.assertEqual(str(path.resolve()), document["source"])
            self.assertEqual("text/markdown", document["media_type"])
            with self.assertRaises(ValueError):
                TextDocumentConnector(max_bytes=3).read(path)
            binary = Path(directory) / "data.pdf"
            binary.write_bytes(b"not a supported document")
            with self.assertRaises(ValueError):
                TextDocumentConnector().read(binary)

    def test_api_connector_uses_allowlist_no_redirects_and_optional_headers(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), APIHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        origin = f"127.0.0.1:{server.server_port}"
        connector = JSONAPIConnector(
            {origin},
            headers={"Authorization": "Bearer test-only"},
        )

        self.assertEqual(
            [{"id": 1, "value": "ok"}],
            connector.read_json(f"http://{origin}/records", {"active": 1}),
        )
        self.assertEqual("Bearer test-only", APIHandler.observed_authorization)
        with self.assertRaises(PermissionError):
            connector.read_json("https://example.com/data")
        with self.assertRaises(ValueError):
            connector.read_json("http://example.com/data")
        with self.assertRaises(RuntimeError) as error:
            connector.read_json(f"http://{origin}/redirect")
        error.exception.__cause__.close()

    def test_event_connector_validates_and_preserves_source(self):
        connector = EventConnector()
        bus = EventBus()
        received = []
        bus.subscribe("task.finished", received.append)
        count = connector.publish(
            [{
                "name": "task.finished",
                "payload": {"state": "ok"},
                "occurred_at": datetime.now(timezone.utc).isoformat(),
                "task_id": "task-1",
            }],
            source="import:events.json",
            event_bus=bus,
        )
        self.assertEqual(1, count)
        self.assertEqual("import:events.json", received[0].source)
        self.assertEqual("task-1", received[0].task_id)
        with self.assertRaises(ValueError):
            connector.read([{"name": "bad", "occurred_at": "2026-01-01T00:00:00"}],
                           source="import")

    def test_record_validation_duplicate_scope_is_per_batch(self):
        validator = RecordValidator({"id": int}, frozenset({"id"}), unique_by="id")
        self.assertEqual(1, len(validator.validate([{"id": 1}]).accepted))
        next_batch = validator.validate([{"id": 1}])
        self.assertEqual(1, len(next_batch.accepted))
        self.assertEqual((), next_batch.issues)


if __name__ == "__main__":
    unittest.main()

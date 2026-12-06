import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from ai_reliability.errors import IntegrityError
from ai_reliability.integration_outbox import IntegrationOutbox

EVENT_ID = "3da84fb4-124b-4bd0-84bb-d9a1326c4592"


class IntegrationOutboxTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "outbox.sqlite3"
        self.key = b"x" * 32
        self.outbox = IntegrationOutbox(self.path, self.key)
        self.event = {"event_id": EVENT_ID, "action": "test"}

    def test_delivery_failure_retains_intent_and_ack_is_reused(self):
        self.outbox.enqueue(self.event, "data")
        with self.assertRaises(RuntimeError):
            self.outbox.deliver(EVENT_ID, Mock(side_effect=RuntimeError("disconnected")))
        replay = IntegrationOutbox(self.path, self.key)
        sender = Mock(return_value={
            "status": "PASS", "response": {
                "ok": True, "protocol": "mathmesh-integration-audit-v1", "event_id": EVENT_ID,
                "seq": 1, "rowHash": "b" * 64, "replayed": True,
            },
        })
        receipt = replay.deliver(EVENT_ID, sender)
        self.assertEqual(receipt["seq"], 1)
        self.assertEqual(replay.deliver(EVENT_ID, sender), receipt)
        sender.assert_called_once_with(self.event, "data")
        with self.assertRaises(IntegrityError):
            replay.enqueue(self.event, "different")

    def test_authentication_and_malformed_receipt_fail_closed(self):
        self.outbox.enqueue(self.event, "data")
        with self.assertRaises(IntegrityError):
            IntegrationOutbox(self.path, b"z" * 32).deliver(EVENT_ID, Mock())
        with self.assertRaises(IntegrityError):
            self.outbox.deliver(EVENT_ID, Mock(return_value={"status": "PASS", "response": {}}))
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE integration_outbox SET payload='{}' WHERE event_id=?", (EVENT_ID,))
        with self.assertRaises(IntegrityError):
            self.outbox.deliver(EVENT_ID, Mock())


if __name__ == "__main__":
    unittest.main()

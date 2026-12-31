"""Tests for anchored proof: anchor chains and stack attestation."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from anchor import AnchorChain, verify
from attestation import StackAttestation

MANIFEST = {
    "stack": "GateGard",
    "components": {"promptgate": "1.0", "paradoxgate": "1.0",
                   "citationgate": "1.2"},
    "operator": "Slangy0-AFK",
}


class TestAnchorChain(unittest.TestCase):
    def test_chain_of_three_verifies(self):
        chain = AnchorChain()
        chain.append("head-aaa")
        chain.append("head-bbb")
        chain.append("head-ccc")
        self.assertEqual([a["seq"] for a in chain.anchors], [0, 1, 2])
        self.assertEqual(chain.anchors[0]["prev_anchor_hash"], "0" * 64)
        self.assertTrue(verify(chain.anchors))

    def test_mutated_chain_head_fails_verify(self):
        chain = AnchorChain()
        chain.append("head-aaa")
        chain.append("head-bbb")
        chain.append("head-ccc")
        tampered = [dict(a) for a in chain.anchors]
        tampered[1]["chain_head"] = "head-EDITED"
        self.assertFalse(verify(tampered))


class TestStackAttestation(unittest.TestCase):
    def test_verify_right_manifest_and_secret(self):
        att = StackAttestation(b"operator-secret")
        response = att.respond(MANIFEST, "nonce-123")
        self.assertTrue(att.verify(MANIFEST, "nonce-123", response))

    def test_changed_manifest_fails(self):
        att = StackAttestation(b"operator-secret")
        response = att.respond(MANIFEST, "nonce-123")
        changed = dict(MANIFEST, components={"promptgate": "9.9"})
        self.assertFalse(att.verify(changed, "nonce-123", response))

    def test_different_secret_fails(self):
        att = StackAttestation(b"operator-secret")
        response = att.respond(MANIFEST, "nonce-123")
        other = StackAttestation(b"somebody-elses-secret")
        self.assertFalse(other.verify(MANIFEST, "nonce-123", response))


if __name__ == "__main__":
    unittest.main()

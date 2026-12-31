"""Exported anchors for a hash-chained proof log.

A gate's audit log is a hash chain inside one system. An anchor takes
the chain's current head and folds it into a second, small chain of
its own:

    anchor_hash = sha256(prev_anchor_hash + "|" + chain_head)

with the genesis prev_anchor_hash = "0" * 64. The anchor list can be
exported and handed to anyone; verify() recomputes it from scratch.
If the underlying log is later edited, its head changes and no longer
matches the anchored head; if an anchor entry itself is edited, the
recompute breaks at that entry.

Stdlib only. No network.
"""

import hashlib

GENESIS_PREV = "0" * 64


def _anchor_hash(prev_anchor_hash: str, chain_head: str) -> str:
    return hashlib.sha256(
        (prev_anchor_hash + "|" + chain_head).encode()
    ).hexdigest()


class AnchorChain:
    """Append-only list of anchors over successive chain heads."""

    def __init__(self):
        self.anchors = []

    def append(self, chain_head: str) -> dict:
        """Anchor `chain_head` as the next entry; returns the anchor."""
        prev = self.anchors[-1]["anchor_hash"] if self.anchors else GENESIS_PREV
        anchor = {
            "seq": len(self.anchors),
            "chain_head": chain_head,
            "prev_anchor_hash": prev,
            "anchor_hash": _anchor_hash(prev, chain_head),
        }
        self.anchors.append(anchor)
        return anchor


def verify(anchors: list) -> bool:
    """Recompute an exported anchor list; True iff every entry checks out."""
    prev = GENESIS_PREV
    for expected_seq, anchor in enumerate(anchors):
        if anchor.get("seq") != expected_seq:
            return False
        if anchor.get("prev_anchor_hash") != prev:
            return False
        if anchor.get("anchor_hash") != _anchor_hash(prev, anchor.get("chain_head", "")):
            return False
        prev = anchor["anchor_hash"]
    return True

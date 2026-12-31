# Anchored Proof

Two small tools for taking a gate stack's evidence outside the system
that produced it. Standard library only.

## Exported anchors (`anchor.py`)

A gate's audit log is a hash chain: each entry commits to the one
before it. An anchor takes the chain's current head and folds it into
a second, small chain:

    anchor_hash = sha256(prev_anchor_hash + "|" + chain_head)

The anchor list can be exported as plain data and handed to anyone.

**What an anchor proves:** that a specific chain head existed at the
time it was anchored, and that the exported anchor chain still
recomputes — no entry was edited, reordered, or dropped afterwards.
If the underlying log is later changed, its head changes and no
longer matches the anchored head.

**What it does not prove:** that the log's contents were true, only
that they are unchanged since anchoring. And an anchor kept only by
the operator proves nothing to a skeptic by itself — publishing the
anchor hashes somewhere the operator cannot later rewrite (a public
timestamp, a third-party log, another party's records) is the
operator's step. This module makes the anchor; where it is published
is a deployment choice.

## Stack attestation (`attestation.py`)

A stack manifest is a dict describing a running stack: components,
versions, configuration. Its fingerprint is the sha256 of its
canonical JSON. The operator holds a secret key. Challenged with a
nonce, the responder answers with an HMAC over the nonce and the
manifest fingerprint.

**What attestation proves:** that the responder holds the operator's
key, and that the response commits to this exact manifest — change
one field and the valid response changes. It lets a challenger who
trusts the operator's key confirm "the stack answering me claims
precisely this configuration, and the answer came from the key
holder."

**What it does not prove:** that the manifest is honest. A responder
can attest a manifest that does not match what is actually running;
attestation binds a claim to a key, it does not inspect the machine.
Checking that the claimed stack is the running stack still requires
testing the stack's behavior — which is what the test kit and the
benchmark are for.

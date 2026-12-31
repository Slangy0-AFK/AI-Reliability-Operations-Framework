"""Stack attestation: prove a responder runs a claimed stack manifest.

An operator holds a secret key. A stack manifest is a dict describing
the stack (component names, versions, configuration — whatever the
operator declares). Its fingerprint is the sha256 of the manifest's
canonical JSON. To answer a challenger's nonce, the responder returns

    HMAC-SHA256(secret, nonce + "|" + fingerprint)

A challenger who knows the manifest and has a verification channel to
the operator can check the response: it verifies only for that exact
manifest and that operator's key. Change one field of the manifest
and the fingerprint — and therefore the valid response — changes.

Stdlib only. No network.
"""

import hashlib
import hmac
import json


class StackAttestation:
    """HMAC attestation over a stack manifest, keyed by an operator secret."""

    def __init__(self, secret: bytes):
        if not isinstance(secret, (bytes, bytearray)) or not secret:
            raise ValueError("secret must be non-empty bytes")
        self._secret = bytes(secret)

    def manifest_fingerprint(self, manifest: dict) -> str:
        """sha256 of the manifest's canonical (sorted-key) JSON."""
        canonical = json.dumps(manifest, sort_keys=True)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def respond(self, manifest: dict, nonce: str) -> str:
        """Answer a challenge nonce for `manifest`."""
        message = (nonce + "|" + self.manifest_fingerprint(manifest)).encode()
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()

    def verify(self, manifest: dict, nonce: str, response: str) -> bool:
        """True iff `response` is this key's answer for manifest + nonce."""
        return hmac.compare_digest(self.respond(manifest, nonce), response)

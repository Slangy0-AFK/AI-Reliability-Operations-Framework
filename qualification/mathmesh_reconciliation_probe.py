#!/usr/bin/env python3
"""Reconcile a deliberately lost response from an actual disposable MathMesh service."""

import argparse
import json
import sys
from http.client import RemoteDisconnected
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen

from live_services import _environment, _request, isolated_mathmesh


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mathmesh-repository", type=Path, required=True)
    parser.add_argument("--recall-repository", type=Path, required=True)
    parser.add_argument("--node-modules", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.recall_repository.resolve(strict=True)))
    from adapters.mathmesh_adapter import AuditOutcomeUnknown, MathMeshAdapter

    def lose_response(request, timeout):
        with urlopen(request, timeout=timeout) as response:
            response.read()
        raise RemoteDisconnected("controlled loss after the service response")

    with isolated_mathmesh(args.mathmesh_repository.resolve(strict=True),
                           args.node_modules.resolve(strict=True)) as service:
        environment = {
            "RECALL_MATHMESH_BASE_URL": service["base"],
            "RECALL_MATHMESH_ADMIN_TOKEN": service["token"],
            "RECALL_ALLOW_REMOTE_AUDIT_WRITES": "1",
        }
        adapter = MathMeshAdapter(None)
        with _environment(environment):
            with patch("adapters.mathmesh_adapter.urlopen", side_effect=lose_response):
                try:
                    adapter.record_observation("recovery_probe", "qualification-live-recovery", "synthetic")
                except AuditOutcomeUnknown as error:
                    receipt = error.receipt
                else:
                    raise RuntimeError("controlled response loss was not detected")
            result = adapter.reconcile_observation(receipt)
            chain = _request(
                service["base"] + "/api/functions/verifyAuditChain", data={},
                headers={"Authorization": "Bearer " + service["token"]},
            )
            if (result["status"] != "FOUND_UNVERIFIED" or result["seq"] != 1
                    or not chain.get("ok") or chain.get("checked") != 1):
                raise RuntimeError(f"unexpected reconciliation {result} or chain {chain}")
            print(json.dumps({
                "status": "PASS", "service": "actual disposable MathMesh",
                "fault": "client-side response loss after receiving server response",
                "matching_sequence": result["seq"], "matching_row_status": result["status"],
                "chain_ok": chain["ok"], "chain_checked": chain["checked"],
                "writes_attempted": 1,
                "limitations": "not a mid-write network disconnect or exactly-once proof",
            }, indent=2))


if __name__ == "__main__":
    main()

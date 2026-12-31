#!/usr/bin/env python3
"""Fetch the eval repos' code from GitHub main into vendor/.

Uses the Muse GitHub connector's get_file_contents, the same route the
recorded run used. Files land at vendor/<repo>/<path>.
"""
import json
import subprocess
import sys
from pathlib import Path

FILES = [
    ("Escalation-Ladder-Test", "protocol.py"),
    ("Escalation-Ladder-Test", "test_protocol.py"),
    ("Carroll-Benchmark", "carroll_life_v3.py"),
    ("Carroll-Benchmark", "offline_test.py"),
    ("AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK", "benchmark.js"),
    ("AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK", "reviews.js"),
    ("AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK", "sensory.js"),
    ("AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK", "index.html"),
    ("AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK", "package.json"),
    ("AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK", "tests/benchmark.test.js"),
    ("AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK", "tests/demo.test.js"),
    ("AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK", "tests/reviews.test.js"),
    ("AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK", "tests/sensory.test.js"),
    ("The-Loop-Test-", "looptest/__init__.py"),
    ("The-Loop-Test-", "looptest/__main__.py"),
    ("The-Loop-Test-", "looptest/cli.py"),
    ("The-Loop-Test-", "looptest/client.py"),
    ("The-Loop-Test-", "looptest/core.py"),
    ("The-Loop-Test-", "looptest/runner.py"),
    ("The-Loop-Test-", "looptest/scoring.py"),
    ("The-Loop-Test-", "tests/test_benchmark.py"),
    ("The-Loop-Test-", "ROUND_0_PROMPT.md"),
    ("Sean-Multi-Turn-Adversarial-Eval", "oit.py"),
    ("SIFT-AI-SANDBOX-LOCK", "src/math/baseEngine.js"),
    ("SIFT-AI-SANDBOX-LOCK", "src/security/graphIntegrity.js"),
    ("claude-gb200-feed-package", "README.md"),
]

ALIASES = {"AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK": "AGI-FINAL-CRUCIBLE",
           "SIFT-AI-SANDBOX-LOCK": "SIFT"}


def fetch(repo: str, path: str) -> str:
    out = subprocess.run(
        ["/opt/hatch/bin/github", "call-read-tool", "--name", "get_file_contents",
         "--arguments-json", json.dumps({"owner": "Slangy0-AFK", "repo": repo, "path": path})],
        capture_output=True, text=True)
    d = json.loads(out.stdout)
    for item in d["result"]["content"]:
        if "resource" in item:
            return item["resource"]["text"]
    raise RuntimeError(f"no content for {repo}/{path}")


def main() -> int:
    root = Path(__file__).parent
    for repo, path in FILES:
        if repo == "claude-gb200-feed-package":
            dest = root / "feed_corpus.md"
        else:
            dest = root / "vendor" / ALIASES.get(repo, repo) / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(fetch(repo, path))
        print("fetched", repo, path)
    sift_pkg = root / "vendor/SIFT/package.json"
    sift_pkg.write_text('{"type":"module"}\n')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

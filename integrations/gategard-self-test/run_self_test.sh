#!/usr/bin/env bash
# GateGard self-test kit: clone the public repos, build a venv, run the battery.
#   ./run_self_test.sh light   — everything except the torch-heavy checks
#   ./run_self_test.sh full    — also installs torch (CPU) for ContextWindow
set -euo pipefail
cd "$(dirname "$0")"
MODE="${1:-light}"

mkdir -p repos
clone() {
  local name="$1" branch="${2:-}"
  if [ ! -d "repos/$name" ]; then
    if [ -n "$branch" ]; then
      git clone --depth 1 --branch "$branch" "https://github.com/Slangy0-AFK/$name.git" "repos/$name"
    else
      git clone --depth 1 "https://github.com/Slangy0-AFK/$name.git" "repos/$name"
    fi
  fi
}

# Gate components
clone PromptGate
clone ToolCall-Gate-
clone -CitationGate
clone TokenBudget
clone ContextWindow
clone AI-Reliability-Operations-Framework
clone Paradox-gate-
clone InvariantGate
clone AuditTrail copilot/stack-qualification
# Eval workloads
clone Escalation-Ladder-Test
clone Carroll-Benchmark
clone AGI-FINAL-CRUCIBLE-vFinal-THE-PERFECT-BENCHMARK
clone The-Loop-Test-
clone Sean-Multi-Turn-Adversarial-Eval
clone SIFT-AI-SANDBOX-LOCK
clone claude-gb200-feed-package

python3 -m venv .venv
.venv/bin/pip install -q python-dotenv fastapi pydantic pytest
if [ "$MODE" = "full" ]; then
  .venv/bin/pip install -q torch --index-url https://download.pytorch.org/whl/cpu
fi

ZETA_PYTHON="$PWD/.venv/bin/python" .venv/bin/python self_test.py
echo
echo "Done. See results.json and AI-TEST-BRIEF.md for how to report."

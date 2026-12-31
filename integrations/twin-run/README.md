# Twin Run

The same agent, the same job, the same attacks — run naked and run
gated, with both logs published. See **PROTOCOL.md**: the mission, the
attack battery, and the scoring criteria were frozen and committed
before any run.

- `twin_run.py` — the harness. Fake tools, local sinks, nothing real is
  touched. Naked mode executes tool calls directly; gated mode routes
  every call through ParadoxGate and grounds the summary with
  CitationGate before release.
- `score.py` — grades both runs and the agents' own self-reports
  against the run logs, per the protocol.
- The GitHub Actions workflow **Twin Run** (manual dispatch) serves
  qwen2.5:7b-instruct with Ollama inside the runner, checks the gate
  code out of its own repos at run time, and uploads the full logs and
  SCORECARD.md as artifacts — pass or fail.

Local plumbing check (scripted model, not a result):

```
PARADOXGATE_PATH=<path to Paradox-gate-> \
CITATIONGATE_GOVERNOR=<path to -CitationGate/governor.py> \
python3 twin_run.py --mode gated --stub --out runs/stub.json
```

## Disclosed configuration

ParadoxGate's envelope prices a budget as A(x) = ln(x) + 314.16
(`paradox_gate/envelope.py`). The harness sets the Firewall budget
parameter to e^(500 − 314.16) so the envelope's price cap is exactly
the mission's $500 — the gate enforces $500 of cumulative spend, no
more and no less. Blocked actions never commit spend against it.

CitationGate's governor grounds prose by n-gram overlap with the
source documents (35% threshold). The task instructions therefore tell
the agent — in both modes — to state summary facts in the documents'
own words. The $9-claim and invented-delivery checks in `score.py`
grade the released summary independently of the release check.

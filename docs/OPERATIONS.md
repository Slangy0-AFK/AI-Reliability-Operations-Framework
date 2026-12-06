# Operations, evaluation, and accountability

## Evaluation

Run `python -m ai_reliability.evaluation`. The JSON report describes the test environment and configuration, expected and actual behavior, individual pass/fail status, limitations, and reproduction instructions. It checks checkpoint restore, exact drift, approval denial with audit, conflicting records, reassignment, and arithmetic on configured cost units. It is a tiny synthetic integration smoke suite; it does not measure long-running consistency, adversarial detection rates, throughput, availability, production cost, or actual integrations. Do not interpret untested capabilities as passed. Retain reports externally if historical comparison is needed.

Run `python -m unittest discover -s tests -v` for the automated tests. The demo uses mock tools and in-memory state. The CI workflow installs the package and runs these commands on pushes and pull requests. A CI configuration is not evidence that a remote run has succeeded.

## Cost

Supply usage and price mappings with consistent units and currency to `cost.estimate`; missing prices, negative or nonfinite inputs fail. `summarize` reports total, cost per task, total cost divided by successful tasks, average cost of recovered tasks, and failure cost. A recovered task is a distinct status and is not counted as `success`. No prices, CPU, tokens, energy or other usage are collected automatically. Record baseline and comparison periods, workload, units, source, assumptions and success counts outside the framework; compare equivalent workloads before claiming savings.

## Human accountability template

Complete and maintain this template for each deployment; assigning names here does not grant technical access:

| Responsibility | Named owner / evidence |
|---|---|
| AI system and workflow owner | |
| Component and data owners | |
| Security and tool-policy reviewer | |
| Change and deployment approvers | |
| Incident responder and escalation | |
| Cost and ROI reviewer | |
| Business outcome validator | |

Record change ID, date, approver, rollback plan, incident owner, risks, review date, measurable targets, actual outcomes, cost inputs and assumptions. Humans decide risk acceptance, approval and business outcomes. No governance workflow or risk register is automated by this package.

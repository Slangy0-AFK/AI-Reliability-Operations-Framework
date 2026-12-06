"""Run a small, entirely local example of the composed framework."""

import json
import tempfile
from pathlib import Path

from ai_reliability import Actor, FrameworkConfig, ReliabilityFramework
from ai_reliability.cost import CostRates, Usage
from ai_reliability.evaluation import EvaluationRunner
from ai_reliability.models import Event


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="ai-reliability-") as directory:
        framework = ReliabilityFramework(
            FrameworkConfig(
                data_dir=Path(directory),
                allowed_tools=frozenset({"knowledge.search", "memory.write"}),
            ),
            rates=CostRates(model_input_per_token=0.000001),
        )
        framework.policy.authorize(Actor("demo-agent"), "knowledge.search")
        actor = Actor("demo-agent")
        framework.memory.put("project", "Local reliability demo", source="example", actor=actor)
        framework.memory.checkpoint("demo-task", {"phase": "finished"}, actor=actor)
        framework.events.subscribe("task.completed", lambda event: framework.metrics.increment("completed"))
        framework.events.publish(Event("task.completed", task_id="demo-task"))
        framework.costs.record(Usage("demo-task", input_tokens=1000, successful=True))

        evaluation = EvaluationRunner({"example": "quickstart"})
        evaluation.register("checkpoint-restores", lambda: framework.memory.restore("demo-task") is not None)
        report = evaluation.run()
        print(json.dumps({
            "memory": framework.memory.get("project").value,
            "metrics": framework.metrics.snapshot(),
            "costs": framework.costs.report(),
            "evaluation": report["summary"],
        }, indent=2))


if __name__ == "__main__":
    main()

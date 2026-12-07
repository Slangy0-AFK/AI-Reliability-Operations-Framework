"""Small sequential workflows that authorize each registered tool action."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from .models import Actor
from .observability import Metrics, Tracer
from .security import PolicyEngine


@dataclass(frozen=True)
class WorkflowStep:
    name: str
    tool: str
    action: Callable[[Mapping[str, Any]], Any]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.name, str)
            or not self.name
            or not isinstance(self.tool, str)
            or not self.tool
            or not callable(self.action)
        ):
            raise ValueError("workflow step requires a name, tool, and callable action")


@dataclass(frozen=True)
class WorkflowResult:
    workflow_id: str
    status: Literal["completed", "failed"]
    outputs: Mapping[str, Any]
    failed_step: str | None = None
    error: str | None = None


class WorkflowRunner:
    """Run in-process steps in order, applying configured policy before each action."""

    def __init__(self, policy: PolicyEngine, metrics: Metrics, tracer: Tracer) -> None:
        self.policy = policy
        self.metrics = metrics
        self.tracer = tracer

    def run(
        self,
        workflow_id: str,
        steps: Sequence[WorkflowStep],
        actor: Actor,
        *,
        initial_context: Mapping[str, Any] | None = None,
        approved_tools: frozenset[str] = frozenset(),
    ) -> WorkflowResult:
        if not isinstance(workflow_id, str) or not workflow_id:
            raise ValueError("workflow_id is required")
        if not isinstance(steps, Sequence) or isinstance(steps, (str, bytes)) or not steps:
            raise ValueError("workflow must contain at least one step")
        if not isinstance(actor, Actor):
            raise ValueError("actor must be an Actor")
        if initial_context is not None and not isinstance(initial_context, Mapping):
            raise ValueError("initial_context must be a mapping")
        if any(not isinstance(step, WorkflowStep) for step in steps):
            raise ValueError("steps must contain WorkflowStep values")
        if not isinstance(approved_tools, frozenset) or any(
            not isinstance(tool, str) or not tool for tool in approved_tools
        ):
            raise ValueError("approved_tools must be a frozenset of non-empty tool names")
        names = [step.name for step in steps]
        if len(set(names)) != len(names):
            raise ValueError("workflow step names must be unique")

        outputs = dict(initial_context or {})
        for step in steps:
            try:
                self.policy.authorize(
                    actor, step.tool, approved=step.tool in approved_tools
                )
                with self.tracer.span(
                    "workflow.step", workflow_id=workflow_id, step=step.name
                ):
                    output = step.action(dict(outputs))
            except Exception as error:
                self.metrics.increment("workflow.steps.failed")
                return WorkflowResult(
                    workflow_id,
                    "failed",
                    outputs,
                    failed_step=step.name,
                    error=f"{type(error).__name__}: {error}",
                )

            outputs[step.name] = output
            self.metrics.increment("workflow.steps.completed")

        return WorkflowResult(workflow_id, "completed", outputs)

from collections.abc import Callable

from ..errors import ApprovalRequired, PermissionDenied
from ..mathematics import SetConstraint
from ..models import Actor, PolicyDecision


def classify_input(value: str, *, trusted: bool = False) -> str:
    """Classify provenance; this is not a prompt-injection detector."""
    return "trusted_instruction" if trusted else "untrusted_data"


class PolicyEngine:
    def __init__(
        self,
        allowed_tools: frozenset[str],
        approval_required_tools: frozenset[str] = frozenset(),
        audit: Callable[..., None] | None = None,
    ) -> None:
        self.allowed_tools = allowed_tools
        self._tool_constraint = SetConstraint("tool", allowed_tools)
        self.approval_required_tools = approval_required_tools
        self.audit = audit

    def decide(self, actor: Actor, tool: str, *, approved: bool = False) -> PolicyDecision:
        if not self._tool_constraint.accepts(tool):
            return PolicyDecision(False, f"Tool {tool!r} is not in the allowlist")
        if tool in self.approval_required_tools and not approved:
            return PolicyDecision(False, f"Tool {tool!r} requires human approval", True)
        if not actor.actor_id:
            return PolicyDecision(False, "Actor identity is required")
        return PolicyDecision(True, "Allowed by configured policy")

    def authorize(self, actor: Actor, tool: str, *, approved: bool = False) -> None:
        decision = self.decide(actor, tool, approved=approved)
        if self.audit:
            self.audit("policy.decision", actor_id=actor.actor_id, tool=tool, decision=decision.reason)
        if decision.approval_required:
            raise ApprovalRequired(decision.reason)
        if not decision.allowed:
            raise PermissionDenied(decision.reason)

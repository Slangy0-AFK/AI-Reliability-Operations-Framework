"""Composition root for independently usable framework components."""

from pathlib import Path

from .agents import AgentCoordinator
from .audit import AuditLog
from .config import FrameworkConfig
from .cost import CostMeter, CostRates
from .dashboard import DashboardServer
from .events import EventBus
from .evaluation import EvaluationRunner
from .energy import EnergyPlanner
from .governance import GovernanceLedger
from .integrations import EnergyEvidenceAdapter, RecallHarnessAdapter
from .memory import MemoryStore
from .models import Actor
from .observability import Metrics, Tracer
from .qualification import QualificationRunner
from .registry import AdapterRegistry
from .reliability import HealthRegistry
from .security import PolicyEngine
from .stability import StabilityToolkitAdapter
from .workflows import WorkflowRunner


class ReliabilityFramework:
    def __init__(self, config: FrameworkConfig | None = None, *, rates: CostRates | None = None) -> None:
        self.config = config or FrameworkConfig()
        root: Path = self.config.data_dir
        root.mkdir(parents=True, exist_ok=True)
        self.audit = AuditLog(root / "audit.jsonl", self.config.redact_fields)
        self.policy = PolicyEngine(
            self.config.allowed_tools, self.config.approval_required_tools, self.audit.record
        )
        self.events = EventBus()
        self.energy = EnergyPlanner()
        self.adapters = AdapterRegistry()
        self.adapters.register("recall_deeptrace", RecallHarnessAdapter())
        self.adapters.register("self_sustaining_energy", EnergyEvidenceAdapter())

        def authorize_memory(action: str, actor: Actor | None, approved: bool) -> None:
            self.policy.authorize(actor or Actor(""), action, approved=approved)

        self.memory = MemoryStore(
            root / "memory.sqlite3", self.config.retention_days, authorize=authorize_memory
        )
        self.agents = AgentCoordinator(root / "coordination.sqlite3", max_retries=self.config.max_retries)
        self.governance = GovernanceLedger(root / "governance.sqlite3")
        self.metrics = Metrics()
        self.tracer = Tracer(self.metrics)
        self.workflow = WorkflowRunner(self.policy, self.metrics, self.tracer)
        self.health = HealthRegistry()
        self.costs = CostMeter(rates or CostRates())
        self.evaluation = EvaluationRunner()
        if self.config.stability_toolkit_repo is not None:
            stability = StabilityToolkitAdapter(
                self.config.stability_toolkit_repo, metrics=self.metrics, events=self.events
            )
            self.adapters.register(stability.name, stability)
            self.health.register(stability.name, stability.health_check)
            self.evaluation.register(stability.name, stability.evaluate)

    def qualify(self) -> dict[str, object]:
        """Run registered integration probes; this does not certify the full ecosystem."""
        return QualificationRunner(self.adapters).run()

    def dashboard_server(self, *, port: int = 0) -> DashboardServer:
        """Create a loopback-only read-only dashboard server."""
        return DashboardServer(self, port=port)

"""In-process task ownership and explicit lifecycle transitions."""

from dataclasses import dataclass
from time import monotonic

from .observability import EventLog


@dataclass
class Task:
    owner: str
    dependencies: tuple[str, ...]
    status: str = "assigned"
    deadline: float | None = None


class Coordinator:
    def __init__(self, log: EventLog) -> None:
        self.tasks: dict[str, Task] = {}
        self.log = log

    def assign(self, task_id: str, owner: str, dependencies: tuple[str, ...] = ()) -> None:
        if not task_id or not owner or task_id in self.tasks or any(dep not in self.tasks for dep in dependencies):
            raise ValueError("duplicate task, invalid owner, or unknown dependency")
        self.tasks[task_id] = Task(owner, dependencies)
        self.log.emit(task_id, "coordination", "assigned", task_id=task_id, agent=owner)

    def start(self, task_id: str, owner: str, timeout: float) -> None:
        task = self.tasks[task_id]
        if task.owner != owner or task.status != "assigned" or timeout <= 0:
            raise ValueError("invalid start")
        if any(self.tasks[dep].status != "completed" for dep in task.dependencies):
            raise ValueError("dependencies incomplete")
        task.status, task.deadline = "running", monotonic() + timeout
        self.log.emit(task_id, "coordination", "started", task_id=task_id, agent=owner)

    def finish(self, task_id: str, owner: str, success: bool) -> None:
        task = self.tasks[task_id]
        if task.owner != owner or task.status != "running":
            raise ValueError("invalid completion")
        task.status = "timed_out" if task.deadline is not None and monotonic() >= task.deadline else ("completed" if success else "failed")
        self.log.emit(task_id, "coordination", "finished", task_id=task_id, agent=owner, status=task.status)

    def reassign(self, task_id: str, new_owner: str) -> None:
        task = self.tasks[task_id]
        if task.status not in {"failed", "timed_out"} or not new_owner:
            raise ValueError("only failed or timed-out tasks can be reassigned")
        task.owner, task.status, task.deadline = new_owner, "assigned", None
        self.log.emit(task_id, "coordination", "reassigned", task_id=task_id, agent=new_owner)

    def check_timeouts(self) -> None:
        for task_id, task in self.tasks.items():
            if task.status == "running" and task.deadline is not None and monotonic() >= task.deadline:
                task.status = "timed_out"
                self.log.emit(task_id, "coordination", "timeout", task_id=task_id, agent=task.owner)

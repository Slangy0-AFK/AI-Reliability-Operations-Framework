"""Bounded, resumable synthetic memory workload using a real Recall RAG adapter."""

import hashlib
import json
import math
import re
import sqlite3
import time
import uuid
from bisect import bisect_left
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from ai_reliability.integration_outbox import IntegrationOutbox
from ai_reliability.memory import MemoryStore
from ai_reliability.qualification_journal import QualificationJournal
from ai_reliability.resource_supervisor import ResourceSample
from qualification.grounded_questions import GroundedQuestion, build_question, score_answer


class GovernedRetrieval(Protocol):
    def health(self) -> dict[str, Any]: ...

    def govern_query(
        self, agent_id: str, query: str, experiment_id: str, *,
        include_answer: bool = False, timeout_seconds: float = 30.0,
        event: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...


class RagAudit(Protocol):
    def verify_release(
        self, request_id: str, agent_id: str, answer: str, event: dict[str, Any] | None = None,
        execution: dict[str, str] | None = None,
    ) -> None: ...

    def wait_for_capacity(self, agent_id: str, timeout_seconds: float, supervisor: "StopCheck | None") -> None: ...

    def read_decision(self, request_id: str, agent_id: str, event: dict[str, Any]) -> dict[str, Any]: ...


class StopCheck(Protocol):
    def check(self) -> None: ...

    @property
    def latest_sample(self) -> ResourceSample | None: ...


def _validate_model_evidence(evidence: Any) -> dict[str, Any]:
    fields = {
        "backend", "decode_mode", "model_id", "model_revision", "tokenizer_id", "tokenizer_revision",
        "zeta_revision", "precision", "input_tokens", "output_tokens", "model_execution_seconds",
    }
    if not isinstance(evidence, dict) or set(evidence) != fields:
        raise RuntimeError("invalid synthetic model execution evidence")
    if (evidence["backend"] != "zeta-pretrained"
            or not isinstance(evidence["decode_mode"], str)
            or evidence["decode_mode"] not in {"cached", "replay", "replay-equivalent"}
            or evidence["precision"] != "float32"
            or any(not isinstance(evidence[name], str) or not 1 <= len(evidence[name]) <= 256
                   for name in ("model_id", "tokenizer_id"))
            or any(not isinstance(evidence[name], str) or re.fullmatch(r"[0-9a-f]{40}", evidence[name]) is None
                   for name in ("model_revision", "tokenizer_revision", "zeta_revision"))
            or any(type(evidence[name]) is not int or not 1 <= evidence[name] <= limit
                   for name, limit in (("input_tokens", 8192), ("output_tokens", 256)))
            or isinstance(evidence["model_execution_seconds"], bool)
            or not isinstance(evidence["model_execution_seconds"], (int, float))
            or not math.isfinite(evidence["model_execution_seconds"])
            or evidence["model_execution_seconds"] < 0):
        raise RuntimeError("invalid synthetic model execution evidence")
    return evidence


class SQLiteRagAudit:
    """Verify an actual local RAG audit row through a read-only connection."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve(strict=True)

    def verify_release(
        self, request_id: str, agent_id: str, answer: str, event: dict[str, Any] | None = None,
        execution: dict[str, str] | None = None,
    ) -> None:
        with sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True) as db:
            rows = db.execute(
                "SELECT agent_id, decision, payload FROM log WHERE request_id=?", (request_id,)
            ).fetchall()
        if (len(rows) != 1 or rows[0][0] != agent_id or rows[0][1] != "release"
                or json.loads(rows[0][2]).get("answer") != answer
                or (event is not None and json.loads(rows[0][2]).get("event") != event)
                or (execution is not None and json.loads(rows[0][2]).get("execution") != execution)):
            raise RuntimeError("RAG audit does not contain exactly one matching release")

    def read_decision(self, request_id: str, agent_id: str, event: dict[str, Any]) -> dict[str, Any]:
        with sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True) as db:
            rows = db.execute(
                "SELECT agent_id, decision, payload FROM log WHERE request_id=?", (request_id,)
            ).fetchall()
        if len(rows) != 1 or rows[0][0] != agent_id:
            raise RuntimeError("RAG audit does not contain exactly one matching decision")
        payload = json.loads(rows[0][2])
        if not isinstance(payload, dict) or payload.get("event") != event:
            raise RuntimeError("RAG audit event does not match the request")
        released = payload.get("released")
        execution = payload.get("execution")
        reason = payload.get("reason")
        if (type(released) is not bool or rows[0][1] != ("release" if released else "hold")
                or not isinstance(execution, dict) or set(execution) != {"retrieval", "generation"}
                or execution["retrieval"] not in ("not_run", "backend", "retrieval_cache")
                or execution["generation"] not in ("not_run", "backend", "answer_cache")
                or (reason is not None and not isinstance(reason, str))
                or (released and not isinstance(payload.get("answer"), str))
                or (not released and "answer" in payload)):
            raise RuntimeError("RAG audit decision has invalid content")
        decision = {
            "released": released, "answer": payload.get("answer"), "reason": reason,
            "execution": execution,
        }
        if "synthetic_retrieval_sha256" in payload:
            digests = payload["synthetic_retrieval_sha256"]
            if (not isinstance(digests, list) or len(digests) > 100
                    or any(not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
                           for value in digests)
                    or execution["retrieval"] == "not_run"):
                raise RuntimeError("RAG audit has invalid synthetic retrieval evidence")
            decision["synthetic_retrieval_sha256"] = digests
        if "synthetic_model_execution" in payload:
            if execution["generation"] != "backend":
                raise RuntimeError("model evidence exists without backend generation")
            decision["synthetic_model_execution"] = _validate_model_evidence(payload["synthetic_model_execution"])
        return decision

    def wait_for_capacity(
        self, agent_id: str, timeout_seconds: float, supervisor: StopCheck | None,
    ) -> None:
        deadline = time.monotonic() + timeout_seconds
        while True:
            if supervisor is not None:
                supervisor.check()
            now = time.time()
            with sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True) as db:
                count, oldest = db.execute(
                    "SELECT count(*), min(created_at) FROM loops WHERE agent_id=? AND created_at>=?",
                    (agent_id, now - 300),
                ).fetchone()
            if count < 3:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("RAG loop-gate capacity did not become available")
            time.sleep(min(1.0, remaining, max(0.01, oldest + 300 - now + 0.01)))


class IntegratedMemoryWorkload:
    """Journal real memory writes and governed exact-key retrievals.

    Only synthetic data may be used. An interrupted remote request requires
    reconciliation; unlike memory writes, the remote effects are not atomic.
    """

    def __init__(
        self, directory: Path, run_id: str, *, steps: int, retrieval_interval: int,
        distance_steps: int, agent_id: str, service_identity: str,
        retriever: GovernedRetrieval, audit: RagAudit, min_free_bytes: int = 0,
        loop_wait_timeout_seconds: float = 330, propagate_events: bool = False,
        checkpoint_authentication_key: bytes | None = None,
        integration_audit: Callable[[Mapping[str, Any], str], dict[str, Any]] | None = None,
        integration_audit_identity: str | None = None,
        retrieval_distances: tuple[int, ...] | None = None,
        retrieval_action_distances: tuple[int, ...] | None = None,
        retrieval_plan: tuple[tuple[int, int], ...] | None = None,
        retrieval_categories: tuple[str, ...] | None = None,
        record_action_distances: bool = False,
        require_backend_execution: bool = False,
        require_retrieval_evidence: bool = False,
        synthetic_dataset: str = "markers",
        stability_identity: str | None = None,
        require_model_evidence: bool = False,
    ) -> None:
        for name, value in (("steps", steps), ("retrieval_interval", retrieval_interval)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if isinstance(distance_steps, bool) or not isinstance(distance_steps, int) or distance_steps < 0:
            raise ValueError("distance_steps must be a non-negative integer")
        if not isinstance(synthetic_dataset, str) or synthetic_dataset not in {"markers", "structured"}:
            raise ValueError("synthetic_dataset must be markers or structured")
        if retrieval_distances is not None and (
            not isinstance(retrieval_distances, tuple) or not retrieval_distances
            or any(type(distance) is not int or distance < 0 for distance in retrieval_distances)
        ):
            raise ValueError("retrieval_distances must be a non-empty tuple of non-negative integers")
        if retrieval_distances is not None:
            if len(retrieval_distances) > steps // retrieval_interval:
                raise ValueError("retrieval schedule contains distances that would never be exercised")
            for index, distance in enumerate(retrieval_distances, start=1):
                if distance >= index * retrieval_interval:
                    raise ValueError(
                        f"retrieval distance {distance} exceeds available history "
                        f"at step {index * retrieval_interval}"
                    )
        if retrieval_action_distances is not None:
            if (retrieval_distances is not None or not isinstance(retrieval_action_distances, tuple)
                    or not retrieval_action_distances
                    or any(type(distance) is not int or distance < 1 for distance in retrieval_action_distances)):
                raise ValueError("action distances must be a non-empty tuple of positive integers, used alone")
            if len(retrieval_action_distances) > steps // retrieval_interval:
                raise ValueError("retrieval schedule contains distances that would never be exercised")
            for index, distance in enumerate(retrieval_action_distances, start=1):
                retrieval_action = index * (retrieval_interval + 1)
                target_action = retrieval_action - distance
                if target_action < 1 or target_action % (retrieval_interval + 1) == 0:
                    raise ValueError(
                        f"action distance {distance} does not identify a stored write at action {retrieval_action}"
                    )
        if retrieval_plan is not None:
            if (retrieval_distances is not None or retrieval_action_distances is not None
                    or not isinstance(retrieval_plan, tuple) or not retrieval_plan
                    or any(not isinstance(item, tuple) or len(item) != 2
                           or any(type(value) is not int or value < 1 for value in item)
                           for item in retrieval_plan)):
                raise ValueError("retrieval plan must be a non-empty tuple of positive action-distance pairs, used alone")
            actions = [item[0] for item in retrieval_plan]
            if actions != sorted(set(actions)) or actions[-1] > steps + len(actions):
                raise ValueError("retrieval plan actions must be unique, ordered, and within the workload")
            action_set = set(actions)
            for action, distance in retrieval_plan:
                target = action - distance
                if target < 1 or target in action_set:
                    raise ValueError(f"action distance {distance} does not identify a stored write at action {action}")
        if retrieval_categories is not None:
            allowed = {"exact", "paraphrased", "multi-fact", "relationship", "date",
                       "distractor", "updated-fact", "conflicting-fact", "negative-control"}
            if (retrieval_plan is None or not isinstance(retrieval_categories, tuple)
                    or len(retrieval_categories) != len(retrieval_plan)
                    or any(not isinstance(category, str) or category not in allowed
                           for category in retrieval_categories)):
                raise ValueError("retrieval categories must match the explicit retrieval plan")
            for index, ((action, distance), category) in enumerate(zip(retrieval_plan, retrieval_categories)):
                target_action = action - distance
                target_step = target_action - bisect_left(actions, target_action)
                current_step = action - index - 1
                if category in {"multi-fact", "distractor", "updated-fact", "conflicting-fact"} \
                        and target_step >= current_step:
                    raise ValueError(f"{category} requires later stored history at action {action}")
                if category in {"relationship", "date", "distractor"} and synthetic_dataset != "structured":
                    raise ValueError(f"{category} requires the structured synthetic dataset")
            if not propagate_events or not require_backend_execution or checkpoint_authentication_key is None:
                raise ValueError("grounded retrieval requires events, backend verification and authenticated checkpoints")
        if not isinstance(record_action_distances, bool) or (
            record_action_distances and retrieval_distances is None
            and retrieval_action_distances is None and retrieval_plan is None
        ):
            raise ValueError("action-distance evidence requires scheduled retrieval distances")
        if retrieval_action_distances is not None or retrieval_plan is not None:
            record_action_distances = True
        if not agent_id or not service_identity:
            raise ValueError("agent_id and service_identity are required")
        if not isinstance(propagate_events, bool):
            raise ValueError("propagate_events must be a boolean")
        if not isinstance(require_backend_execution, bool) or (require_backend_execution and not propagate_events):
            raise ValueError("backend execution verification requires event propagation")
        if not isinstance(require_retrieval_evidence, bool) or (
            require_retrieval_evidence and retrieval_categories is None
        ):
            raise ValueError("retrieval evidence requires grounded questions")
        if stability_identity is not None and (
            not isinstance(stability_identity, str) or not stability_identity
            or checkpoint_authentication_key is None
        ):
            raise ValueError("Stability integration requires an identity and authenticated checkpoints")
        if not isinstance(require_model_evidence, bool) or (
            require_model_evidence and retrieval_categories is None
        ):
            raise ValueError("model evidence requires grounded questions")
        if integration_audit is not None and (
            not callable(integration_audit) or not propagate_events or checkpoint_authentication_key is None
            or not isinstance(integration_audit_identity, str) or not integration_audit_identity
        ):
            raise ValueError("integration audit requires a sender, identity, event propagation and checkpoint key")
        if integration_audit is None and integration_audit_identity is not None:
            raise ValueError("integration audit identity requires a sender")
        if (isinstance(loop_wait_timeout_seconds, bool)
                or not isinstance(loop_wait_timeout_seconds, (int, float))
                or not math.isfinite(loop_wait_timeout_seconds) or loop_wait_timeout_seconds <= 0):
            raise ValueError("loop_wait_timeout_seconds must be finite and positive")
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.steps = steps
        self.interval = retrieval_interval
        self.distance = distance_steps
        self.retrieval_distances = retrieval_distances
        self.retrieval_action_distances = retrieval_action_distances
        self.retrieval_plan = retrieval_plan
        self.retrieval_categories = retrieval_categories
        self._planned_actions = tuple(action for action, _ in retrieval_plan) if retrieval_plan else ()
        self.record_action_distances = record_action_distances
        self.require_backend_execution = require_backend_execution
        self.require_retrieval_evidence = require_retrieval_evidence
        self.synthetic_dataset = synthetic_dataset
        self.stability_identity = stability_identity
        self.require_model_evidence = require_model_evidence
        self.agent_id = agent_id
        self.retriever = retriever
        self.audit = audit
        self.loop_wait_timeout_seconds = loop_wait_timeout_seconds
        self.propagate_events = propagate_events
        self.integration_audit = integration_audit
        self._checkpoint_authentication_key = checkpoint_authentication_key
        self.authenticated = checkpoint_authentication_key is not None
        config = {
            "schema": 1, "steps": steps, "retrieval_interval": retrieval_interval,
            "distance_steps": distance_steps, "agent_id": agent_id,
            "service_identity": service_identity,
            "workload": "synthetic-exact-key-v2",
        }
        if propagate_events:
            config["event_schema_version"] = 1
        if integration_audit is not None:
            config["integration_audit_identity"] = integration_audit_identity
        if retrieval_distances is not None:
            config["retrieval_distances"] = list(retrieval_distances)
        if retrieval_action_distances is not None:
            config["retrieval_action_distances"] = list(retrieval_action_distances)
        if retrieval_plan is not None:
            config["retrieval_plan"] = [list(item) for item in retrieval_plan]
        if retrieval_categories is not None:
            config["retrieval_categories"] = list(retrieval_categories)
        if record_action_distances:
            config["action_distance_evidence"] = 1
        if require_backend_execution:
            config["require_backend_execution"] = True
        if require_retrieval_evidence:
            config["require_retrieval_evidence"] = True
        if synthetic_dataset != "markers":
            config["synthetic_dataset"] = synthetic_dataset
        if stability_identity is not None:
            config["stability_identity"] = stability_identity
        if require_model_evidence:
            config["require_model_evidence"] = True
        self.measurement_config = config
        self.journal = QualificationJournal(
            self.directory / "journal.sqlite3", run_id, config, min_free_bytes=min_free_bytes,
            authentication_key=checkpoint_authentication_key,
        )
        self.memory = MemoryStore(self.directory / "memory.sqlite3", retention_days=None,
                                  checkpoint_authentication_key=checkpoint_authentication_key)
        self.outbox = (IntegrationOutbox(self.directory / "integration-outbox.sqlite3",
                                         checkpoint_authentication_key)
                       if integration_audit is not None and checkpoint_authentication_key is not None else None)

    @staticmethod
    def _fact(step: int) -> str:
        return f"Synthetic marker {step} contains blue marbles."

    def _recorded_fact(self, step: int) -> str:
        if self.synthetic_dataset == "markers":
            return self._fact(step)
        date = f"{2020 + step % 7:04d}-{1 + step % 12:02d}-{1 + step % 28:02d}"
        return (f"Synthetic marker {step}: asset asset-{step} is assigned to group group-{step} "
                f"on {date}, with identifier record-{step}.")

    @staticmethod
    def _key(step: int) -> str:
        return f"item-{step}"

    def _retrieval_target(self, action_number: int, memory_step: int) -> tuple[str, int]:
        if self.retrieval_plan is not None:
            index = bisect_left(self._planned_actions, action_number)
            if index >= len(self.retrieval_plan) or self.retrieval_plan[index][0] != action_number:
                raise RuntimeError("retrieval action is absent from the configured plan")
            operation, target = self._action(action_number - self.retrieval_plan[index][1])
            if operation != "write" or target < 1:
                raise RuntimeError("retrieval plan does not identify a stored write")
            return self._key(target), target
        if self.retrieval_action_distances is not None:
            index = memory_step // self.interval - 1
            distance = self.retrieval_action_distances[index % len(self.retrieval_action_distances)]
            retrieval_action = (index + 1) * (self.interval + 1)
            operation, target = self._action(retrieval_action - distance)
            if operation != "write" or target < 1:
                raise RuntimeError("retrieval schedule does not identify a stored write")
            return self._key(target), target
        if self.retrieval_distances is not None:
            index = memory_step // self.interval - 1
            distance = self.retrieval_distances[index % len(self.retrieval_distances)]
            if distance >= memory_step:
                raise ValueError(f"retrieval distance {distance} exceeds available history at step {memory_step}")
            return ("current", memory_step) if distance == 0 else (self._key(memory_step - distance), memory_step - distance)
        if (memory_step // self.interval) % 2 == 0:
            return "current", memory_step
        target = max(1, memory_step - self.distance)
        return self._key(target), target

    def _action(self, action_number: int) -> tuple[str, int]:
        if self.retrieval_plan is not None:
            index = bisect_left(self._planned_actions, action_number)
            is_retrieval = index < len(self._planned_actions) and self._planned_actions[index] == action_number
            return ("retrieve" if is_retrieval else "write",
                    action_number - index - int(is_retrieval))
        block, offset = divmod(action_number - 1, self.interval + 1)
        if offset == self.interval:
            return "retrieve", (block + 1) * self.interval
        return "write", block * self.interval + offset + 1

    def _checkpoint_name(self, action_number: int, kind: str) -> str:
        return f"qualification:{self.run_id}:{kind}:{action_number}"

    def _distance_evidence(self, action_number: int, target_step: int) -> dict[str, int]:
        if not self.record_action_distances:
            return {}
        if self.retrieval_plan is not None:
            index = bisect_left(self._planned_actions, action_number)
            return {"distance_actions": self.retrieval_plan[index][1]}
        write_action = target_step + (target_step - 1) // self.interval
        return {"distance_actions": action_number - write_action}

    def _total_actions(self) -> int:
        return self.steps + (len(self._planned_actions) if self.retrieval_plan is not None
                             else self.steps // self.interval)

    def _execution_evidence(self) -> dict[str, Any]:
        if not self.require_backend_execution:
            return {}
        return {"execution": {"retrieval": "backend", "generation": "backend"}}

    def _verify_release(self, request_id: str, answer: str, event: dict[str, Any] | None) -> None:
        if self.require_backend_execution:
            self.audit.verify_release(request_id, self.agent_id, answer, event,
                                      self._execution_evidence()["execution"])
        elif event is not None:
            self.audit.verify_release(request_id, self.agent_id, answer, event)
        else:
            self.audit.verify_release(request_id, self.agent_id, answer)

    def _question(self, action_number: int, memory_step: int) -> GroundedQuestion:
        if self.retrieval_categories is None:
            raise RuntimeError("grounded retrieval is not configured")
        index = bisect_left(self._planned_actions, action_number)
        if index >= len(self._planned_actions) or self._planned_actions[index] != action_number:
            raise RuntimeError("retrieval action is absent from the configured plan")
        _, target = self._retrieval_target(action_number, memory_step)
        question = build_question(self.retrieval_categories[index], target, memory_step, self._recorded_fact)
        for key in question.required_keys:
            record = self.memory.get(key)
            if key.startswith("absent-"):
                if record is not None:
                    raise RuntimeError("negative-control key is unexpectedly present")
            elif key == "current":
                with sqlite3.connect(self.memory.path) as db:
                    row = db.execute(
                        "SELECT value, checksum FROM memories WHERE key='current' AND version=?", (memory_step,)
                    ).fetchone()
                value = self._recorded_fact(memory_step)
                if row != (value, hashlib.sha256(value.encode()).hexdigest()):
                    raise RuntimeError("current memory does not match the stored ground truth")
            else:
                step = int(key.removeprefix("item-"))
                if record is None or record.version != 1 or record.value != self._recorded_fact(step):
                    raise RuntimeError("memory fact does not match the stored ground truth")
        if question.category in {"updated-fact", "conflicting-fact"}:
            with sqlite3.connect(self.memory.path) as db:
                row = db.execute(
                    "SELECT value, checksum FROM memories WHERE key='current' AND version=?", (target,)
                ).fetchone()
            old_value = self._recorded_fact(target)
            if row != (old_value, hashlib.sha256(old_value.encode()).hexdigest()):
                raise RuntimeError("prior current version does not match the stored ground truth")
        return question

    def _grounded_evidence(
        self, action_number: int, memory_step: int, wait: float, event: dict[str, Any],
        decision: dict[str, Any], *, latency: float | None, recovered: bool = False,
    ) -> dict[str, Any]:
        if (recovered and latency is not None) or (
            latency is not None and (
                isinstance(latency, bool) or not isinstance(latency, (int, float))
                or not math.isfinite(latency) or latency < 0
            )
        ) or (not recovered and latency is None):
            raise RuntimeError("invalid grounded retrieval latency")
        question = self._question(action_number, memory_step)
        execution = decision.get("execution")
        if (not isinstance(execution, dict)
                or execution.get("retrieval") == "retrieval_cache"
                or execution.get("generation") == "answer_cache"):
            raise RuntimeError("grounded retrieval used a cache or lacks execution evidence")
        if decision.get("released") is True and execution != {"retrieval": "backend", "generation": "backend"}:
            raise RuntimeError("released grounded answer lacks backend execution")
        model_evidence = decision.get("synthetic_model_execution")
        if self.require_model_evidence and execution["generation"] == "backend" and model_evidence is None:
            raise RuntimeError("RAG audit lacks required synthetic model execution evidence")
        _, target = self._retrieval_target(action_number, memory_step)
        evidence = {
            "action": action_number, "request_id": event["correlation_id"], "memory_step": memory_step,
            "target_step": target, "distance_steps": memory_step - target,
            **self._distance_evidence(action_number, target),
            "distance_kind": ("anchor" if question.category in {
                              "negative-control", "updated-fact", "conflicting-fact"}
                              else "target"),
            "category": question.category, "query": question.query, "expected": list(question.expected),
            "answer": decision["answer"], "released": decision["released"], "reason": decision["reason"],
            "execution": execution, "outcome": score_answer(question, decision["released"], decision["answer"]),
            "loop_wait_seconds": wait, "retrieval_latency_seconds": latency, "event": event,
        }
        if model_evidence is not None:
            if execution["generation"] != "backend":
                raise RuntimeError("model evidence exists without backend generation")
            evidence["model_execution"] = _validate_model_evidence(model_evidence)
        digests = decision.get("synthetic_retrieval_sha256")
        if self.require_retrieval_evidence and execution["retrieval"] == "backend" and digests is None:
            raise RuntimeError("RAG audit lacks required synthetic retrieval evidence")
        if digests is not None:
            if (not isinstance(digests, list) or len(digests) > 100
                    or any(not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
                           for value in digests)
                    or execution["retrieval"] == "not_run"):
                raise RuntimeError("invalid synthetic retrieval evidence")
            relevant = set()
            for key in question.required_keys:
                if key == "current":
                    relevant.add(hashlib.sha256(self._recorded_fact(memory_step).encode()).hexdigest())
                elif key.startswith("item-") and (
                    question.category != "distractor" or int(key[5:]) == target
                ):
                    relevant.add(hashlib.sha256(self._recorded_fact(int(key[5:])).encode()).hexdigest())
            if question.category == "conflicting-fact":
                relevant.add(hashlib.sha256(self._recorded_fact(target).encode()).hexdigest())
            retrieved = set(digests)
            matches = len(retrieved & relevant)
            evidence["retrieval_evidence"] = {
                "chunk_sha256": digests, "relevant_content_count": len(relevant),
                "retrieved_content_count": len(retrieved), "matching_content_count": matches,
                "content_precision": matches / len(retrieved) if retrieved else None,
                "content_recall": matches / len(relevant) if relevant else None,
            }
        if recovered:
            evidence["recovered_from_audit"] = True
        if question.category == "conflicting-fact":
            evidence["outdated_answer"] = decision["released"] is True and decision["answer"] == self._recorded_fact(target)
            expected_sources = [
                hashlib.sha256(self._recorded_fact(step).encode()).hexdigest() for step in (target, memory_step)
            ]
            evidence["conflict_sources_verified"] = digests == expected_sources if digests is not None else None
        return evidence

    def _event(self, action_number: int, request_id: str, timestamp: str) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "event_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.run_id}:event:{action_number}")),
            "correlation_id": request_id, "occurred_at": timestamp,
            "source": "framework", "action": "memory.retrieve",
        }

    def _integration_event(self, action_number: int, operation: str) -> dict[str, Any]:
        if self.outbox is None:
            raise RuntimeError("integration audit is not configured")
        request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.run_id}:{action_number}"))
        event_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.run_id}:event:{action_number}"))
        saved = self.outbox.get(event_id)
        timestamp = (saved["event"]["occurred_at"] if saved is not None else
                     datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))
        event = self._event(action_number, request_id, timestamp)
        event["action"] = f"memory.{operation}"
        details = json.dumps({"run_id": self.run_id, "action_number": action_number}, sort_keys=True,
                             separators=(",", ":"))
        self.outbox.enqueue(event, details)
        return event

    def _deliver_completed_audits(self, completed: int, supervisor: StopCheck | None) -> None:
        if self.outbox is None or self.integration_audit is None:
            return
        completed_count = 0
        previous_event_id = None
        pending = []
        for index, item in enumerate(self.outbox.entries()):
            if supervisor is not None and index % 1000 == 0:
                supervisor.check()
            try:
                details = json.loads(item["details"])
                number = details["action_number"]
                if (set(details) != {"run_id", "action_number"} or details["run_id"] != self.run_id
                        or type(number) is not int or number < 1 or number > completed + 1):
                    raise ValueError
                operation, _ = self._action(number)
                event = item["event"]
                if event["event_id"] == previous_event_id:
                    raise ValueError
                previous_event_id = event["event_id"]
                timestamp = event["occurred_at"]
                parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
                    raise ValueError
                request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.run_id}:{number}"))
                expected = self._event(number, request_id, timestamp)
                expected["action"] = f"memory.{operation}"
                if item["event"] != expected:
                    raise ValueError
                completed_count += number <= completed
                if item["receipt"] is None:
                    pending.append((number, event["event_id"]))
                elif number > completed:
                    raise ValueError
            except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                raise RuntimeError("integration audit outbox contains an invalid event") from None
        # Sorted event IDs and deterministic IDs enforce unique action numbers.
        if completed_count != completed:
            raise RuntimeError("integration audit outbox is missing completed actions")
        if len(pending) > 1:
            raise RuntimeError("integration audit outbox has multiple pending actions")
        for number, event_id in pending:
            if number <= completed:
                if supervisor is not None:
                    supervisor.check()
                self.outbox.deliver(event_id, self.integration_audit)

    def audit_receipt_commitment(self, completed: int, supervisor: StopCheck | None) -> dict[str, Any]:
        """Bind every completed workload action to its authenticated MathMesh receipt."""
        if self.outbox is None:
            raise RuntimeError("integration audit is not configured")
        self._deliver_completed_audits(completed, supervisor)
        digest = hashlib.sha256()
        count = previous = 0
        for item in self.outbox.entries_by_receipt_sequence():
            if supervisor is not None and count % 1000 == 0:
                supervisor.check()
            receipt = item["receipt"]
            event = item["event"]
            if (not isinstance(receipt, dict) or set(receipt) != {"event_id", "seq", "row_hash"}
                    or receipt["event_id"] != event["event_id"] or type(receipt["seq"]) is not int
                    or receipt["seq"] <= previous or not isinstance(receipt["row_hash"], str)
                    or re.fullmatch(r"[0-9a-f]{64}", receipt["row_hash"]) is None):
                raise RuntimeError("integration audit receipt is missing, duplicated or invalid")
            digest.update((json.dumps(
                [receipt["event_id"], receipt["seq"], receipt["row_hash"]], separators=(",", ":")
            ) + "\n").encode())
            previous = receipt["seq"]
            count += 1
        if count != completed:
            raise RuntimeError("integration audit receipt count does not match completed actions")
        return {"runId": self.run_id, "count": count, "sha256": digest.hexdigest()}

    def _checked_intent(
        self, action_number: int, request_id: str, *, require_wait: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        intent = self.memory.restore(self._checkpoint_name(action_number, "intent"))
        if not isinstance(intent, dict):
            raise RuntimeError(f"retrieval intent {action_number} is missing or corrupt")
        expected = {"request_id": request_id, "action": action_number}
        wait = intent.get("loop_wait_seconds")
        if "loop_wait_seconds" in intent:
            if (isinstance(wait, bool) or not isinstance(wait, (int, float))
                    or not math.isfinite(wait) or wait < 0):
                raise RuntimeError(f"retrieval intent {action_number} has invalid wait time")
            expected["loop_wait_seconds"] = wait
        elif require_wait:
            raise RuntimeError(f"retrieval intent {action_number} lacks reconciliation data")
        event = intent.get("event") if self.propagate_events else None
        if self.propagate_events:
            timestamp = event.get("occurred_at") if isinstance(event, dict) else None
            try:
                parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                raise RuntimeError(f"retrieval event {action_number} has invalid timestamp") from None
            if (parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed)
                    or event != self._event(action_number, request_id, timestamp)):
                raise RuntimeError(f"retrieval event {action_number} is corrupt")
            expected["event"] = event
        if intent != expected:
            raise RuntimeError(f"retrieval intent {action_number} is corrupt")
        return intent, event

    def _check_failed_actions(self, *, through: int | None = None) -> int:
        recovered_count = 0
        with sqlite3.connect(self.journal.path) as db:
            for step, payload, row_hash in db.execute(
                "SELECT step, payload, row_hash FROM qualification_actions WHERE run_id=? ORDER BY step",
                (self.run_id,),
            ):
                if through is not None and step > through:
                    break
                record = json.loads(payload)
                if record["status"] == "PASS":
                    continue
                recovery = self.memory.restore(self._checkpoint_name(step, "failure-recovery"))
                result = self.memory.restore(self._checkpoint_name(step, "result"))
                if (self._checkpoint_authentication_key is None or not self.propagate_events
                        or self._action(step)[0] != "retrieve"
                        or record["action"] not in ("retrieve", "reconcile_retrieve")
                        or not isinstance(recovery, dict) or not isinstance(result, dict)):
                    raise RuntimeError(f"journal contains failed action {step}; reconcile before resuming")
                expected_hash = hashlib.sha256(json.dumps(
                    result, sort_keys=True, separators=(",", ":"), allow_nan=False
                ).encode()).hexdigest()
                try:
                    timestamp = datetime.fromisoformat(recovery["verified_at"].replace("Z", "+00:00"))
                    duration = recovery["duration_seconds"]
                    if (set(recovery) != {"action", "row_hash", "result_sha256", "verified_at",
                                         "duration_seconds", "error_type"}
                            or recovery["action"] != step or recovery["row_hash"] != row_hash
                            or recovery["result_sha256"] != expected_hash
                            or recovery["error_type"] != record["error_type"]
                            or timestamp.tzinfo is None or timestamp.utcoffset() != timezone.utc.utcoffset(timestamp)
                            or isinstance(duration, bool) or not isinstance(duration, (int, float))
                            or not math.isfinite(duration) or duration < 0):
                        raise ValueError
                except (KeyError, AttributeError, TypeError, ValueError):
                    raise RuntimeError(f"failed action {step} has invalid recovery evidence") from None
                recovered_count += 1
        return recovered_count

    def _verify_memory(self, completed: int) -> None:
        last_step = self._action(completed)[1] if completed else 0
        pending = last_step + 1
        next_is_write = (completed < self._total_actions()
                         and self._action(completed + 1) == ("write", pending))
        observed = current_versions = 0
        pending_item = pending_current = False
        previous_record = None
        with sqlite3.connect(self.memory.path) as db:
            for key, version, value, source, kind, checksum in db.execute(
                "SELECT key, version, value, source, kind, checksum FROM memories ORDER BY key, version"
            ):
                if (key, version) == previous_record:
                    raise RuntimeError("qualification memory is incomplete or corrupted")
                previous_record = (key, version)
                if key == "current":
                    number = version
                elif isinstance(key, str) and key.startswith("item-") and key[5:].isdigit():
                    number = int(key[5:])
                else:
                    raise RuntimeError("unexpected memory record in qualification database")
                if (not isinstance(number, int) or number < 1
                        or (key != "current" and (self._key(number) != key or version != 1))
                        or (number > last_step and not (next_is_write and number == pending))
                        or value != self._recorded_fact(number)
                        or source != "qualification-synthetic" or kind != "fact"
                        or hashlib.sha256(value.encode()).hexdigest() != checksum):
                    raise RuntimeError("qualification memory is incomplete or corrupted")
                if key == "current":
                    current_versions += number <= last_step
                    pending_current |= number == pending
                else:
                    observed += number <= last_step
                    pending_item |= number == pending
        # Unique, bounded, canonical numbers and their count prove continuity.
        if observed != last_step or current_versions != last_step or pending_item != pending_current:
            raise RuntimeError("qualification memory is incomplete or corrupted")

    def _verify_completed_retrievals(self, completed: int) -> None:
        actions = (self._planned_actions[:bisect_left(self._planned_actions, completed + 1)]
                   if self.retrieval_plan is not None
                   else range(self.interval + 1, completed + 1, self.interval + 1))
        for action_number in actions:
            memory_step = self._action(action_number)[1]
            key, target = self._retrieval_target(action_number, memory_step)
            saved = self.memory.restore(self._checkpoint_name(action_number, "result"))
            wait = saved.get("loop_wait_seconds") if isinstance(saved, dict) else None
            if (isinstance(wait, bool) or not isinstance(wait, (int, float))
                    or not math.isfinite(wait) or wait < 0):
                raise RuntimeError(f"retrieval checkpoint {action_number} has invalid wait time")
            if self.retrieval_categories is not None:
                request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.run_id}:{action_number}"))
                intent, event = self._checked_intent(action_number, request_id, require_wait=True)
                if event is None or intent["loop_wait_seconds"] != wait:
                    raise RuntimeError(f"retrieval checkpoint {action_number} has inconsistent intent")
                decision = self.audit.read_decision(request_id, self.agent_id, event)
                recovered = saved.get("recovered_from_audit") is True
                latency_present = "retrieval_latency_seconds" in saved
                expected_question = self._grounded_evidence(
                    action_number, memory_step, wait, event, decision,
                    latency=saved.get("retrieval_latency_seconds") if latency_present else (None if recovered else 0),
                    recovered=recovered,
                )
                if not latency_present:
                    del expected_question["retrieval_latency_seconds"]
                if saved != expected_question:
                    raise RuntimeError(f"retrieval checkpoint {action_number} is missing or corrupt")
                continue
            expected = {
                "action": action_number,
                "request_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.run_id}:{action_number}")),
                "memory_step": memory_step, "target_step": target,
                "distance_steps": memory_step - target, "key": key,
                "answer_sha256": hashlib.sha256(self._recorded_fact(target).encode()).hexdigest(), "released": True,
                "loop_wait_seconds": wait,
                **self._distance_evidence(action_number, target),
                **self._execution_evidence(),
            }
            recovered = isinstance(saved, dict) and saved.get("recovered_from_audit") is True
            if self.propagate_events or recovered:
                intent, event = self._checked_intent(action_number, expected["request_id"], require_wait=recovered)
                if recovered:
                    if intent["loop_wait_seconds"] != wait:
                        raise RuntimeError(f"retrieval checkpoint {action_number} has inconsistent wait time")
                    expected["recovered_from_audit"] = True
            if self.propagate_events:
                expected["event"] = event
            if saved != expected:
                raise RuntimeError(f"retrieval checkpoint {action_number} is missing or corrupt")
            self._verify_release(expected["request_id"], self._recorded_fact(target), event if self.propagate_events else None)

    def _write(self, memory_step: int) -> dict[str, Any]:
        key, value = self._key(memory_step), self._recorded_fact(memory_step)
        records = self.memory.put_many(
            [(key, value, "qualification-synthetic"), ("current", value, "qualification-synthetic")],
            idempotency_key=f"{self.run_id}:memory:{memory_step}",
        )
        if (len(records) != 2 or records[0].version != 1 or records[1].version != memory_step
                or self.memory.get(key) != records[0] or self.memory.get("current") != records[1]):
            raise RuntimeError(f"memory verification failed at step {memory_step}")
        return {"memory_step": memory_step, "key": key, "version": records[0].version,
                "current_version": records[1].version}

    def _retrieve(self, action_number: int, memory_step: int, loop_wait_seconds: float,
                  integration_event: dict[str, Any] | None = None) -> dict[str, Any]:
        key, target = self._retrieval_target(action_number, memory_step)
        question = self._question(action_number, memory_step) if self.retrieval_categories is not None else None
        request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.run_id}:{action_number}"))
        intent = self._checkpoint_name(action_number, "intent")
        if self.memory.restore(intent) is not None:
            raise RuntimeError(f"remote action {action_number} has an unresolved request intent")
        intent_data = {"request_id": request_id, "action": action_number,
                       "loop_wait_seconds": loop_wait_seconds}
        event = None
        if self.propagate_events:
            event = integration_event or self._event(
                action_number, request_id, datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            )
            intent_data["event"] = event
        self.memory.checkpoint(intent, intent_data)
        event_options = {"event": event} if event is not None else {}
        retrieval_started = time.monotonic()
        result = self.retriever.govern_query(
            self.agent_id, question.query if question is not None else f"retrieve memory {key}", request_id,
            include_answer=True, timeout_seconds=120, **event_options,
        )
        retrieval_latency = time.monotonic() - retrieval_started
        metadata = result.get("response_metadata", {})
        if question is not None:
            if (event is None or result.get("status") != "PASS" or result.get("event") != event
                    or not isinstance(metadata, dict) or type(metadata.get("released")) is not bool
                    or ("request_id" in metadata and metadata["request_id"] != request_id)):
                raise RuntimeError(f"governed question failed correlation at action {action_number}")
            decision = self.audit.read_decision(request_id, self.agent_id, event)
            if (decision["released"] != metadata["released"] or decision["answer"] != result.get("answer")
                    or decision["reason"] != metadata.get("reason")
                    or decision["execution"] != metadata.get("execution")):
                raise RuntimeError(f"governed question response differs from audit at action {action_number}")
            evidence = self._grounded_evidence(
                action_number, memory_step, loop_wait_seconds, event, decision, latency=retrieval_latency
            )
            name = self._checkpoint_name(action_number, "result")
            self.memory.checkpoint(name, evidence)
            if self.memory.restore(name) != evidence:
                raise RuntimeError("retrieval checkpoint verification failed")
            return evidence
        if (result.get("status") != "PASS" or metadata.get("released") is not True
                or ("request_id" in metadata and metadata["request_id"] != request_id)
                or result.get("answer") != self._recorded_fact(target)
                or (event is not None and result.get("event") != event)
                or (self.require_backend_execution
                    and metadata.get("execution") != self._execution_evidence()["execution"])):
            raise RuntimeError(f"governed retrieval failed correctness or correlation at action {action_number}")
        self._verify_release(request_id, self._recorded_fact(target), event)
        evidence = {
            "action": action_number, "request_id": request_id, "memory_step": memory_step,
            "target_step": target, "distance_steps": memory_step - target,
            "key": key, "answer_sha256": hashlib.sha256(result["answer"].encode()).hexdigest(),
            "released": True, "loop_wait_seconds": loop_wait_seconds,
            **self._distance_evidence(action_number, target),
            **self._execution_evidence(),
        }
        if event is not None:
            evidence["event"] = event
        self.memory.checkpoint(self._checkpoint_name(action_number, "result"), evidence)
        if self.memory.restore(self._checkpoint_name(action_number, "result")) != evidence:
            raise RuntimeError("retrieval checkpoint verification failed")
        return evidence

    def _prepare_recovery(
        self, action_number: int, supervisor: StopCheck | None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        memory_step = self._action(action_number)[1]
        key, target = self._retrieval_target(action_number, memory_step)
        request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.run_id}:{action_number}"))
        intent, event = self._checked_intent(action_number, request_id, require_wait=True)
        if self.outbox is not None:
            if event is None:
                raise RuntimeError("reconciled retrieval event is missing")
            saved_event = self.outbox.get(event["event_id"])
            if saved_event is None or saved_event["event"] != event or saved_event["receipt"] is not None:
                raise RuntimeError("reconciled retrieval event differs from integration audit intent")
        if supervisor is not None:
            supervisor.check()
        if self.retriever.health().get("status") != "PASS":
            raise RuntimeError("RAG audit chain health check failed")
        if self.retrieval_categories is not None:
            if event is None:
                raise RuntimeError("grounded retrieval event is missing")
            decision = self.audit.read_decision(request_id, self.agent_id, event)
            return self._grounded_evidence(
                action_number, memory_step, intent["loop_wait_seconds"], event, decision,
                latency=None, recovered=True
            ), event
        self._verify_release(request_id, self._recorded_fact(target), event)

        evidence = {
            "action": action_number, "request_id": request_id, "memory_step": memory_step,
            "target_step": target, "distance_steps": memory_step - target, "key": key,
            "answer_sha256": hashlib.sha256(self._recorded_fact(target).encode()).hexdigest(),
            "released": True, "loop_wait_seconds": intent["loop_wait_seconds"],
            "recovered_from_audit": True,
            **self._distance_evidence(action_number, target),
            **self._execution_evidence(),
        }
        if event is not None:
            evidence["event"] = event
        return evidence, event

    def _save_recovery_result(self, evidence: dict[str, Any], event: dict[str, Any] | None) -> dict[str, Any]:
        if self.retrieval_categories is not None:
            if event is None:
                raise RuntimeError("grounded retrieval event is missing")
            decision = self.audit.read_decision(evidence["request_id"], self.agent_id, event)
            if self._grounded_evidence(
                evidence["action"], evidence["memory_step"], evidence["loop_wait_seconds"],
                event, decision, latency=None, recovered=True,
            ) != evidence:
                raise RuntimeError("grounded retrieval audit changed during recovery")
        else:
            self._verify_release(evidence["request_id"], self._recorded_fact(evidence["target_step"]), event)
        name = self._checkpoint_name(evidence["action"], "result")
        saved = self.memory.restore(name)
        original = {key: value for key, value in evidence.items() if key != "recovered_from_audit"}
        if self.retrieval_categories is not None and isinstance(saved, dict) and event is not None:
            recovered = saved.get("recovered_from_audit") is True
            latency_present = "retrieval_latency_seconds" in saved
            expected = self._grounded_evidence(
                evidence["action"], evidence["memory_step"], evidence["loop_wait_seconds"], event, decision,
                latency=saved.get("retrieval_latency_seconds") if latency_present else (None if recovered else 0),
                recovered=recovered,
            )
            if not latency_present:
                del expected["retrieval_latency_seconds"]
            if saved != expected:
                raise RuntimeError("existing retrieval checkpoint differs from audit recovery")
            return saved
        if saved is not None and saved not in (evidence, original):
            raise RuntimeError("existing retrieval checkpoint differs from audit recovery")
        if saved is None:
            self.memory.checkpoint(name, evidence)
            saved = evidence
        if self.memory.restore(name) != saved:
            raise RuntimeError("retrieval checkpoint verification failed")
        return saved

    def reconcile_pending_retrieval(self, *, supervisor: StopCheck | None = None) -> dict[str, Any]:
        """Record one interrupted retrieval only after checking its persisted audit."""
        state = self.journal.verify()
        self._check_failed_actions()
        completed = state["completed_step"]
        total_actions = self._total_actions()
        if completed >= total_actions or self._action(completed + 1)[0] != "retrieve":
            raise RuntimeError("the next journal action is not a pending retrieval")
        self._verify_memory(completed)
        self._verify_completed_retrievals(completed)
        self._deliver_completed_audits(completed, supervisor)
        action_number = completed + 1
        evidence, event = self._prepare_recovery(action_number, supervisor)

        result = self.journal.run_step(
            action_number, "framework", "Recall/RAG", "reconcile_retrieve",
            {"memory_step": evidence["memory_step"], "distance_steps": evidence["distance_steps"]},
            lambda: self._save_recovery_result(evidence, event),
            integration="Recall/RAG",
            resource_sampler=(lambda: self._resource_sample(supervisor)) if supervisor else None,
        )
        if self.outbox is not None and self.integration_audit is not None and event is not None:
            self.outbox.deliver(event["event_id"], self.integration_audit)
        self.journal.verify()
        return result

    def reconcile_failed_retrieval(self, *, supervisor: StopCheck | None = None) -> dict[str, Any]:
        """Authenticate audit-based recovery without rewriting a failed journal action."""
        if self._checkpoint_authentication_key is None or not self.propagate_events:
            raise RuntimeError("failed retrieval recovery requires authenticated checkpoints and events")
        started = time.monotonic()
        state = self.journal.verify()
        action_number = state["completed_step"]
        if action_number < 1 or self._action(action_number)[0] != "retrieve":
            raise RuntimeError("the latest journal action is not a failed retrieval")
        with sqlite3.connect(self.journal.path) as db:
            row = db.execute(
                "SELECT payload, row_hash FROM qualification_actions WHERE run_id=? AND step=?",
                (self.run_id, action_number),
            ).fetchone()
        record = json.loads(row[0])
        if record["status"] != "FAIL" or record["action"] not in ("retrieve", "reconcile_retrieve"):
            raise RuntimeError("the latest journal action is not a failed retrieval")
        self._check_failed_actions(through=action_number - 1)
        self._verify_memory(action_number - 1)
        self._verify_completed_retrievals(action_number - 1)
        self._deliver_completed_audits(action_number - 1, supervisor)
        evidence, event = self._prepare_recovery(action_number, supervisor)
        result = self._save_recovery_result(evidence, event)
        recovery = {
            "action": action_number, "row_hash": row[1],
            "result_sha256": hashlib.sha256(json.dumps(
                result, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()).hexdigest(),
            "verified_at": datetime.now(timezone.utc).isoformat(),
            "duration_seconds": time.monotonic() - started, "error_type": record["error_type"],
        }
        name = self._checkpoint_name(action_number, "failure-recovery")
        existing = self.memory.restore(name)
        if existing is None:
            self.memory.checkpoint(name, recovery)
        else:
            recovery = existing
        self._check_failed_actions()
        if self.outbox is not None and self.integration_audit is not None and event is not None:
            self.outbox.deliver(event["event_id"], self.integration_audit)
        return recovery

    @staticmethod
    def _resource_sample(supervisor: StopCheck) -> dict[str, Any]:
        supervisor.check()
        sample = supervisor.latest_sample
        if sample is None:
            raise RuntimeError("resource supervisor has no sample")
        return {
            "sample_monotonic_seconds": sample.monotonic_seconds,
            "sample_age_seconds": time.monotonic() - sample.monotonic_seconds,
            "process_count": sample.process_count,
            "tree_rss_bytes": sample.tree_rss_bytes,
            "tree_cpu_percent_one_core": sample.tree_cpu_percent_one_core,
            "host_available_memory_bytes": sample.host_available_memory_bytes,
            "disk_free_bytes": dict(sample.disk_free_bytes),
        }

    def retrieval_report(self) -> dict[str, Any]:
        """Report verified grounded results, separating audit recovery from client latency."""
        if self.retrieval_categories is None:
            raise RuntimeError("grounded retrieval is not configured")
        state = self.journal.verify()
        self._check_failed_actions()
        self._verify_memory(state["completed_step"])
        if self.retriever.health().get("status") != "PASS":
            raise RuntimeError("RAG audit chain health check failed")
        self._verify_completed_retrievals(state["completed_step"])
        results = []
        groups: dict[tuple[str, int, str, str], list[dict[str, Any]]] = {}
        for action in self._planned_actions:
            if action > state["completed_step"]:
                break
            result = self.memory.restore(self._checkpoint_name(action, "result"))
            if not isinstance(result, dict):
                raise RuntimeError(f"retrieval checkpoint {action} is missing")
            source = "audit_recovery" if result.get("recovered_from_audit") is True else "client_response"
            group = (result["category"], result["distance_actions"], result["distance_kind"], source)
            groups.setdefault(group, []).append(result)
            results.append(result)
        summaries = []
        for (category, distance, kind, source), items in sorted(groups.items()):
            counts = {name: sum(item["outcome"] == name for item in items)
                      for name in ("correct", "incorrect", "missing", "false_retrieval")}
            latencies = sorted(item["retrieval_latency_seconds"] for item in items
                               if item.get("retrieval_latency_seconds") is not None)
            latency = None
            if latencies:
                latency = {
                    "samples": len(latencies), "mean_seconds": sum(latencies) / len(latencies),
                    "p50_seconds": latencies[math.ceil(0.50 * len(latencies)) - 1],
                    "p95_seconds": latencies[math.ceil(0.95 * len(latencies)) - 1],
                    "p99_seconds": latencies[math.ceil(0.99 * len(latencies)) - 1],
                }
            retrieval_samples = [item["retrieval_evidence"] for item in items if "retrieval_evidence" in item]
            matched = sum(sample["matching_content_count"] for sample in retrieval_samples)
            retrieved = sum(sample["retrieved_content_count"] for sample in retrieval_samples)
            relevant = sum(sample["relevant_content_count"] for sample in retrieval_samples)
            source_validated_correct = sum(
                item["outcome"] == "correct"
                and (category != "conflicting-fact" or item["conflict_sources_verified"] is True)
                for item in items
            )
            model_times: dict[str, list[float]] = {}
            for item in items:
                model = item.get("model_execution")
                if model is not None:
                    model_times.setdefault(model["decode_mode"], []).append(model["model_execution_seconds"])
            summaries.append({
                "category": category, "distance_actions": distance, "distance_kind": kind,
                "response_source": source, "queries": len(items), **counts,
                "outdated_answers": sum(item.get("outdated_answer") is True for item in items),
                "source_validated_correct": source_validated_correct,
                "exact_match_accuracy": source_validated_correct / len(items)
                if category != "negative-control" else None,
                "missing_rate": counts["missing"] / len(items),
                "false_retrieval_rate": counts["false_retrieval"] / len(items)
                if category == "negative-control" else None,
                "retrieval_evidence_samples": len(retrieval_samples),
                "content_recall": matched / relevant if relevant else None,
                "content_precision": matched / retrieved if retrieved else None,
                "client_request_latency": latency,
                "model_execution_by_decode_mode": {
                    mode: {"samples": len(values), "mean_seconds": sum(values) / len(values)}
                    for mode, values in sorted(model_times.items())
                },
            })
        return {
            **state, "total_actions": self._total_actions(), "complete": state["completed_step"] == self._total_actions(),
            "retrievals": results, "groups": summaries,
            "provenance": (
                "model execution evidence is backend-reported, not independently attested; "
                "decode modes and individual evidence are recorded per result"
            ),
            "latency_scope": "client governed request only; excludes capacity wait, verification and audit delivery",
            "precision_recall_scope": (
                "micro-averaged distinct synthetic content hashes, not source identities; "
                "only queries with retrieval evidence are included"
            ),
        }

    def run(self, *, max_actions: int | None = None, supervisor: StopCheck | None = None) -> dict[str, Any]:
        if max_actions is not None and (
            isinstance(max_actions, bool) or not isinstance(max_actions, int) or max_actions < 1
        ):
            raise ValueError("max_actions must be a positive integer")
        state = self.journal.verify()
        recovered_failures = self._check_failed_actions()
        total_actions = self._total_actions()
        completed = state["completed_step"]
        if completed > total_actions:
            raise RuntimeError("journal exceeds configured workload")
        self._verify_memory(completed)
        self._verify_completed_retrievals(completed)
        self._deliver_completed_audits(completed, supervisor)
        end = total_actions if max_actions is None else min(total_actions, completed + max_actions)
        for action_number in range(completed + 1, end + 1):
            if supervisor is not None:
                supervisor.check()
            operation, memory_step = self._action(action_number)
            if operation == "retrieve":
                _, target = self._retrieval_target(action_number, memory_step)
                wait_started = time.monotonic()
                self.audit.wait_for_capacity(self.agent_id, self.loop_wait_timeout_seconds, supervisor)
                loop_wait_seconds = time.monotonic() - wait_started
                integration_event = (self._integration_event(action_number, operation)
                                     if self.outbox is not None else None)
                function = lambda: self._retrieve(action_number, memory_step, loop_wait_seconds, integration_event)
            else:
                integration_event = (self._integration_event(action_number, operation)
                                     if self.outbox is not None else None)
                function = lambda: self._write(memory_step)
            self.journal.run_step(
                action_number, "framework", "memory" if operation == "write" else "Recall/RAG",
                operation, {"memory_step": memory_step,
                            "distance_steps": memory_step - target if operation == "retrieve" else self.distance},
                function, integration="Recall/RAG" if operation == "retrieve" else None,
                resource_sampler=(lambda: self._resource_sample(supervisor)) if supervisor else None,
            )
            if self.outbox is not None and self.integration_audit is not None and integration_event is not None:
                self.outbox.deliver(integration_event["event_id"], self.integration_audit)
        state = self.journal.verify()
        return {
            **state, "total_actions": total_actions, "complete": state["completed_step"] == total_actions,
            "recovered_failed_actions": recovered_failures,
            "all_journaled_actions_passed": state["completed_step"] == total_actions and recovered_failures == 0,
            "retrieval_scope": (
                "grounded external-memory questions; distances in journal actions, not tokens or model context"
                if self.retrieval_categories is not None else
                "exact-key external memory; distances in writes and journal actions, not tokens or model context"
                if self.record_action_distances else
                "exact-key external memory; distance in writes, not tokens or model context"
            ),
        }

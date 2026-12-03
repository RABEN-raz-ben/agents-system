"""Compile untrusted work proposals into a bounded local execution graph."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, replace
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from orchestration.auto_routing import task_affinity
from orchestration.goals import DYNAMIC_PLAN_VERSION, Criterion, GoalPlan, Step, memory_requested, parse_criteria, read_object
from orchestration.planning import InvalidTask
from orchestration.reports import InvalidReport, _valid_text
from orchestration.roles import ROLE_LIMIT, valid_role
from orchestration.strength import STRENGTH_CAPS
from strategy_contract import DynamicStrategy


Purpose = Literal["contribution", "review", "repair"]
Outcome = Literal["success", "failed", "skipped"]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,23}$")]
ShortText = Annotated[str, StringConstraints(min_length=1, max_length=240)]
Tool = Literal["memory.search"]


class TriggerProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    step: Identifier
    outcome: Literal["success", "failure"]


class WorkProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    key: Identifier
    objective: str = Field(min_length=1, max_length=400)
    role: str = Field(min_length=1, max_length=ROLE_LIMIT)
    reason: ShortText
    success: ShortText
    purpose: Purpose = "contribution"
    depends_on: list[Identifier] = Field(default_factory=list, max_length=4)
    profile: str | None = Field(default=None, min_length=1, max_length=48)
    tools: list[Tool] = Field(default_factory=list, max_length=1)
    max_output_tokens: int = Field(default=384, ge=1, le=384)
    when: TriggerProposal | None = None


class GraphProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    rationale: ShortText
    work: list[WorkProposal] = Field(min_length=1, max_length=4)

    @classmethod
    def parse(cls, raw: str) -> GraphProposal:
        try:
            return cls.model_validate(read_object(raw, 10_000))
        except ValidationError:
            raise InvalidReport("Invalid adaptive workflow proposal") from None


@dataclass(frozen=True)
class Assignment:
    """The remit is data. Execution rights are resolved by the registry and budget."""

    reason: str
    success: str
    max_output_tokens: int

    def as_data(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Trigger:
    dependency: str
    outcome: Literal["success", "failure"]


@dataclass(frozen=True)
class DynamicStep(Step):
    purpose: Purpose | None = None
    assignment: Assignment | None = None
    trigger: Trigger | None = None

    def as_data(self) -> dict:
        data = super().as_data()
        for name in ("purpose", "assignment", "trigger"):
            if data[name] is None:
                del data[name]
        return data


@dataclass(frozen=True)
class DynamicGoalPlan(GoalPlan):
    revision: int
    strategy: DynamicStrategy

    def as_data(self) -> dict:
        return {
            **super().as_data(),
            "version": DYNAMIC_PLAN_VERSION,
            "revision": self.revision,
            "strategy": self.strategy.as_data(),
        }

    @classmethod
    def from_data(cls, raw, registry, limits, *, strength=None) -> DynamicGoalPlan:
        if (not isinstance(raw, dict)
                or set(raw) != {"version", "mode", "rationale", "nodes", "acceptance_criteria", "revision", "strategy"}
                or type(raw["version"]) is not int or raw["version"] != DYNAMIC_PLAN_VERSION
                or raw["mode"] != "dynamic" or not _valid_text(raw["rationale"], 240)
                or not isinstance(raw["nodes"], list) or not 1 <= len(raw["nodes"]) <= limits.max_nodes
                or type(raw["revision"]) is not int):
            raise InvalidTask("Invalid adaptive workflow plan")
        try:
            strategy = DynamicStrategy.from_data(raw["strategy"])
        except ValueError:
            raise InvalidTask("Invalid persisted workflow strategy") from None
        revision = raw["revision"]
        if not 0 <= revision <= min(limits.max_retries, strategy.max_replans):
            raise InvalidTask("Adaptive workflow exceeds the revision limit")
        worker_cap = min(strategy.max_agents, limits.max_workers)
        if strength is not None:
            if strength not in STRENGTH_CAPS:
                raise InvalidTask("Invalid execution strength")
            worker_cap = min(worker_cap, STRENGTH_CAPS[strength])
        ids, objectives, nodes, depths = set(), set(), [], {}
        repair_targets, repairs = set(), set()
        assigned = 0
        for index, value in enumerate(raw["nodes"]):
            node = _read_node(value, registry, ids, strategy, final=index == len(raw["nodes"]) - 1,
                              single=len(raw["nodes"]) == 1)
            if node.purpose == "repair":
                target = node.trigger.dependency
                if target in repair_targets or target in repairs:
                    raise InvalidTask("A workflow assignment may have only one nonrecursive repair")
                repair_targets.add(target)
                repairs.add(node.id)
            if node.kind != "synthesis":
                objective = _objective_key(node.objective)
                if not objective or objective in objectives:
                    raise InvalidTask("Duplicate workflow work")
                objectives.add(objective)
                assigned += int(node.id != "repair-1")
                depths[node.id] = 1 + max((depths[key] for key in node.dependencies), default=0)
                if depths[node.id] > limits.max_depth:
                    raise InvalidTask("Adaptive workflow exceeds the dependency depth")
            ids.add(node.id)
            nodes.append(node)
        if assigned > worker_cap or ("repair-1" in ids) != bool(revision):
            raise InvalidTask("Adaptive workflow exceeds the delegation limit")
        return cls("dynamic", raw["rationale"], tuple(nodes), parse_criteria(raw["acceptance_criteria"]),
                   revision, strategy)

    def action(self, step: DynamicStep, checkpoints: dict) -> Literal["run", "wait", "skip", "blocked"]:
        if any(key not in checkpoints for key in step.dependencies):
            return "wait"
        outcomes = {key: checkpoint_outcome(checkpoints[key]) for key in step.dependencies}
        if step.kind == "synthesis":
            repaired = {node.trigger.dependency for node in self.nodes if node.trigger
                        and node.trigger.outcome == "failure" and outcomes.get(node.id) == "success"}
            unresolved = {key for key, value in outcomes.items() if value == "failed"} - repaired
            return "blocked" if unresolved else "run"
        if step.trigger:
            expected = "failed" if step.trigger.outcome == "failure" else "success"
            if outcomes.pop(step.trigger.dependency) != expected:
                return "skip"
        if "failed" in outcomes.values():
            return "blocked"
        return "skip" if "skipped" in outcomes.values() else "run"


def terminal_checkpoint(outcome: Literal["failed", "skipped"]) -> dict:
    if outcome not in ("failed", "skipped"):
        raise InvalidTask("Unknown workflow outcome")
    return {"workflow_outcome": outcome}


def checkpoint_outcome(result: dict) -> Outcome:
    if not isinstance(result, dict):
        raise InvalidTask("Invalid workflow checkpoint")
    if "workflow_outcome" not in result:
        return "success"
    value = result["workflow_outcome"]
    if set(result) == {"workflow_outcome"} and value in ("failed", "skipped"):
        return value
    raise InvalidTask("Invalid workflow terminal outcome")


def _objective_key(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold()))


def _read_node(raw, registry, previous, strategy, *, final, single) -> DynamicStep:
    required = {"id", "agent", "objective", "dependencies", "capabilities", "kind"}
    optional = {"assigned_role", "purpose", "assignment", "trigger"}
    if (not isinstance(raw, dict) or not required <= raw.keys() <= required | optional
            or not isinstance(raw["id"], str) or raw["id"] in previous
            or not isinstance(raw["agent"], str) or not _valid_text(raw["objective"], 400)
            or not isinstance(raw["dependencies"], list)
            or any(not isinstance(key, str) or key not in previous for key in raw["dependencies"])
            or len(set(raw["dependencies"])) != len(raw["dependencies"])):
        raise InvalidTask("Invalid workflow node or dependency")
    key, agent, kind = raw["id"], raw["agent"], raw["kind"]
    dependencies, tools = tuple(raw["dependencies"]), raw["capabilities"]
    try:
        profile = registry[agent]
    except KeyError:
        raise InvalidTask("Unknown workflow execution profile") from None
    if tools not in ([], ["memory.search"]) or any(tool not in profile.tools for tool in tools):
        raise InvalidTask("Invalid workflow tool grant")
    if final and not single:
        if ((key, agent, kind) != ("synthesis", "manager", "synthesis") or set(dependencies) != previous
                or tools or set(raw) != required):
            raise InvalidTask("Invalid workflow synthesis")
        return DynamicStep(key, agent, raw["objective"], dependencies, (), kind)
    if (agent == "manager" or kind != ("answer" if single else "specialist")
            or (key != "answer" if single else not re.fullmatch(r"(?:step-[1-4]|repair-1)", key))
            or not valid_role(raw.get("assigned_role"))
            or raw.get("purpose") not in ("contribution", "review", "repair")):
        raise InvalidTask("Invalid workflow agent assignment")
    purpose = raw["purpose"]
    if purpose == "review" and (not dependencies or not strategy.independent_review):
        raise InvalidTask("An independent review requires authorized evidence")
    assignment = raw.get("assignment")
    if (not isinstance(assignment, dict) or set(assignment) != {"reason", "success", "max_output_tokens"}
            or not _valid_text(assignment["reason"], 240) or not _valid_text(assignment["success"], 240)
            or type(assignment["max_output_tokens"]) is not int
            or not 1 <= assignment["max_output_tokens"] <= min(profile.max_output_tokens, 384)):
        raise InvalidTask("Invalid workflow agent remit")
    trigger = None
    if "trigger" in raw:
        gate = raw["trigger"]
        if (not isinstance(gate, dict) or set(gate) != {"dependency", "outcome"}
                or gate["dependency"] not in dependencies or gate["outcome"] not in ("success", "failure")):
            raise InvalidTask("Invalid workflow condition")
        trigger = Trigger(gate["dependency"], gate["outcome"])
    if (purpose == "repair") != bool(trigger and trigger.outcome == "failure") or (
        key == "repair-1" and purpose != "repair"
    ):
        raise InvalidTask("A repair requires an explicit failed dependency")
    return DynamicStep(key, agent, raw["objective"], dependencies, tuple(tools), kind,
                       assigned_role=raw["assigned_role"], purpose=purpose,
                       assignment=Assignment(**assignment), trigger=trigger)


def _ordered(proposal):
    pending = {item.key: item for item in proposal.work}
    if len(pending) != len(proposal.work):
        raise InvalidTask("Duplicate workflow node")
    ordered, resolved = [], set()
    while pending:
        ready = [item for item in pending.values() if resolved.issuperset(item.depends_on)]
        if not ready:
            raise InvalidTask("Cyclic or missing workflow dependency")
        ordered.extend(ready)
        for item in ready:
            del pending[item.key]
            resolved.add(item.key)
    return ordered


def compile_graph(proposal: GraphProposal, *, goal: str, criteria: tuple[Criterion, ...], registry, limits,
                  candidates, worker_cap: int, allowance: int, strategy: DynamicStrategy | None = None,
                  strength=None) -> DynamicGoalPlan:
    """Use model suggestions only to choose work inside the run's available profiles and resources."""
    strategy = DynamicStrategy() if strategy is None else strategy
    workers = len(proposal.work)
    capacity = min(worker_cap, allowance, limits.max_workers, strategy.max_agents)
    if not candidates or workers > capacity or workers + int(workers > 1) > limits.max_nodes:
        raise InvalidTask("Adaptive workflow exceeds available resources")
    ordered = _ordered(proposal)
    single = workers == 1
    ids = {item.key: "answer" if single else f"step-{index}" for index, item in enumerate(ordered, 1)}
    nodes = []
    for item in ordered:
        available = [key for key in candidates if key != "manager" and set(item.tools) <= set(registry[key].tools)]
        if (not available or (item.tools and not memory_requested(goal))
                or (item.profile is not None and item.profile not in available)):
            raise InvalidTask("Workflow requested an unavailable profile or tool")
        if item.when and item.when.step not in item.depends_on:
            raise InvalidTask("Workflow condition must reference a dependency")
        profile = item.profile or max(available, key=lambda key: task_affinity(registry[key], item.objective))
        trigger = Trigger(ids[item.when.step], item.when.outcome) if item.when else None
        assignment = Assignment(item.reason, item.success, min(item.max_output_tokens, registry[profile].max_output_tokens))
        nodes.append(DynamicStep(ids[item.key], profile, item.objective, tuple(ids[key] for key in item.depends_on),
                                 tuple(item.tools), "answer" if single else "specialist",
                                 assigned_role=item.role, purpose=item.purpose, assignment=assignment, trigger=trigger))
    if not single:
        nodes.append(DynamicStep("synthesis", "manager", "Synthesize the supported workflow evidence.",
                                 tuple(node.id for node in nodes), (), "synthesis"))
    plan = DynamicGoalPlan("dynamic", proposal.rationale, tuple(nodes), criteria, 0, strategy)
    return DynamicGoalPlan.from_data(plan.as_data(), registry, limits, strength=strength)


class RepairProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    objective: str = Field(min_length=1, max_length=400)
    role: str = Field(min_length=1, max_length=ROLE_LIMIT)
    reason: ShortText
    success: ShortText

    @classmethod
    def parse(cls, raw: str) -> RepairProposal:
        try:
            return cls.model_validate(read_object(raw, 2_000))
        except ValidationError:
            raise InvalidReport("Invalid adaptive workflow repair") from None


def revise_graph(plan: DynamicGoalPlan, replacement: RepairProposal, *, failed_id: str, checkpoints: dict,
                 registry, limits, strength=None) -> DynamicGoalPlan:
    """Keep every started remit immutable, adding one bounded replacement for unfinished work."""
    if (plan.revision >= min(plan.strategy.max_replans, limits.max_retries)
            or len(plan.nodes) >= limits.max_nodes or len(plan.nodes) == 1
            or failed_id not in checkpoints or checkpoint_outcome(checkpoints[failed_id]) != "failed"):
        raise InvalidTask("Adaptive workflow cannot be revised")
    failed = next((node for node in plan.nodes if node.id == failed_id and node.kind == "specialist"), None)
    if failed is None or failed.purpose == "repair" or any(
        node.trigger == Trigger(failed_id, "failure") for node in plan.nodes
    ):
        raise InvalidTask("Only an original specialist without a repair may be revised")
    new = DynamicStep("repair-1", failed.agent, replacement.objective,
                      (*failed.dependencies, failed_id), (), "specialist", assigned_role=replacement.role,
                      purpose="repair", trigger=Trigger(failed_id, "failure"),
                      assignment=Assignment(replacement.reason, replacement.success, failed.assignment.max_output_tokens))
    nodes = []
    for node in plan.nodes:
        if node.id in checkpoints:
            nodes.append(node)
        elif node.kind == "synthesis":
            nodes.append(replace(node, dependencies=tuple(item.id for item in nodes)))
        elif failed_id in node.dependencies:
            dependencies = tuple(new.id if key == failed_id else key for key in node.dependencies)
            trigger = node.trigger
            if trigger and trigger.dependency == failed_id:
                trigger = replace(trigger, dependency=new.id)
            nodes.append(replace(node, dependencies=dependencies, trigger=trigger))
        else:
            nodes.append(node)
        if node.id == failed_id:
            nodes.append(new)
    revised = replace(plan, nodes=tuple(nodes), revision=plan.revision + 1)
    return DynamicGoalPlan.from_data(revised.as_data(), registry, limits, strength=strength)

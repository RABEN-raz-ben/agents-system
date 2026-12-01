"""Versioned goal plans. The runtime owns node IDs, dependencies and grants."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agents import AgentRegistry
from orchestration.improvement_policy import validate_config
from orchestration.planning import EngineLimits, InvalidTask
from orchestration.reports import InvalidReport, _unique_fields, _valid_text
from orchestration.exact_checks import arithmetic_result, required_literals


PlanMode = Literal["direct", "specialist", "multi_agent", "workflow"]
MODES = ("auto", "direct", "specialist", "multi_agent", "workflow")
PLAN_VERSION = 1
_MEMORY_REQUEST = re.compile(
    r"\b(?:project (?:notes|documents|knowledge)|shared (?:notes|documents|knowledge))\b"
    r"|(?:מסמכי הפרויקט|מסמכים משותפים|הערות הפרויקט|הערות משותפות|ידע משותף)", re.I,
)
_ORDERED_GOAL = re.compile(r"\b(?:then|afterwards|after that)\b|(?:לאחר מכן|אחר כך|ואז)", re.I)
_LIST_ITEM = re.compile(r"^[ \t]*(?:[-*•]|[0-9]{1,3}[.)])[ \t]+(.+)$", re.M)


class PlannedWork(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    objective: str = Field(min_length=1, max_length=400)
    specialist: str = Field(min_length=1, max_length=48)


class PlanProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: PlanMode
    rationale: str = Field(min_length=1, max_length=240)
    work: list[PlannedWork] = Field(max_length=4)
    acceptance_criteria: list[str] = Field(max_length=5)

    @classmethod
    def parse(cls, raw: str) -> PlanProposal:
        try:
            proposal = cls.model_validate(read_object(raw, 8_000))
        except ValidationError:
            raise InvalidReport("Invalid plan proposal fields") from None
        if not _valid_text(proposal.rationale, 240) or any(
            not _valid_text(item, 300) for item in proposal.acceptance_criteria
        ) or any(not _valid_text(work.objective, 400) for work in proposal.work):
            raise InvalidReport("Invalid plan proposal text")
        return proposal


def read_object(raw: str, limit: int) -> dict:
    if not _valid_text(raw, limit):
        raise InvalidReport("Invalid structured response text")
    body = raw.strip()
    opening, newline, rest = body.partition("\n")
    if newline and opening.rstrip().casefold() in {"```", "```json"} and rest.endswith("\n```"):
        body = rest[:-4]
    try:
        value = json.loads(body, object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        raise InvalidReport("Expected a single JSON object") from None
    if not isinstance(value, dict):
        raise InvalidReport("Expected a single JSON object")
    return value


def memory_requested(goal: str) -> bool:
    return bool(_MEMORY_REQUEST.search(goal))


def heuristic_mode(goal: str, registry: AgentRegistry, *, ordered_min_chars: int = 160) -> PlanMode:
    if memory_requested(goal):
        return "workflow" if _ORDERED_GOAL.search(goal) else "specialist"
    if len(goal) >= ordered_min_chars and _ORDERED_GOAL.search(goal):
        return "workflow"
    if len(_LIST_ITEM.findall(goal)) >= 3:
        return "multi_agent"
    if len(goal) > 600:
        return "specialist" if registry.ranked(goal)[0].affinity(goal) else "direct"
    return "direct"


def planning_preferences(goal, registry, requested_mode, *, planning_config=None):
    """Apply an explicitly supplied policy before existing capacity, grant and DAG checks."""
    if planning_config is None:
        selected = heuristic_mode(goal, registry) if requested_mode == "auto" else requested_mode
        return selected, registry.ranked(goal)
    config = validate_config(planning_config)
    selected = (heuristic_mode(goal, registry, ordered_min_chars=config["ordered_min_chars"])
                if requested_mode == "auto" else requested_mode)
    return selected, registry.ranked(goal, keyword_boundary_weight=config["keyword_boundary_weight"])


@dataclass(frozen=True)
class Step:
    id: str
    agent: str
    objective: str
    dependencies: tuple[str, ...]
    capabilities: tuple[str, ...]
    kind: Literal["answer", "specialist", "synthesis"]

    def as_data(self) -> dict:
        return {**asdict(self), "dependencies": list(self.dependencies), "capabilities": list(self.capabilities)}


@dataclass(frozen=True)
class Criterion:
    id: str
    description: str


@dataclass(frozen=True)
class GoalPlan:
    mode: PlanMode
    rationale: str
    nodes: tuple[Step, ...]
    acceptance_criteria: tuple[Criterion, ...]

    def as_data(self) -> dict:
        return {"version": PLAN_VERSION, "mode": self.mode, "rationale": self.rationale,
                "nodes": [node.as_data() for node in self.nodes],
                "acceptance_criteria": [asdict(item) for item in self.acceptance_criteria]}

    @classmethod
    def from_data(cls, raw: dict, registry: AgentRegistry, limits: EngineLimits) -> GoalPlan:
        if (not isinstance(raw, dict) or set(raw) != {"version", "mode", "rationale", "nodes", "acceptance_criteria"}
                or type(raw["version"]) is not int or raw["version"] != PLAN_VERSION
                or raw["mode"] not in MODES[1:] or not _valid_text(raw["rationale"], 240)
                or not isinstance(raw["nodes"], list) or not 1 <= len(raw["nodes"]) <= limits.max_nodes
                or not isinstance(raw["acceptance_criteria"], list) or len(raw["acceptance_criteria"]) > 12):
            raise InvalidTask("Invalid or unsupported goal plan")
        mode = raw["mode"]
        agents = {item["id"] for item in registry.describe()}
        nodes = []
        for index, item in enumerate(raw["nodes"], 1):
            if (not isinstance(item, dict) or set(item) != {"id", "agent", "objective", "dependencies", "capabilities", "kind"}
                    or not isinstance(item["agent"], str) or item["agent"] not in agents
                    or not _valid_text(item["objective"], 400) or not isinstance(item["dependencies"], list)
                    or not isinstance(item["capabilities"], list)):
                raise InvalidTask("Invalid goal plan node")
            agent = registry[item["agent"]]
            if item["capabilities"] not in ([], ["memory.search"]) or any(
                name not in agent.tools for name in item["capabilities"]
            ):
                raise InvalidTask("Invalid goal plan capability")
            if mode == "direct":
                expected = ("answer", "answer", [], "manager")
            elif mode == "specialist":
                expected = ("answer", "answer", [], agent.id if agent.id != "manager" else None)
            elif index == len(raw["nodes"]):
                expected = ("synthesis", "synthesis", [node.id for node in nodes], "manager")
            else:
                chain = [nodes[-1].id] if nodes and mode == "workflow" else []
                expected = (f"step-{index}", "specialist", chain, agent.id if agent.id != "manager" else None)
            if (item["id"], item["kind"], item["dependencies"], item["agent"]) != expected:
                raise InvalidTask("Invalid goal plan topology")
            if item["kind"] == "synthesis" and item["capabilities"]:
                raise InvalidTask("Synthesis cannot use tools")
            nodes.append(Step(item["id"], agent.id, item["objective"], tuple(item["dependencies"]),
                              tuple(item["capabilities"]), item["kind"]))
        if mode in {"direct", "specialist"}:
            if len(nodes) != 1 or (mode == "direct" and nodes[0].capabilities):
                raise InvalidTask("Answer plans must contain a single node")
        elif not 2 <= len(nodes) - 1 <= min(limits.max_workers, limits.max_depth if mode == "workflow" else 8):
            raise InvalidTask("Invalid goal plan delegation bounds")
        elif len({step.agent for step in nodes}) != len(nodes):
            raise InvalidTask("A specialist may occur once in a goal plan")
        criteria = []
        allowed_ids = {"arithmetic", "synthesis-anchors"} | {
            f"{kind}-{index}" for kind in ("criterion", "literal") for index in range(1, 6)
        }
        for item in raw["acceptance_criteria"]:
            if (not isinstance(item, dict) or set(item) != {"id", "description"}
                    or not isinstance(item["id"], str) or item["id"] not in allowed_ids
                    or not _valid_text(item["description"], 300)):
                raise InvalidTask("Invalid goal plan acceptance criterion")
            criteria.append(Criterion(item["id"], item["description"]))
        if len({item.id for item in criteria}) != len(criteria):
            raise InvalidTask("Duplicate goal plan acceptance criterion")
        return cls(mode, raw["rationale"], tuple(nodes), tuple(criteria))


def build_plan(goal: str, requested: str, selected: PlanMode, proposal: PlanProposal | None,
               registry: AgentRegistry, limits: EngineLimits, candidates: list[str], allowance: int) -> GoalPlan:
    """Place bounded work on deterministically generated stages, independent of model output."""
    mode = selected if requested == "auto" else requested
    capacity = min(limits.max_workers, limits.max_nodes - 1, len(candidates), allowance, 4)
    if mode == "workflow":
        capacity = min(capacity, limits.max_depth)
    constrained = False
    if mode in {"multi_agent", "workflow"} and capacity < 2:
        mode = "specialist" if candidates and allowance >= 1 else "direct"
        constrained = True
    if mode == "specialist" and (not candidates or allowance < 1):
        mode = "direct"
        constrained = True
    rationale = {
        "direct": "One response handles this goal within the available resources.",
        "specialist": "One specialist handles the requested work.",
        "multi_agent": "Independent specialists produce evidence before synthesis.",
        "workflow": "Specialists work in sequence before synthesis.",
    }[mode]
    if constrained:
        rationale = "Available model and execution capacity reduced the requested delegation. " + rationale
    elif proposal and proposal.mode == mode:
        rationale = proposal.rationale.strip()
    descriptions = list(dict.fromkeys(item.strip() for item in (proposal.acceptance_criteria if proposal else [])))
    criteria = tuple(Criterion(f"criterion-{index}", value) for index, value in enumerate(descriptions, 1))
    criteria += tuple(Criterion(f"literal-{index}", f"Preserve exact text: {value}")
                      for index, value in enumerate(required_literals(goal), 1))
    if arithmetic_result(goal) is not None:
        criteria += (Criterion("arithmetic", "Check the result of the stated arithmetic expression."),)
    if mode in ("multi_agent", "workflow"):
        criteria += (Criterion("synthesis-anchors", "Check delegated numeric claims and references."),)
    if mode == "direct":
        return GoalPlan(mode, rationale, (Step("answer", "manager", "Answer the current request.", (), (), "answer"),), criteria)
    defaults = [item[:400] for item in _LIST_ITEM.findall(goal)[:4]]
    proposed = proposal.work if proposal and proposal.mode == mode else []
    count = 1 if mode == "specialist" else min(capacity, max(2, len(proposed), len(defaults)))
    remaining = list(candidates)
    nodes = []
    for index in range(count):
        suggestion = proposed[index] if index < len(proposed) else None
        objective = (suggestion.objective.strip() if suggestion else defaults[index] if index < len(defaults) else
                     "Address the goal using your specialty." if index == 0 or mode == "multi_agent" else
                     "Review the earlier work against the requested outcome and identify corrections.")
        agent_id = max(remaining, key=lambda item: (
            int(memory_requested(goal) and "memory.search" in registry[item].tools),
            int(suggestion is not None and suggestion.specialist == item), registry[item].affinity(objective),
        ))
        remaining.remove(agent_id)
        tools = ("memory.search",) if memory_requested(goal) and "memory.search" in registry[agent_id].tools else ()
        dependencies = (nodes[-1].id,) if nodes and mode == "workflow" else ()
        node_id = "answer" if mode == "specialist" else f"step-{index + 1}"
        kind = "answer" if mode == "specialist" else "specialist"
        nodes.append(Step(node_id, agent_id, objective, dependencies, tools, kind))
    if mode != "specialist":
        nodes.append(Step("synthesis", "manager", "Synthesize and attribute the specialist evidence.",
                          tuple(node.id for node in nodes), (), "synthesis"))
    return GoalPlan(mode, rationale, tuple(nodes), criteria)

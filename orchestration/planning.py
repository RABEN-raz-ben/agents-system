"""Construct an immutable DAG before any model receives operator data."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from agents import Agent, AgentRegistry
from orchestration.auto_routing import route_goal, task_affinity
from orchestration.roles import task_role
from orchestration.strength import STRENGTH_CAPS, Strength


class InvalidTask(ValueError):
    pass


@dataclass(frozen=True)
class EngineLimits:
    max_active: int = 2
    max_queued: int = 8
    max_workers: int = 3
    max_depth: int = 2
    max_nodes: int = 6
    max_retries: int = 1
    max_tokens: int = 24_000
    timeout_seconds: float = 90
    max_prompt_chars: int = 4_000

    def __post_init__(self) -> None:
        bounds = {
            "max_active": (1, 16), "max_queued": (0, 128), "max_workers": (1, 8),
            "max_depth": (1, 4), "max_nodes": (2, 16), "max_retries": (0, 2),
            "max_tokens": (1, 256_000), "max_prompt_chars": (1, 16_000),
        }
        for key, (low, high) in bounds.items():
            value = getattr(self, key)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"Invalid run limit {key}")
        if type(self.timeout_seconds) not in (int, float) or not (
            math.isfinite(self.timeout_seconds) and 0 < self.timeout_seconds <= 900
        ):
            raise ValueError("Invalid task timeout")


@dataclass(frozen=True)
class Node:
    id: str
    agent: Agent
    parent_id: str | None
    depth: int
    delegate: Node | None = None
    focus: tuple[tuple[int, str], ...] = ()
    assigned_role: str | None = None
    objective: str | None = None

    def metadata(self) -> dict:
        info = {"node_id": self.id, "agent": self.agent.id,
                "parent_id": self.parent_id, "depth": self.depth}
        if self.assigned_role:
            info["assigned_role"] = self.assigned_role
        if self.focus:
            info["focus_items"] = [number for number, _ in self.focus]
        return info


def _assign_items(prompt: str, workers: list[Agent]) -> dict[str, list[tuple[int, str]]]:
    assignments = {worker.id: [] for worker in workers}
    # Divide explicit lists by specialty. Short requests use each assigned role's remit.
    items = re.findall(r"^[ \t]*(?:[-*•]|[0-9]{1,3}[.)])[ \t]+(.+)$", prompt, re.MULTILINE)
    if 2 <= len(items) <= 16:
        for number, item in enumerate(items, 1):
            worker = max(workers, key=lambda role: (role.affinity(item), -len(assignments[role.id])))
            assignments[worker.id].append((number, item[:400]))
    return assignments


def plan(prompt: str, workers: list[str] | None, registry: AgentRegistry,
         limits: EngineLimits, *, strength: Strength | None = None) -> tuple[Node, ...]:
    capacity = min(limits.max_workers, limits.max_nodes - 1)
    if strength is not None:
        if strength not in STRENGTH_CAPS:
            raise InvalidTask("Unknown execution strength")
        capacity = min(capacity, STRENGTH_CAPS[strength])

    if workers is None and strength == "instant":
        return ()
    if workers is None and strength is not None:
        ranked = sorted(registry.ranked(prompt), key=lambda role: -task_affinity(role, prompt))
        matching = [role for role in ranked if task_affinity(role, prompt)]
        objectives = route_goal(prompt, registry, needs_memory=False).objectives
        slots = min(capacity, max(len(matching), len(objectives)))
        chosen = ranked[:slots]
        if not chosen:
            # Very short, unclassified messages can be answered by the manager.
            if len(prompt.split()) < 3:
                return ()
            chosen = ranked[:1]
    elif workers is None:
        chosen = registry.ranked(prompt)[:min(2, capacity)]
    else:
        if (not isinstance(workers, list) or not 1 <= len(workers) <= capacity
                or any(not isinstance(item, str) or item == "manager" for item in workers)
                or len(set(workers)) != len(workers)):
            raise InvalidTask("Select distinct worker IDs within the configured task limit")
        try:
            chosen = [registry[worker] for worker in workers]
        except KeyError:
            raise InvalidTask("Unknown worker ID") from None

    # Reserve all requested root nodes; only one branch receives an optional review chain.
    assignments = _assign_items(prompt, chosen)
    taken = {agent.id for agent in chosen} | {"manager"}
    nodes = []
    delegated = False
    for index, agent in enumerate(chosen, 1):
        branch = [agent]
        while (not delegated and len(branch) < limits.max_depth
               and len(taken) < limits.max_nodes
               and (strength is None or len(taken) - 1 < capacity)):
            following = next((key for key in branch[-1].delegates if key not in taken
                              and (workers is None or strength is None or task_affinity(registry[key], prompt))), None)
            if following is None:
                break
            taken.add(following)
            branch.append(registry[following])
            if workers is None:
                break
        delegated = delegated or len(branch) > 1
        child = None
        for level in range(len(branch), 0, -1):
            node_id = f"worker-{index}" + ".1" * (level - 1)
            parent = "manager" if level == 1 else node_id.rsplit(".", 1)[0]
            focus = tuple(assignments[agent.id])
            role = objective = None
            if workers is None:
                objective = " ".join(item for _, item in focus) or prompt
                remit = "Review" if level > 1 else "Analyze" if index == 1 else "Evaluate alternatives for"
                role = task_role(f"{remit} {objective}")
            child = Node(node_id, branch[level - 1], parent, level, child, focus, role, objective)
        nodes.append(child)
    return tuple(nodes)

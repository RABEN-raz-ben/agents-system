"""Trusted, operator-installed specialist profiles and deterministic role selection."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path


_PROFILE_ID = re.compile(r"[a-z][a-z0-9_]{0,47}")
_BUILTINS = Path(__file__).with_name("profiles.json")
_REPORT = "agent-report-v1"
PROFILE_VERSION = 1


@dataclass(frozen=True)
class Agent:
    id: str
    label: str
    role: str
    tools: tuple[str, ...]
    keywords: tuple[str, ...]
    delegates: tuple[str, ...]
    model: str
    max_output_tokens: int

    def affinity(self, text: str, *, keyword_boundary_weight: int = 0) -> int:
        folded = text.casefold()
        score = sum(word.casefold() in folded for word in self.keywords)
        if keyword_boundary_weight:
            # Keep partial matches useful for inflected words; prefer unambiguous whole terms.
            score += keyword_boundary_weight * sum(
                bool(re.search(r"(?<!\w)" + re.escape(word.casefold()) + r"(?!\w)", folded))
                for word in self.keywords)
        return score

    def describe(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "role": self.role,
            "model": self.model,
            "tools": list(self.tools),
            "permissions": ["read shared project notes"] if self.tools else [],
            "limits": {"max_output_tokens": self.max_output_tokens},
            "memory_scope": "project/shared" if self.tools else "task/worker_reports",
            "output_format": _REPORT,
            "delegates": list(self.delegates),
            "keywords": list(self.keywords),
        }


def _text(value: object, name: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Invalid agent {name}")
    return value.strip()


def _strings(value: object, name: str, item_limit: int) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > 32:
        raise ValueError(f"Invalid agent {name}")
    items = tuple(_text(item, name, item_limit) for item in value)
    if len(set(items)) != len(items):
        raise ValueError(f"Duplicate agent {name}")
    return items


def _read_profiles(path: Path) -> list[Agent]:
    with path.open(encoding="utf-8") as handle:
        raw = handle.read(160_001)
    if len(raw) > 160_000:
        raise ValueError("Agent profile file is too large")
    rows = json.loads(raw)
    if isinstance(rows, dict):
        if (set(rows) != {"version", "agents"} or type(rows["version"]) is not int
                or rows["version"] != PROFILE_VERSION):
            raise ValueError("Unsupported agent profile manifest")
        rows = rows["agents"]
    if not isinstance(rows, list) or len(rows) > 64:
        raise ValueError("Expected an array of up to 64 agent profiles")
    profiles = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid agent profile")
        agent_id = _text(row.get("id"), "id", 48)
        if not _PROFILE_ID.fullmatch(agent_id) or agent_id == "user":
            raise ValueError("Invalid agent id")
        tools = _strings(row.get("tools", []), "tools", 48)
        if set(tools) - {"memory.search"}:
            raise ValueError("The engine only supports the shared memory search permission")
        cap = row.get("max_output_tokens", 512)
        if type(cap) is not int or not 256 <= cap <= 2048:
            raise ValueError("Agent output limit must be between 256 and 2048 tokens")
        route = _text(row.get("model", agent_id), "model routing key", 48)
        if not _PROFILE_ID.fullmatch(route):
            raise ValueError("Invalid model routing key")
        profiles.append(Agent(
            id=agent_id, label=_text(row.get("label"), "label", 80),
            role=_text(row.get("role"), "role", 2000), tools=tools,
            keywords=_strings(row.get("keywords", []), "keywords", 80),
            delegates=_strings(row.get("delegates", []), "delegates", 48),
            model=route, max_output_tokens=cap,
        ))
    return profiles


class AgentRegistry:
    def __init__(self, agents: list[Agent]):
        self._agents = {agent.id: agent for agent in agents}
        if len(self._agents) != len(agents):
            raise ValueError("Duplicate agent ID")
        if "manager" not in self._agents or len(agents) < 3:
            raise ValueError("Manager and at least two workers required")
        workers = set(self._agents) - {"manager"}
        for agent in agents:
            if set(agent.delegates) - workers:
                raise ValueError(f"Unknown or disallowed delegate for {agent.id}")

    @classmethod
    def load(cls, extra_file: str | Path | None = None) -> AgentRegistry:
        profiles = _read_profiles(_BUILTINS)
        if extra_file:
            profiles.extend(_read_profiles(Path(extra_file)))
        return cls(profiles)

    def __getitem__(self, agent_id: str) -> Agent:
        return self._agents[agent_id]

    def ranked(self, prompt: str, *, keyword_boundary_weight: int = 0) -> list[Agent]:
        workers = (agent for agent in self._agents.values() if agent.id != "manager")
        return sorted(workers, key=lambda agent: -agent.affinity(prompt, keyword_boundary_weight=keyword_boundary_weight))

    def describe(self) -> list[dict]:
        return [agent.describe() for agent in self._agents.values()]


def list_agents() -> list[dict]:
    return AgentRegistry.load(os.environ.get("WORKBENCH_AGENT_PROFILES")).describe()

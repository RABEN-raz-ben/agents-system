"""Local model capability profiles supplied by the operator."""

from __future__ import annotations

import json
from dataclasses import dataclass


MODEL_CATALOG_VERSION = 1
CAPABILITIES = frozenset({"conversation", "analysis", "structured", "synthesis"})


@dataclass(frozen=True)
class RouteRequest:
    capability: str
    prefer_quality: bool = True

    def __post_init__(self):
        if self.capability not in CAPABILITIES or type(self.prefer_quality) is not bool:
            raise ValueError("Invalid model routing requirements")


@dataclass(frozen=True)
class LocalModelProfile:
    name: str
    capabilities: frozenset[str]
    context_tokens: int
    quality: int
    latency_ms: int
    memory_mib: int
    available: bool


def _integer(value, low, high) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid local model profile limit")
    return value


def load_profiles(raw: str, validate_name) -> tuple[LocalModelProfile, ...]:
    if len(raw) > 40_000:
        raise ValueError("Local model catalog is too large")
    data = json.loads(raw or "[]")
    if isinstance(data, dict):
        if (set(data) != {"version", "models"} or type(data["version"]) is not int
                or data["version"] != MODEL_CATALOG_VERSION):
            raise ValueError("Unsupported local model catalog version")
        rows = data["models"]
    else:
        rows = data
    if not isinstance(rows, list) or len(rows) > 32:
        raise ValueError("Invalid local model catalog")
    profiles = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {
            "name", "capabilities", "context_tokens", "quality", "latency_ms", "memory_mib", "available",
        } or type(row["available"]) is not bool:
            raise ValueError("Invalid local model profile")
        capabilities = row["capabilities"]
        if (not isinstance(capabilities, list) or not capabilities
                or any(not isinstance(item, str) or item not in CAPABILITIES for item in capabilities)
                or len(set(capabilities)) != len(capabilities)):
            raise ValueError("Invalid local model capabilities")
        profiles.append(LocalModelProfile(
            validate_name(row["name"]), frozenset(capabilities),
            _integer(row["context_tokens"], 256, 2_000_000), _integer(row["quality"], 1, 100),
            _integer(row["latency_ms"], 1, 900_000), _integer(row["memory_mib"], 1, 1_000_000), row["available"],
        ))
    if len({profile.name for profile in profiles}) != len(profiles):
        raise ValueError("Duplicate local model profile")
    return tuple(profiles)

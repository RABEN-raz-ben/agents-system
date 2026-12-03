"""Versioned local model profiles and routing requirements."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


MODEL_CATALOG_VERSION = 1
CAPABILITIES = frozenset({
    "conversation", "analysis", "structured", "synthesis", "coding", "reasoning", "hebrew",
})
_REQUIRED = frozenset({
    "name", "capabilities", "context_tokens", "quality", "latency_ms", "memory_mib", "available",
})
_METADATA = frozenset({
    "engine", "execution", "quantization", "version", "kv_mib_per_ktoken", "recommendation_tier",
    "reasoning", "evidence", "source", "measurement_ref", "priority",
})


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
    quality: int | None
    latency_ms: int | None
    memory_mib: int
    available: bool
    engine: str = "any"
    execution: str = "auto"
    quantization: str | None = None
    version: str | None = None
    kv_mib_per_ktoken: int = 128
    recommendation_tier: int | None = None
    reasoning: str = "default"
    evidence: str = "operator"
    source: str | None = None
    measurement_ref: str | None = None
    priority: int = 1


def _integer(value, low, high) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid local model profile limit")
    return value


def _optional_integer(value, low, high) -> int | None:
    return None if value is None else _integer(value, low, high)


def _label(value, limit=100) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not 1 <= len(value) <= limit or not value.isprintable():
        raise ValueError("Invalid local model profile label")
    return value


def _choice(value, options) -> str:
    if not isinstance(value, str) or value not in options:
        raise ValueError("Invalid local model profile option")
    return value


def _source(value) -> str | None:
    value = _label(value, 512)
    if value is not None:
        url = urlsplit(value)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("Invalid local model profile source")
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
        if (not isinstance(row, dict) or not _REQUIRED <= row.keys() <= _REQUIRED | _METADATA
                or type(row["available"]) is not bool):
            raise ValueError("Invalid local model profile")
        capabilities = row["capabilities"]
        if (not isinstance(capabilities, list) or not capabilities
                or any(not isinstance(item, str) or item not in CAPABILITIES for item in capabilities)
                or len(set(capabilities)) != len(capabilities)):
            raise ValueError("Invalid local model capabilities")
        engine = row.get("engine", "any")
        if not isinstance(engine, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", engine):
            raise ValueError("Invalid local model engine")
        evidence = _choice(row.get("evidence", "operator"), {"operator", "estimate", "vendor", "measured"})
        measurement_ref = _label(row.get("measurement_ref"), 512)
        if evidence == "measured" and measurement_ref is None:
            raise ValueError("Measured profiles require a measurement reference")
        profiles.append(LocalModelProfile(
            validate_name(row["name"]), frozenset(capabilities),
            _integer(row["context_tokens"], 256, 2_000_000), _optional_integer(row["quality"], 1, 100),
            _optional_integer(row["latency_ms"], 1, 900_000),
            _integer(row["memory_mib"], 1, 1_000_000), row["available"],
            engine=engine,
            execution=_choice(row.get("execution", "auto"), {"auto", "cpu", "gpu"}),
            quantization=_label(row.get("quantization")),
            version=_label(row.get("version")),
            kv_mib_per_ktoken=_integer(row.get("kv_mib_per_ktoken", 128), 0, 32_768),
            recommendation_tier=_optional_integer(row.get("recommendation_tier"), 0, 5),
            reasoning=_choice(row.get("reasoning", "default"), {"default", "ollama_qwen", "ollama_boolean"}),
            evidence=evidence, source=_source(row.get("source")), measurement_ref=measurement_ref,
            priority=_integer(row.get("priority", 1), 1, 100),
        ))
    if len({profile.name for profile in profiles}) != len(profiles):
        raise ValueError("Duplicate local model profile")
    return tuple(profiles)


def load_builtin_profiles(validate_name) -> tuple[LocalModelProfile, ...]:
    path = Path(__file__).with_name("local_catalog.json")
    return load_profiles(path.read_text(encoding="utf-8"), validate_name)

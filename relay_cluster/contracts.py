"""Bounded, side-effect-free workload contracts shared by coordinators."""

import hashlib
import json
import re

from strategy_contract import DynamicStrategy, EVALUATION_MODES

from .db import ClusterError

KINDS = frozenset({"prompt", "workflow", "evaluation", "fixture", "learning"})
WORKFLOW_MODES = ("direct", "specialist", "multi_agent", "dynamic")
DYNAMIC_WORKFLOW_NODES = 6
DYNAMIC_WORKFLOW_REVISIONS = DynamicStrategy().max_replans
KEY = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"
SHA = r"[0-9a-f]{40}"
DIGEST = r"(?:sha256:)?[0-9a-f]{64}"
MODEL = r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}"
OUTCOMES = frozenset({"succeeded", "failed", "cancelled"})
PROFILES = frozenset({"pr", "quick", "standard", "deep", "release"})


def matching(value, pattern):
    if type(value) is not str or re.fullmatch(pattern, value, flags=re.ASCII) is None:
        raise ClusterError("invalid_input")
    return value


def bounded(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ClusterError("invalid_input")
    return value


def text(value, limit):
    if type(value) is not str or not value.strip() or "\0" in value:
        raise ClusterError("invalid_input")
    try:
        if len(value.encode()) <= limit:
            return value
    except UnicodeError:
        pass
    raise ClusterError("invalid_input")


def json_object(value, limit=32768):
    if type(value) is not dict:
        raise ClusterError("invalid_input")
    try:
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
        # PostgreSQL refuses U+0000 in JSONB. Check the serialized representation in addition to text inputs.
        if len(raw) > limit or b"\\u0000" in raw:
            raise ValueError
        return raw
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ClusterError("invalid_input") from None


def identity(value):
    return hashlib.sha256(json_object(value, 65536)).hexdigest()


def inventory(hardware, models, revision):
    mandatory = {"cpu_cores", "ram_mib", "vram_mib", "os", "arch"}
    if (type(hardware) is not dict or not mandatory <= hardware.keys()
            or hardware.keys() - (mandatory | {"available_ram_mib", "available_vram_mib", "load_percent", "workflow_modes",
                                               "strategy_evaluation", "learning", "runtime_context_tokens"})
            or type(models) is not list or len(models) > 24):
        raise ClusterError("invalid_input")
    for key in ("os", "arch"):
        matching(hardware[key], KEY)
    bounded(hardware["cpu_cores"], 1, 2048)
    for key in ("ram_mib", "vram_mib", "available_ram_mib", "available_vram_mib"):
        if hardware.get(key) is not None:
            bounded(hardware[key], 0, 16_777_216)
    if hardware.get("load_percent") is not None:
        bounded(hardware["load_percent"], 0, 100)
    if "strategy_evaluation" in hardware and type(hardware["strategy_evaluation"]) is not bool:
        raise ClusterError("invalid_input")
    if "runtime_context_tokens" in hardware:
        bounded(hardware["runtime_context_tokens"], 512, 2_000_000)
    if "learning" in hardware:
        learning = hardware["learning"]
        required_learning = {"profile", "ready", "reason", "max_tokens", "max_seconds"}
        session_learning = {"session_protocol", "idle_ready", "idle_reason", "requires_idle"}
        if (type(learning) is not dict or learning.keys() not in (required_learning, required_learning | session_learning)
                or learning["profile"] not in ("light", "balanced", "dedicated")
                or type(learning["ready"]) is not bool):
            raise ClusterError("invalid_input")
        if learning["reason"] is not None:
            matching(learning["reason"], r"[a-z][a-z0-9_]{0,39}")
        bounded(learning["max_tokens"], 1, 32000)
        bounded(learning["max_seconds"], 1, 150)
        if "session_protocol" in learning:
            bounded(learning["session_protocol"], 2, 2)
            reason = learning["idle_reason"]
            if (type(learning["requires_idle"]) is not bool or type(learning["idle_ready"]) is not bool
                    or reason not in ("user_active", "idle_unknown", None)
                    or learning["idle_ready"] != (reason is None)):
                raise ClusterError("invalid_input")
    modes = hardware.get("workflow_modes", [])
    if (type(modes) is not list or len(modes) > len(WORKFLOW_MODES)
            or any(type(mode) is not str or mode not in WORKFLOW_MODES for mode in modes)
            or len(set(modes)) != len(modes)):
        raise ClusterError("invalid_input")
    pins = set()
    required = {"provider", "name", "digest"}
    optional = {"context_tokens", "learning_context_tokens", "learning_weight_mib", "quantization", "languages", "tools",
                "version"}
    clean = []
    for item in models:
        if (type(item) is not dict or not required <= item.keys() <= required | optional or item["provider"] != "local"):
            raise ClusterError("invalid_input")
        name = matching(item["name"], MODEL)
        if name in pins or re.search(r"(?:^|[-._:])cloud(?:$|[-._:])", name, re.I):
            raise ClusterError("invalid_input")
        pins.add(name)
        digest = "sha256:" + matching(item["digest"], DIGEST).removeprefix("sha256:")
        for field in ("context_tokens", "learning_context_tokens"):
            if item.get(field) is not None:
                bounded(item[field], 1, 10_000_000)
        if "learning_weight_mib" in item:
            bounded(item["learning_weight_mib"], 1, 24_576)
        for key in ("quantization", "version"):
            if item.get(key) is not None:
                matching(item[key], KEY)
        languages = item.get("languages", [])
        if (type(languages) is not list or len(languages) > 12
                or not all(type(lang) is str and re.fullmatch(r"[a-z]{2,3}", lang) for lang in languages)):
            raise ClusterError("invalid_input")
        if "tools" in item and type(item["tools"]) is not bool:
            raise ClusterError("invalid_input")
        clean.append({**item, "digest": digest})
    return dict(hardware), clean, matching(revision, SHA)


def strategy_variant(value):
    """Versioned, declarative settings accepted as an evaluator input or receipt."""
    if (type(value) is not dict or set(value) != {"version", "mode", "settings"}
            or type(value["version"]) is not int or value["version"] != 1
            or value["mode"] not in EVALUATION_MODES):
        raise ClusterError("invalid_input")
    if value["mode"] != "dynamic":
        if value["settings"] is not None:
            raise ClusterError("invalid_input")
        return dict(value)
    if type(value["settings"]) is not dict:
        raise ClusterError("invalid_input")
    try:
        settings = DynamicStrategy.from_data(value["settings"]).as_data()
    except (TypeError, ValueError):
        raise ClusterError("invalid_input") from None
    return {**value, "settings": settings}


def workload(kind, payload, requirements):
    if type(kind) is not str or kind not in KINDS or type(payload) is not dict:
        raise ClusterError("invalid_input")
    if kind == "learning":
        raise ClusterError("unauthorized")
    requirements = requirements if requirements is not None else {}
    numeric = {"context_tokens": 10_000_000, "min_ram_mib": 16_777_216, "min_vram_mib": 16_777_216, "benchmark_family": 30}
    patterns = {"model_name": MODEL, "model_digest": DIGEST, "revision": SHA, "language": r"[a-z]{2,3}", "worker_id": KEY}
    if type(requirements) is not dict or requirements.keys() - (numeric.keys() | patterns.keys()):
        raise ClusterError("invalid_input")
    requirements = dict(requirements)
    for key, value in requirements.items():
        if key in numeric:
            bounded(value, 1, numeric[key])
        else:
            matching(value, patterns[key])
    if "model_digest" in requirements:
        requirements["model_digest"] = "sha256:" + requirements["model_digest"].removeprefix("sha256:")
    if kind in {"prompt", "workflow"}:
        required = {"prompt", "mode"} if kind == "workflow" else {"prompt"}
        if not required <= payload.keys() <= required | {"memory_query", "include_dependencies"}:
            raise ClusterError("invalid_input")
        text(payload["prompt"], 12000)
        if kind == "workflow" and payload["mode"] not in WORKFLOW_MODES:
            raise ClusterError("invalid_input")
        if "memory_query" in payload:
            text(payload["memory_query"], 480)
        if "include_dependencies" in payload and type(payload["include_dependencies"]) is not bool:
            raise ClusterError("invalid_input")
    elif kind == "evaluation":
        basic_fields = {"profile", "family_ids", "seed"}
        if (not basic_fields <= payload.keys() <= basic_fields | {"strategy"} or type(payload["profile"]) is not str
                or payload["profile"] not in PROFILES or type(payload["family_ids"]) is not list
                or len(payload["family_ids"]) > 30):
            raise ClusterError("invalid_input")
        matching(payload["seed"], r"[A-Za-z0-9_-]{1,64}")
        for family in payload["family_ids"]:
            bounded(family, 1, 30)
        if len(set(payload["family_ids"])) != len(payload["family_ids"]):
            raise ClusterError("invalid_input")
        if "strategy" in payload:
            if not {"model_name", "model_digest", "revision"} <= requirements.keys():
                raise ClusterError("invalid_input")
            payload = {**payload, "strategy": strategy_variant(payload["strategy"])}
    else:
        if set(payload) != {"value"}:
            raise ClusterError("invalid_input")
        bounded(payload["value"], -1_000_000, 1_000_000)
    return dict(payload), requirements


def as_json(value):
    from psycopg.types.json import Jsonb
    return Jsonb(value)

"""Closed, per-invocation planning parameters. No model, tool, permission, or code fields."""
import hashlib
import json

DEFAULT_CONFIG = {"schema": 1, "ordered_min_chars": 160, "keyword_boundary_weight": 0}
BOUNDS = {"ordered_min_chars": (8, 1024), "keyword_boundary_weight": (0, 8)}


def validate_config(value):
    if (type(value) is not dict or value.keys() != DEFAULT_CONFIG.keys()
            or type(value["schema"]) is not int or value["schema"] != 1):
        raise ValueError("Invalid planning configuration schema")
    for key, (low, high) in BOUNDS.items():
        if type(value[key]) is not int or not low <= value[key] <= high:
            raise ValueError("Planning configuration exceeds its permitted range")
    return dict(value)


def config_digest(value):
    raw = json.dumps(validate_config(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()

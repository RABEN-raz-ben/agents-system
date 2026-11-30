"""A closed, bounded JSON Schema subset for administrator-reviewed MCP tools."""

from __future__ import annotations

import json
import math
import re

MAX_SCHEMA_BYTES = 12_288
_MAX_DEPTH = 6
_MAX_PROPERTIES = 32
_MAX_ITEMS = 64
_MAX_STRING = 16_384
_MAX_SAFE_INTEGER = (1 << 53) - 1
_DRAFT = "https://json-schema.org/draft/2020-12/schema"
_PROPERTY = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")
_ANNOTATIONS = {"title", "description", "default", "examples", "$schema"}
_COMMON = _ANNOTATIONS | {"type", "enum", "const"}
_BOUNDS = {
    "object": {"properties", "required", "additionalProperties"},
    "array": {"items", "minItems", "maxItems"},
    "string": {"minLength", "maxLength"},
    "integer": {"minimum", "maximum"},
    "number": {"minimum", "maximum"},
    "boolean": set(),
    "null": set(),
}


class SchemaError(ValueError):
    """Schema or value falls outside the local contract."""


def bounded_json(value, limit):
    """Canonical wire JSON. Reject non-finite numbers and invalid Unicode."""
    try:
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")
    except (UnicodeError, TypeError, ValueError, RecursionError, OverflowError):
        raise SchemaError("Invalid JSON") from None
    if len(encoded) > limit:
        raise SchemaError("JSON exceeds its size limit")
    return encoded


def _numeric(value):
    if type(value) is int:
        return -_MAX_SAFE_INTEGER <= value <= _MAX_SAFE_INTEGER
    return type(value) is float and math.isfinite(value)


def _bounds(schema, low, high, maximum):
    left, right = schema.get(low, 0), schema.get(high, maximum)
    if type(left) is not int or type(right) is not int or not 0 <= left <= right <= maximum:
        raise SchemaError("Unsupported schema collection bound")


def _schema(node, depth):
    if type(node) is not dict or depth > _MAX_DEPTH:
        raise SchemaError("Unsupported nested schema")
    raw_type = node.get("type")
    kinds = raw_type if type(raw_type) is list else [raw_type]
    if (not 1 <= len(kinds) <= 2 or any(type(kind) is not str or kind not in _BOUNDS for kind in kinds)
            or len(kinds) != len(set(kinds)) or len(kinds) == 2 and "null" not in kinds):
        raise SchemaError("Unsupported schema type")
    primary = next((kind for kind in kinds if kind != "null"), "null")
    if set(node) - (_COMMON | _BOUNDS[primary]):
        raise SchemaError("Unsupported schema keyword")
    if "$schema" in node and (depth or node["$schema"] != _DRAFT):
        raise SchemaError("Unsupported JSON Schema dialect")
    for name in ("title", "description"):
        if name in node and (type(node[name]) is not str or len(node[name]) > 2048):
            raise SchemaError("Invalid schema annotation")
    if primary == "object":
        props, required = node.get("properties", {}), node.get("required", [])
        if (type(props) is not dict or len(props) > _MAX_PROPERTIES or node.get("additionalProperties", False) is not False
                or any(type(key) is not str or not _PROPERTY.fullmatch(key) for key in props)
                or type(required) is not list or len(required) > _MAX_PROPERTIES
                or any(type(key) is not str or key not in props for key in required)
                or len(required) != len(set(required))):
            raise SchemaError("Unsupported object schema")
        for entry in props.values():
            _schema(entry, depth + 1)
    elif primary == "array":
        _bounds(node, "minItems", "maxItems", _MAX_ITEMS)
        _schema(node.get("items"), depth + 1)
    elif primary == "string":
        _bounds(node, "minLength", "maxLength", _MAX_STRING)
    elif primary in ("integer", "number"):
        if any(not _numeric(node[bound]) for bound in _BOUNDS[primary] if bound in node):
            raise SchemaError("Unsupported schema number bound")
    for name in ("enum", "const"):
        if name not in node:
            continue
        values = node[name] if name == "enum" else [node[name]]
        if (type(values) is not list or not 1 <= len(values) <= 32
                or any(type(x) not in {str, int, bool, float, type(None)} for x in values)):
            raise SchemaError("Unsupported schema enumeration")
        for value in values:
            _value(node, value, depth, check_enum=False)
    return kinds


def check_schema(schema, *, object_only=False):
    bounded_json(schema, MAX_SCHEMA_BYTES)
    kinds = _schema(schema, 0)
    if object_only and kinds != ["object"]:
        raise SchemaError("A tool schema must describe an object")
    return schema


def _same(left, right):
    return type(left) is type(right) and left == right


def _value(schema, value, depth, *, check_enum=True):
    if depth > _MAX_DEPTH:
        raise SchemaError("Tool value exceeds the nesting limit")
    raw_type = schema["type"]
    kinds = raw_type if type(raw_type) is list else [raw_type]
    kind = {str: "string", bool: "boolean", dict: "object", list: "array",
            int: "integer", float: "number", type(None): "null"}.get(type(value))
    if kind not in kinds and not (kind == "integer" and "number" in kinds):
        raise SchemaError("Tool value does not match its declared type")
    if check_enum and (("const" in schema and not _same(value, schema["const"]))
                       or ("enum" in schema and not any(_same(value, x) for x in schema["enum"]))):
        raise SchemaError("Tool value is outside its allowed enumeration")
    if kind == "object":
        fields = schema.get("properties", {})
        if set(value) - fields.keys() or set(schema.get("required", [])) - value.keys():
            raise SchemaError("Tool object has missing or unapproved fields")
        for key, item in value.items():
            _value(fields[key], item, depth + 1)
    elif kind == "array":
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", _MAX_ITEMS):
            raise SchemaError("Tool array is outside its bounds")
        for item in value:
            _value(schema["items"], item, depth + 1)
    elif kind == "string":
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", _MAX_STRING):
            raise SchemaError("Tool text is outside its bounds")
    elif kind in ("integer", "number"):
        if (not _numeric(value) or "minimum" in schema and value < schema["minimum"]
                or "maximum" in schema and value > schema["maximum"]):
            raise SchemaError("Tool number is outside its bounds")


def validate_value(schema, value):
    """Validate and return a JSON value, without coercion or resolving references."""
    check_schema(schema)
    bounded_json(value, 131_072)
    _value(schema, value, 0)
    return value

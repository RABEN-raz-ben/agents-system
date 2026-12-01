"""Version 1 capability contracts for reviewed, host-installed provider adapters."""

from dataclasses import asdict, dataclass
import json
import math
import re
from typing import Protocol

SDK_VERSION = 1
EFFECTS = frozenset({"read", "reversible_write", "external_communication", "destructive", "production"})
_NAME = re.compile(r"[a-z][a-z0-9_.-]{0,79}")
_TYPES = {"object", "array", "string", "boolean", "null", "number", "integer"}
_META = {"title", "description", "default", "examples", "$schema", "$comment"}
_KEYS = {"type", "properties", "required", "additionalProperties", "items", "enum", "const",
         "minLength", "maxLength", "minItems", "maxItems", "minimum", "maximum", *_META}


class IntegrationError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class WriteNotSent(IntegrationError):
    """A reviewed adapter confirmed it failed before issuing its mutation."""


def mutating_action(kind, name, effect):
    # Web searches can disclose a query and require review, but only retrieve data.
    return effect != "read" and not (kind == "web" and name in {"search", "research.run"})


def canonical(value, *, max_bytes=192_000):
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        data = encoded.encode()
    except (ValueError, TypeError, RecursionError, UnicodeError) as error:
        raise IntegrationError("invalid_json", "Integration data must be bounded JSON") from error
    if len(data) > max_bytes:
        raise IntegrationError("limit", "Integration JSON exceeds its byte limit")
    return encoded


def check_schema(schema, depth=0):
    if type(schema) is not dict or depth > 10 or set(schema) - _KEYS:
        raise ValueError("Unsupported capability schema")
    kinds = schema.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if not isinstance(kinds, list) or len(kinds) > 7 or any(type(k) is not str or k not in _TYPES for k in kinds):
        raise ValueError("Invalid capability schema type")
    props = schema.get("properties", {})
    required = schema.get("required", [])
    if (type(props) is not dict or len(props) > 64 or any(len(key) > 128 for key in props)
            or not isinstance(required, list) or any(not isinstance(key, str) or key not in props for key in required)):
        raise ValueError("Invalid capability schema fields")
    for prop in props.values():
        check_schema(prop, depth + 1)
    additional = schema.get("additionalProperties", True)
    if type(additional) is not bool:
        check_schema(additional, depth + 1)
    if "items" in schema:
        check_schema(schema["items"], depth + 1)
    for key in ("minLength", "maxLength", "minItems", "maxItems"):
        if key in schema and (type(schema[key]) is not int or not 0 <= schema[key] <= 192_000):
            raise ValueError("Invalid capability schema bound")
    for key in ("minimum", "maximum"):
        if key in schema and (type(schema[key]) not in {int, float} or not math.isfinite(schema[key])):
            raise ValueError("Invalid capability schema number")
    if "enum" in schema and (not isinstance(schema["enum"], list) or not 1 <= len(schema["enum"]) <= 64):
        raise ValueError("Invalid capability schema enumeration")
    if depth == 0:
        canonical(schema, max_bytes=24_000)
    return schema


def _types(value):
    mapping = {dict: "object", list: "array", str: "string", bool: "boolean", type(None): "null",
               float: "number", int: "integer"}
    kind = mapping.get(type(value))
    return {kind, "number"} if kind == "integer" else {kind}


def _equal_json(value, expected):
    return canonical(value) == canonical(expected)


def _matches(schema, value, depth=0):
    if depth > 24:
        return False
    wanted = schema.get("type")
    if wanted and not (_types(value) & ({wanted} if isinstance(wanted, str) else set(wanted))):
        return False
    if "enum" in schema and not any(_equal_json(value, item) for item in schema["enum"]):
        return False
    if "const" in schema and not _equal_json(value, schema["const"]):
        return False
    if type(value) is dict:
        fields = schema.get("properties", {})
        if len(value) > 128 or not set(schema.get("required", [])) <= value.keys():
            return False
        for name, item in value.items():
            spec = fields.get(name, schema.get("additionalProperties", True))
            if spec is False or type(spec) is dict and not _matches(spec, item, depth + 1):
                return False
    elif type(value) is list:
        if not schema.get("minItems", 0) <= len(value) <= min(schema.get("maxItems", 256), 256):
            return False
        if not all(_matches(schema.get("items", {}), item, depth + 1) for item in value):
            return False
    elif type(value) is str:
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 192_000):
            return False
    elif type(value) in {int, float}:
        if not schema.get("minimum", -math.inf) <= value <= schema.get("maximum", math.inf):
            return False
    return True


def validate_value(schema, value):
    canonical(value)
    if not _matches(schema, value):
        raise IntegrationError("schema_mismatch", "Integration data did not match its declared schema")
    return value


@dataclass(frozen=True)
class Capability:
    name: str
    title: str
    input_schema: dict
    output_schema: dict
    effect: str = "read"
    timeout: int = 12
    max_bytes: int = 131072
    destinations: tuple = ()
    description: str = ""

    def __post_init__(self):
        if (not _NAME.fullmatch(self.name) or self.effect not in EFFECTS
                or not 1 <= self.timeout <= 90 or not 1 <= self.max_bytes <= 192_000
                or not isinstance(self.destinations, tuple) or not 1 <= len(self.destinations) <= 24
                or any(not isinstance(item, str) or not item or len(item) > 6200 for item in self.destinations)):
            raise ValueError("Invalid capability bounds")
        check_schema(self.input_schema)
        check_schema(self.output_schema)

    @property
    def requires_approval(self):
        return True

    def describe(self):
        return {**asdict(self), "version": SDK_VERSION, "permission": "project_integration",
                "requires_approval": self.requires_approval}


class Provider(Protocol):
    capabilities: dict[str, Capability]

    async def invoke(self, name, args, *, credential, transport) -> dict: ...

"""Versioned data grammar for reviewed skills. Instructions are display-only."""

import hashlib
import json
import re

INPUT_KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")
MAX_STEPS = 6
MAX_TESTS = 8
MAX_OUTPUT = 24_576
MAX_SECONDS = 3
# Each operation has a host grant, required arguments, optional arguments and typed outputs.
ACTIONS = {
    "project.summary": ("project.read", {}, {}, {"project": "text", "title": "text", "recent_tasks": "list"}),
    "project.source_status": ("source.index.read", {}, {}, {"indexed": "boolean", "dirty": "boolean", "revision": "nullable_text"}),
    "project.memory_search": ("memory.context.read", {"query": "text"}, {"limit": "integer", "include_excerpts": "boolean"},
                              {"count": "integer", "items": "list"}),
    "text.normalize": ("text.transform", {"text": "text"}, {"lowercase": "boolean"}, {"text": "text"}),
}


def catalog():
    return {
        "actions": [{"name": name, "capability": grant, "required": dict(required), "optional": dict(optional),
                     "outputs": dict(outputs)} for name, (grant, required, optional, outputs) in ACTIONS.items()],
        "limits": {"steps": MAX_STEPS, "tests": MAX_TESTS, "output_bytes": MAX_OUTPUT,
                   "seconds": MAX_SECONDS, "versions": 32, "skills_per_scope": 64},
    }


def canonical(value, limit=16_384):
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
        size = len(raw.encode("utf-8"))
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise ValueError("Invalid skill JSON") from None
    if size > limit:
        raise ValueError("Skill payload exceeds the byte limit")
    return raw


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _object(value, required, optional=()):
    if type(value) is not dict or not set(required) <= value.keys() <= set(required) | set(optional):
        raise ValueError("Unexpected or missing skill fields")


def _text(value, limit):
    if type(value) is not str or not value.strip() or len(value.encode()) > limit or "\0" in value:
        raise ValueError("Invalid or oversized skill text")


def _list(value, maximum):
    if type(value) is not list or not 1 <= len(value) <= maximum:
        raise ValueError("Invalid skill list length")


def _check_type(kind, value):
    if kind == "text":
        _text(value, 2048)
    elif kind == "nullable_text" and value is not None:
        _text(value, 2048)
    elif kind == "integer" and (type(value) is not int or abs(value) > 1_000_000):
        raise ValueError("Expected bounded skill integer")
    elif kind == "boolean" and type(value) is not bool:
        raise ValueError("Expected skill boolean")
    elif kind == "list" and type(value) is not list:
        raise ValueError("Expected skill result list")


def check_argument(name, value):
    if name == "limit" and not 1 <= value <= 5:
        raise ValueError("Skill memory search limit must be 1 to 5")
    if name == "query" and len(value) > 500:
        raise ValueError("Skill search query exceeds 500 characters")


def validate_inputs(definition, inputs):
    canonical(inputs, 8192)
    schema = definition["inputs"]
    _object(inputs, [key for key, field in schema.items() if field["required"]], schema)
    normalized = {}
    for key, field in schema.items():
        value = inputs[key] if key in inputs else field["default"]
        _check_type(field["type"], value)
        normalized[key] = value
    for step in definition["steps"]:
        for name, arg in step["arguments"].items():
            if type(arg) is not dict:
                check_argument(name, arg)
            elif "input" in arg:
                check_argument(name, normalized[arg["input"]])
    return normalized


def _input_schema(schema):
    if type(schema) is not dict or len(schema) > 8:
        raise ValueError("Invalid skill input schema")
    for key, field in schema.items():
        if not isinstance(key, str) or not INPUT_KEY.fullmatch(key):
            raise ValueError("Invalid skill input key")
        _object(field, {"type", "required"}, {"default"})
        if field["type"] not in ("text", "integer", "boolean") or type(field["required"]) is not bool:
            raise ValueError("Invalid skill input declaration")
        if field["required"] == ("default" in field):
            raise ValueError("Only optional skill inputs require defaults")
        if "default" in field:
            _check_type(field["type"], field["default"])


def _argument(value, kind, schema, previous):
    if type(value) is not dict:
        _check_type(kind, value)
        return
    if value.keys() == {"input"}:
        key = value["input"]
        if type(key) is not str or key not in schema or schema[key]["type"] != kind:
            raise ValueError("Unknown or incompatible skill input reference")
        return
    _object(value, {"step", "field"})
    position, field = value["step"], value["field"]
    if (type(position) is not int or not 0 <= position < len(previous) or type(field) is not str
            or previous[position].get(field) != kind):
        raise ValueError("Unknown or incompatible prior step result")


def _step_outputs(definition):
    _list(definition["steps"], MAX_STEPS)
    outputs = []
    for step in definition["steps"]:
        _object(step, {"action", "arguments"})
        name, supplied = step["action"], step["arguments"]
        if type(name) is not str or name not in ACTIONS:
            raise ValueError("Unregistered skill action")
        _, required, optional, result = ACTIONS[name]
        _object(supplied, required, optional)
        for key, value in supplied.items():
            _argument(value, (required | optional)[key], definition["inputs"], outputs)
            if key == "limit" and type(value) is int and not 1 <= value <= 5:
                raise ValueError("Skill memory search limit must be 1 to 5")
        outputs.append(result)
    return outputs


def validate_definition(definition):
    # Round trip after checking the original data so e.g. tuples cannot substitute for JSON arrays.
    raw = canonical(definition)
    _object(definition, {"schema_version", "title", "description", "instructions", "triggers", "inputs", "steps", "tests"})
    if type(definition["schema_version"]) is not int or definition["schema_version"] != 1:
        raise ValueError("Unsupported skill schema version")
    for key, limit in (("title", 192), ("description", 640), ("instructions", 2048)):
        _text(definition[key], limit)
    _list(definition["triggers"], 12)
    for trigger in definition["triggers"]:
        _text(trigger, 160)
    if len({t.casefold().strip() for t in definition["triggers"]}) != len(definition["triggers"]):
        raise ValueError("Duplicate skill trigger")
    _input_schema(definition["inputs"])
    outputs = _step_outputs(definition)
    _list(definition["tests"], MAX_TESTS)
    coverage = set()
    for case in definition["tests"]:
        _object(case, {"inputs", "expect"})
        validate_inputs(definition, case["inputs"])
        _list(case["expect"], 12)
        for check in case["expect"]:
            _object(check, {"step", "field", "equals"})
            position, key = check["step"], check["field"]
            if (type(position) is not int or not 0 <= position < len(outputs) or type(key) is not str
                    or key not in outputs[position]):
                raise ValueError("Test must assert a registered output field")
            _check_type(outputs[position][key], check["equals"])
            coverage.add(position)
    if coverage != set(range(len(outputs))):
        raise ValueError("Skill tests must assert an output from each step")
    return json.loads(raw)


def capabilities(definition):
    return sorted({ACTIONS[step["action"]][0] for step in definition["steps"]})


def parameterize_definition(source, *, step, argument, trigger):
    """Derive a v1 workflow by turning one authored text literal into a required input."""
    definition = json.loads(canonical(source))
    if type(step) is not int or not 0 <= step < len(definition["steps"]):
        raise ValueError("Select a source step")
    selected = definition["steps"][step]
    _, required, optional, _ = ACTIONS[selected["action"]]
    if (type(argument) is not str or (required | optional).get(argument) != "text"
            or type(selected["arguments"].get(argument)) is not str or argument in definition["inputs"]):
        raise ValueError("Select a distinct literal text argument")
    _text(trigger, 160)
    if trigger.casefold().strip() in {t.casefold().strip() for t in [source["title"], *source["triggers"]]}:
        raise ValueError("Choose a distinct trigger for the new behavior")
    literal = selected["arguments"][argument]
    definition["inputs"][argument] = {"type": "text", "required": True}
    selected["arguments"][argument] = {"input": argument}
    for case in definition["tests"]:
        case["inputs"][argument] = literal
    definition.update(title=trigger.strip(), triggers=[trigger.strip()])
    return validate_definition(definition)

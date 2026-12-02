"""Bounded JSON and path handling shared by the offline inspector."""

import json
import math
import os
from contextlib import contextmanager
from pathlib import Path

OUTPUT_LIMIT = 4 * 1024 * 1024
WALL_SECONDS = 10


class InspectorError(ValueError):
    """A safe operator-facing message. Never include source payloads."""


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InspectorError("Duplicate JSON key.")
        result[key] = value
    return result


def _finite(value):
    result = float(value)
    if not math.isfinite(result):
        raise InspectorError("Non-finite JSON number.")
    return result


def parse_json(raw, *, max_depth=24):
    """Check nesting before allocating a tree, respecting JSON string escapes."""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise InspectorError("Invalid JSON encoding.") from None
    if not isinstance(raw, str):
        raise InspectorError("Invalid JSON value.")
    depth = 0
    quoted = escaped = False
    for char in raw:
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif not quoted:
            if char in "[{":
                depth += 1
                if depth > max_depth:
                    raise InspectorError("JSON exceeds nesting limit.")
            elif char in "]}":
                depth -= 1
                if depth < 0:
                    raise InspectorError("Invalid JSON nesting.")
    try:
        return json.loads(raw, object_pairs_hook=_unique_keys,
                          parse_float=_finite, parse_constant=_finite)
    except InspectorError:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise InspectorError("Invalid JSON value.") from None


@contextmanager
def open_directory(path):
    """Open each component through its parent. Reject links and traversal."""
    path = Path(path)
    if ".." in path.parts:
        raise InspectorError("Parent traversal in path.")
    path = path.absolute()
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for name in path.parts[1:]:
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)

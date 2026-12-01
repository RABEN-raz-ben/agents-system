"""Small JSON contracts and error projection shared by built-in adapters."""

from __future__ import annotations

import json
import re
from unicodedata import category

from .net import NetworkDenied, NetworkUnavailable, PublicHTTP
from .sdk import IntegrationError


def object_schema(properties=None, required=()):
    return {"type": "object", "properties": properties or {}, "required": list(required),
            "additionalProperties": False}


def text_schema(maximum, *, minimum=0):
    return {"type": "string", "minLength": minimum, "maxLength": maximum}


def list_schema(item, maximum):
    return {"type": "array", "items": item, "maxItems": maximum}


def require_config(condition):
    if not condition:
        raise IntegrationError("invalid_config", "Invalid integration configuration")


def config_fields(config, required, optional=()):
    require_config(type(config) is dict and set(required) <= set(config) <= set(required) | set(optional))


def clean_text(value, maximum):
    if not isinstance(value, str):
        return ""
    # Preserve normal scripts and line breaks while dropping controls and invalid Unicode.
    return "".join(char for char in value if char in "\n\t" or category(char) not in {"Cc", "Cs"})[:maximum]


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate field")
        value[key] = item
    return value


def _invalid_constant(_):
    raise ValueError("Invalid JSON number")


def json_response(response):
    try:
        return json.loads(response.body, object_pairs_hook=_unique, parse_constant=_invalid_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise IntegrationError("invalid_response", "The provider returned invalid JSON") from None


def request_json(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (ValueError, UnicodeError, TypeError, RecursionError):
        raise IntegrationError("invalid_arguments", "Invalid JSON request body") from None


async def http_request(transport, capability, method, url, *, headers=None, body=None, status_errors=None):
    client = transport if transport is not None else PublicHTTP()
    try:
        response = await client.request(
            method, url, allowed_hosts=tuple(capability.destinations), headers=headers, body=body,
            max_bytes=capability.max_bytes, timeout=capability.timeout,
        )
    except NetworkDenied:
        raise IntegrationError("destination_denied", "The request was outside public egress policy") from None
    except NetworkUnavailable:
        raise IntegrationError("provider_unavailable", "The approved provider could not complete the request") from None
    if status_errors and response.status in status_errors:
        raise IntegrationError(*status_errors[response.status])
    if not 200 <= response.status < 300:
        # Never put a provider body, secret header or URL into the exception.
        if 300 <= response.status < 400:
            raise IntegrationError("redirect_denied", "The approved provider returned a redirect")
        raise IntegrationError("provider_http_error", f"The approved provider returned HTTP {response.status}")
    return response


def endpoint_path(path):
    """An administrator's fixed route, without query, credentials or encoded traversal."""
    if (not isinstance(path, str) or not 1 <= len(path) <= 480 or not path.isascii()
            or not re.fullmatch(r"/[A-Za-z0-9._~/\-]*", path)
            or "//" in path or any(part in {".", ".."} for part in path.split("/"))):
        raise IntegrationError("invalid_config", "A fixed HTTP endpoint path is required")
    return path

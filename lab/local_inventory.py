"""Read pinned identities from an operator's loopback Ollama inventory, without loading a model."""

from contextlib import closing
import http.client
import json
import re
from urllib.parse import urlsplit


def unique_evidence_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate evidence field")
    return fields


def validate_inventory_target(url, names):
    if type(url) is not str or not re.fullmatch(r"http://(?:127\.0\.0\.1|\[::1\])(?::[1-9][0-9]{0,4})?/v1", url):
        raise ValueError("An exact loopback inventory is required")
    parsed = urlsplit(url)
    # Accessing .port also rejects numbers above 65535 before opening a socket.
    port = parsed.port
    if len(names) not in (1, 2) or any(
        type(name) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}", name)
        or re.search(r"(?:^|[-._:])cloud(?:$|[-._:])", name, re.I) for name in names
    ):
        raise ValueError("Explicitly select one or two installed local models")
    return parsed.hostname, port


def inspect_inventory(url, names):
    """Return all requested pins and a reason, using only the local metadata endpoint."""
    names = set(names)
    host, port = validate_inventory_target(url, names)
    try:
        with closing(http.client.HTTPConnection(host, port, timeout=2)) as conn:
            conn.request("GET", "/api/tags")
            response = conn.getresponse()
            if response.status != 200:
                return {}, "identity_unverified"
            raw = response.read(65537)
            if len(raw) > 65536:
                return {}, "identity_unverified"
    except OSError:
        return {}, "endpoint_unavailable"
    except http.client.HTTPException:
        return {}, "identity_unverified"
    try:
        rows = json.loads(raw, object_pairs_hook=unique_evidence_fields)["models"]
        if not isinstance(rows, list):
            return {}, "identity_unverified"
        pins = {}
        for item in rows:
            name = item["name"]
            if not isinstance(name, str) or not name:
                return {}, "identity_unverified"
            if name not in names:
                continue
            digest = item.get("digest")
            if (name in pins or type(digest) is not str or not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", digest)
                    or item.get("remote_host") not in (None, "") or item.get("remote_model") not in (None, "")):
                return {}, "identity_unverified"
            pins[name] = "sha256:" + digest.removeprefix("sha256:")
        return (pins, "installed") if set(pins) == names else ({}, "model_missing")
    except (ValueError, TypeError, KeyError, RecursionError):
        return {}, "identity_unverified"


def installed_identities(url, names):
    pins, _ = inspect_inventory(url, names)
    return pins

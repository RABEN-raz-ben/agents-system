"""Read pinned identities from an operator's loopback Ollama inventory, without loading a model."""

from contextlib import closing
import http.client
import json
import re
from urllib.parse import urlsplit


def installed_identities(url, names):
    if not re.fullmatch(r"http://(?:127\.0\.0\.1|\[::1\])(?::[1-9][0-9]{0,4})?/v1", url):
        raise ValueError("An exact loopback inventory is required")
    parsed = urlsplit(url)
    names = set(names)
    if len(names) not in (1, 2) or any(
        not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}", name)
        or re.search(r"(?:^|[-._:])cloud(?:$|[-._:])", name, re.I) for name in names
    ):
        raise ValueError("Explicitly select one or two installed local models")
    try:
        with closing(http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=2)) as conn:
            conn.request("GET", "/api/tags")
            response = conn.getresponse()
            raw = response.read(65537)
            if response.status != 200 or len(raw) > 65536:
                return {}
        rows = json.loads(raw)["models"]
        if not isinstance(rows, list):
            return {}
        pins = {}
        for item in rows:
            name = item.get("name")
            if name not in names:
                continue
            digest = str(item.get("digest", "")).removeprefix("sha256:")
            if (name in pins or not re.fullmatch(r"[0-9a-f]{64}", digest)
                    or item.get("remote_host") or item.get("remote_model")):
                return {}
            pins[name] = "sha256:" + digest
        return pins if set(pins) == names else {}
    except (ValueError, TypeError, KeyError, AttributeError, OSError, http.client.HTTPException, RecursionError):
        return {}

"""Small process-local cache of approved, redacted public source projections."""

from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import time
from urllib.parse import urlsplit


MAX_CACHE_AGE = 3600


def _http_date(value):
    when = parsedate_to_datetime(value)
    if when.tzinfo is None:
        raise ValueError("HTTP date must include its timezone")
    return when


def origin_cache_seconds(headers, now=None):
    """Bound reuse by origin freshness. Unknown or conflicting directives fail closed."""
    now = now or datetime.now(timezone.utc)
    if ("set-cookie" in headers or headers.get("vary") or "no-cache" in headers.get("pragma", "").lower()):
        return 0
    fresh = MAX_CACHE_AGE
    try:
        for part in headers.get("cache-control", "").lower().split(","):
            directive, _, value = part.strip().partition("=")
            if directive in {"no-cache", "no-store", "private"}:
                return 0
            if directive in {"max-age", "s-maxage"}:
                value = value.strip('"')
                if not value.isdecimal() or len(value) > 10:
                    return 0
                fresh = min(fresh, int(value))
        age = headers.get("age", "0")
        if not age.isdecimal() or len(age) > 10:
            return 0
        apparent_age = (now - _http_date(headers["date"])).total_seconds() if "date" in headers else 0
        fresh -= max(int(age), max(0, int(apparent_age)))
        if "expires" in headers:
            fresh = min(fresh, int((_http_date(headers["expires"]) - now).total_seconds()))
    except (TypeError, ValueError, OverflowError, IndexError):
        return 0
    return max(0, fresh)


class SourceCache:
    """The caller keys reads by project, integration revision, URL and projection options."""

    def __init__(self, *, max_entries=32, clock=time.monotonic):
        self._entries = OrderedDict()
        self._max_entries = max_entries
        self._clock = clock

    def get(self, key, max_age_seconds):
        entry = self._entries.get(key)
        if entry is None:
            return None
        saved_at, ttl, source = entry
        if self._clock() - saved_at >= min(max_age_seconds, ttl):
            self._entries.pop(key)
            return None
        self._entries.move_to_end(key)
        return {**deepcopy(source), "cache_hit": True}

    def put(self, key, source, max_age_seconds):
        self._entries.pop(key, None)
        ttl = min(max_age_seconds, source.get("cache_max_age_seconds", 0), MAX_CACHE_AGE)
        if ttl <= 0 or self._max_entries <= 0 or urlsplit(source["url"]).query:
            return
        self._entries[key] = (self._clock(), ttl, deepcopy(source))
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

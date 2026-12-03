"""Operator-owned cloud routes and process-local admission limits."""

from __future__ import annotations

import json
import re
import time
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from .budget import usd
from .routing import _integer

CLOUD_MODES = {"legacy", "offline", "local-only", "free-cloud-only", "hybrid-free", "hybrid-paid"}
FREE_MODES = {"free-cloud-only", "hybrid-free"}
LOCAL_MODES = {"offline", "local-only"}
OPENROUTER = "https://openrouter.ai/api/v1"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai"
NVIDIA = "https://integrate.api.nvidia.com/v1"


def _free_selector(url, model):
    return url == OPENROUTER and (
        model == "openrouter/free"
        or re.fullmatch(r"[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*:free", model) is not None
    )


def _key(value):
    if value and not re.fullmatch(r"[!-~]{1,4096}", value):
        raise ValueError("Invalid external provider credential")
    return value


@dataclass(frozen=True)
class CloudEndpoint:
    id: str
    url: str = field(repr=False)
    model: str
    key: str = field(repr=False)
    input_price: Decimal | None
    output_price: Decimal | None
    requests_per_minute: int = 10
    requests_per_day: int = 50
    context_tokens: int | None = None
    token_parameter: str = "max_completion_tokens"

    @property
    def origin(self):
        return urlsplit(self.url).netloc

    @property
    def priced(self):
        return self.input_price is not None and self.output_price is not None

    @property
    def free(self):
        return self.input_price == self.output_price == 0 and _free_selector(self.url, self.model)

    @property
    def price_basis(self):
        if self.free:
            return "free-only-selector"
        if self.priced and (self.input_price or self.output_price):
            return "operator-configured"
        return "unknown" if not self.priced else "unverified-zero"


def load_cloud_endpoints(raw, env, validate_url, validate_model):
    if len(raw) > 20_000:
        raise ValueError("External model catalog is too large")
    rows = json.loads(raw or "[]")
    if not isinstance(rows, list) or len(rows) > 8:
        raise ValueError("Invalid external model catalog")
    required = {"id", "url", "model", "key_env"}
    optional = {"input_usd_per_mtok", "output_usd_per_mtok", "requests_per_minute",
                "requests_per_day", "context_tokens", "token_parameter"}
    routes = []
    for row in rows:
        if not isinstance(row, dict) or not required <= row.keys() <= required | optional:
            raise ValueError("Invalid external model route")
        route_id, key_name = row["id"], row["key_env"]
        if (not isinstance(route_id, str) or route_id == "legacy"
                or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", route_id)
                or not isinstance(key_name, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", key_name)):
            raise ValueError("Invalid external route identifier or key variable")
        url, model = validate_url(row["url"]), validate_model(row["model"])
        default_tokens = "max_tokens" if url in {OPENROUTER, GEMINI, NVIDIA} else "max_completion_tokens"
        token_parameter = row.get("token_parameter", default_tokens)
        if token_parameter not in ("max_tokens", "max_completion_tokens"):
            raise ValueError("Invalid external output limit field")
        context = row.get("context_tokens")
        input_price = row.get("input_usd_per_mtok")
        output_price = row.get("output_usd_per_mtok")
        routes.append(CloudEndpoint(
            route_id, url, model, _key(env.get(key_name, "")),
            usd(input_price) if input_price is not None else None,
            usd(output_price) if output_price is not None else None,
            _integer(row.get("requests_per_minute", 10), 1, 1_000),
            _integer(row.get("requests_per_day", 50), 1, 10_000),
            _integer(context, 256, 2_000_000) if context is not None else None, token_parameter,
        ))
    if len({route.id for route in routes}) != len(routes):
        raise ValueError("Duplicate external route ID")
    if len({(route.url, route.model) for route in routes}) != len(routes):
        raise ValueError("Duplicate external destination and model")
    return tuple(routes)


def retry_delay(value, now):
    """Parse Retry-After seconds or an HTTP-date without trusting the response body."""
    if not isinstance(value, str) or len(value) > 128:
        return None
    value = value.strip()
    if re.fullmatch(r"[0-9]+", value):
        return float(value)
    try:
        date = parsedate_to_datetime(value)
        return max(0.0, date.timestamp() - now) if date.tzinfo else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


@dataclass
class _OriginState:
    requests: deque[float] = field(default_factory=deque)
    minute_limit: int = 1_000
    day_limit: int = 10_000
    blocked_until: float = 0.0

    def quota(self, now):
        while self.requests and self.requests[0] <= now - 86_400:
            self.requests.popleft()
        if len(self.requests) >= self.day_limit:
            return "daily-quota"
        if len(self.requests) >= self.minute_limit and self.requests[-self.minute_limit] > now - 60:
            return "minute-quota"
        return None


@dataclass
class _Circuit:
    failures: int = 0
    blocked_until: float = 0.0
    probe_in_flight: bool = False


class CloudPolicy:
    def __init__(self, mode, endpoints, *, monotonic=time.monotonic, wall_clock=time.time):
        self.mode = mode
        self.endpoints = endpoints
        self._now = monotonic
        self._wall = wall_clock
        self._origins = {}
        self._circuits = {route.id: _Circuit() for route in endpoints}
        for route in endpoints:
            if self._configured(route, legacy=mode == "legacy") is None:
                origin = self._origins.setdefault(route.origin, _OriginState())
                origin.minute_limit = min(origin.minute_limit, route.requests_per_minute)
                origin.day_limit = min(origin.day_limit, route.requests_per_day)

    @property
    def local_allowed(self):
        return self.mode != "free-cloud-only"

    def _configured(self, route, *, legacy):
        if self.mode in LOCAL_MODES or (self.mode == "legacy") != legacy:
            return "mode-disabled"
        if (route.id == "legacy") != legacy:
            return "mode-disabled"
        if not route.key:
            return "credential-missing"
        if self.mode in FREE_MODES and not route.free:
            return "free-route-required"
        if route.price_basis in {"unknown", "unverified-zero"}:
            return route.price_basis
        return None

    def _blocked(self, route, now):
        origin = self._origins[route.origin]
        circuit = self._circuits[route.id]
        if origin.blocked_until > now:
            return "provider-cooldown"
        if circuit.blocked_until > now or circuit.probe_in_flight:
            return "circuit-open"
        return origin.quota(now)

    def candidates(self, allow_external, legacy=False, *, available_only=True):
        if allow_external is not True:
            return ()
        now = self._now()
        return tuple(
            route for route in self.endpoints
            if self._configured(route, legacy=legacy) is None
            and (not available_only or self._blocked(route, now) is None)
        )

    def reserve(self, endpoint):
        """Claim a quota slot immediately before dispatch. No await between check and charge."""
        now = self._now()
        if (not any(route is endpoint for route in self.endpoints)
                or self._configured(endpoint, legacy=self.mode == "legacy") is not None
                or self._blocked(endpoint, now) is not None):
            return False
        self._origins[endpoint.origin].requests.append(now)
        circuit = self._circuits[endpoint.id]
        circuit.probe_in_flight = circuit.blocked_until > 0
        return True

    def success(self, endpoint):
        self._circuits[endpoint.id] = _Circuit()

    def cancelled(self, endpoint):
        # Keep the claimed quota slot. A canceled request may have reached the provider.
        self._circuits[endpoint.id].probe_in_flight = False

    def failure(self, endpoint, status=None, retry_after=None):
        now = self._now()
        delay = retry_delay(retry_after, self._wall())
        circuit = self._circuits[endpoint.id]
        circuit.probe_in_flight = False
        if status in {401, 402, 403, 429}:
            origin = self._origins[endpoint.origin]
            fallback = 60 if status == 429 else 300
            origin.blocked_until = max(origin.blocked_until, now + max(1, delay if delay is not None else fallback))
            return
        circuit.failures += 1
        if delay is not None or status == 404 or circuit.failures >= 2:
            circuit.blocked_until = max(circuit.blocked_until, now + max(1, delay if delay is not None else 30))

    def describe(self):
        now = self._now()
        routes = []
        for route in self.endpoints:
            status = self._configured(route, legacy=self.mode == "legacy")
            if status is None:
                status = self._blocked(route, now)
            origin = self._origins.get(route.origin)
            routes.append({
                "id": route.id, "origin": route.origin, "model": route.model,
                "status": status or "configured", "pricing": route.price_basis,
                "context_tokens": route.context_tokens,
                "requests_per_minute": origin.minute_limit if origin else route.requests_per_minute,
                "requests_per_day": origin.day_limit if origin else route.requests_per_day,
            })
        return {"mode": self.mode, "routes": routes}

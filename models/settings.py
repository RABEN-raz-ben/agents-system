"""Administrator-owned routing and endpoint configuration."""

import ipaddress
import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal

import httpx

from .hardware_policy import HardwarePolicy

from .budget import usd
from .cloud import CLOUD_MODES, GEMINI, CloudEndpoint, _key, load_cloud_endpoints
from .routing import LocalModelProfile, _integer, load_profiles

PROVIDERS = {"mock", "local", "external"}


def _endpoint(raw: str, *, local: bool, service: str = "") -> str:
    # Reject URL constructs with different meanings across URL/HTTP parsers.
    if not isinstance(raw, str) or re.search(r"[\s\\?#@\x00-\x1f\x7f]", raw):
        raise ValueError("Invalid provider URL")
    try:
        url = httpx.URL(raw)
    except httpx.InvalidURL:
        raise ValueError("Invalid provider URL") from None
    if not url.host or url.scheme not in ({"http", "https"} if local else {"https"}):
        raise ValueError("Invalid provider URL scheme or host")
    base = str(url).rstrip("/")
    if not re.fullmatch(r"(?:/[a-zA-Z0-9_-]+)*/v1/?", url.path) and (local or base != GEMINI):
        raise ValueError("Provider URL must be an API base ending in /v1")
    if local:
        if url.host == "localhost":
            url = url.copy_with(host="127.0.0.1")
        try:
            loopback = ipaddress.ip_address(url.host).is_loopback
        except ValueError:
            loopback = False
        compose_service = service in {"ollama", "vllm"} and url.host == service
        desktop_ollama = (service == "docker-desktop"
                          and str(url).rstrip("/") == "http://host.docker.internal:11434/v1")
        if not (loopback or compose_service or desktop_ollama):
            raise ValueError("Local provider requires loopback or an explicitly trusted Compose service")
    return str(url).rstrip("/")


def _bounded_number(value, minimum, maximum):
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError("Invalid model timing limit")
    return number


def _model(value: str):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", value):
        raise ValueError("Invalid model identifier")
    return value


def _local_model(value: str):
    value = _model(value)
    if re.search(r"(?:^|[-._:/])cloud(?:$|[-._:/])", value, re.IGNORECASE):
        raise ValueError("Cloud models require the external provider")
    return value


@dataclass(frozen=True)
class Settings:
    provider: str
    routes: dict[str, str]
    fallback: str | None
    local_url: str
    local_model: str
    external_url: str = field(repr=False)
    external_model: str
    external_key: str = field(repr=False)
    input_price: Decimal
    output_price: Decimal
    timeout: float
    mock_delay: float
    local_models: dict[str, str] = field(default_factory=dict)
    local_catalog: tuple[LocalModelProfile, ...] = ()
    local_memory_mib: int = 1_000_000
    require_local_response_model: bool = False
    cloud_mode: str = "legacy"
    cloud_endpoints: tuple[CloudEndpoint, ...] = ()

    hardware_policy: HardwarePolicy | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None):
        env = os.environ if env is None else env
        provider = env.get("MODEL_PROVIDER", "mock")
        fallback = env.get("MODEL_FALLBACK") or None
        routes = json.loads(env.get("MODEL_ROUTES") or "{}")
        if not isinstance(routes, dict) or not all(isinstance(v, str) and v in PROVIDERS for v in routes.values()):
            raise ValueError("Invalid agent-to-provider routes")
        if provider not in PROVIDERS or (fallback is not None and fallback not in PROVIDERS):
            raise ValueError("Unknown model provider")
        local_url = _endpoint(env.get("MODEL_LOCAL_URL") or "http://127.0.0.1:11434/v1",
                              local=True, service=env.get("MODEL_LOCAL_SERVICE", ""))
        local_model = _local_model(env.get("MODEL_LOCAL_NAME") or "qwen2.5:3b")
        local_overrides = json.loads(env.get("MODEL_LOCAL_MODELS") or "{}")
        if (not isinstance(local_overrides, dict) or len(local_overrides) > 128
                or any(not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", key) for key in local_overrides)):
            raise ValueError("Invalid agent-to-local-model mapping")
        local_models = {key: _local_model(value) for key, value in local_overrides.items()}
        external_url = env.get("MODEL_EXTERNAL_URL", "")
        if external_url:
            external_url = _endpoint(external_url, local=False)
        external_model = env.get("MODEL_EXTERNAL_NAME", "")
        if external_model:
            _model(external_model)
        external_key = _key(env.get("MODEL_EXTERNAL_KEY", ""))
        raw_input_price = env.get("MODEL_EXTERNAL_INPUT_USD_PER_MTOK") or None
        raw_output_price = env.get("MODEL_EXTERNAL_OUTPUT_USD_PER_MTOK") or None
        input_price = usd(raw_input_price or 0)
        output_price = usd(raw_output_price or 0)
        cloud_endpoints = load_cloud_endpoints(
            env.get("MODEL_CLOUD_ENDPOINTS", ""), env, lambda value: _endpoint(value, local=False), _model,
        )
        cloud_mode = env.get("MODEL_CLOUD_MODE") or ("hybrid-free" if cloud_endpoints else "legacy")
        if cloud_mode not in CLOUD_MODES:
            raise ValueError("Invalid cloud operating mode")
        legacy = None
        if external_url and external_model:
            legacy = CloudEndpoint(
                "legacy", external_url, external_model, external_key,
                input_price if raw_input_price is not None else None,
                output_price if raw_output_price is not None else None,
            )
        if cloud_mode == "legacy" and "external" in {provider, fallback, *routes.values()}:
            if legacy is None or not legacy.key or legacy.price_basis in {"unknown", "unverified-zero"}:
                raise ValueError("External provider requires an HTTPS endpoint, model, key and known token prices")
        timeout = _bounded_number(env.get("MODEL_TIMEOUT_SECONDS", 45), 0.01, 3600)
        delay = _bounded_number(env.get("MODEL_MOCK_DELAY_MS", 0), 0, 60_000) / 1_000
        catalog = load_profiles(env.get("MODEL_LOCAL_CATALOG", ""), _local_model)
        memory = _integer(int(env.get("MODEL_LOCAL_MAX_MEMORY_MIB") or 1_000_000), 1, 1_000_000)
        strict_identity = env.get("MODEL_LOCAL_REQUIRE_RESPONSE_MODEL", "0")
        if strict_identity not in {"0", "1"}:
            raise ValueError("MODEL_LOCAL_REQUIRE_RESPONSE_MODEL expects 0 or 1")
        return cls(provider, routes, fallback, local_url, local_model,
                   external_url, external_model, external_key, input_price, output_price, timeout, delay,
                   local_models=local_models, local_catalog=catalog, local_memory_mib=memory,
                   require_local_response_model=strict_identity == "1",
                   cloud_mode=cloud_mode, cloud_endpoints=cloud_endpoints + ((legacy,) if legacy else ()),
                   hardware_policy=HardwarePolicy.from_env(env, local_url))

"""Policy, capability routing and accounting for bounded model requests."""

import asyncio
import time
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlsplit

from .budget import BudgetExceeded, ModelError, RunBudget, Usage
from .providers import ProviderUnavailable, chat_reply, mock_reply
from .routing import MODEL_CATALOG_VERSION, RouteRequest
from .settings import Settings


@dataclass(frozen=True)
class Generation:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: int
    simulated: bool
    estimated: bool
    truncated: bool = False


class Gateway:
    def __init__(self, settings: Settings, *, transport=None):
        self.settings = settings
        self._transport = transport
        self._unavailable_until: dict[str, float] = {}

    @classmethod
    def from_env(cls, env=None, *, transport=None):
        return cls(Settings.from_env(env), transport=transport)

    @property
    def uses_injected_transport(self):
        return self._transport is not None

    def describe(self):
        cfg = self.settings
        endpoint = urlsplit(cfg.external_url)
        return {
            "provider": cfg.provider, "routes": dict(cfg.routes), "fallback": cfg.fallback,
            "models": {"mock": "deterministic-v1", "local": cfg.local_model, "external": cfg.external_model},
            "local_models": dict(cfg.local_models),
            "local_catalog_version": MODEL_CATALOG_VERSION if cfg.local_catalog else None,
            "local_catalog": [
                {"name": profile.name, "capabilities": sorted(profile.capabilities),
                 "context_tokens": profile.context_tokens, "quality": profile.quality,
                 "latency_ms": profile.latency_ms, "memory_mib": profile.memory_mib,
                 "available": profile.available}
                for profile in cfg.local_catalog
            ],
            "external_url": f"{endpoint.scheme}://{endpoint.netloc}" if endpoint.netloc else "",
            "timeout_seconds": cfg.timeout,
        }

    async def generate(self, *, agent: str, system: str, prompt: str, budget: RunBudget,
                       allow_external: bool = False, max_output_tokens: int = 256,
                       requirements: RouteRequest | None = None, json_object: bool = False, on_delta=None) -> Generation:
        if json_object and on_delta is not None:
            raise ModelError("Structured model output cannot be streamed to the user")
        if type(json_object) is not bool or json_object and (allow_external or requirements is None):
            raise ModelError("Structured JSON output requires a local capability route")
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 8192:
            raise ModelError("Invalid model output limit")
        if not isinstance(agent, str) or not 1 <= len(agent) <= 100:
            raise ModelError("Invalid agent identifier")
        if not isinstance(system, str) or not isinstance(prompt, str) or len(system) + len(prompt) > 256_000:
            raise ModelError("Invalid or oversized model input")
        try:
            input_bytes = len(system.encode("utf-8")) + len(prompt.encode("utf-8"))
        except UnicodeEncodeError:
            raise ModelError("Invalid model input encoding") from None
        if input_bytes > 256_000:
            raise ModelError("Model input exceeded the byte limit")
        cfg = self.settings
        provider = cfg.routes.get(agent, cfg.provider)
        if requirements is not None:
            return await self._generate_adaptive(
                agent, system, prompt, input_bytes, max_output_tokens, budget, requirements,
                allow_external, json_object, on_delta,
            )
        providers = [provider]
        if cfg.fallback and cfg.fallback != provider:
            providers.append(cfg.fallback)
        for index, current in enumerate(providers):
            if current == "external" and allow_external is not True:
                raise ModelError("External model use requires approval for this payload")
            try:
                return await self._attempt(current, agent, system, prompt, input_bytes, max_output_tokens, budget,
                                           on_delta=on_delta)
            except ProviderUnavailable:
                if index == len(providers) - 1:
                    raise
        raise AssertionError("At least one provider is required")

    def _adaptive_routes(self, agent, requirements, input_bytes, max_output, budget, allow_external=False):
        cfg = self.settings
        primary = cfg.routes.get(agent, cfg.provider)
        now = time.monotonic()
        remaining_ms = (budget.deadline - now) * 1_000
        candidates = []
        for provider in dict.fromkeys((primary, cfg.fallback)):
            if provider == "external" and allow_external is True:
                candidates.append((provider, cfg.external_model))
            elif provider == "mock":
                candidates.append((provider, "deterministic-v1"))
            elif provider == "local":
                preferred = cfg.local_models.get(agent, cfg.local_model)
                if not cfg.local_catalog:
                    candidates.append((provider, preferred))  # Fixed configured route, unknown capabilities.
                    continue
                eligible = [profile for profile in cfg.local_catalog
                            if profile.available and requirements.capability in profile.capabilities
                            and profile.context_tokens >= 64 + input_bytes + max_output
                            and profile.memory_mib <= cfg.local_memory_mib and profile.latency_ms <= remaining_ms
                            and self._unavailable_until.get(profile.name, 0) <= now]
                if requirements.prefer_quality:
                    eligible.sort(key=lambda p: (-p.quality, p.name != preferred, p.latency_ms, p.memory_mib))
                else:
                    eligible.sort(key=lambda p: (p.latency_ms, p.memory_mib, p.name != preferred, -p.quality))
                candidates.extend((provider, profile.name) for profile in eligible[:2])
        return candidates

    def local_route_available(self, agent, requirements, input_bytes, max_output, budget):
        return bool(self._adaptive_routes(agent, requirements, input_bytes, max_output, budget))

    async def _generate_adaptive(self, agent, system, prompt, input_bytes, max_output, budget,
                                 requirements, allow_external, json_object, on_delta):
        routes = self._adaptive_routes(agent, requirements, input_bytes, max_output, budget, allow_external)
        if not routes:
            raise ProviderUnavailable("No approved model route fits the requested capability and limits")
        for index, (provider, model) in enumerate(routes):
            remaining = budget.max_tokens - budget.input_tokens - budget.output_tokens - budget.reserved_tokens
            input_estimate = self._input_estimate(provider, input_bytes)
            output = min(max_output, remaining - input_estimate)
            if output < min(64, max_output):
                if index < len(routes) - 1:
                    continue
                raise BudgetExceeded("Task model token limit reached")
            try:
                return await self._attempt(provider, agent, system, prompt, input_bytes, output, budget, model,
                                           json_object=json_object, on_delta=on_delta)
            except ProviderUnavailable:
                if provider == "local" and self.settings.local_catalog:
                    self._unavailable_until[model] = time.monotonic() + 20
                if index == len(routes) - 1:
                    raise
        raise AssertionError("At least one model route is required")

    def _usage(self, provider, input_tokens, output_tokens):
        cost = Decimal(0)
        if provider == "external":
            cost = (self.settings.input_price * input_tokens +
                    self.settings.output_price * output_tokens) / 1_000_000
        return Usage(input_tokens, output_tokens, cost)

    @staticmethod
    def _input_estimate(provider, input_bytes):
        # Chat framing and one byte per token is conservative for typical tokenizers.
        if provider == "mock":
            return 16 + (input_bytes + 3) // 4
        return 64 + input_bytes

    @classmethod
    def local_request_fits(cls, budget, system, prompt, output):
        remaining = budget.max_tokens - budget.input_tokens - budget.output_tokens - budget.reserved_tokens
        return cls._input_estimate("local", len(system.encode()) + len(prompt.encode())) + output <= remaining

    async def _attempt(self, provider, agent, system, prompt, input_bytes, max_output, budget, model_name=None,
                       *, json_object=False, on_delta=None):
        cfg = self.settings
        input_estimate = self._input_estimate(provider, input_bytes)
        estimate = self._usage(provider, input_estimate, max_output)
        budget.reserve(estimate)
        actual = None
        published = False

        async def publish(text):
            nonlocal published
            published = True
            await on_delta(text)

        started = time.monotonic()
        try:
            timeout = min(cfg.timeout, budget.deadline - started)
            async with asyncio.timeout(timeout):
                if provider == "mock":
                    model = "deterministic-v1"
                    reply = await mock_reply(agent, system, prompt, max_output, input_estimate, cfg.mock_delay)
                    if on_delta is not None:
                        await publish(reply.text)
                else:
                    external = provider == "external"
                    model = model_name or (cfg.external_model if external else cfg.local_models.get(agent, cfg.local_model))
                    reply = await chat_reply(
                        url=cfg.external_url if external else cfg.local_url, model=model,
                        key=cfg.external_key if external else None, system=system, prompt=prompt,
                        input_estimate=input_estimate, max_output=max_output, timeout=timeout,
                        transport=self._transport, external=external, json_object=json_object,
                        on_delta=publish if on_delta is not None else None,
                        require_response_model=not external and cfg.require_local_response_model,
                    )
            actual = self._usage(provider, reply.input_tokens, reply.output_tokens)
            if reply.input_tokens > input_estimate or reply.output_tokens > max_output:
                raise BudgetExceeded("Model usage exceeded the reserved allowance")
            return Generation(reply.text, provider, model, reply.input_tokens, reply.output_tokens,
                              float(actual.cost), round((time.monotonic() - started) * 1_000),
                              provider == "mock", reply.estimated, reply.truncated)
        except ProviderUnavailable:
            if published:
                raise ModelError("Model answer was interrupted") from None
            raise
        except TimeoutError:
            if published:
                raise ModelError("Model answer was interrupted") from None
            if time.monotonic() >= budget.deadline:
                raise BudgetExceeded("Task model deadline reached") from None
            raise ProviderUnavailable("Model provider timed out") from None
        finally:
            budget.settle(estimate, actual)

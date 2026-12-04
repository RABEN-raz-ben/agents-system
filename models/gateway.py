"""Policy, capability routing and accounting for bounded model requests."""

import asyncio
import json
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlsplit

from .budget import BudgetExceeded, ModelError, RunBudget, Usage
from .cloud import CloudEndpoint, CloudPolicy
from .hardware import OllamaInventory
from .providers import ProviderUnavailable, chat_reply, mock_reply
from .resources import ResourceManager, ResourceUnavailable
from .routing import MODEL_CATALOG_VERSION, LocalModelProfile, RouteRequest, load_builtin_profiles
from .settings import Settings, _local_model


_runtime_pin = ContextVar("relay_runtime_model_pin", default=None)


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
    routing: tuple[str, ...] = ()


@dataclass(frozen=True)
class Route:
    provider: str
    model: str
    profile: LocalModelProfile | None = None
    cloud: CloudEndpoint | None = None
    reason: str = "configured"


class Gateway:
    def __init__(self, settings: Settings, *, transport=None, resources=None, ollama_context=None):
        self.settings = settings
        self._transport = transport
        self._ollama_context = ollama_context
        self._unavailable_until: dict[str, float] = {}
        self.cloud = CloudPolicy(settings.cloud_mode, settings.cloud_endpoints)
        policy = settings.hardware_policy
        self.resources = resources
        self._catalog = settings.local_catalog
        self._configured_models = frozenset(profile.name for profile in self._catalog)
        if policy is not None:
            if self.resources is None:
                self.resources = ResourceManager(
                    mode=policy.mode, profile=policy.profile, engine=policy.engine, endpoint=settings.local_url,
                    memory_limit_mib=settings.local_memory_mib, parallel_limit=policy.parallel_limit,
                    context_limit=policy.context_limit, loaded_limit=policy.loaded_limit,
                    engine_parallel=policy.engine_parallel,
                    inventory=OllamaInventory(settings.local_url, transport) if policy.engine == "ollama" else None,
                )
            if policy.engine == "ollama":
                configured = {profile.name: profile for profile in self._catalog}
                self._catalog += tuple(profile for profile in load_builtin_profiles(_local_model)
                                       if profile.name not in configured)

    @classmethod
    def from_env(cls, env=None, *, transport=None, resources=None, ollama_context=None):
        return cls(Settings.from_env(env), transport=transport, resources=resources, ollama_context=ollama_context)

    async def refresh_hardware(self):
        if self.resources is not None and self.cloud.local_allowed:
            await self.resources.refresh()

    @property
    def uses_injected_transport(self):
        return self._transport is not None

    def pinned_runtime_model(self):
        """Expose a model and context only when every model call has a single local route."""
        cfg = self.settings
        policy = cfg.hardware_policy
        if (cfg.provider != "local" or cfg.fallback or cfg.routes or cfg.local_models or not self.cloud.local_allowed
                or not cfg.require_local_response_model or policy is None or policy.engine != "ollama"
                or self.resources is None):
            return None
        installed = [profile for profile in self._catalog if self._available(profile)]
        if (len(installed) != 1 or installed[0].name != cfg.local_model
                or self.resources.installed(cfg.local_model) is not True):
            return None
        context = min(policy.context_limit, installed[0].context_tokens,
                      self._ollama_context or policy.context_limit)
        return cfg.local_model, context

    @contextmanager
    def pin_runtime_model(self, model):
        token = _runtime_pin.set((self, model))
        try:
            yield
        finally:
            _runtime_pin.reset(token)

    def describe(self):
        cfg = self.settings
        endpoint = urlsplit(cfg.external_url)
        hardware = self.resources.describe() if self.resources else None
        tier = int(hardware["profile"][1:]) if hardware and hardware["profile"] else None
        return {
            "provider": cfg.provider, "routes": dict(cfg.routes), "fallback": cfg.fallback,
            "models": {"mock": "deterministic-v1", "local": cfg.local_model, "external": cfg.external_model},
            "local_models": dict(cfg.local_models),
            "local_catalog_version": MODEL_CATALOG_VERSION if self._catalog else None,
            "local_catalog": [
                {"name": profile.name, "capabilities": sorted(profile.capabilities),
                 "context_tokens": profile.context_tokens, "quality": profile.quality,
                 "latency_ms": profile.latency_ms, "memory_mib": profile.memory_mib,
                 "available": self._available(profile),
                 "engine": profile.engine, "execution": profile.execution, "quantization": profile.quantization,
                 "version": profile.version, "evidence": profile.evidence, "source": profile.source,
                 "measurement_ref": profile.measurement_ref, "recommendation_tier": profile.recommendation_tier,
                 "within_reference_tier": profile.recommendation_tier <= tier
                 if tier is not None and profile.recommendation_tier is not None else None,
                 "kv_mib_per_ktoken": profile.kv_mib_per_ktoken,
                 "installed": self.resources.installed(profile.name) if self.resources else None,
                 "loaded": self.resources.loaded(profile.name) if hardware and hardware["loaded"] is not None else None}
                for profile in self._catalog
            ],
            "external_url": f"{endpoint.scheme}://{endpoint.netloc}" if endpoint.netloc else "",
            "timeout_seconds": cfg.timeout,
            "hardware": hardware,
            "cloud": self.cloud.describe(),
        }

    async def generate(self, *, agent: str, system: str, prompt: str, budget: RunBudget,
                       allow_external: bool = False, max_output_tokens: int = 256,
                       requirements: RouteRequest | None = None, json_object: bool = False, on_delta=None,
                       cloud_route: str | None = None, cloud_only: bool = False,
                       strengthen_after: str | None = None) -> Generation:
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
        if cloud_route is not None and (allow_external is not True or not isinstance(cloud_route, str)):
            raise ModelError("External model use requires approval for this payload and route")
        if cloud_only and cloud_route is None:
            raise ModelError("Select an approved cloud route")
        if (self.resources is not None or requirements is not None or cfg.cloud_mode != "legacy"
                or cloud_route is not None):
            if not cloud_only:
                await self.refresh_hardware()
            return await self._generate_adaptive(
                agent, system, prompt, input_bytes, max_output_tokens, budget, requirements,
                allow_external, json_object, on_delta, cloud_route, cloud_only, strengthen_after,
            )
        providers = [provider]
        if cfg.fallback and cfg.fallback != provider:
            providers.append(cfg.fallback)
        for index, current in enumerate(providers):
            if current == "external" and allow_external is not True:
                raise ModelError("External model use requires approval for this payload")
            try:
                cloud = self._legacy_cloud() if current == "external" else None
                return await self._attempt(current, agent, system, prompt, input_bytes, max_output_tokens, budget,
                                           on_delta=on_delta, cloud=cloud)
            except ProviderUnavailable:
                if index == len(providers) - 1:
                    raise
        raise AssertionError("At least one provider is required")

    def _available(self, profile):
        if self.resources is None:
            return profile.available
        installed = self.resources.installed(profile.name)
        if self.settings.hardware_policy.engine == "ollama":
            return installed is True and (profile.available or profile.name not in self._configured_models)
        return profile.available

    def _legacy_cloud(self):
        routes = self.cloud.candidates(True, legacy=True, available_only=False)
        if not routes:
            raise ProviderUnavailable("The configured external model route is unavailable")
        return routes[0]

    def _adaptive_routes(self, agent, requirements, input_bytes, max_output, budget, allow_external=False,
                         cloud_route=None, cloud_only=False, strengthen_after=None):
        cfg = self.settings
        primary = cfg.routes.get(agent, cfg.provider)
        now = time.monotonic()
        remaining_ms = (budget.deadline - now) * 1_000
        context = 64 + input_bytes + max_output
        policy = cfg.hardware_policy
        pin = _runtime_pin.get()
        pinned_model = pin[1] if pin and pin[0] is self else None
        providers = () if cloud_only else dict.fromkeys((primary, cfg.fallback))
        candidates = []
        for provider in providers:
            if provider == "external" and cfg.cloud_mode == "legacy" and allow_external is True and not cloud_route:
                candidates.append(Route(provider, cfg.external_model, cloud=self._legacy_cloud()))
            elif provider == "mock" and cfg.cloud_mode in {"legacy", "offline", "local-only"}:
                candidates.append(Route(provider, "deterministic-v1"))
            elif provider == "local" and self.cloud.local_allowed:
                preferred = cfg.local_models.get(agent, cfg.local_model)
                if not self._catalog and self.resources is None:
                    candidates.append(Route(provider, preferred))
                    continue
                eligible = [profile for profile in self._catalog
                            if (pinned_model is None or profile.name == pinned_model) and self._available(profile)
                            and (requirements is None or requirements.capability in profile.capabilities)
                            and profile.context_tokens >= context
                            and profile.memory_mib <= cfg.local_memory_mib
                            and (profile.latency_ms is None or profile.latency_ms <= remaining_ms)
                            and (policy is None or profile.engine in {"any", policy.engine}
                                 and self.resources.fits(profile.name, profile.memory_mib, context,
                                                         profile.kv_mib_per_ktoken, execution=profile.execution))
                            and self._unavailable_until.get(profile.name, 0) <= now]
                prefer_quality = requirements is None or requirements.prefer_quality
                if policy is not None:
                    prefer_quality = (strengthen_after is not None or policy.mode == "maximum-intelligence"
                                      or prefer_quality and policy.mode != "eco")
                ranked = self._rank(eligible, preferred, prefer_quality, strengthen_after)
                for profile in ranked[:2]:
                    reason = "verification_retry" if strengthen_after and profile.name != strengthen_after else (
                        "quality_fit" if prefer_quality else "lightweight_fit")
                    candidates.append(Route(provider, profile.name, profile, reason=reason))
        if cloud_route is not None and pinned_model is None:
            approved = [endpoint for endpoint in self.cloud.candidates(
                allow_external, legacy=cfg.cloud_mode == "legacy", available_only=False,
            ) if endpoint.id == cloud_route and (endpoint.context_tokens is None or context <= endpoint.context_tokens)]
            candidates.extend(Route("external", endpoint.model, cloud=endpoint, reason="approved_cloud")
                              for endpoint in approved)
        return candidates

    def _rank(self, eligible, preferred, prefer_quality, strengthen_after):
        def quality(profile):
            return (profile.quality or profile.priority)

        def latency(profile):
            return profile.latency_ms if profile.latency_ms is not None else float("inf")

        def loaded(profile):
            return bool(self.resources and self.resources.loaded(profile.name))

        if prefer_quality:
            return sorted(eligible, key=lambda p: (
                p.name == strengthen_after, -quality(p), p.name != preferred, not loaded(p), latency(p), p.memory_mib,
            ))
        return sorted(eligible, key=lambda p: (latency(p), p.memory_mib, not loaded(p), p.name != preferred, -quality(p)))

    def local_route_available(self, agent, requirements, input_bytes, max_output, budget):
        return bool(self._adaptive_routes(agent, requirements, input_bytes, max_output, budget))

    async def _dispatch_route(self, route, agent, system, prompt, input_bytes, output, budget, requirements,
                              json_object, on_delta, reasons):
        effort = None
        profile = route.profile
        policy = self.settings.hardware_policy
        native = bool(self.resources is not None and profile and policy.engine == "ollama")
        if native and profile.reasoning in {"ollama_qwen", "ollama_boolean"}:
            deep = policy.mode == "maximum-intelligence" or (requirements and requirements.prefer_quality
                   and requirements.capability in {"analysis", "reasoning", "coding", "synthesis"})
            effort = "medium" if deep and policy.mode != "eco" and output >= 768 else "none"
        kwargs = dict(json_object=json_object, on_delta=on_delta, cloud=route.cloud,
                      reasoning_effort=effort, reasons=reasons)
        if self.resources is not None and profile:
            context = self._input_estimate(route.provider, input_bytes) + output
            async with self.resources.reserve(route.model, profile.memory_mib, context, profile.kv_mib_per_ktoken,
                                              deadline=budget.deadline, execution=profile.execution):
                if native:
                    kwargs["ollama_context"] = min(policy.context_limit, profile.context_tokens)
                    if not self.resources.loaded(route.model):
                        kwargs["ollama_keep_alive"] = "30s" if policy.mode == "eco" else "90s"
                return await self._attempt(route.provider, agent, system, prompt, input_bytes, output, budget,
                                           route.model, **kwargs)
        return await self._attempt(route.provider, agent, system, prompt, input_bytes, output, budget, route.model,
                                   **kwargs)

    async def _generate_adaptive(self, agent, system, prompt, input_bytes, max_output, budget,
                                 requirements, allow_external, json_object, on_delta, cloud_route, cloud_only,
                                 strengthen_after):
        routes = self._adaptive_routes(agent, requirements, input_bytes, max_output, budget, allow_external,
                                       cloud_route, cloud_only, strengthen_after)
        if not routes:
            if self.settings.cloud_mode == "free-cloud-only" and not cloud_route:
                raise ModelError("External model use requires approval for this payload and route")
            raise ProviderUnavailable("No approved model route fits the requested capability and limits")
        reasons = []
        for index, route in enumerate(routes):
            remaining = budget.max_tokens - budget.input_tokens - budget.output_tokens - budget.reserved_tokens
            input_estimate = self._input_estimate(route.provider, input_bytes)
            output = min(max_output, remaining - input_estimate)
            if output < (max_output if route.cloud else min(64, max_output)):
                if index < len(routes) - 1:
                    continue
                raise BudgetExceeded("Task model token limit reached")
            try:
                return await self._dispatch_route(route, agent, system, prompt, input_bytes, output, budget,
                                                  requirements, json_object, on_delta, (*reasons, route.reason))
            except ResourceUnavailable as error:
                reasons.append("local_resources")
                if index == len(routes) - 1:
                    raise ProviderUnavailable(str(error), reason="local_resources") from None
            except ProviderUnavailable as error:
                reasons.append(error.reason)
                if route.profile:
                    self._unavailable_until[route.model] = time.monotonic() + (60 if error.reason == "out_of_memory" else 20)
                if index == len(routes) - 1:
                    raise
        raise AssertionError("At least one model route is required")

    def _usage(self, cloud, input_tokens, output_tokens):
        cost = Decimal(0)
        if cloud:
            cost = (cloud.input_price * input_tokens + cloud.output_price * output_tokens) / 1_000_000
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
                       *, json_object=False, on_delta=None, cloud=None, reasoning_effort=None, reasons=(),
                       ollama_context=None, ollama_keep_alive=None):
        cfg = self.settings
        if provider == "local" and self._ollama_context is not None:
            ollama_context = min(ollama_context or self._ollama_context, self._ollama_context)
        input_estimate = self._input_estimate(provider, input_bytes)
        estimate = self._usage(cloud, input_estimate, max_output)
        if provider == "external":
            if cloud is None:
                raise ModelError("External model use requires an approved route")
            budget.check(estimate)
            if not self.cloud.reserve(cloud):
                raise ProviderUnavailable("Cloud model quota or circuit is unavailable", reason="cloud_admission")
        try:
            budget.reserve(estimate)
        except BudgetExceeded:
            if cloud:
                self.cloud.cancelled(cloud)
            raise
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
                    model = cloud.model if cloud else model_name or cfg.local_models.get(agent, cfg.local_model)
                    reply = await chat_reply(
                        url=cloud.url if cloud else cfg.local_url, model=model,
                        key=cloud.key if cloud else None, system=system, prompt=prompt,
                        input_estimate=input_estimate, max_output=max_output, timeout=timeout,
                        transport=self._transport, external=external, json_object=json_object,
                        on_delta=publish if on_delta is not None else None,
                        require_response_model=not external and cfg.require_local_response_model,
                        cloud_endpoint=cloud, reasoning_effort=reasoning_effort,
                        ollama_context=ollama_context, ollama_keep_alive=ollama_keep_alive,
                    )
            if cloud:
                self.cloud.success(cloud)
            actual = self._usage(cloud, reply.input_tokens, reply.output_tokens)
            if reply.input_tokens > input_estimate or reply.output_tokens > max_output:
                raise BudgetExceeded("Model usage exceeded the reserved allowance")
            if json_object and self.resources is not None:
                try:
                    if reply.truncated or not isinstance(json.loads(reply.text), dict):
                        raise ValueError("Expected a complete JSON object")
                except (ValueError, RecursionError):
                    raise ProviderUnavailable("Model returned invalid structured output", reason="invalid_output") from None
            return Generation(reply.text, provider, model, reply.input_tokens, reply.output_tokens,
                              float(actual.cost), round((time.monotonic() - started) * 1_000),
                              provider == "mock", reply.estimated, reply.truncated, reasons)
        except ProviderUnavailable as error:
            if cloud:
                self.cloud.failure(cloud, error.status, error.retry_after)
            if published:
                raise ModelError("Model answer was interrupted") from None
            raise
        except TimeoutError:
            if cloud:
                self.cloud.failure(cloud)
            if published:
                raise ModelError("Model answer was interrupted") from None
            if time.monotonic() >= budget.deadline:
                raise BudgetExceeded("Task model deadline reached") from None
            raise ProviderUnavailable("Model provider timed out", reason="timeout") from None
        except BaseException:
            if cloud:
                self.cloud.cancelled(cloud)
            raise
        finally:
            budget.settle(estimate, actual)

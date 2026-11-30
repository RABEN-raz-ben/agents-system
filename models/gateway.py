"""Policy and accounting around a single fixed-route model request."""

import asyncio
import time
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlsplit

from .budget import BudgetExceeded, ModelError, RunBudget, Usage
from .providers import ProviderUnavailable, chat_reply, mock_reply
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


class Gateway:
    def __init__(self, settings: Settings, *, transport=None):
        self.settings = settings
        self._transport = transport

    @classmethod
    def from_env(cls, env=None, *, transport=None):
        return cls(Settings.from_env(env), transport=transport)

    def describe(self):
        cfg = self.settings
        endpoint = urlsplit(cfg.external_url)
        return {
            "provider": cfg.provider, "routes": dict(cfg.routes), "fallback": cfg.fallback,
            "models": {"mock": "deterministic-v1", "local": cfg.local_model, "external": cfg.external_model},
            "local_models": dict(cfg.local_models),
            "external_url": f"{endpoint.scheme}://{endpoint.netloc}" if endpoint.netloc else "",
            "timeout_seconds": cfg.timeout,
        }

    async def generate(self, *, agent: str, system: str, prompt: str, budget: RunBudget,
                       allow_external: bool = False, max_output_tokens: int = 256) -> Generation:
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
        providers = [provider]
        if cfg.fallback and cfg.fallback != provider:
            providers.append(cfg.fallback)
        for index, current in enumerate(providers):
            if current == "external" and allow_external is not True:
                raise ModelError("External model use requires approval for this payload")
            try:
                return await self._attempt(current, agent, system, prompt, input_bytes, max_output_tokens, budget)
            except ProviderUnavailable:
                if index == len(providers) - 1:
                    raise
        raise AssertionError("At least one provider is required")

    def _usage(self, provider, input_tokens, output_tokens):
        cost = Decimal(0)
        if provider == "external":
            cost = (self.settings.input_price * input_tokens +
                    self.settings.output_price * output_tokens) / 1_000_000
        return Usage(input_tokens, output_tokens, cost)

    async def _attempt(self, provider, agent, system, prompt, input_bytes, max_output, budget):
        cfg = self.settings
        # A byte per token plus chat framing is conservative for typical byte-level text tokenizers.
        # An operator-provided chat template or atypical tokenizer may use more; retain actual overruns.
        input_estimate = 64 + input_bytes
        if provider == "mock":
            input_estimate = 16 + (input_bytes + 3) // 4
        estimate = self._usage(provider, input_estimate, max_output)
        budget.reserve(estimate)
        actual = None
        started = time.monotonic()
        try:
            timeout = min(cfg.timeout, budget.deadline - started)
            async with asyncio.timeout(timeout):
                if provider == "mock":
                    model = "deterministic-v1"
                    reply = await mock_reply(agent, system, prompt, max_output, input_estimate, cfg.mock_delay)
                else:
                    external = provider == "external"
                    model = cfg.external_model if external else cfg.local_models.get(agent, cfg.local_model)
                    reply = await chat_reply(
                        url=cfg.external_url if external else cfg.local_url, model=model,
                        key=cfg.external_key if external else None, system=system, prompt=prompt,
                        input_estimate=input_estimate, max_output=max_output, timeout=timeout,
                        transport=self._transport, external=external,
                    )
            actual = self._usage(provider, reply.input_tokens, reply.output_tokens)
            if reply.input_tokens > input_estimate or reply.output_tokens > max_output:
                raise BudgetExceeded("Model usage exceeded the reserved allowance")
            return Generation(reply.text, provider, model, reply.input_tokens, reply.output_tokens,
                              float(actual.cost), round((time.monotonic() - started) * 1_000),
                              provider == "mock", reply.estimated)
        except TimeoutError:
            if time.monotonic() >= budget.deadline:
                raise BudgetExceeded("Task model deadline reached") from None
            raise ProviderUnavailable("Model provider timed out") from None
        finally:
            budget.settle(estimate, actual)

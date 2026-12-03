"""An event-loop-local ledger shared by every model call in a task."""

import math
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


class ModelError(Exception):
    """A sanitized, user-facing model error."""


class BudgetExceeded(ModelError):
    pass


def usd(value: float | str | Decimal) -> Decimal:
    try:
        decimal = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Invalid USD amount") from None
    if (not decimal.is_finite() or not 0 <= decimal <= 1_000_000
            or 0 < decimal < Decimal("1e-12")):
        raise ValueError("Invalid USD amount")
    return decimal


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cost: Decimal

    @property
    def tokens(self):
        return self.input_tokens + self.output_tokens


class RunBudget:
    """Atomic reserve/settle operations contain no await points. Use on one event loop."""

    def __init__(self, max_tokens=16_000, max_cost_usd=0.0, timeout_seconds=90):
        if type(max_tokens) is not int or not 1 <= max_tokens <= 10_000_000:
            raise ValueError("Invalid token limit")
        if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 86_400:
            raise ValueError("Invalid task timeout")
        self.max_tokens = max_tokens
        self.max_cost_usd = usd(max_cost_usd)
        self.started = time.monotonic()
        self.deadline = self.started + timeout_seconds
        self.input_tokens = self.output_tokens = self.calls = self.uncertain_calls = 0
        self.cost = self.reserved_cost = Decimal(0)
        self.reserved_tokens = 0
        self.max_calls = None

    def limit_calls(self, limit: int):
        self.max_calls = limit if self.max_calls is None else min(self.max_calls, limit)

    def check(self, estimate: Usage):
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise BudgetExceeded("Task model call limit reached")
        if time.monotonic() >= self.deadline:
            raise BudgetExceeded("Task model deadline reached")
        if self.input_tokens + self.output_tokens + self.reserved_tokens + estimate.tokens > self.max_tokens:
            raise BudgetExceeded("Task model token limit reached")
        if self.cost + self.reserved_cost + estimate.cost > self.max_cost_usd:
            raise BudgetExceeded("Task model cost limit reached")

    def reserve(self, estimate: Usage):
        self.check(estimate)
        self.calls += 1
        self.reserved_tokens += estimate.tokens
        self.reserved_cost += estimate.cost

    def settle(self, estimate: Usage, actual: Usage | None):
        self.reserved_tokens -= estimate.tokens
        self.reserved_cost -= estimate.cost
        if actual is None:
            # A lost connection/receipt cannot prove that the server did no work.
            self.uncertain_calls += 1
            actual = estimate
        self.input_tokens += actual.input_tokens
        self.output_tokens += actual.output_tokens
        self.cost += actual.cost

    def snapshot(self):
        return {
            "calls": self.calls, "uncertain_calls": self.uncertain_calls,
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens, "cost_usd": float(self.cost),
            "reserved_tokens": self.reserved_tokens, "reserved_cost_usd": float(self.reserved_cost),
            "elapsed_ms": round((time.monotonic() - self.started) * 1_000),
        }

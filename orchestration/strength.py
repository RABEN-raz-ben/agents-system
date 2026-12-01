"""Operator-selected ceilings for delegated agents, excluding the manager."""

from typing import Literal

Strength = Literal["instant", "weak", "medium", "deep", "strong"]
STRENGTH_CAPS: dict[Strength, int] = {"instant": 1, "weak": 1, "medium": 2, "deep": 3, "strong": 4}

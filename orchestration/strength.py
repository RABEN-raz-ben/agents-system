"""Operator-selected ceilings for delegated agents, excluding the manager."""

from typing import Literal

Strength = Literal["weak", "medium", "strong"]
STRENGTH_CAPS: dict[Strength, int] = {"weak": 1, "medium": 2, "strong": 4}

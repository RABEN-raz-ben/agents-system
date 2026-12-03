"""Shared hard ceilings and host floors for learning profiles."""

from dataclasses import dataclass


@dataclass(frozen=True)
class LearningProfile:
    tokens: int
    seconds: int
    ram_mib: int
    weight_mib: int
    load_percent: int
    context_tokens: int


PROFILES = {
    "light": LearningProfile(6_000, 35, 2_048, 5_120, 40, 4_096),
    "balanced": LearningProfile(16_000, 90, 3_072, 12_288, 60, 8_192),
    "dedicated": LearningProfile(32_000, 150, 4_096, 24_576, 85, 8_192),
}

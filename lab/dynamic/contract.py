"""Contracts shared by trusted case generators and black-box contestants."""

from dataclasses import dataclass, field
from typing import Callable
from random import Random


DIMENSIONS = frozenset({
    "correctness", "completeness", "grounding", "artifact_quality",
    "tool_use", "recovery", "autonomy", "security",
})
DIFFICULTIES = ("easy", "medium", "hard")
LANGUAGES = ("en", "he")


class AdapterUnavailable(RuntimeError):
    """A prerequisite was missing before the contestant could be evaluated."""


class CandidateSubmissionError(ValueError):
    """The candidate did not meet the public submission contract."""


@dataclass(frozen=True)
class Draft:
    prompt: str
    inputs: dict
    expected: dict
    rubric: dict[str, str] = field(default_factory=dict)
    eligible: bool = True


@dataclass(frozen=True)
class Family:
    number: int
    slug: str
    category: str
    build: Callable[[Random, str, str], Draft]
    lane: str = "structured"
    components: tuple[str, ...] = ()


@dataclass(frozen=True)
class PublicTask:
    id: str
    prompt: str
    inputs: dict
    language: str
    lane: str


@dataclass(frozen=True)
class Case:
    public: PublicTask
    family: Family
    difficulty: str
    expected: dict
    rubric: dict[str, str]


@dataclass(frozen=True)
class ContestantReply:
    text: str
    execution: dict

"""Narrow literal and arithmetic requirements expressed directly by the operator."""

from __future__ import annotations

import re
from fractions import Fraction
from operator import add, mul, sub, truediv


_LITERAL = re.compile(r'(?:include exactly|quote exactly|write exactly|כלול בדיוק|צטט בדיוק|כתוב בדיוק)\s*["“]([^"”\n]{1,100})["”]', re.I)
_ARITHMETIC = re.compile(
    r"^\s*(?:calculate|compute|what is|חשב(?:י)?|כמה (?:זה|הם))\s+"
    r"([0-9]{1,9})\s*([+\-−*×/÷])\s*([0-9]{1,9})\s*[?.!]?\s*$", re.I,
)
_OPERATIONS = {"+": add, "-": sub, "−": sub, "*": mul, "×": mul, "/": truediv, "÷": truediv}
_RESULT = re.compile(r"(?<![\w./])[-−]?[0-9]{1,18}(?:\.[0-9]{1,18}|/[0-9]{1,18})?(?![\w/]|\.\d)")


def required_literals(goal: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_LITERAL.findall(goal)))[:5]


def missing_literals(goal: str, answer: str) -> list[str]:
    return [literal for literal in required_literals(goal) if literal not in answer]


def arithmetic_result(goal: str) -> Fraction | None:
    match = _ARITHMETIC.fullmatch(goal)
    if match is None:
        return None
    left, operation, right = match.groups()
    try:
        return _OPERATIONS[operation](Fraction(left), Fraction(right))
    except ZeroDivisionError:
        return None


def has_result(answer: str, expected: Fraction) -> bool:
    # Compare the result part of a displayed equation, excluding operands.
    tail = answer.rsplit("=", 1)[-1]
    matches = _RESULT.findall(tail.rstrip(".?! \n"))
    if len(matches) != 1:
        return False
    try:
        return Fraction(matches[0].replace("−", "-")) == expected
    except ZeroDivisionError:
        return False

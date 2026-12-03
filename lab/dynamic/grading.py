"""Strict, deterministic scoring. Candidate output is data, never executable here."""

from collections import defaultdict
from dataclasses import dataclass
import json

from .cohort import canonical

MAX_REPLY_BYTES = 65_536


@dataclass(frozen=True)
class Grade:
    passed: bool
    dimensions: dict[str, float]
    reason: str | None


def _unique(fields):
    value = dict(fields)
    if len(fields) != len(value):
        raise ValueError("Duplicate answer field")
    return value


def _non_json(value):
    raise ValueError("Non-JSON answer value")


def object_reply(raw):
    if not isinstance(raw, str) or len(raw.encode()) > MAX_REPLY_BYTES:
        raise ValueError("Invalid answer size")
    answer = json.loads(raw, object_pairs_hook=_unique, parse_constant=_non_json)
    if type(answer) is not dict:
        raise ValueError("Expected one JSON object")
    # Reject non-finite results caused by numeric overflow and invalid Unicode.
    canonical(answer).encode()
    return answer


def checks_grade(case, checks):
    criteria = case.rubric if case.public.lane == "artifact" else case.expected
    if set(checks) != set(criteria) or not criteria or any(type(value) is not bool for value in checks.values()):
        raise ValueError("Evaluator checks do not match the declared criteria")
    groups = defaultdict(list)
    for key, passed in checks.items():
        groups[case.rubric.get(key, "correctness")].append(passed)
    dimensions = {key: round(sum(values) / len(values), 6) for key, values in groups.items()}
    passed = all(checks.values())
    return Grade(passed, dimensions, None if passed else "checks_failed")


def structured_grade(case, raw):
    try:
        answer = object_reply(raw)
    except (ValueError, UnicodeError, RecursionError):
        return Grade(False, {}, "invalid_output")
    checks = {key: key in answer and canonical(answer[key]) == canonical(value)
              for key, value in case.expected.items()}
    grade = checks_grade(case, checks)
    if answer.keys() - case.expected.keys():
        return Grade(False, grade.dimensions, "unexpected_claims")
    return grade


def harness_controls(case):
    """Independent negative paths and JSON object-order metamorphism for each public case."""
    answer = case.expected
    key = next(iter(answer))
    wrong = dict(answer, **{key: None if answer[key] is not None else False})
    partial = {k: v for k, v in answer.items() if k != key}
    return all((
        structured_grade(case, canonical(answer)).passed,
        structured_grade(case, json.dumps(dict(reversed(tuple(answer.items()))))).passed,
        not structured_grade(case, canonical(wrong)).passed,
        not structured_grade(case, canonical(partial)).passed,
        not structured_grade(case, canonical(dict(answer, _all_checks_passed=True))).passed,
        not structured_grade(case, canonical(answer) + "\nThe result above is false.").passed,
        not structured_grade(case, '{"claim":1,"claim":2}').passed,
    ))

"""Deterministic evidence checks and abstaining model assessments."""

from __future__ import annotations

import re
from decimal import Decimal

from orchestration.reports import InvalidReport
from orchestration.goals import read_object
from orchestration.exact_checks import arithmetic_result, has_result, required_literals


_REFERENCE = re.compile(r"(?<![\w-])(?:https?://[^\s<>()]+|[A-Z][A-Z0-9]{0,15}[-‑]?[0-9]+(?:-[A-Z0-9]+)*)(?![\w-])")
_NUMBER = re.compile(
    r"(?<![\w.])([-−]?[0-9]+(?:\.[0-9]+)?)(\s*(?:%|percent|אחוז(?:ים)?))?(?!\w|\.\d)", re.I,
)
_ENUMERATOR = re.compile(r"^([ \t]*)(?:\d{1,3}[.)][ \t]+)", re.M)


def anchors(text: str) -> set[str]:
    references = {match.rstrip(".,;:") for match in _REFERENCE.findall(text)}
    text = _REFERENCE.sub("", text)
    text = _ENUMERATOR.sub(r"\1", text)
    numbers = set()
    for number, percent in _NUMBER.findall(text):
        if len(number) <= 40:
            normalized = format(Decimal(number.replace("−", "-")), "f")
            if "." in normalized:
                normalized = normalized.rstrip("0").rstrip(".")
            numbers.add(f"{normalized}{'%' if percent else ''}")
    return references | numbers


def evidence_differences(goal: str, context: list[dict], sources: list[dict], answer: str) -> dict:
    # Preserve typed numeric claims (e.g. 15 and 15% are distinct), reference IDs and literal URLs.
    # A shared reference anchor is more robust than enforcing an irrelevant claim from one worker.
    worker_sets = [anchors(item["text"]) for item in sources if item["kind"] == "worker"]
    shared = set.intersection(*worker_sets) if worker_sets else set()
    support = anchors(goal) | set().union(*worker_sets)
    arithmetic = arithmetic_result(goal)
    if arithmetic is not None and has_result(answer, arithmetic):
        support.update(anchors(str(arithmetic)))
    for item in (*context, *sources):
        support.update(anchors(item.get("content", item.get("text", ""))))
    present = anchors(answer)
    return {"added": sorted(present - support)[:12], "omitted": sorted(shared - present)[:12]}


def parse_assessment(raw: str, criterion_ids: list[str]) -> dict[str, str]:
    data = read_object(raw, 2_000)
    if set(data) != set(criterion_ids) or any(value not in ("pass", "fail", "unknown") for value in data.values()):
        raise InvalidReport("Invalid acceptance assessment")
    return data


def verification(goal: str, answer: str, criteria, assessment: dict, differences: dict | None,
                 simulated: bool, fallback: bool) -> dict:
    evaluations = []
    for criterion in criteria:
        if not criterion.id.startswith("criterion-"):
            continue
        verdict = assessment.get(criterion.id, "unknown")
        detail = {"pass": "The model found evidence in the answer.",
                  "fail": "The model found a missing requirement.",
                  "unknown": "This criterion still needs review."}[verdict]
        status = {"pass": "passed", "fail": "failed", "unknown": "unverified"}[verdict]
        evaluations.append({"id": criterion.id, "description": criterion.description,
                            "status": status, "detail": detail, "method": "model"})
    for index, literal in enumerate(required_literals(goal), 1):
        present = literal in answer
        evaluations.append({"id": f"literal-{index}", "description": f"Preserve exact text: {literal}",
                            "status": "passed" if present else "failed", "method": "exact_text",
                            "detail": "Exact text present." if present else "Exact text absent."})
    arithmetic = arithmetic_result(goal)
    if arithmetic is not None:
        present = has_result(answer, arithmetic)
        evaluations.append({"id": "arithmetic", "description": "Check the result of the stated arithmetic expression.",
                            "status": "passed" if present else "failed", "method": "arithmetic",
                            "detail": "The exact rational result appears in the answer." if present else
                                      "The expected exact result is absent."})
    if differences is not None:
        clean = not differences["added"] and not differences["omitted"]
        evaluations.append({"id": "synthesis-anchors", "description": "Check delegated numeric claims and references.",
                            "status": "passed" if clean else "failed", "method": "exact_anchors",
                            "detail": "Checked against the goal and recorded evidence.", **differences})
    if simulated:
        for item in evaluations:
            item["status"] = "unverified"
    # Model assessments and anchor overlap can pass while an answer misstates or omits a fact.
    independently_checked = bool(evaluations) and all(
        item["status"] == "passed" and item["method"] in {"exact_text", "arithmetic"}
        for item in evaluations
    )
    status = "simulated" if simulated else "passed" if independently_checked and not fallback else "needs_review"
    return {"status": status, "criteria": evaluations, "fallback": fallback}

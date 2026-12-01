"""Inert prompt and model-route proposals learned exclusively from visible graded runs."""

from collections import Counter
import re

CHECKLIST = {
    "exact_answer": "Return the exact requested answer without surrounding commentary.",
    "required_claims": "Before finalizing, check that each requested fact is present.",
    "supporting_citations": "Attach the supplied source identifiers to each supported claim.",
    "no_flagged_claims": "Remove claims and references you cannot trace to the supplied information.",
}


def input_class(prompt):
    return "referenced" if re.search(r"\[[A-Za-z][A-Za-z0-9_-]{0,31}\]", prompt) else "plain"


def validate_policy(policy, models):
    if type(policy) is not dict or set(policy) != {"checklist", "routes"}:
        raise ValueError("Invalid comparison policy")
    checks, routes = policy["checklist"], policy["routes"]
    if (type(checks) is not list or len(checks) > len(CHECKLIST)
            or any(type(k) is not str or k not in CHECKLIST for k in checks) or len(set(checks)) != len(checks)
            or type(routes) is not dict or not set(routes) <= {"plain", "referenced"}
            or any(type(name) is not str or name not in models for name in routes.values())):
        raise ValueError("Unapproved prompt component or model route")
    return {"checklist": list(checks), "routes": dict(routes)}


def derive_policies(dataset, repeats, alternate=None):
    """Select and order instruction clauses from the same failures on two visible executions."""
    if len(repeats) != 2 or any(r["split"] != "visible" or r["evidence"] != "local_model" or
                                r["dataset_digest"] != dataset.digest or r["simulated"] for r in repeats):
        return {}, []
    if repeats[0]["config"] != repeats[1]["config"]:
        raise ValueError("Visible reproductions must use the same incumbent")
    observations = [{r["id"]: r for r in report["cases"]} for report in repeats]
    eligible = {c.id: c for c in dataset.cases if c.split == "visible" and c.category in {"research", "answer"}}
    if any(set(rows) != set(eligible) for rows in observations):
        raise ValueError("Reproductions are incomplete")
    issues = Counter()
    classes = set()
    for case in eligible.values():
        first, second = (rows[case.id] for rows in observations)
        if not all(r["status"] == "completed" for r in (first, second)):
            continue
        missed = [name for name in CHECKLIST if all(r["checks"].get(name) is False for r in (first, second))]
        issues.update(missed)
        if missed:
            classes.add(input_class(case.request["prompt"]))
    if not issues:
        return {}, []
    ranked = sorted(issues, key=lambda k: (-issues[k], k))
    proposals = [("prompt", {"checklist": ranked, "routes": {}})]
    if alternate and alternate != repeats[0]["config"]["model"]:
        proposals.append(("model-routing", {"checklist": [], "routes": {k: alternate for k in sorted(classes)}}))
    return dict(issues), proposals

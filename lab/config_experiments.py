"""Empirical search over bounded production planner parameters using visible evidence only."""
from hashlib import sha256
import json
from pathlib import Path

from agents import AgentRegistry
from orchestration.goals import GoalPlan, build_plan, planning_preferences
from orchestration.improvement_policy import BOUNDS, DEFAULT_CONFIG, config_digest, validate_config
from orchestration.planning import EngineLimits
from .state import identity

VISIBLE = Path(__file__).with_name("fixtures") / "config-visible-v1.json"
PARAMETER = {"workflow": "ordered_min_chars", "routing": "keyword_boundary_weight"}


def family_name(family):
    if family == "planning":
        return "workflow"
    if family not in PARAMETER:
        raise ValueError("Unsupported planning experiment")
    return family


def execute_plan(family, goal, config, registry, *, limits=None, eligible=None, allowance=3):
    """Run the real fallback classifier, ranked specialist selection, DAG builder and plan verifier."""
    limits = limits or EngineLimits()
    requested = "auto" if family == "workflow" else "specialist"
    selected, ordered = planning_preferences(goal, registry, requested, planning_config=config)
    candidates = [worker.id for worker in ordered if eligible is None or worker.id in eligible]
    plan = build_plan(goal, requested, selected, None, registry, limits, candidates, allowance, use_policy_ranking=True)
    return GoalPlan.from_data(plan.as_data(), registry, limits)


def observe(family, goal, config, registry):
    plan = execute_plan(family, goal, config, registry)
    return plan.mode if family == "workflow" else plan.nodes[0].agent


def visible_cases(family):
    return [row for row in json.loads(VISIBLE.read_bytes())["cases"] if row["family"] == family]


def reproduce(family, incumbent=None):
    family = family_name(family)
    config = validate_config(DEFAULT_CONFIG if incumbent is None else incumbent)
    cases = visible_cases(family)
    independent = (AgentRegistry.load(), AgentRegistry.load())
    rows = []
    for row in cases:
        predictions = [observe(family, row["goal"], config, registry) for registry in independent]
        feature = {"input_characters": len(row["goal"])} if family == "workflow" else {"selected_role": predictions[0]}
        rows.append({"id": row["id"], "expected": row["expected"], "actual": predictions[0],
                     "repeat_actual": predictions[1], "feature": feature})
    correct = sum(row["expected"] == row["actual"] for row in rows)
    reproduced = sum(row["expected"] != row["actual"] == row["repeat_actual"] for row in rows)
    return {"family": family, "baseline_sha256": config_digest(config), "observations": rows,
            "metrics": {"correct": correct, "total": len(rows), "failed": len(rows)-correct,
                        "reproduced_failures": reproduced}, "stable": all(r["actual"] == r["repeat_actual"] for r in rows),
            "fixture_sha256": sha256(VISIBLE.read_bytes()).hexdigest()}


def hypothesize(family, reproduction):
    family = family_name(family)
    failures = [r["id"] for r in reproduction["observations"] if r["expected"] != r["actual"] == r["repeat_actual"]]
    if reproduction["family"] != family or not reproduction["stable"] or not failures:
        raise ValueError("The hypothesis requires repeatable visible failure evidence")
    if family == "workflow":
        cause = "The existing minimum goal length can suppress an explicit sequence of steps."
        prediction = "A length boundary fitted to visible staged and single-stage goals recovers missed workflows."
    else:
        cause = "Keywords inside longer words can tie or outweigh complete specialist terms."
        prediction = "A fitted whole-term weight reduces misassignment while preserving useful partial matches."
    return {"cause": cause, "prediction": prediction, "observed_failures": failures,
            "measure": "Paired plan decisions on preregistered cases, preserved controls and zero case regressions."}


def propose(family, observations, incumbent=None):
    family = family_name(family)
    base = validate_config(DEFAULT_CONFIG if incumbent is None else incumbent)
    if observations != reproduce(family, base):
        raise ValueError("Visible evidence no longer matches reproducible planner behavior")
    if not observations["stable"] or not observations["metrics"]["reproduced_failures"]:
        return None
    cases, registry = visible_cases(family), AgentRegistry.load()
    key = PARAMETER[family]
    low, high = BOUNDS[key]
    if family == "workflow":
        # Predictions can change only at a training example's length boundary.
        values = {min(high, max(low, len(row["goal"]) + offset)) for row in cases for offset in (0, 1)}
    else:
        values = range(low, high + 1)
    previous = {row["id"] for row in observations["observations"] if row["expected"] == row["actual"]}
    best = None
    for value in values:
        candidate = dict(base, **{key: value})
        hits = {row["id"] for row in cases if observe(family, row["goal"], candidate, registry) == row["expected"]}
        if not previous < hits:
            continue
        rank = (len(hits), -abs(value-base[key]), value)
        if best is None or best[0] < rank:
            best = (rank, candidate)
    return best[1] if best else None


def evaluation_manifest(*, heldout_path=None):
    from .config_grader import manifest
    return manifest(heldout_path=heldout_path)


def evaluate_config(family, config, incumbent=None, *, heldout_path=None, frozen_manifest=None):
    from .config_grader import evaluate
    return evaluate(family_name(family), validate_config(config),
                    validate_config(DEFAULT_CONFIG if incumbent is None else incumbent),
                    heldout_path=heldout_path, frozen_manifest=frozen_manifest)

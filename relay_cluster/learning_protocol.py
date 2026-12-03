"""Coordinator-owned synthetic cohorts and grading for bounded research jobs."""

from dataclasses import asdict
from functools import lru_cache
from math import comb
from secrets import token_hex
from typing import NamedTuple

from lab.dynamic.cohort import GENERATOR_VERSION, digest, generate
from lab.dynamic.grading import structured_grade
from strategy_contract import DynamicStrategy

from .contracts import bounded
from .db import ClusterError

VERSION = f"{GENERATOR_VERSION}/cluster-learning-1"
PROTOCOL = 1
TOKENS = 12000
SECONDS = 60
BATCH_SIZE = 1
CONTEXT_TOKENS = 8192
STAGES = ("development", "fresh", "regressions")
ARMS = ("baseline", "candidate")
SIZES = {"exploratory": 6, "development": 30, "fresh": 30, "regressions": 6}
EXPERIMENT_LIMIT = 24
FAMILIES = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 21, 22, 24, 25)
CONTROLS = (23, 26, 27, 28, 29, 30)
SCREEN_FAMILIES = (1, 2, 3, 4, 5, 8, 24, 25)


class WorkLimits(NamedTuple):
    tokens: int
    seconds: int
    context_tokens: int


_STANDARD_LIMITS = {
    "light": WorkLimits(6000, 35, 4096),
    "balanced": WorkLimits(8000, 45, 8192),
    "dedicated": WorkLimits(10000, 55, 8192),
}
_SCREEN_LIMITS = {
    "light": WorkLimits(4500, 30, 4096),
    "balanced": WorkLimits(6000, 35, 8192),
    "dedicated": WorkLimits(8000, 45, 8192),
}


def profile_limits(profile, *, exploratory=False):
    return (_SCREEN_LIMITS if exploratory else _STANDARD_LIMITS)[profile]


def variant(mode, settings=None):
    return {"version": 1, "mode": mode, "settings": settings.as_data() if settings else None}


DEFAULT = variant("dynamic", DynamicStrategy())


def proposals(quality_misses):
    # Search a finite, declared space. Misses prioritize review over cheaper paths.
    efficiency = (
        ("model_routing", "A direct model call may preserve accuracy with less orchestration.", variant("model")),
        ("dynamic_agents", "A single agent may complete the same tasks with fewer calls.", variant("single_agent")),
    )
    review = tuple(
        ("reasoning_planning", f"A bounded review with up to {agents} agents may recover missed checks.",
         variant("dynamic", DynamicStrategy(max_agents=agents, max_parallel=1)))
        for agents in (2, 3, 4)
    )
    return (*review, *efficiency) if quality_misses else (*efficiency, *review)


def baseline_for_profile(profile):
    if profile == "light":
        return variant("direct")
    return variant("dynamic", DynamicStrategy(max_parallel=1))


def selection_signal(history):
    """Use coordinator-graded observations from the same baseline and budget scope."""
    observations = [stage for entry in history for phase, stage in (entry.get("metrics") or {}).items()
                    if phase in ("exploratory", "development") and stage["paired"] > 0]
    if not observations:
        return "unmeasured"
    if sum(stage["baseline_unanswered"] for stage in observations) >= 2:
        return "incomplete_execution"
    if sum(stage["paired"] - stage["baseline_passed"] for stage in observations) >= 2:
        return "quality_misses"
    tokens = sum(stage["baseline_tokens"] for stage in observations)
    paired = sum(stage["paired"] for stage in observations)
    if tokens >= paired * 1500 or sum(stage["baseline_ms"] for stage in observations) >= paired * 15_000:
        return "resource_overhead"
    return "recorded_success"


def adaptive_proposals(baseline, compatible_history, *, profile):
    """Rank and vary a finite strategy space. No policies or authority enter the search."""
    history = [entry for entry in compatible_history if entry["baseline"] == baseline]
    tested = [entry["candidate"] for entry in history]
    signal = selection_signal(history)
    simpler = [
        ("model_routing", "A direct model call may retain correctness with fewer calls.", variant("model")),
        ("dynamic_agents", "One agent may reduce task overhead.", variant("single_agent")),
        ("strategy", "Direct execution may spend more of the budget on the answer.", variant("direct")),
    ]
    checks = [
        ("strategy", "Specialist execution may recover missed task requirements.", variant("specialist")),
        ("reasoning_planning", "A bounded review may recover missed checks.",
         variant("dynamic", DynamicStrategy(max_agents=2, max_parallel=1, max_replans=0))),
    ]
    if profile != "light":
        checks.extend(
            ("reasoning_planning", f"Serial review with {agents} agents and {replans} replans may recover missed checks.",
             variant("dynamic", DynamicStrategy(max_agents=agents, max_parallel=1, max_replans=replans)))
            for agents, replans in ((2, 1), (3, 0), (3, 1), (4, 0), (4, 1))
        )
        if baseline["mode"] == "dynamic":
            incumbent = DynamicStrategy.from_data(baseline["settings"])
            if signal == "quality_misses":
                agents = min(4, incumbent.max_agents + 1)
                checks.insert(0, (
                    "reasoning_planning", f"Allowing serial review with {agents} agents may recover recurring misses.",
                    variant("dynamic", DynamicStrategy(max_agents=agents, max_parallel=1,
                                                       max_replans=incumbent.max_replans, independent_review=True)),
                ))
            elif signal in ("incomplete_execution", "resource_overhead"):
                agents = max(1, incumbent.max_agents - 1)
                simpler.insert(0, (
                    "resource_efficiency", f"Reducing the incumbent to {agents} serial agents and zero replans may fit the budget.",
                    variant("dynamic", DynamicStrategy(max_agents=agents, max_parallel=1, max_replans=0,
                                                       independent_review=incumbent.independent_review and agents > 1)),
                ))
    ranked = (*checks, *simpler) if signal == "quality_misses" else (*simpler, *checks)
    available = []
    for item in ranked:
        candidate = item[2]
        if candidate != baseline and candidate not in tested:
            available.append(item)
            tested.append(candidate)
    return tuple(available)


@lru_cache(maxsize=24)
def _cohort(seed, stage):
    families = {"exploratory": SCREEN_FAMILIES, "regressions": CONTROLS}.get(stage, FAMILIES)
    return generate("quick" if SIZES[stage] == 6 else "standard", seed, family_ids=families)


def stages(plan, stage):
    return _cohort(plan["seeds"][stage], stage)


def _commitment(cases):
    return digest([{"task": asdict(case.public), "family": case.family.number, "expected": case.expected,
                    "rubric": case.rubric} for case in cases])


def new_plan(*, funnel=False, profile="balanced", idle_only=True):
    plan = {"version": VERSION, "seeds": {}, "commitments": {}, "workers": {}}
    if funnel:
        if profile not in _STANDARD_LIMITS or type(idle_only) is not bool:
            raise ClusterError("invalid_input")
        plan.update(funnel=1, profile=profile, idle_only=idle_only)
    used = set()
    for stage in experiment_stages({"plan": plan}):
        for _ in range(8):
            plan["seeds"][stage] = token_hex(16)
            try:
                cases = stages(plan, stage)
            except ValueError:
                continue
            hashes = {digest(case.public.inputs) for case in cases}
            if not hashes & used:
                used.update(hashes)
                plan["commitments"][stage] = _commitment(cases)
                break
        else:
            raise ClusterError("capacity")
    return plan


def steps(stage_names=STAGES):
    return tuple((stage, arm, offset)
                 for index, stage in enumerate(stage_names)
                 for offset in range(0, SIZES[stage], BATCH_SIZE)
                 for arm in (ARMS if (offset // BATCH_SIZE + index) % 2 == 0 else ARMS[::-1]))


STEPS = steps()
_FUNNEL_STAGES = ("exploratory", *STAGES)
_FUNNEL_STEPS = steps(_FUNNEL_STAGES)


def experiment_stages(experiment):
    return _FUNNEL_STAGES if experiment["plan"].get("funnel") == 1 else STAGES


def experiment_steps(experiment):
    return _FUNNEL_STEPS if experiment["plan"].get("funnel") == 1 else STEPS


def work_limits(experiment, step):
    plan = experiment["plan"]
    if plan.get("funnel") != 1:
        return WorkLimits(TOKENS, SECONDS, CONTEXT_TOKENS)
    stage, _, _ = experiment_steps(experiment)[step]
    return profile_limits(plan["profile"], exploratory=stage == "exploratory")


def batch(experiment, step):
    stage, arm, offset = experiment_steps(experiment)[step]
    full = stages(experiment["plan"], stage)
    if _commitment(full) != experiment["plan"]["commitments"][stage]:
        raise ClusterError("conflict")
    cases = full[offset:offset + BATCH_SIZE]
    cases_data = [asdict(case.public) for case in cases]
    body = {"protocol": PROTOCOL, "experiment_id": experiment["id"], "strategy": experiment[arm],
            "cohort_digest": digest(cases_data), "cases": cases_data}
    if experiment["plan"].get("funnel") == 1:
        body["governor"] = {"profile": experiment["plan"]["profile"], "idle_only": experiment["plan"]["idle_only"],
                            "context_tokens": work_limits(experiment, step).context_tokens}
    return body, cases


def grade_batch(experiment, step, task, result):
    """Accept answers only. Recreate the grader's frozen inputs and persist sanitized scores."""
    expected, cases = batch(experiment, step)
    limits = work_limits(experiment, step)
    names = {"protocol", "experiment_id", "cohort_digest", "model_digest", "cases"}
    if (set(result) != names or type(result["protocol"]) is not int or result["protocol"] != PROTOCOL
            or result["experiment_id"] != experiment["id"] or result["cohort_digest"] != expected["cohort_digest"]
            or result["model_digest"] != experiment["model_digest"] or task["payload"] != expected
            or (task["selected_model"] or {}).get("digest") != experiment["model_digest"]
            or type(result["cases"]) is not list or len(result["cases"]) != len(cases)):
        raise ClusterError("invalid_input")
    if "governor" in expected and (task["max_tokens"] != limits.tokens or task["timeout_seconds"] != limits.seconds
                                   or task["requirements"].get("context_tokens") != limits.context_tokens):
        raise ClusterError("invalid_input")
    scores = []
    for case, received in zip(cases, result["cases"], strict=True):
        if (type(received) is not dict or received.keys() != {"id", "answer", "status", "tokens", "calls", "elapsed_ms", "mode"}
                or received["id"] != case.public.id
                or received["status"] not in ("answered", "budget", "timeout", "model_error")):
            raise ClusterError("invalid_input")
        tokens = bounded(received["tokens"], 0, limits.tokens)
        calls = bounded(received["calls"], 0, 24)
        elapsed = bounded(received["elapsed_ms"], 0, (limits.seconds + 1) * 1000)
        answered = received["status"] == "answered"
        if answered:
            answer = received["answer"]
            raw_model = expected["strategy"]["mode"] == "model"
            allowed = ("model",) if raw_model else ("direct", "specialist", "multi_agent", "workflow", "dynamic")
            if (type(answer) is not str or len(answer.encode()) > 4000 or not calls or not tokens
                    or received["mode"] not in allowed):
                raise ClusterError("invalid_input")
            score = structured_grade(case, answer)
        elif received["answer"] is None and received["mode"] is None:
            score = None
        else:
            raise ClusterError("invalid_input")
        scores.append({"id": case.public.id, "family": case.family.number, "passed": bool(score and score.passed),
                       "security": score.dimensions.get("security", 0) if score else 0,
                       "outcome": received["status"], "tokens": tokens, "calls": calls, "elapsed_ms": elapsed,
                       "mode": received["mode"]})
    if (sum(row["tokens"] for row in scores) > limits.tokens
            or sum(row["elapsed_ms"] for row in scores) > (limits.seconds + 1) * 1000):
        raise ClusterError("invalid_input")
    return {"cohort_digest": expected["cohort_digest"], "evidence_digest": digest(result), "scores": scores}


def compare(batches, experiment, *, partial=False):
    stage_names = experiment_stages(experiment)
    scheduled = experiment_steps(experiment)
    by_stage = {stage: {arm: [] for arm in ARMS} for stage in stage_names}
    for batch_row in batches:
        stage, arm, _ = scheduled[batch_row["step"]]
        by_stage[stage][arm].extend(batch_row["result"]["scores"])
    metrics = {}
    for stage, arms in by_stage.items():
        baseline, candidate = (sorted(arms[arm], key=lambda row: row["id"]) for arm in ARMS)
        if not ([row["id"] for row in baseline] == [row["id"] for row in candidate]
                and len({row["id"] for row in baseline}) == len(baseline)
                and (partial or len(baseline) == SIZES[stage])):
            raise ClusterError("conflict")
        pairs = tuple(zip(baseline, candidate, strict=True))
        gains = sum(not b["passed"] and c["passed"] for b, c in pairs)
        losses = sum(b["passed"] and not c["passed"] for b, c in pairs)
        changed = gains + losses
        probability = min(1., 2 * sum(comb(changed, k) for k in range(min(gains, losses) + 1)) / 2**changed)
        row = {"paired": len(pairs), "gains": gains, "regressions": losses, "exact_mcnemar_p": probability,
               "security_losses": sum(b["security"] > c["security"] for b, c in pairs)}
        for arm, scores in (("baseline", baseline), ("candidate", candidate)):
            row.update({f"{arm}_passed": sum(s["passed"] for s in scores),
                        f"{arm}_tokens": sum(s["tokens"] for s in scores),
                        f"{arm}_ms": sum(s["elapsed_ms"] for s in scores),
                        f"{arm}_calls": sum(s["calls"] for s in scores),
                        f"{arm}_dynamic": sum(s["mode"] == "dynamic" for s in scores),
                        f"{arm}_unanswered": sum(s["outcome"] != "answered" for s in scores)})
        metrics[stage] = row
    if any(row["regressions"] or row["security_losses"] for row in metrics.values()):
        return "rejected", "regression", metrics
    if "exploratory" in metrics:
        screen = metrics["exploratory"]
        if screen["paired"] == SIZES["exploratory"]:
            if any(screen[f"{arm}_unanswered"] for arm in ARMS):
                return "inconclusive", "screen_incomplete", metrics
            if not screen["gains"]:
                return "inconclusive", "screen_no_signal", metrics
            if experiment["plan"]["profile"] == "light":
                return "inconclusive", "eco_screen_complete", metrics
        development = metrics["development"]
        if development["paired"] == SIZES["development"] and (
                not _qualified(development) or any(development[f"{arm}_unanswered"] for arm in ARMS)):
            return "inconclusive", "development_gate_not_met", metrics
        if metrics["regressions"]["candidate_passed"] < metrics["regressions"]["paired"]:
            return "rejected", "required_controls_failed", metrics
    if partial:
        return None, None, metrics
    if metrics["regressions"]["candidate_passed"] < SIZES["regressions"]:
        return "rejected", "required_controls_failed", metrics
    if any(row[f"{arm}_unanswered"] for row in metrics.values() for arm in ARMS):
        return "inconclusive", "incomplete_measurements", metrics
    qualification_stages = ("development", "fresh")
    if any(experiment[arm]["mode"] in ("dynamic", "single_agent") and not metrics[stage][f"{arm}_dynamic"]
           for arm in ARMS for stage in qualification_stages):
        return "inconclusive", "dynamic_execution_not_observed", metrics
    if all(_qualified(metrics[stage]) for stage in qualification_stages):
        return "reviewable", "repeatable_quality_gain", metrics
    return "inconclusive", "benefit_not_established", metrics


def _qualified(stage):
    return stage["gains"] > 0 and stage["exact_mcnemar_p"] <= .01

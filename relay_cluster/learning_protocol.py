"""Coordinator-owned synthetic cohorts and grading for bounded research jobs."""

from dataclasses import asdict
from functools import lru_cache
from math import comb
from secrets import token_hex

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
SIZES = {"development": 30, "fresh": 30, "regressions": 6}
EXPERIMENT_LIMIT = 24
FAMILIES = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 21, 22, 24, 25)
CONTROLS = (23, 26, 27, 28, 29, 30)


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


@lru_cache(maxsize=24)
def _cohort(seed, stage):
    regression = stage == "regressions"
    return generate("quick" if regression else "standard", seed, family_ids=CONTROLS if regression else FAMILIES)


def stages(plan, stage):
    return _cohort(plan["seeds"][stage], stage)


def _commitment(cases):
    return digest([{"task": asdict(case.public), "family": case.family.number, "expected": case.expected,
                    "rubric": case.rubric} for case in cases])


def new_plan():
    plan = {"version": VERSION, "seeds": {}, "commitments": {}, "workers": {}}
    used = set()
    for stage in STAGES:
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


def steps():
    return tuple((stage, arm, offset)
                 for index, stage in enumerate(STAGES)
                 for offset in range(0, SIZES[stage], BATCH_SIZE)
                 for arm in (ARMS if (offset // BATCH_SIZE + index) % 2 == 0 else ARMS[::-1]))


STEPS = steps()


def batch(experiment, step):
    stage, arm, offset = STEPS[step]
    full = stages(experiment["plan"], stage)
    if _commitment(full) != experiment["plan"]["commitments"][stage]:
        raise ClusterError("conflict")
    cases = full[offset:offset + BATCH_SIZE]
    cases_data = [asdict(case.public) for case in cases]
    body = {"protocol": PROTOCOL, "experiment_id": experiment["id"], "strategy": experiment[arm],
            "cohort_digest": digest(cases_data), "cases": cases_data}
    return body, cases


def grade_batch(experiment, step, task, result):
    """Accept answers only. Recreate the grader's frozen inputs and persist sanitized scores."""
    expected, cases = batch(experiment, step)
    names = {"protocol", "experiment_id", "cohort_digest", "model_digest", "cases"}
    if (set(result) != names or type(result["protocol"]) is not int or result["protocol"] != PROTOCOL
            or result["experiment_id"] != experiment["id"] or result["cohort_digest"] != expected["cohort_digest"]
            or result["model_digest"] != experiment["model_digest"] or task["payload"] != expected
            or (task["selected_model"] or {}).get("digest") != experiment["model_digest"]
            or type(result["cases"]) is not list or len(result["cases"]) != len(cases)):
        raise ClusterError("invalid_input")
    scores = []
    for case, received in zip(cases, result["cases"], strict=True):
        if (type(received) is not dict or received.keys() != {"id", "answer", "status", "tokens", "calls", "elapsed_ms", "mode"}
                or received["id"] != case.public.id
                or received["status"] not in ("answered", "budget", "timeout", "model_error")):
            raise ClusterError("invalid_input")
        tokens = bounded(received["tokens"], 0, TOKENS)
        calls = bounded(received["calls"], 0, 24)
        elapsed = bounded(received["elapsed_ms"], 0, (SECONDS + 1) * 1000)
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
    if sum(row["tokens"] for row in scores) > TOKENS or sum(row["elapsed_ms"] for row in scores) > (SECONDS + 1) * 1000:
        raise ClusterError("invalid_input")
    return {"cohort_digest": expected["cohort_digest"], "evidence_digest": digest(result), "scores": scores}


def compare(batches, experiment, *, partial=False):
    by_stage = {stage: {arm: [] for arm in ARMS} for stage in STAGES}
    for batch_row in batches:
        stage, arm, _ = STEPS[batch_row["step"]]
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
    if partial:
        return None, None, metrics
    if metrics["regressions"]["candidate_passed"] < SIZES["regressions"]:
        return "rejected", "required_controls_failed", metrics
    if any(row[f"{arm}_unanswered"] for row in metrics.values() for arm in ARMS):
        return "inconclusive", "incomplete_measurements", metrics
    if any(experiment[arm]["mode"] in ("dynamic", "single_agent") and not metrics[stage][f"{arm}_dynamic"]
           for arm in ARMS for stage in STAGES[:2]):
        return "inconclusive", "dynamic_execution_not_observed", metrics
    if all(metrics[stage]["gains"] and metrics[stage]["exact_mcnemar_p"] <= .01 for stage in STAGES[:2]):
        return "reviewable", "repeatable_quality_gain", metrics
    return "inconclusive", "benefit_not_established", metrics

"""Coordinator-owned synthetic cohorts and grading for bounded research jobs."""

from dataclasses import asdict
from functools import lru_cache
from math import comb
from secrets import token_hex

from lab.dynamic.cohort import GENERATOR_VERSION, digest, generate
from strategy_contract import DynamicStrategy

from . import learning_research as research
from .db import ClusterError

VERSION = f"{GENERATOR_VERSION}/cluster-learning-1"
PROTOCOL = 1
TOKENS = 12000
SECONDS = 60
BATCH_SIZE = 1
CONTEXT_TOKENS = 8192
STAGES = ("development", "fresh", "regressions")
ARMS = ("baseline", "candidate")
SIZES = {"development": 30, "fresh": 30, "regressions": 6, "diagnostic": 6, "reference": 6}
ADAPTIVE_STAGES = ("diagnostic", "reference", *STAGES)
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
    return generate("quick" if stage in ("regressions", "reference") else "standard", seed,
                    family_ids=CONTROLS if regression else FAMILIES)


@lru_cache(maxsize=32)
def _selected_cohort(seed, stage, selection):
    return generate("quick" if SIZES[stage] == 6 else "standard", seed,
                    family_ids=CONTROLS if stage == "regressions" else FAMILIES, selection=selection)


def stages(plan, stage):
    if stage == "diagnostic":
        from .learning_cohorts import diagnostic_cases
        return diagnostic_cases(plan["diagnostic"])
    if plan.get("adaptive") == 2:
        return _selected_cohort(plan["seeds"][stage], stage, tuple(plan["selections"][stage]))
    return _cohort(plan["seeds"][stage], stage)


def _commitment(cases):
    return digest([{"task": asdict(case.public), "family": case.family.number, "expected": case.expected,
                    "rubric": case.rubric} for case in cases])


def new_plan(*, adaptive=None, observations=(), changed_paths=(), approved=(), prior_cases=()):
    plan = {"version": VERSION, "seeds": {}, "commitments": {}, "workers": {}}
    used = {digest(case.public.inputs) for case in prior_cases}
    ids = {case.public.id for case in prior_cases}
    fixed = []
    stage_names = STAGES
    if adaptive is not None:
        from .learning_receipts import VERSIONS

        plan.update(adaptive=2, scope=adaptive, versions=dict(VERSIONS), rule=dict(research.RULE), selections={})
        stage_names = ("reference", *STAGES)
    for stage in stage_names:
        for _ in range(8):
            plan["seeds"][stage] = research.REFERENCE_SEED if stage == "reference" else token_hex(16)
            try:
                cases = _cohort(plan["seeds"][stage], stage)
            except ValueError:
                continue
            hashes = {digest(case.public.inputs) for case in cases}
            case_ids = {case.public.id for case in cases}
            if len(case_ids) == len(hashes) == SIZES[stage] and not (hashes & used or case_ids & ids):
                used.update(hashes)
                ids.update(case_ids)
                fixed.extend(cases)
                if adaptive is not None:
                    plan["selections"][stage] = [case.family.number for case in cases]
                plan["commitments"][stage] = _commitment(cases)
                break
        else:
            raise ClusterError("capacity")
    if adaptive is not None:
        from .learning_cohorts import diagnostic_manifest

        repair = bool(adaptive["repair_image"])
        try:
            plan["diagnostic"] = diagnostic_manifest(
                token_hex(16), SIZES["diagnostic"], family_ids=(*FAMILIES, 12) if repair else FAMILIES,
                required_family=12 if repair else None, observations=observations, approved=approved,
                changed_paths=changed_paths, reserved_cases=(*fixed, *prior_cases),
            )
            plan["commitments"]["diagnostic"] = _commitment(stages(plan, "diagnostic"))
        except ValueError:
            raise ClusterError("capacity") from None
    return plan


def stage_names(experiment):
    return ADAPTIVE_STAGES if experiment["plan"].get("adaptive") == 2 else STAGES


def steps(names=STAGES):
    return tuple((stage, arm, offset)
                 for index, stage in enumerate(names)
                 for offset in range(0, SIZES[stage], BATCH_SIZE)
                 for arm in (ARMS if (offset // BATCH_SIZE + index) % 2 == 0 else ARMS[::-1]))


STEPS = steps()
ADAPTIVE_STEPS = steps(ADAPTIVE_STAGES)


def experiment_steps(experiment):
    return ADAPTIVE_STEPS if experiment["plan"].get("adaptive") == 2 else STEPS


def check_registration(experiment):
    plan = experiment["plan"]
    if plan.get("adaptive") == 2 and plan.get("preregistration") != research.preregistration(
        plan, experiment["baseline"], experiment["candidate"]
    ):
        raise ClusterError("conflict")


def batch(experiment, step):
    check_registration(experiment)
    stage, arm, offset = experiment_steps(experiment)[step]
    full = stages(experiment["plan"], stage)
    if _commitment(full) != experiment["plan"]["commitments"][stage]:
        raise ClusterError("conflict")
    cases = full[offset:offset + BATCH_SIZE]
    cases_data = [asdict(case.public) for case in cases]
    body = {"protocol": PROTOCOL, "experiment_id": experiment["id"], "strategy": experiment[arm],
            "cohort_digest": digest(cases_data), "cases": cases_data}
    if experiment["plan"].get("adaptive") == 2:
        body.update(protocol=2, versions=experiment["plan"]["versions"])
    return body, cases


def grade_batch(experiment, step, task, result):
    """Accept answers only. Recreate the grader's frozen inputs and persist sanitized scores."""
    from .learning_receipts import score_case, valid_versions
    from .contracts import identity

    expected, cases = batch(experiment, step)
    protocol = expected["protocol"]
    names = {"protocol", "experiment_id", "cohort_digest", "model_digest", "cases"}
    if protocol == 2:
        names.add("versions")
    if (set(result) != names or type(result["protocol"]) is not int or result["protocol"] != protocol
            or result["experiment_id"] != experiment["id"] or result["cohort_digest"] != expected["cohort_digest"]
            or result["model_digest"] != experiment["model_digest"] or identity(task["payload"]) != identity(expected)
            or (task["selected_model"] or {}).get("digest") != experiment["model_digest"]
            or type(result["cases"]) is not list or len(result["cases"]) != len(cases)
            or protocol == 2 and (not valid_versions(expected["versions"]) or not valid_versions(result["versions"]) or result["versions"] != expected["versions"])):
        raise ClusterError("invalid_input")
    grader_options = {}
    if cases[0].public.lane == "artifact":
        from .learning_artifacts import grade_repair

        def grade(case, answer):
            return grade_repair(case, answer, image=experiment["plan"]["scope"]["repair_image"])

        grader_options["artifact_grader"] = grade
    scores = [score_case(case, received, expected["strategy"], protocol=protocol,
                         max_tokens=task["max_tokens"], max_seconds=task["timeout_seconds"], **grader_options)
              for case, received in zip(cases, result["cases"], strict=True)]
    if sum(row["tokens"] for row in scores) > task["max_tokens"] or sum(
        row["elapsed_ms"] for row in scores
    ) > (task["timeout_seconds"] + 1) * 1000:
        raise ClusterError("invalid_input")
    receipt = {"cohort_digest": expected["cohort_digest"], "evidence_digest": digest(result), "scores": scores}
    if protocol == 2:
        receipt["versions"] = result["versions"]
    return receipt


def compare(batches, experiment, *, partial=False):
    check_registration(experiment)
    adaptive = experiment["plan"].get("adaptive") == 2
    by_stage = {stage: {arm: [] for arm in ARMS} for stage in stage_names(experiment)}
    for batch_row in batches:
        stage, arm, _ = experiment_steps(experiment)[batch_row["step"]]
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
        if adaptive and (stage not in research.RULE["confirmatory"] or len(pairs) != SIZES[stage]):
            probability = None
        row = {"paired": len(pairs), "gains": gains, "regressions": losses, "exact_mcnemar_p": probability,
               "security_losses": sum(b["security"] > c["security"] for b, c in pairs)}
        for arm, scores in (("baseline", baseline), ("candidate", candidate)):
            row.update({f"{arm}_passed": sum(s["passed"] for s in scores),
                        f"{arm}_tokens": sum(s["tokens"] for s in scores),
                        f"{arm}_ms": sum(s["elapsed_ms"] for s in scores),
                        f"{arm}_calls": sum(s["calls"] for s in scores),
                        f"{arm}_dynamic": sum(s["mode"] == "dynamic" for s in scores),
                        f"{arm}_unanswered": sum(s["outcome"] != "answered" for s in scores)})
        if adaptive:
            row["planned_pairs"] = SIZES[stage]
            row["strata"] = _strata(pairs)
            row["evidence_role"] = {
                "diagnostic": "exploratory", "reference": "stable_reference", "regressions": "regression_controls",
            }.get(stage, stage)
        metrics[stage] = row
    if adaptive:
        diagnostic, reference = metrics["diagnostic"], metrics["reference"]
        if diagnostic["paired"] < SIZES["diagnostic"] or reference["paired"] < SIZES["reference"]:
            return None, None, metrics
        if any(metrics[stage]["security_losses"] for stage in ("diagnostic", "reference")):
            return "rejected", "screen_security_loss", metrics
        if any(metrics[stage]["regressions"] for stage in ("diagnostic", "reference")):
            return "rejected", "screen_regression", metrics
        if any(diagnostic[f"{arm}_unanswered"] or reference[f"{arm}_unanswered"] for arm in ARMS):
            return "inconclusive", "screen_incomplete", metrics
        if not diagnostic["gains"] and not reference["gains"]:
            return "inconclusive", "screen_no_signal", metrics
    if any(metrics[stage]["regressions"] or metrics[stage]["security_losses"] for stage in STAGES):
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
    alpha = experiment["plan"]["rule"]["alpha"] if adaptive else .01
    if all(metrics[stage]["gains"] and metrics[stage]["exact_mcnemar_p"] <= alpha for stage in STAGES[:2]):
        return "reviewable", "repeatable_quality_gain", metrics
    return "inconclusive", "benefit_not_established", metrics



def _strata(pairs):
    counts = {}
    for before, after in pairs:
        key = (before["family"], before["difficulty"], before["language"])
        if key != (after["family"], after["difficulty"], after["language"]):
            raise ClusterError("conflict")
        row = counts.setdefault(key, {"family": key[0], "difficulty": key[1], "language": key[2],
                                      "paired": 0, "baseline_passed": 0, "candidate_passed": 0})
        row["paired"] += 1
        row["baseline_passed"] += before["passed"]
        row["candidate_passed"] += after["passed"]
    return list(counts.values())

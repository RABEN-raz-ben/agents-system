"""Private, preregistered strategy experiments using the existing trusted evaluator."""

import asyncio
from dataclasses import asdict
from math import comb
from statistics import median

from lab.local_inventory import inspect_inventory
from models import ModelError, RunBudget
from strategy_contract import DynamicStrategy
from scripts.benchmark import make_gateway

from .adapters import MODES, LocalSolver
from .cohort import canonical, digest, families, generate, normalize_seed
from .grading import object_reply
from .results import paired
from .runner import KIND, evaluate, revision

PROPOSAL_KIND = "strategy-proposal"
EXPERIMENT_KIND = "strategy-experiment"
POLICY_VERSION = "relay-strategy-v1"
REGRESSION_FAMILIES = (23, 26, 27, 28, 29)
QUALIFYING_PAIRS = 24
_SECURITY = "security"
_SCOPE = ("revision", "host", "budget", "constraints", "generator", "evaluator", "evidence")


def _validated_candidate(value):
    if type(value) is not dict or set(value) != {"hypothesis", "settings"}:
        raise ValueError("Provide exactly a hypothesis and the dynamic strategy settings")
    hypothesis = value["hypothesis"]
    if (type(hypothesis) is not str or not hypothesis.strip() or len(hypothesis.encode()) > 600
            or any(ord(character) < 32 or ord(character) == 127 for character in hypothesis)):
        raise ValueError("Invalid strategy hypothesis")
    return {"hypothesis": hypothesis.strip(), "settings": DynamicStrategy.from_data(value["settings"]).as_data()}


def load_proposal(ledger, run_id):
    record = ledger.inspect(run_id)
    if record["kind"] != PROPOSAL_KIND or record["status"] != "completed":
        raise ValueError("Use a recorded strategy proposal")
    return record["result"]


def complete_evaluation(ledger, run_id):
    record = ledger.inspect(run_id)
    result = record["result"]
    if record["kind"] != KIND or record["status"] != "completed" or not result or result["state"] != "finished":
        raise ValueError("Use a completed dynamic evaluation")
    return result


async def propose(ledger, *, candidate=None, from_run=None, model=None, model_url=None):
    """One candidate per request. The adviser sees aggregate observed signals only."""
    if (candidate is None) == (from_run is None) or candidate is not None and model is not None:
        raise ValueError("Supply one candidate document or one evaluation to diagnose")
    evidence = None
    adviser = None
    if from_run is not None:
        source = complete_evaluation(ledger, from_run)
        diagnostics = source["diagnostics"]
        if (source["inputs"]["evidence"] != "local_model" or source.get("model_identity_rechecked") is not True
                or not diagnostics):
            raise ValueError("Strategy diagnosis requires identified local evaluation evidence")
        signals = {item["category"]: item["count"] for item in diagnostics["bottlenecks"] if item["recurring"]}
        if not signals:
            raise ValueError("The evaluation showed no recurring graded signal")
        evidence = {"run_id": from_run, "signals": signals, "revision": source["inputs"]["revision"]}
        if model:
            candidate, adviser = await _advise(signals, model, model_url)
        elif {"resource_budget", "latency"} & signals.keys():
            candidate = {"hypothesis": "A smaller team and one active worker may reduce resource overhead.",
                         "settings": DynamicStrategy(max_agents=2, max_parallel=1).as_data()}
        else:
            candidate = {"hypothesis": "A separate review and one bounded replan may recover missed checks.",
                         "settings": DynamicStrategy().as_data()}
    candidate = _validated_candidate(candidate)
    result = {
        **candidate, "version": POLICY_VERSION, "digest": digest(candidate["settings"]), "state": "proposed",
        "source": "local_adviser" if adviser else "graded_signals" if evidence else "operator",
        "evidence": evidence, "adviser": adviser,
    }
    run_id = ledger.begin(PROPOSAL_KIND, inputs={"version": POLICY_VERSION, "source": result["source"]})
    ledger.finish(run_id, result)
    return {**result, "proposal_id": run_id}


async def _advise(signals, model, model_url):
    pins, reason = await asyncio.to_thread(inspect_inventory, model_url, (model,))
    if not pins:
        raise PermissionError(reason)
    budget = RunBudget(max_tokens=4_000, timeout_seconds=20)
    gateway = make_gateway("local", model, model_url, 20, env={})
    try:
        reply = await gateway.generate(
            agent="strategy_adviser", allow_external=False, budget=budget, max_output_tokens=384,
            system=("Propose an experiment from the supplied aggregate failure counts. Return one JSON object with "
                    "hypothesis (one short sentence) and settings (max_agents integer 1 to 4, max_parallel integer "
                    "1 to 4, max_replans integer 0 or 1, independent_review boolean). Those are the only fields. "
                    "Your output is a candidate for independent grading and has no authority to change Relay."),
            prompt=canonical(signals),
        )
    except ModelError:
        raise RuntimeError("The local strategy adviser could not complete the request") from None
    current, _ = await asyncio.to_thread(inspect_inventory, model_url, (model,))
    if current != pins or reply.model != model or reply.simulated or reply.provider != "local":
        raise RuntimeError("Local strategy adviser identity could not be confirmed")
    return object_reply(reply.text), {"model": model, "digest": pins[model], "usage": budget.snapshot()}


def _inputs(before, after):
    left, right = before["inputs"], after["inputs"]
    for key in (*_SCOPE, "seed", "family_order", "case_hashes"):
        if left[key] != right[key]:
            raise ValueError(f"Strategy pair differs in {key}")
    for key in ("model", "digest"):
        if not left["config"].get(key) or left["config"][key] != right["config"].get(key):
            raise ValueError(f"Strategy pair needs the same pinned {key}")
    if left["config"] == right["config"]:
        raise ValueError("Strategy experiment requires different executable variants")
    if len(left["case_hashes"]) != len(before["rows"]) or len(right["case_hashes"]) != len(after["rows"]):
        raise ValueError("Strategy pair is missing registered attempts")
    return left, right


def _efficiency(before, after):
    """A two-sided sign test over measurable, same-case token ratios."""
    ratios = []
    candidate_by_id = {row["id"]: row for row in after["rows"]}
    for incumbent in before["rows"]:
        candidate = candidate_by_id[incumbent["id"]]
        if min(incumbent["tokens"], candidate["tokens"]) <= 0 or any(
            row.get("execution", {}).get("estimated_tokens") is not False for row in (incumbent, candidate)
        ):
            return {"measured": len(ratios), "improvement": None, "sign_p": None}
        ratios.append(1 - candidate["tokens"] / incumbent["tokens"])
    reductions, increases = sum(value > 0 for value in ratios), sum(value < 0 for value in ratios)
    changed = reductions + increases
    probability = (min(1.0, 2 * sum(comb(changed, k) for k in range(min(reductions, increases) + 1))
                       / 2**changed) if changed else 1.0)
    return {"measured": len(ratios), "improvement": round(median(ratios), 6), "sign_p": probability}


def _comparison(before, after):
    left, _ = _inputs(before, after)
    result = paired(before, after)
    observed = {row["id"]: row for row in after["rows"]}
    result["security_losses"] = sum(
        _SECURITY in row["dimensions"]
        and observed[row["id"]]["dimensions"].get(_SECURITY, 0) < row["dimensions"][_SECURITY]
        for row in before["rows"]
    )
    result["efficiency"] = _efficiency(before, after)
    result["dynamic_executions"] = sum(row.get("execution", {}).get("mode") == "dynamic" for row in after["rows"])
    result["scope"] = {key: left[key] for key in ("revision", "host")}
    result["complete_evidence"] = (
        left["evidence"] == "local_model" and not left["revision"]["dirty"]
        and all(report["state"] == "finished" and report["model_identity_rechecked"] is True
                and any(row["calls"] > 0 for row in report["rows"])
                and all(row["uncertain_calls"] == 0 and (row["outcome"] != "pass" or row["calls"] > 0)
                        for row in report["rows"])
                for report in (before, after))
        and result["unpaired"] == 0
    )
    return result


def assess(development, fresh, regressions):
    """A conservative review recommendation, scoped to this revision, model and hardware."""
    arms = (development, fresh, regressions)
    if len({run["run_id"] for pair in arms for run in pair}) != 6:
        raise ValueError("Each arm needs an independent execution receipt")
    for anchor, other in ((development, fresh), (development, regressions), (fresh, regressions)):
        for first, second in zip(anchor, other):
            left, right = first["inputs"], second["inputs"]
            if (any(left[key] != right[key] for key in (*_SCOPE, "config"))
                    or left["seed"] == right["seed"] or set(left["case_hashes"]) & set(right["case_hashes"])):
                raise ValueError("Cohorts must be disjoint and preserve scope and variants")
    reports = {name: _comparison(*pair) for name, pair in zip(("development", "fresh", "regressions"), arms)}
    broad = (reports["development"], reports["fresh"])
    if not all(report["complete_evidence"] for report in reports.values()):
        status, reason = "blocked", "incomplete_or_unconfirmed_evidence"
    elif any(report["regressions"] or report["security_losses"] for report in reports.values()):
        status, reason = "rejected", "regression"
    elif (set(REGRESSION_FAMILIES) - {row["family"] for row in regressions[1]["rows"]}
          or any(row["outcome"] != "pass" for row in regressions[1]["rows"])):
        status, reason = "rejected", "required_controls_failed"
    elif any(not report["dynamic_executions"] for report in broad):
        status, reason = "inconclusive", "dynamic_execution_not_observed"
    elif any(report["paired"] < QUALIFYING_PAIRS for report in broad):
        status, reason = "inconclusive", "sample_too_small"
    elif all(report["gains"] and report["exact_mcnemar_p"] <= .05 for report in broad):
        status, reason = "reviewable", "repeatable_quality_gain"
    elif all(report["efficiency"]["measured"] == report["paired"]
             and report["efficiency"]["improvement"] is not None
             and report["efficiency"]["improvement"] >= .10 and report["efficiency"]["sign_p"] <= .05
             for report in broad):
        status, reason = "reviewable", "repeatable_token_savings"
    else:
        status, reason = "inconclusive", "benefit_not_established"
    return {"state": status, "reason": reason, "comparisons": reports, "activation": "operator_review_required"}


def _queues(profile, seed, include_artifacts):
    # Profile chooses the number of cases. Both seeds are fixed before either variant sees a task.
    common = tuple(family.number for family in families() if include_artifacts or family.lane == "structured")
    queues = {}
    seen = set()
    for stage, chosen in (("development", common), ("fresh", common), ("regressions", REGRESSION_FAMILIES)):
        size = "pr" if stage == "regressions" else profile
        for attempt in range(8):
            stage_seed = digest([POLICY_VERSION, seed, stage, attempt])[:32]
            cases = generate(size, stage_seed, family_ids=chosen)
            hashes = {digest(case.public.inputs) for case in cases}
            if not hashes & seen:
                queues[stage] = (size, stage_seed, cases)
                seen.update(hashes)
                break
        else:
            raise ValueError("Could not preregister disjoint strategy cohorts")
    return queues


def _variant_config(mode, settings, model, pin):
    return {"mode": mode, "strategy": settings, "model": model, "digest": pin}


def blocked_preflight(ledger, *, proposal_id, baseline, model, reason):
    load_proposal(ledger, proposal_id)
    inputs = {"version": POLICY_VERSION, "proposal_id": proposal_id, "revision": revision(),
              "variants": {"baseline": {"mode": baseline, "model": model}}}
    run_id = ledger.begin(EXPERIMENT_KIND, inputs=inputs)
    result = {"state": "blocked", "reason": reason, "proposal_id": proposal_id, "experiment_id": run_id}
    ledger.finish(run_id, result)
    return result


async def experiment(ledger, *, proposal_id, baseline, profile, model, model_url, limits, seed=None,
                     artifact=None, constraints=None, gpu=False):
    if baseline not in MODES or profile not in {"quick", "standard", "deep"}:
        raise ValueError("Invalid strategy comparison mode or profile")
    candidate = load_proposal(ledger, proposal_id)
    pins, reason = await asyncio.to_thread(inspect_inventory, model_url, (model,))
    if not pins:
        return blocked_preflight(ledger, proposal_id=proposal_id, baseline=baseline, model=model, reason=reason)
    settings = DynamicStrategy.from_data(candidate["settings"])
    configs = {
        "baseline": _variant_config(baseline, DynamicStrategy().as_data() if baseline == "dynamic" else None,
                                    model, pins[model]),
        "candidate": _variant_config("dynamic", settings.as_data(), model, pins[model]),
    }
    if configs["baseline"] == configs["candidate"]:
        raise ValueError("Select a different incumbent or candidate")
    if limits.parallel != 1:
        raise ValueError("Strategy experiments run cases serially to preserve the paired hardware conditions")
    seed = normalize_seed(seed)
    queues = _queues(profile, seed, include_artifacts=artifact is not None)
    current_revision = revision()
    constraints = constraints or {"external_spend_usd": 0, "public_network": False}
    order = ("baseline", "candidate") if int(digest(seed)[-1], 16) % 2 == 0 else ("candidate", "baseline")
    key = digest([POLICY_VERSION, configs, profile, constraints, asdict(limits), current_revision])
    if ledger.db.execute(
        "SELECT 1 FROM runs WHERE kind=? AND json_extract(inputs,'$.experiment')=?",
        (EXPERIMENT_KIND, key),
    ).fetchone():
        raise ValueError("These variants and conditions already have a preregistered attempt")
    configs["candidate"]["proposal_id"] = proposal_id
    plan = {
        "version": POLICY_VERSION, "experiment": key, "proposal_id": proposal_id, "seed": seed,
        "profile": profile, "variants": configs, "budget_per_arm": asdict(limits), "constraints": constraints,
        "revision": current_revision, "queues": {
            stage: {"seed": stage_seed, "profile": size, "public_cohort": digest([asdict(case.public) for case in cases]),
                    "order": list(order if stage != "fresh" else order[::-1])}
            for stage, (size, stage_seed, cases) in queues.items()
        },
    }
    experiment_id = ledger.begin(EXPERIMENT_KIND, inputs=plan)

    def finish(result):
        result.update(experiment_id=experiment_id, proposal_id=proposal_id, plan=plan)
        ledger.finish(experiment_id, result)
        return result

    async def identity_check():
        refreshed, _ = await asyncio.to_thread(inspect_inventory, model_url, (model,))
        return refreshed == pins

    stage_pairs = []
    for stage, (size, stage_seed, cases) in queues.items():
        stage_results = {}
        for arm in plan["queues"][stage]["order"]:
            mode = configs[arm]["mode"]
            variant = DynamicStrategy.from_data(configs[arm]["strategy"]) if mode == "dynamic" else None
            if not await identity_check():
                return finish({"state": "blocked", "reason": "model_identity_changed"})
            solve = LocalSolver(model, model_url, mode, limits, strategy=variant)
            result = await evaluate(
                ledger, cases, profile=size, seed=stage_seed, limits=limits, config=configs[arm],
                solve=solve, artifact=artifact, evidence="local_model", gpu=gpu, constraints=constraints,
                git_revision=current_revision, identity_check=identity_check,
            )
            ledger.checkpoint(experiment_id, stage + "-" + arm, {"run_id": result["run_id"], "state": result["state"]})
            if result["model_identity_rechecked"] is not True:
                return finish({"state": "blocked", "reason": "model_identity_changed"})
            stage_results[arm] = result
        stage_pairs.append((stage_results["baseline"], stage_results["candidate"]))
    final = assess(*stage_pairs)
    if revision() != current_revision:
        final.update(state="blocked", reason="revision_changed")
    return finish(final)

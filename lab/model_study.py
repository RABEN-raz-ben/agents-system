"""Compare bounded local prompt and routing changes after repeated visible failures."""

import asyncio
from collections import Counter

from .evaluation import evaluate_models
from .local_inventory import installed_identities
from .model_policy import derive_policies
from .pipeline import _dataset, _failure, _report
from .state import report_directory


def _assess_candidate(kind, policy, observed, pins):
    reports = observed["reports"]
    comparison = dict(observed["comparison"])
    arms = []
    for report in reports:
        confirmed = {r["id"]: r["confirmed_model"] for r in report["cases"]
                     if r["status"] == "completed" and r.get("confirmed_model")}
        arms.append({"confirmed_models": confirmed, "counts": dict(Counter(confirmed.values()))})
    result = {"kind": kind, "policy": policy, "comparison": comparison, "arms": arms,
              "metrics": [r["metrics"] for r in reports]}
    if not comparison["measured"] or not pins or any(
        len(arm["confirmed_models"]) != report["metrics"]["cases"] or not arm["counts"].keys() <= pins.keys()
        for arm, report in zip(arms, reports)
    ):
        comparison.update(measured=False, improved=False)
        return dict(result, verdict="blocked", reason="incomplete_or_unconfirmed_arms")

    if kind == "model-routing":
        old, new = (arm["confirmed_models"] for arm in arms)
        # Different inventory names can be aliases for identical installed model bytes.
        changed = {case for case in old if pins[old[case]] != pins[new[case]]}
        gains = sorted(changed.intersection(comparison["gains"]))
        comparison.update(changed_model_cases=sorted(changed), changed_model_gains=gains)
        comparison["improved"] = comparison["improved"] and bool(gains)
        if not gains and not comparison["regressions"]:
            return dict(result, verdict="inconclusive", reason="no_gain_on_changed_model")
    verdict = "regressed" if comparison["regressions"] else (
        "qualified_for_review" if comparison["improved"] else "inconclusive")
    return dict(result, verdict=verdict)


async def run_model_study(ledger, *, model, alternate=None, url, max_tokens, timeout, dataset_path=None, transport=None):
    if type(max_tokens) is not int or not 1536 <= max_tokens <= 64000 or type(timeout) is not int or not 1 <= timeout <= 180:
        raise ValueError("Use 1536–64000 total tokens and a 1–180 second study deadline")
    dataset = _dataset(ledger, dataset_path)
    config = {"model": model, "prompt": "compact", "agent_profile": "general"}
    incumbent = {"checklist": [], "routes": {}}
    names = {model, *([alternate] if alternate else [])}
    allowance = {"allowed_models": names, "url": url, "max_tokens": max_tokens // 6,
                 "timeout": timeout, "transport": transport}
    run = ledger.begin("model-policy-study", dataset=dataset.digest,
                       inputs={"model": model, "alternative_model": alternate, "total_tokens": max_tokens,
                               "wall_seconds": timeout, "max_cost_usd": 0})
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout

    async def measure(policies, split):
        if loop.time() >= deadline:
            raise TimeoutError
        async with asyncio.timeout_at(deadline):
            return await evaluate_models(dataset, [config] * len(policies), split=split, policies=policies, **allowance)

    with report_directory(ledger.home, run) as directory:
        try:
            pins = None if transport is not None else installed_identities(url, names)
            if pins == {}:
                report = {"run_id": run, "verdict": "blocked", "reason": "installed_loopback_model_unavailable",
                          "evidence": "inventory_only", "inference_calls": 0, "candidates": []}
                ledger.finish(run, dict(report, report_sha256=_report(directory, report)))
                return report

            repeats = []
            for _ in range(2):
                try:
                    observed = await measure([incumbent], "visible")
                except TimeoutError:
                    break
                repeats.append(observed["reports"][0])
            reproduced = len(repeats) == 2 and all(r["metrics"]["completed"] == r["metrics"]["cases"] for r in repeats)
            issues, proposals = derive_policies(dataset, repeats, alternate=alternate) if reproduced else ({}, [])
            ledger.checkpoint(run, "reproduce", {"checks_failed_twice": issues, "completed": reproduced,
                                                  "evidence": [r["evidence"] for r in repeats],
                                                  "metrics": [r["metrics"] for r in repeats]})
            results = []
            for kind, policy in proposals:
                try:
                    observed = await measure([incumbent, policy], "heldout")
                except TimeoutError:
                    results.append({"kind": kind, "policy": policy, "verdict": "blocked", "reason": "study_deadline",
                                    "comparison": None, "arms": [], "metrics": []})
                else:
                    results.append(_assess_candidate(kind, policy, observed, pins))

            reason = None
            if not reproduced:
                reason = "visible_reproduction_incomplete"
            elif any(r["verdict"] == "blocked" for r in results):
                reason = "incomplete_candidate_arms"
            if pins and installed_identities(url, names) != pins:
                reason = "model_identity_changed"
                for candidate in results:
                    candidate.update(verdict="blocked", reason=reason)
                    if candidate["comparison"]:
                        candidate["comparison"].update(improved=False, measured=False)
            verdicts = {r["verdict"] for r in results}
            verdict = next((v for v in ("qualified_for_review", "regressed") if v in verdicts), "inconclusive")
            evidence = repeats[0]["evidence"] if repeats else (
                "transport_fixture" if transport is not None else "no_completed_arm")
            report = {"run_id": run, "verdict": "blocked" if reason else verdict, "reason": reason,
                      "reproduced_checks": issues, "candidates": results, "model_identities": pins,
                      "evidence": evidence, "dataset_sha256": dataset.digest}
            digest = _report(directory, report)
            ledger.finish(run, dict(report, report_sha256=digest))
            return report
        except Exception as error:
            _failure(ledger, run, directory, error)
            raise

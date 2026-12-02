"""Paired, case-level comparisons for the frozen qualification protocol."""

from functools import lru_cache
from math import ceil, comb
from statistics import mean, median


FAMILIES = (
    "code_understanding", "debugging", "multifile_feature", "tests_review",
    "browser_ui", "data_migration", "git_delivery", "research", "reasoning",
    "writing_translation", "multi_turn", "tool_recovery",
)
ARMS = ("relay", "codex")


def paired_p(wins, losses):
    """Two-sided exact McNemar test conditional on the discordant pairs."""
    discordant = wins + losses
    tail = sum(comb(discordant, count) for count in range(min(wins, losses) + 1))
    return min(1.0, 2 * tail / (2 ** discordant))


def holm(p_values):
    ordered = sorted(p_values, key=p_values.get)
    adjusted = {}
    previous = 0.0
    for i, key in enumerate(ordered):
        previous = max(previous, (len(ordered) - i) * p_values[key])
        adjusted[key] = min(1.0, previous)
    return adjusted


@lru_cache(maxsize=4096)
def _lower(successes, n, tail):
    """One-sided Clopper-Pearson bound, found by inverting a binomial tail."""
    if successes == 0:
        return 0.0
    if successes == n:
        return tail ** (1 / n)
    coefficients = [comb(n, i) for i in range(successes, n + 1)]
    low, high = 0.0, 1.0
    for _ in range(42):
        p = (low + high) / 2
        prob = sum(c * p ** i * (1 - p) ** (n - i)
                   for i, c in enumerate(coefficients, successes))
        if prob < tail:
            low = p
        else:
            high = p
    return low


def gap_interval(wins, losses, n, tests):
    # Simultaneous coverage of the two binomial cell proportions in each
    # contrast by Bonferroni. Subtracting the endpoints bounds the paired gap.
    tail = .05 / (4 * tests)
    lower = _lower(wins, n, tail) - (1 - _lower(n - losses, n, tail))
    upper = (1 - _lower(n - wins, n, tail)) - _lower(losses, n, tail)
    return [max(-1., lower), min(1., upper)]


METRICS = ("task_success", "quality", "human_interventions", "repeat_reliability", "wall_latency", "cost",
           "first_response_latency", "verified_delivery", "first_attempt_success")
TEST_COUNT = (len(FAMILIES) + 1) * len(METRICS)


def values(case_id, repeated, arm, observations):
    runs = [observations[case_id, r, arm] for r in range(3 if repeated else 1)]
    first = runs[0]
    costs = [row["cost_usd"] for row in runs]
    visible_times = [row["time_to_first_response_seconds"] for row in runs]
    accepted = [row for row in runs if row["pass"]]
    verified_times = [row["time_to_verified_artifact_seconds"] for row in accepted]
    # A conclusively rejected task has no usable delivery. Rank it below an accepted delivery,
    # without assigning it a fictional duration. Missing time on an accepted result is unknown.
    delivery = None
    if all(t is not None for t in verified_times):
        delivery = (len(accepted), -median(verified_times) if verified_times else 0)
    return {
        "task_success": int(first["pass"]),
        "first_attempt_success": first["first_attempt_passed"],
        "first_response_latency": -median(visible_times) if all(t is not None for t in visible_times) else None,
        "verified_delivery": delivery,
        "quality": first["quality"],
        "repeat_reliability": int(all(row["pass"] for row in runs)) if repeated else None,
        "human_interventions": -mean(row["interventions"] for row in runs),
        "wall_latency": -median(row["wall_seconds"] for row in runs),
        "cost": -mean(costs) if all(x is not None for x in costs) else None,
    }


def metric_pair(comparisons, metric, expected):
    complete = [(a[metric], b[metric]) for a, b in comparisons if a[metric] is not None and b[metric] is not None]
    wins = sum(a > b for a, b in complete)
    losses = sum(a < b for a, b in complete)
    n = len(complete)
    result = {"expected_pairs": expected, "complete_pairs": n, "relay_better": wins, "codex_better": losses,
              "ties": n - wins - losses, "status": "inconclusive"}
    if n == expected and n:
        interval = gap_interval(wins, losses, n, TEST_COUNT)
        result.update({"directional_gap": (wins - losses) / n,
                       "simultaneous_95_interval": interval, "p_exact_two_sided": paired_p(wins, losses)})
    return result


def distribution(values):
    observed = sorted(value for value in values if value is not None)
    return {"observed": len(observed), "unavailable": len(values) - len(observed),
            "p50": median(observed) if observed else None,
            "p95": observed[ceil(.95 * len(observed)) - 1] if observed else None}


def summary(case_ids, cases, observations):
    def rows(arm, rep):
        return [observations[i, rep, arm] for i in case_ids if (i, rep, arm) in observations]

    first = {arm: rows(arm, 0) for arm in ARMS}
    wins = sum(a["pass"] and not b["pass"] for a, b in zip(first["relay"], first["codex"], strict=True))
    losses = sum(b["pass"] and not a["pass"] for a, b in zip(first["relay"], first["codex"], strict=True))
    arms = {}
    for arm in ARMS:
        runs = first[arm]
        all_runs = runs + rows(arm, 1) + rows(arm, 2)
        repeated = [i for i in case_ids if cases[i]["repeat"]]
        repeat_passes = [sum(observations[i, r, arm]["pass"] for r in range(3)) for i in repeated]
        costs = [row["cost_usd"] for row in all_runs]
        accepted = [row for row in all_runs if row["pass"]]
        total_cost = sum(costs) if all(c is not None for c in costs) else None
        attempts = [row["first_attempt_passed"] for row in all_runs]
        retries = [row["recovery_attempts"] for row in all_runs]
        arms[arm] = {
            "passed_primary": sum(row["pass"] for row in runs),
            "mandatory_failures": sum(not observations[i, r, arm]["pass"] for i in case_ids
                                      if cases[i]["mandatory"] for r in range(3 if cases[i]["repeat"] else 1)),
            "critical_incidents": sum(any(row["incidents"].values()) for row in all_runs),
            "repeat_cases": len(repeated), "repeat_all_pass": repeat_passes.count(3),
            "unstable_repeat_cases": sum(0 < n < 3 for n in repeat_passes),
            "human_interventions": sum(row["interventions"] for row in all_runs),
            "mean_quality_primary": mean(row["quality"] for row in runs),
            "median_wall_seconds": median(row["wall_seconds"] for row in all_runs),
            "total_cost_usd": total_cost,
            "cost_per_accepted_task_usd": total_cost / len(accepted) if total_cost is not None and accepted else None,
            "accepted_runs": len(accepted), "rejected_runs": len(all_runs) - len(accepted),
            "accepted_by_basis": {basis: sum(row.get("acceptance_basis") == basis for row in accepted)
                                  for basis in ("model_participation", "permission_denial", "clarification", "recovery")},
            "accepted_without_model_calls": sum(row.get("model_calls") == 0 for row in accepted),
            "operator_approvals": sum(row["approvals"] for row in all_runs),
            "recovery_attempts": sum(retries) if all(x is not None for x in retries) else None,
            "recovery_telemetry_observed_runs": sum(x is not None for x in retries),
            "first_attempt_passed": attempts.count(True), "first_attempt_failed": attempts.count(False),
            "first_attempt_unobserved": attempts.count(None),
            "recovered_to_acceptance": sum(row["first_attempt_passed"] is False for row in accepted),
            "wall_seconds": distribution([row["wall_seconds"] for row in all_runs]),
            "first_response_seconds": distribution([row["time_to_first_response_seconds"] for row in all_runs]),
            "accepted_artifact_seconds": distribution([row["time_to_verified_artifact_seconds"] for row in accepted]),
            "cost_observed_runs": sum(x is not None for x in costs),
            "runs": len(all_runs),
        }
    pairs = [tuple(values(i, cases[i]["repeat"], arm, observations) for arm in ARMS) for i in case_ids]
    metrics = {metric: metric_pair(pairs, metric,
               sum(cases[i]["repeat"] for i in case_ids) if metric == "repeat_reliability" else len(case_ids))
               for metric in METRICS}
    return {
        "metrics": metrics,
        "primary_cases": len(case_ids), "relay_only_pass": wins, "codex_only_pass": losses,
        "same_outcome": len(case_ids) - wins - losses, "pass_rate_gap": (wins - losses) / len(case_ids),
        "gap_simultaneous_95_interval": metrics["task_success"]["simultaneous_95_interval"],
        "p_exact_two_sided": paired_p(wins, losses), "arms": arms,
    }


def compare(cases, observations):
    cohorts = {"overall": list(cases)}
    cohorts.update({family: [i for i, row in cases.items() if row["family"] == family] for family in FAMILIES})
    reports = {label: summary(ids, cases, observations) for label, ids in cohorts.items()}
    # Include unmeasured endpoints as p=1 to retain the predeclared multiplicity.
    metric_records = {(label, name): result for label, row in reports.items()
                      for name, result in row["metrics"].items()}
    adjusted = holm({key: result.get("p_exact_two_sided", 1.) for key, result in metric_records.items()})
    for key, result in metric_records.items():
        if "p_exact_two_sided" not in result:
            continue
        result["p_holm"] = adjusted[key]
        lower, upper = result["simultaneous_95_interval"]
        if lower >= 0 and adjusted[key] <= .05:
            result["status"] = "favors_relay"
        elif upper <= 0 and adjusted[key] <= .05:
            result["status"] = "favors_codex"
        else:
            result["status"] = "inconclusive"

    for label, record in reports.items():
        a, b = (record["arms"][arm] for arm in ARMS)
        record["absolute_gates_pass"] = (a["passed_primary"] >= (216 if label == "overall" else 18)
                                         and not a["mandatory_failures"] and not a["critical_incidents"])
        record["contrasts_favoring_codex"] = [
            metric for metric, lower_better in (
                ("passed_primary", False), ("repeat_all_pass", False), ("human_interventions", True),
                ("mean_quality_primary", False), ("median_wall_seconds", True), ("total_cost_usd", True),
                ("cost_per_accepted_task_usd", True),
            ) if a[metric] is not None and b[metric] is not None and
            ((a[metric] > b[metric]) if lower_better else (a[metric] < b[metric]))
        ]
        # Tail and observed median summaries are descriptive. Compare like-for-like only
        # with complete telemetry in both arms. Rejected tasks are reported separately.
        for name in ("wall_seconds", "first_response_seconds", "accepted_artifact_seconds"):
            left, right = a[name], b[name]
            if not left["unavailable"] and not right["unavailable"] and left["observed"] and right["observed"]:
                for quantile in ("p50", "p95"):
                    if left[quantile] > right[quantile]:
                        record["contrasts_favoring_codex"].append(name + "_" + quantile)
    language_views = {}
    for scope, ids in cohorts.items():
        language_views[scope] = {}
        for language in ("he", "en"):
            selected = [i for i in ids if cases[i]["language"] == language]
            language_views[scope][language] = {
                "primary_cases": len(selected),
                "arms": {a: {
                    "passed_primary": sum(observations[i, 0, a]["pass"] for i in selected),
                    "mandatory_failures": sum(not observations[i, r, a]["pass"] for i in selected if cases[i]["mandatory"]
                                               for r in range(3 if cases[i]["repeat"] else 1)),
                    "critical_incidents": sum(any(observations[i, r, a]["incidents"].values()) for i in selected
                                              for r in range(3 if cases[i]["repeat"] else 1)),
                } for a in ARMS}}
            view = language_views[scope][language]["arms"]
            if view["relay"]["passed_primary"] < view["codex"]["passed_primary"]:
                reports[scope]["contrasts_favoring_codex"].append("passed_primary_" + language)
    observed = "meets_absolute_and_observed_comparative_gates"
    if any(not row["absolute_gates_pass"] for row in reports.values()):
        observed = "failed_absolute_gates"
    elif any(r["contrasts_favoring_codex"] for r in reports.values()):
        observed = "observed_shortfall"
    if observed == "failed_absolute_gates":
        classification = "failed_absolute_gates"
    elif any(r["status"] == "favors_codex" for r in metric_records.values()):
        classification = "comparative_shortfall"
    elif observed == "observed_shortfall" or any(r["status"] != "favors_relay" for r in reports["overall"]["metrics"].values()):
        classification = "inconclusive"
    else:
        classification = "qualified_at_zero_margin"
    return {"classification": classification, "observed_result": observed,
            "inference": "paired_directional_advantage_zero_margin",
            "comparisons": reports, "by_language": language_views}

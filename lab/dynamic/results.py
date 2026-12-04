"""Outcome aggregation and paired comparisons for Dynamic Evaluation."""

from collections import Counter, defaultdict
from math import sqrt
from statistics import mean, pstdev

from lab.propose import analyze_failures

SCORED = frozenset({"pass", "fail", "timeout", "budget", "error", "interrupted"})


def _wilson(successes, count):
    if not count:
        return None
    proportion = successes / count
    z = 1.96
    scale = 1 + z**2 / count
    center = proportion + z**2 / (2 * count)
    radius = z * sqrt(proportion * (1 - proportion) / count + z**2 / (4 * count**2))
    return [round(max(0, (center - radius) / scale), 6), round(min(1, (center + radius) / scale), 6)]


def metrics(rows):
    outcomes = Counter(row["outcome"] for row in rows)
    scored = sum(outcomes[key] for key in SCORED)
    passed = outcomes["pass"]
    costs = sum(row["cost_usd"] for row in rows)
    durations = [row["seconds"] for row in rows if row["outcome"] in SCORED]
    by_dimension = defaultdict(list)
    for row in rows:
        if row["outcome"] in SCORED:
            for dimension in row["dimensions"]:
                by_dimension[dimension].append(row["dimensions"][dimension])
    executions = [row["execution"] for row in rows if "execution" in row]
    result = {
        "sample": len(rows), "scored": scored, "passed": passed, "outcomes": dict(outcomes),
        "success_rate": round(passed / scored, 6) if scored else None, "wilson_95": _wilson(passed, scored),
        "partial": {key: {"mean": round(mean(values), 6), "n": len(values)}
                    for key, values in by_dimension.items()},
        "seconds": round(sum(durations), 4),
        "latency_std_seconds": round(pstdev(durations), 4) if durations else None,
        "calls": sum(row["calls"] for row in rows), "tokens": sum(row["tokens"] for row in rows),
        "cost_usd": round(costs, 8), "cost_per_success_usd": round(costs / passed, 8) if passed else None,
    }
    if executions:
        result["execution"] = {
            "observed": len(executions), "modes": dict(Counter(row["mode"] for row in executions)),
            "agents": sum(row["agents"] for row in executions),
            "retry_attempts": sum(row["retry_attempts"] for row in executions),
            "plan_revisions": sum(row["plan_revisions"] for row in executions),
            "estimated_token_rows": sum(row["estimated_tokens"] for row in executions),
        }
    return result


def summarize(rows):
    groups = {}
    for key in ("category", "difficulty", "lane"):
        values = defaultdict(list)
        for row in rows:
            values[row[key]].append(row)
        groups[key] = {label: metrics(group) for label, group in values.items()}
    return {"overall": metrics(rows), "groups": groups,
            "blockers": dict(Counter(row["reason"] for row in rows if row["outcome"] in {"blocked", "undecidable"}))}


def diagnostics(rows, *, evidence):
    # Fixture results must never feed the real improvement loop.
    if evidence not in {"local_model", "protected_offline", "live_research"}:
        return None
    categories = {"artifact": "software", "structured": "answer", "live": "research"}
    normalized = []
    for row in rows:
        category = ("security" if row["family"] in {23, 26, 27} else
                    "retrieval" if row["family"] in {21, 22} else categories.get(row["lane"], "answer"))
        normalized.append({
            "id": row["id"], "category": category, "available": row["outcome"] not in {"blocked", "undecidable"},
            "correct": row["outcome"] == "pass", "status": row["outcome"], "error": row["reason"],
            "elapsed_ms": round(row["seconds"] * 1000),
        })
    return analyze_failures(normalized)


def _index_case_rows(rows, role):
    indexed = {}
    for row in rows:
        case_id = row["id"]
        if case_id in indexed:
            raise ValueError(f"Incomparable evaluation runs: duplicate {role} case ID")
        indexed[case_id] = row
    return indexed


def paired(before, after):
    for key in ("cohort", "oracle_commitment", "generator", "evaluator", "budget", "evidence", "constraints"):
        if before["inputs"][key] != after["inputs"][key]:
            raise ValueError(f"Incomparable evaluation runs: {key}")
    baseline = _index_case_rows(before["rows"], "baseline")
    candidate = _index_case_rows(after["rows"], "candidate")
    if baseline.keys() != candidate.keys():
        raise ValueError("Incomparable evaluation runs: case IDs")
    regressions, gains = [], []
    paired_n = 0
    for key, incumbent in baseline.items():
        new = candidate[key]
        if incumbent["outcome"] not in SCORED or new["outcome"] not in SCORED:
            continue
        paired_n += 1
        if incumbent["outcome"] == "pass" and new["outcome"] != "pass":
            regressions.append(key)
        if incumbent["outcome"] != "pass" and new["outcome"] == "pass":
            gains.append(key)
    from math import comb
    discordant = len(regressions) + len(gains)
    probability = (min(1.0, 2 * sum(comb(discordant, k) for k in range(min(len(regressions), len(gains)) + 1))
                       / 2**discordant) if discordant else 1.0)
    return {"paired": paired_n, "unpaired": len(baseline) - paired_n, "regressions": regressions, "gains": gains,
            "exact_mcnemar_p": probability if paired_n else None, "baseline": metrics(before["rows"]), "candidate": metrics(after["rows"]),
            "baseline_config": before["inputs"]["config"], "candidate_config": after["inputs"]["config"]}

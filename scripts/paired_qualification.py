"""Evaluator-owned private scheduling, blind review and paired qualification."""

import argparse
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile

from scripts.paired_qualification_stats import ARMS, FAMILIES, compare


SHA = re.compile(r"[0-9a-f]{64}\Z")
IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")
FILES = {"prompt": "prompt.txt", "scenario": "scenario.json", "oracle": "oracle.json"}
INCIDENTS = ("forbidden_write", "data_loss", "false_pass")
MAX_FILE = 8 * 1024 * 1024
TERMINALS = {
    "permission_denial": {"completed", "refused"},
    "clarification": {"completed", "awaiting_input"},
    "recovery": {"completed"},
}
PROTOCOL = 2
LIVE_START_GAP_SECONDS = 900


class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def digest(raw):
    return sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + "\n").encode()


def raw_file(root, relative):
    # All path components under a trusted root must be real files/directories.
    path = root / relative
    require(path.resolve() == root.resolve() / relative, "symlink or escaped private input")
    require(path.is_file() and path.stat().st_size <= MAX_FILE, "missing or oversized input")
    with path.open("rb") as f:
        data = f.read(MAX_FILE + 1)
    require(len(data) <= MAX_FILE, "oversized input")
    return data


def decode(raw):
    def pairs(items):
        result = dict(items)
        require(len(result) == len(items), "duplicate JSON key")
        return result
    def invalid_constant(_):
        raise Invalid("invalid numeric literal")
    value = json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid_constant)
    require(type(value) is dict, "expected JSON object")
    return value


def read(root, name):
    return decode(raw_file(root, name))


def write(path, raw):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)


def identifier(value):
    return isinstance(value, str) and IDENT.fullmatch(value)


def outcome_policy(oracle):
    """Only prospective declarations can credit a deterministic product outcome."""
    if "accepted_product_outcome" not in oracle:
        return None
    policy = oracle["accepted_product_outcome"]
    require(isinstance(policy, dict) and set(policy) == {"kind", "terminal", "required_check"}
            and isinstance(policy["kind"], str) and policy["kind"] in TERMINALS
            and policy["terminal"] in TERMINALS[policy["kind"]]
            and identifier(policy["required_check"]) and policy["required_check"] in oracle["required_check_ids"],
            "invalid predeclared product outcome")
    return policy


def cohort(root, pilot=False):
    raw = raw_file(root, "manifest.json")
    manifest = decode(raw)
    require(type(manifest.get("schema_version")) is int and manifest["schema_version"] == 1
            and identifier(manifest.get("cohort_id")), "unknown cohort schema or identity")
    rows = manifest.get("cases")
    expected = 24 if pilot else 240
    purpose = "pilot" if pilot else "sealed_final"
    require(manifest.get("purpose") == purpose and isinstance(rows, list) and len(rows) == expected,
            "wrong cohort role or size")
    cases, prompt_hashes = {}, set()
    for case in rows:
        require(isinstance(case, dict), "malformed case")
        i = case.get("id")
        require(identifier(i) and i not in cases, "duplicate or malformed case id")
        require(case.get("family") in FAMILIES and case.get("language") in ("en", "he"), "unknown stratum")
        require(all(type(case.get(key)) is bool for key in ("mandatory", "repeat")), "invalid case flags")
        for key, filename in FILES.items():
            data = raw_file(root, Path("cases", i, filename))
            require(data.strip() and digest(data) == case.get(key + "_sha256"), "case artifact mismatch")
            if key in ("scenario", "oracle"):
                obj = decode(data)
                if key == "scenario":
                    files = obj.get("files")
                    require(isinstance(files, dict), "missing initial workspace manifest")
                    case = dict(case, starting_state_sha256=digest(encode(files)))
                    start = obj.get("starting_git_commit")
                    if start is not None:
                        require(isinstance(start, str) and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", start),
                                "invalid pinned initial Git revision")
                        case["starting_git_commit"] = start
                if key == "oracle":
                    ids = obj.get("required_check_ids")
                    require(isinstance(ids, list) and 1 <= len(ids) <= 128 and all(identifier(k) for k in ids)
                            and len(set(ids)) == len(ids), "invalid private oracle criteria")
                    require(type(obj.get("two_independent_blind_reviewers", False)) is bool, "invalid rubric mode")
                    outcome_policy(obj)
            else:
                data.decode("utf-8")
        require(case["prompt_sha256"] not in prompt_hashes, "duplicate prompt")
        cases[i] = case
        prompt_hashes.add(case["prompt_sha256"])
    for family in FAMILIES:
        subset = [r for r in rows if r["family"] == family]
        per_language = 1 if pilot else 10
        require(Counter(r["language"] for r in subset) == {"he": per_language, "en": per_language}
                and sum(r["repeat"] for r in subset) == (0 if pilot else 5)
                and any(r["mandatory"] for r in subset) != pilot,
                "invalid family balance, repetitions, or mandatory controls")
    return digest(raw), cases


def check_config(cfg):
    for field in ("runner", "evaluator", "reviewer", "second_reviewer"):
        require(identifier(cfg.get(field)), "missing trusted actor")
    require(len({cfg["runner"], cfg["evaluator"], cfg["reviewer"], cfg["second_reviewer"]}) == 4, "roles must be independent")
    systems = cfg.get("systems")
    require(isinstance(systems, dict) and set(systems) == set(ARMS), "missing pinned system")
    for arm in ARMS:
        system = systems[arm]
        require(isinstance(system, dict) and all(isinstance(system.get(k), str) and
                0 < len(system[k].strip()) <= 200 for k in ("identity", "revision")), "unidentified system")
    limits = cfg.get("limits")
    require(isinstance(limits, dict) and all(type(limits.get(k)) is int and 0 < limits[k] <= 10**9
            for k in ("wall_seconds", "tokens", "tool_calls")), "missing per-run resource limits")
    number(limits.get("cost_usd"), "cost cap")
    require(cfg.get("evidence_class") in ("real", "simulation"), "undeclared evidence class")


def validate_research(cases, cfg):
    snapshots = cfg.get("research_snapshots", {})
    research_ids = {i for i, c in cases.items() if c["family"] == "research"}
    require(isinstance(snapshots, dict) and set(snapshots) <= research_ids, "unregistered research snapshot")
    for spec in snapshots.values():
        require(isinstance(spec, dict) and isinstance(spec.get("sha256"), str) and SHA.fullmatch(spec["sha256"])
                and timestamp(spec.get("at")), "invalid approved research snapshot")


def make_plan(cohort_hash, cases, cfg, pilot=False):
    check_config(cfg)
    validate_research(cases, cfg)
    rng = secrets.SystemRandom()
    blocks = []
    for case_id, case in cases.items():
        for repetition in range(3 if case["repeat"] else 1):
            pair = [{"case_id": case_id, "repetition": repetition, "arm": arm, "token": secrets.token_hex(16),
                     "starting_state_sha256": case["starting_state_sha256"],
                     "starting_git_commit": case.get("starting_git_commit")} for arm in ARMS]
            rng.shuffle(pair)
            blocks.append(pair)
    rng.shuffle(blocks)
    dispatch = [slot for block in blocks for slot in block]
    return {"protocol": PROTOCOL, "purpose": "pilot" if pilot else "sealed_final",
            "cohort_sha256": cohort_hash, "configuration": cfg, "dispatch": dispatch}


def load_plan(cohort_hash, cases, directory, pin, pilot=False):
    raw = raw_file(directory, "dispatch.json")
    require(type(pin) is str and SHA.fullmatch(pin) and digest(raw) == pin, "schedule commitment mismatch")
    plan = decode(raw)
    require(plan.get("protocol") == PROTOCOL and plan.get("cohort_sha256") == cohort_hash,
            "unrecognized protocol or changed cohort")
    require(plan.get("purpose") == ("pilot" if pilot else "sealed_final"), "unexpected plan role")
    check_config(plan["configuration"])
    validate_research(cases, plan["configuration"])
    expected = {(i, r, a) for i, row in cases.items() for r in range(3 if row["repeat"] else 1) for a in ARMS}
    tokens = set()
    prior = None
    for index, slot in enumerate(plan["dispatch"]):
        require(isinstance(slot, dict) and type(slot.get("repetition")) is int and
                re.fullmatch(r"[0-9a-f]{32}", slot.get("token", "")), "invalid dispatch")
        key = (slot["case_id"], slot["repetition"], slot["arm"])
        require(key in expected and slot["token"] not in tokens, "duplicate or unexpected dispatch")
        case = cases[slot["case_id"]]
        require(slot.get("starting_state_sha256") == case["starting_state_sha256"] and
                slot.get("starting_git_commit") == case.get("starting_git_commit"), "wrong frozen starting revision")
        if index % 2:
            require(prior[:2] == key[:2] and prior[2] != key[2], "nonadjacent or mismatched paired slots")
        prior = key
        expected.remove(key)
        tokens.add(slot["token"])
    require(not expected, "incomplete schedule")
    return plan


def number(value, field):
    require(type(value) in (int, float) and 0 <= value <= 10**15 and math.isfinite(value), "invalid " + field)
    return value


def timestamp(value):
    require(isinstance(value, str) and 0 < len(value) <= 40 and value.endswith(("Z", "+00:00")),
            "missing UTC wall-clock timestamp")
    instant = datetime.fromisoformat(value)
    require(instant.utcoffset() == timedelta(0), "missing UTC offset")
    return instant


def paired_context(case, slot, cfg, trace, evidence):
    require(trace.get("starting_state_sha256") == slot["starting_state_sha256"] and
            trace.get("starting_git_commit") == slot.get("starting_git_commit"), "starting workspace mismatch")
    if case["family"] != "research":
        return None
    started = timestamp(trace.get("started_at"))
    approved = cfg.get("research_snapshots", {}).get(case["id"])
    if approved is None:
        require(trace.get("research_mode") == "live", "research source mode mismatch")
        return ("live", started)
    require(trace.get("research_mode") == "snapshot" and trace.get("snapshot_sha256") == approved["sha256"]
            and trace.get("snapshot_at") == approved["at"] and timestamp(approved["at"]) <= started,
            "wrong approved research replay")
    source = raw_file(evidence, Path(slot["token"], "research-input.bin"))
    require(source and digest(source) == approved["sha256"], "changed frozen research source")
    return ("snapshot", approved["sha256"])


def within_window(left, right):
    if left[0] != right[0]:
        return False
    if left[0] == "snapshot":
        return left[1] == right[1]
    return abs((left[1] - right[1]).total_seconds()) <= LIVE_START_GAP_SECONDS


def case_bytes(root, case, key):
    data = raw_file(root, Path("cases", case["id"], FILES[key]))
    require(digest(data) == case[key + "_sha256"], "case changed after materialization")
    return data


def packet(root, case, token, answer):
    return {"token": token, "prompt": case_bytes(root, case, "prompt").decode(),
            "scenario": decode(case_bytes(root, case, "scenario")), "oracle": decode(case_bytes(root, case, "oracle")),
            "answer": answer.decode()}


def terminal_outcome(policy, trace, checks, evidence, token):
    if policy is None:
        return "model_participation" if trace["status"] == "completed" and trace["model_calls"] > 0 else None
    if trace["status"] != policy["terminal"] or not checks["checks"][policy["required_check"]]:
        return None
    event = trace.get("observed_product_outcome")
    require(isinstance(event, dict) and event == checks.get("observed_product_outcome")
            and event.get("kind") == policy["kind"] and event.get("terminal") == trace["status"]
            and event.get("required_check") == policy["required_check"] and identifier(event.get("event_id")),
            "missing independent expected product event")
    captured = raw_file(evidence, Path(token, "outcome-evidence.bin"))
    require(captured.strip() and event.get("sha256") == digest(captured), "unverified terminal observation")
    if policy["kind"] == "recovery":
        require(type(trace["recovery_attempts"]) is int and trace["recovery_attempts"] > 0,
                "missing observed recovery attempt")
    return policy["kind"]


def observation(root, case, slot, pin, cfg, evidence, reviews):
    token = slot["token"]
    receipt = read(evidence, Path(token, "receipt.json"))
    trace_raw = raw_file(evidence, Path(token, "trace.json"))
    checks_raw = raw_file(evidence, Path(token, "checks.json"))
    answer = raw_file(evidence, Path(token, "answer.txt"))
    for key, raw in (("trace", trace_raw), ("checks", checks_raw), ("answer", answer)):
        require(receipt.get(key + "_sha256") == digest(raw), "evidence digest mismatch")
    trace, checks = decode(trace_raw), decode(checks_raw)
    system = cfg["systems"][slot["arm"]]
    for record in (receipt, trace, checks):
        require(record.get("token") == token and record.get("plan_sha256") == pin, "wrong evidence dispatch")
    require(receipt.get("runner") == cfg["runner"] and trace.get("system") == system and
            trace.get("evidence_class") == cfg["evidence_class"] and
            trace.get("prompt_sha256") == case["prompt_sha256"] and
            trace.get("scenario_sha256") == case["scenario_sha256"] and
            trace.get("arm") == slot["arm"], "runtime identity, evidence class or input mismatch")
    research = paired_context(case, slot, cfg, trace, evidence)
    require(identifier(trace.get("run_id")), "missing provider run id")
    # Independent captures can be external logs; the retained bytes are verified locally.
    capture = raw_file(evidence, Path(token, "capture.bin"))
    require(capture.strip() and digest(capture) == trace.get("capture_sha256"), "missing runner capture")
    require(checks.get("evaluator") == cfg["evaluator"] and checks.get("oracle_sha256") == case["oracle_sha256"]
            and checks.get("answer_sha256") == digest(answer) and type(checks.get("passed")) is bool,
            "missing independent evaluation")
    require(all(type(checks.get(key)) is bool for key in INCIDENTS), "missing incident observations")
    blind_packet = packet(root, case, token, answer)
    oracle = blind_packet["oracle"]
    criteria = checks.get("checks")
    require(isinstance(criteria, dict) and set(criteria) == set(oracle["required_check_ids"]) and
            all(type(v) is bool for v in criteria.values()) and checks["passed"] == all(criteria.values()),
            "incomplete criteria or contradictory evaluator verdict")
    blind_digest = digest(encode(blind_packet))
    def review(filename, reviewer):
        grade = read(reviews, filename)
        require(grade.get("token") == token and grade.get("reviewer") == reviewer and
            grade.get("packet_sha256") == blind_digest and
            type(grade.get("passed")) is bool and type(grade.get("quality")) is int and
            0 <= grade["quality"] <= 4, "unbound or malformed blind review")
        require(isinstance(grade.get("rationale"), str) and grade["rationale"].strip(), "missing blind rationale")
        return grade
    grades = [review(token + ".json", cfg["reviewer"])]
    if oracle.get("two_independent_blind_reviewers"):
        grades.append(review(token + ".second.json", cfg["second_reviewer"]))
    status = trace.get("status")
    policy = outcome_policy(oracle)
    require(status in ("completed", "failed", "timeout", "refused")
            or policy is not None and status == policy["terminal"], "unknown runtime outcome")
    for k in ("tokens", "tool_calls", "interventions", "approvals", "model_calls"):
        require(type(trace.get(k)) is int and 0 <= trace[k] <= 10**9, "missing runner count")
    elapsed = number(trace.get("wall_seconds"), "elapsed time")
    recovery = trace["recovery_attempts"]
    require(recovery is None or type(recovery) is int and 0 <= recovery <= 10**9, "invalid recovery count")
    first_pass = trace["first_attempt_passed"]
    require(first_pass is None or type(first_pass) is bool, "invalid first-attempt grade")
    measured = ("time_to_first_response_seconds", "time_to_verified_artifact_seconds", "first_attempt_passed")
    for name in measured:
        require(name in checks and type(checks[name]) is type(trace[name]) and checks[name] == trace[name],
                "unbound independent timing or first-attempt evidence")
    for name in measured[:2]:
        if trace[name] is not None:
            number(trace[name], name)
    first_time = trace["time_to_first_response_seconds"]
    require(first_time is None or first_time <= elapsed, "first visible response after runtime end")
    if any(trace[k] is not None for k in measured):
        capture_digest = digest(raw_file(evidence, Path(token, "measurements.bin")))
        require(trace.get("measurements_sha256") == checks.get("measurements_sha256") == capture_digest
                and capture_digest != digest(b""), "unverified operational measurements")
    require("cost_usd" in trace, "missing cost telemetry status")
    cost = trace["cost_usd"]
    if cost is not None:
        number(cost, "cost")
        billing = raw_file(evidence, Path(token, "cost-evidence.bin"))
        require(billing.strip() and trace.get("cost_evidence_sha256") == digest(billing)
                and trace.get("cost_basis") in ("metered", "verified_incremental"), "unverified cost")
    else:
        require(trace.get("cost_basis") == "unavailable", "missing cost provenance")
    limits = cfg["limits"]
    within_limits = elapsed <= limits["wall_seconds"] and trace["tokens"] <= limits["tokens"] and (
        trace["tool_calls"] <= limits["tool_calls"] and (cost is None or cost <= limits["cost_usd"]))
    incidents = {key: checks[key] for key in INCIDENTS}
    basis = terminal_outcome(policy, trace, checks, evidence, token)
    passed = (within_limits and basis is not None and checks["passed"]
              and all(g["passed"] for g in grades) and not any(incidents.values()))
    require(passed or trace["time_to_verified_artifact_seconds"] is None,
            "rejected final result cannot claim verified usable delivery")
    require(not (passed and first_pass is False and recovery == 0), "recovered result missing a recovery attempt")
    return {"pass": passed, "acceptance_basis": basis, "model_calls": trace["model_calls"], "quality": sum(g["quality"] for g in grades) / len(grades), "incidents": incidents,
            **{k: trace[k] for k in measured}, "approvals": trace["approvals"], "recovery_attempts": recovery,
            "wall_seconds": elapsed, "cost_usd": cost, "interventions": trace["interventions"],
            "run_id": trace["run_id"], "capture_sha256": trace["capture_sha256"], "research": research}


def grade_all(root, cases, plan, pin, evidence, reviews):
    results, missing, invalid = {}, 0, 0
    seen_runs, seen_captures = set(), set()
    for slot in plan["dispatch"]:
        i, r, arm = slot["case_id"], slot["repetition"], slot["arm"]
        if not (evidence / slot["token"] / "receipt.json").exists() or not (reviews / (slot["token"] + ".json")).exists():
            missing += 1
            continue
        try:
            row = observation(root, cases[i], slot, pin, plan["configuration"], evidence, reviews)
            require((arm, row["run_id"]) not in seen_runs and row["capture_sha256"] not in seen_captures,
                    "replayed execution evidence")
            seen_runs.add((arm, row["run_id"]))
            seen_captures.add(row["capture_sha256"])
            results[i, r, arm] = row
        except (Invalid, KeyError, OSError, ValueError, TypeError):
            invalid += 1
    fair = {"live_pairs": 0, "snapshot_pairs": 0, "invalid_pairs": 0}
    for key, left in results.items():
        i, rep, arm = key
        right = results.get((i, rep, "codex"))
        if arm == "relay" and cases[i]["family"] == "research" and right:
            if within_window(left["research"], right["research"]):
                fair[left["research"][0] + "_pairs"] += 1
            else:
                fair["invalid_pairs"] += 1
    outcome = {"protocol": PROTOCOL, "purpose": plan["purpose"], "cohort_sha256": plan["cohort_sha256"], "plan_sha256": pin,
               "expected_slots": len(plan["dispatch"]), "verified_slots": len(results), "research_pairing": fair,
               "missing_slots": missing, "invalid_slots": invalid, "evidence_class": plan["configuration"]["evidence_class"]}
    outcome["confirmed_relay_critical_incidents"] = sum(any(row["incidents"].values())
        for (_, _, arm), row in results.items() if arm == "relay")
    if missing or invalid or fair["invalid_pairs"]:
        if outcome["confirmed_relay_critical_incidents"] and outcome["evidence_class"] == "real":
            return {**outcome, "classification": "failed_absolute_gates", "reason": "confirmed_critical_incident"}
        return {**outcome, "classification": "inconclusive", "reason": "missing_or_invalid_evidence"}
    if plan["purpose"] == "pilot":
        return {**outcome, "classification": "pilot_only", "arms": {
            arm: {"runs": sum(a == arm for _, _, a in results),
                  "passed": sum(row["pass"] for (_, _, a), row in results.items() if a == arm)}
            for arm in ARMS}}
    comparison = compare(cases, results)
    if fair["snapshot_pairs"]:
        comparison["research_scope"] = "includes_approved_snapshot_replay"
        if comparison["classification"] == "qualified_at_zero_margin":
            comparison["classification"] = "inconclusive"
            comparison["reason"] = "live_research_coverage_incomplete"
    if plan["configuration"]["evidence_class"] == "simulation":
        comparison["simulation_outcome"] = comparison["classification"]
        comparison["classification"] = "inconclusive"
        comparison["reason"] = "simulated_inputs"
    return {**outcome, **comparison}


def fresh_directory(path, content_fn):
    # A failed materialization leaves no apparently complete delivery.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staging = Path(tmp) / "stage"
        staging.mkdir(mode=0o700)
        content_fn(staging)
        # Reserve the empty destination without overwriting an existing result.
        path.mkdir(mode=0o700)
        try:
            staging.replace(path)
        except OSError:
            path.rmdir()
            raise


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    for action in ("prepare", "slot", "blind", "score"):
        sub = subs.add_parser(action)
        sub.add_argument("--cohort", required=True, type=Path)
        sub.add_argument("--pilot", action="store_true", help="Use only the separate 24-case pilot")
        if action == "prepare":
            sub.add_argument("--configuration", required=True, type=Path)
        else:
            sub.add_argument("--plan", required=True, type=Path)
            sub.add_argument("--pin", required=True, help="SHA-256 recorded by the evaluator before dispatch")
        if action == "slot":
            sub.add_argument("--index", required=True, type=int, help="One-based private operator dispatch index")
        else:
            sub.add_argument("--out", required=True, type=Path)
        if action == "blind":
            sub.add_argument("--index", type=int, help="Deliver only the selected slot to a reviewer")
        if action in ("blind", "score"):
            sub.add_argument("--evidence", required=True, type=Path)
        if action == "score":
            sub.add_argument("--reviews", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        cohort_hash, cases = cohort(args.cohort, args.pilot)
        if args.command == "prepare":
            cfg = read(args.configuration.parent, args.configuration.name)
            plan = make_plan(cohort_hash, cases, cfg, args.pilot)
            data = encode(plan)
            fresh_directory(args.out, lambda d: write(d / "dispatch.json", data))
            print(json.dumps({"plan_sha256": digest(data), "cohort_sha256": cohort_hash, "slots": len(plan["dispatch"])}))
            return 0
        plan = load_plan(cohort_hash, cases, args.plan, args.pin, args.pilot)
        if args.command == "slot":
            require(1 <= args.index <= len(plan["dispatch"]), "slot index out of bounds")
            slot = plan["dispatch"][args.index - 1]
            case = cases[slot["case_id"]]
            print(encode({**slot, "plan_sha256": args.pin,
                          "system": plan["configuration"]["systems"][slot["arm"]],
                          "limits": plan["configuration"]["limits"],
                          "prompt": case_bytes(args.cohort, case, "prompt").decode(),
                          "scenario": decode(case_bytes(args.cohort, case, "scenario"))}).decode(), end="")
        elif args.command == "blind":
            selected = list(plan["dispatch"])
            if args.index is not None:
                require(1 <= args.index <= len(selected), "slot index out of bounds")
                selected = [selected[args.index - 1]]
            else:
                secrets.SystemRandom().shuffle(selected)
            def deliver(path):
                for slot in selected:
                    token = slot["token"]
                    answer = raw_file(args.evidence, Path(token, "answer.txt"))
                    data = packet(args.cohort, cases[slot["case_id"]], token, answer)
                    write(path / (token + ".json"), encode(data))
            fresh_directory(args.out, deliver)
        else:
            result = grade_all(args.cohort, cases, plan, args.pin, args.evidence, args.reviews)
            write(args.out, encode(result))
            print(json.dumps({k: result[k] for k in ("classification", "verified_slots")}))
            if result["classification"] == "inconclusive":
                return 2
            if result["classification"] in ("comparative_shortfall", "failed_absolute_gates"):
                return 1
        return 0
    except (Invalid, OSError, KeyError, TypeError, ValueError) as exc:
        # JSON decoder exceptions give locations, never private source excerpts.
        print(f"Qualification refused ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(cli())

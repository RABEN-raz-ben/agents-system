"""Interpret one projected Relay run. Evidence references are scoped to its capture."""

from collections import defaultdict
from datetime import datetime
from math import isfinite

from .common import InspectorError


TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
DENIED = {"denied", "policy_denied", "capability_denied", "scope_denied"}
CHECKS = {("python", "-m", "unittest", "discover"),
          ("python", "-m", "unittest", "discover", "-s", "tests"),
          ("python", "-m", "unittest", "discover", "-s", "test")}
TEST_COUNTS = ("run", "failures", "errors", "skipped", "expected_failures", "unexpected_successes")
STAGES = {"plan": "planning", "act": "execution", "verify": "verification",
          "observe": "observation", "correct": "correction", "complete": "completion",
          "design": "planning", "review": "review"}
STATUS_PHASE = {"queued": "queued", "running": "execution", "completed": "completion",
                "interrupted": "interruption", "failed": "failure", "cancelled": "cancellation"}


def _ref(event):
    return f"event:{event['id']}"


def _number(value, integral=True):
    if type(value) is int:
        return 0 <= value <= 2**53
    return not integral and type(value) is float and isfinite(value) and 0 <= value <= 2**53


def _hash(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.tzinfo is not None else None
    except (OverflowError, ValueError):
        return None


def _phase(kind, detail):
    if kind == "run.status":
        return "resume" if detail.get("resumed") is True else STATUS_PHASE.get(detail.get("status"), "unknown")
    if kind in {"run.stage", "application.stage"}:
        return STAGES.get(detail.get("stage"), "unknown")
    if kind == "node.retry":
        return "retry"
    if kind == "research.review":
        return {"pending": "awaiting_approval", "denied": "approval_declined",
                "executing": "execution", "expired": "approval_expired",
                "invalidated": "approval_invalidated",
                "interrupted": "interruption", "completed": "completion"}.get(detail.get("status"), "observation")
    if kind in {"repository.dispatch", "repository.receipt"}:
        if detail.get("outcome") == "denied":
            return "permission_denied" if detail.get("error") in DENIED else "unknown"
        if detail.get("outcome") == "interrupted":
            return "interruption"
        if detail.get("tool") == "repository.verify":
            return "verification"
        return "execution" if kind == "repository.dispatch" else "observation"
    if kind == "tool.receipt" and (detail.get("error") or {}).get("code") in DENIED:
        return "permission_denied" if detail.get("status") == "error" else "conflicting"
    return {"node.started": "attempt", "node.completed": "checkpoint",
            "node.failed": "failure", "node.cancelled": "cancellation",
            "run.planned": "planning", "model.call": "model_response",
            "engineering.checked": "verification", "verification.completed": "verification",
            "engineering.delivered": "delivery", "tool.receipt": "observation",
            "answer_delta": "answer_fragment", "answer_reset": "answer_reset"}.get(kind, "observation")


def _timeline(events, strategy):
    rows = []
    for event in events:
        kind, data = event["kind"], event["detail"]
        row = {"id": event["id"], "kind": kind, "phase": _phase(kind, data), "evidence": [_ref(event)],
               "created_at": event.get("created_at")}
        for key in ("node_id", "agent", "attempt", "sequence", "status", "stage", "action", "tool", "outcome",
                    "check_status", "duration_ms", "source_sha256", "provider", "model", "simulated", "transport",
                    "estimated", "usage_estimated", "latency_ms", "input_tokens", "output_tokens", "cost_usd",
                    "exit_code", "base", "candidate_revision", "arguments_sha256", "argv", "tests", "commands",
                    "actions", "model_calls", "repairs"):
            if key in data:
                row[key] = data[key]
        if kind == "node.started" and "attempt" in data:
            row["attempt_scope"] = "node_lifetime"
        elif kind == "node.retry" and "attempt" in data:
            row["attempt_scope"] = "next_node_attempt" if data.get("error") else data.get("retry_scope", "unknown")
        elif kind == "model.call" and "attempt" in data:
            row["attempt_scope"] = "model_stage"
        if kind == "model.call" and "latency_ms" in data:
            if strategy in {"engineering", "repository", "application"}:
                row["latency_scope"] = "returned_provider_attempt"
            elif "capability" in data and "attempt" in data:
                row["latency_scope"] = "gateway_request"
            else:
                row["latency_scope"] = "producer_reported"
        if kind == "engineering.checked":
            row["ok"] = data.get("ok")
        error = data.get("error")
        if error:
            row["error_code"] = error.get("code") if isinstance(error, dict) else error
        rows.append(row)
    return rows


def _outcome(run, events):
    status = run["status"]
    classification = status
    evidence = ["run:status"]
    error = (run.get("error") or {}).get("code")
    if status == "failed" and error:
        evidence.append("run:error.code")
        if error in DENIED:
            classification = "permission_denied"
        elif error in {"research_denied", "research_expired", "research_invalidated"}:
            classification = {"research_denied": "approval_declined", "research_expired": "approval_expired",
                              "research_invalidated": "approval_invalidated"}[error]
        elif error == "dependency_approval_required":
            classification = "awaiting_approval"
        elif error in {"budget_exhausted", "action_limit", "attempt_limit"}:
            classification = "budget_exhausted"
    if status in {"running", "queued"}:
        approval = (run.get("plan") or {}).get("approval") or {}
        reviews = [event for event in events if event["kind"] == "research.review"]
        if approval.get("status") == "pending":
            evidence.append("run:plan.approval.status")
            classification = "awaiting_approval"
            if reviews and reviews[-1]["detail"].get("status") != "pending":
                classification = "unknown"
                evidence.append(_ref(reviews[-1]))
        elif not approval and reviews and reviews[-1]["detail"].get("status") == "pending":
            evidence.append(_ref(reviews[-1]))
            classification = "awaiting_approval"
    last = next((e for e in reversed(events) if e["kind"] == "run.status"), None)
    if last and last["detail"].get("status") != status:
        classification = "conflicting"
        evidence.append(_ref(last))
    return {"status": status, "classification": classification, "error_code": error, "evidence": evidence}


def _correlation(events, terminal):
    by_sequence = defaultdict(lambda: ([], []))
    issues, groups, checks = [], defaultdict(list), []
    inflight = 0
    for event in events:
        kind = event["kind"]
        if kind not in {"repository.dispatch", "repository.receipt"}:
            continue
        sequence = event["detail"].get("sequence")
        if not _number(sequence) or sequence == 0:
            issues.append(event)
            continue
        dispatches, receipts = by_sequence[sequence]
        if kind == "repository.dispatch":
            dispatches.append(event)
        else:
            receipts.append(event)
    for dispatches, receipts in by_sequence.values():
        if len(dispatches) == 1 and not receipts and not terminal:
            inflight += 1
            continue
        if len(dispatches) != 1 or len(receipts) != 1:
            issues.extend(dispatches + receipts)
            continue
        sent, response = dispatches[0], receipts[0]
        call = sent["detail"]
        reply = response["detail"]
        fields = ("tool", "kind", "arguments_sha256")
        if (sent["id"] >= response["id"] or not _hash(call.get("arguments_sha256"))
                or any(call.get(key) in {None, "unknown"} or call[key] != reply.get(key) for key in fields)):
            issues.extend((sent, response))
            continue
        if reply.get("outcome") == "interrupted":
            issues.extend((sent, response))
        if (reply["tool"] != "repository.verify" or reply.get("kind") != "verify" or reply.get("outcome") != "returned"
                or not _hash(reply.get("source_sha256"))):
            continue
        binding = (reply["source_sha256"], reply["arguments_sha256"], tuple(reply.get("argv") or []))
        if reply.get("check_status") == "failed" and binding[2] in CHECKS:
            groups[binding].append((sent, response))
        checks.append((sent, response))
    return issues, groups, checks, inflight


def _check_readout(pair):
    sent, receipt = pair
    reply = receipt["detail"]
    tests = reply.get("tests") or {}
    complete = all(_number(tests.get(key)) for key in TEST_COUNTS)
    exit_code = reply.get("exit_code")
    passed = complete and tests["run"] > 0 and not any(tests[k] for k in TEST_COUNTS[1:]) and exit_code == 0
    conflicts_with_pass = ((type(exit_code) is int and exit_code != 0)
                           or (complete and (tests["run"] == 0 or any(tests[k] for k in TEST_COUNTS[1:]))))
    reported = reply.get("check_status")
    status = "unknown"
    if reported == "passed":
        if passed:
            status = "checked"
        elif conflicts_with_pass:
            status = "conflicting"
        else:
            status = "reported_pass"
    elif reported == "failed":
        # A failed inventory check can have a zero exit code and passing individual tests.
        status = "failed" if conflicts_with_pass else "reported_failure"
    return {"status": status, "reported_status": reported, "source_sha256": reply["source_sha256"],
            "base": reply.get("base"), "candidate_revision": reply.get("candidate_revision"),
            "sequence": reply["sequence"], "arguments_sha256": reply["arguments_sha256"], "tests": tests,
            "exit_code": exit_code, "evidence": [_ref(sent), _ref(receipt)]}


def _verification(run, checks, events):
    data = run.get("result") or {}
    review = data.get("verification") or {}
    reported = review.get("status")
    evidence = ["run:result.verification.status"]
    criteria = []
    for index, entry in enumerate(review.get("criteria") or []):
        entry = entry if isinstance(entry, dict) else {}
        criteria.append({**{key: entry.get(key) for key in ("id", "method", "status")},
                         "evidence": [f"run:result.verification.criteria[{index}]"]})
    status, method = "unknown", "unknown"
    extra = {"simulated": data.get("simulated")}
    if checks:
        extra["last_repository_check"] = _check_readout(max(checks, key=lambda pair: pair[1]["id"]))
    if reported in {"failed", "needs_review", "simulated", "unverified"}:
        status = reported
    elif reported == "passed":
        status = "reported_pass"
    if criteria:
        methods = {c["method"] for c in criteria}
        if methods <= {"exact_text", "arithmetic"}:
            method = "exact_checks"
        else:
            method = next(iter(methods)) if len(methods) == 1 else "mixed"
        if reported == "passed" and any(c["status"] != "passed" for c in criteria):
            status = "conflicting"
        if (reported == "passed" and method == "exact_checks" and all(c["status"] == "passed" for c in criteria)
                and review.get("fallback") is False and data.get("simulated") is False):
            status = "checked"
            evidence += ["run:result.simulated", "run:result.verification.fallback",
                         "run:result.verification.criteria"]
    if data.get("simulated") is True and review and review.get("method") != "broker":
        status = "simulated"
        evidence.append("run:result.simulated")
    if review.get("method") == "broker":
        method = "broker"
        adoption = (data.get("repository") or {}).get("adoption") or {}
        revision = adoption.get("candidate_revision")
        matches = [pair for pair in checks if _hash(revision) and pair[1]["detail"].get("candidate_revision") == revision
                   and _hash(adoption.get("base_revision")) and pair[1]["detail"].get("base") == adoption["base_revision"]]
        if matches and reported == "passed":
            check = _check_readout(max(matches, key=lambda pair: pair[1]["id"]))
            if check["status"] == "checked" and check["tests"] == review.get("tests"):
                status = "checked"
                extra["source_sha256"] = check["source_sha256"]
            elif (check["status"] in {"conflicting", "failed", "reported_failure"}
                  or (review.get("tests") and check["tests"] and check["tests"] != review["tests"])):
                status = "conflicting"
            evidence += check["evidence"] + ["run:result.repository.adoption.candidate_revision",
                         "run:result.repository.adoption.base_revision", "run:result.verification.tests"]
    if method == "broker" and criteria and run.get("strategy") == "engineering":
        delivery = (data.get("delivery") or {}).get("source_sha256")
        last_check = next((e for e in reversed(events) if e["kind"] == "engineering.checked"), None)
        if last_check:
            evidence.append(_ref(last_check))
            if last_check["detail"].get("ok") is False and reported == "passed":
                status = "conflicting"
        if _hash(delivery):
            extra["delivered_source_sha256"] = delivery
            evidence.append("run:result.delivery.source_sha256")
    application = data.get("application") or {}
    tests = application.get("tests") or {}
    if (not review and _hash(application.get("candidate_revision")) and _number(tests.get("total"))
            and tests["total"] > 0 and tests.get("passed") == tests["total"] and tests.get("failed") == 0):
        status, method = "reported_pass", "declared_cases"
        evidence = ["run:result.application.tests", "run:result.application.candidate_revision"]
        latest = next((e for e in reversed(events) if e["kind"] == "application.stage"
                       and e["detail"].get("stage") == "review"), None)
        if latest:
            evidence.append(_ref(latest))
            if (latest["detail"].get("candidate_revision") != application["candidate_revision"]
                    or latest["detail"].get("tests_passed") != tests["passed"]):
                status = "conflicting"
    return {"status": status, "method": method or "unknown", "reported_status": reported,
            "criteria": criteria, "evidence": evidence, **extra}


def _metric(value, unit, source, coverage, evidence):
    return {"value": value, "unit": unit, "source": source, "coverage": coverage, "evidence": evidence}


def _measure(run, events):
    usage = run.get("usage") or {}
    measures = {}
    for key, unit in (("calls", "calls"), ("uncertain_calls", "calls"), ("pending_calls", "calls"),
                      ("input_tokens", "tokens"), ("output_tokens", "tokens"), ("total_tokens", "tokens"),
                      ("reserved_tokens", "tokens"), ("elapsed_ms", "ms"), ("cost_usd", "USD")):
        value = usage.get(key)
        valid = _number(value, integral=key != "cost_usd")
        coverage = "reported" if valid else "missing"
        if valid and usage.get("uncertain_calls"):
            if key in {"input_tokens", "output_tokens", "total_tokens"}:
                coverage = "includes_reservations"
            elif key == "cost_usd":
                coverage = "uncertain_coverage"
        measures[key] = _metric(value if valid else None, unit, "run_ledger", coverage, [f"run:usage.{key}"])
    if (all(measures[k]["value"] is not None for k in ("input_tokens", "output_tokens", "total_tokens"))
            and usage["total_tokens"] != usage["input_tokens"] + usage["output_tokens"]):
        measures["total_tokens"].update(value=None, coverage="conflicting",
                                        evidence=["run:usage.total_tokens", "run:usage.input_tokens", "run:usage.output_tokens"])

    models = [e for e in events if e["kind"] == "model.call"]
    flagged = []
    estimated = []
    for e in models:
        flags = {e["detail"][key] for key in ("estimated", "usage_estimated") if type(e["detail"].get(key)) is bool}
        if len(flags) == 1:
            flagged.append(e)
            if flags == {True}:
                estimated.append(e)
    for key, subset, denominator in (("calls_with_estimate_flag", flagged, len(models)),
                                     ("calls_estimated", estimated, len(flagged))):
        measures[key] = _metric(len(subset), "events", "event_pages", "observed", [_ref(e) for e in subset])
        measures[key]["denominator"] = denominator
    if estimated:
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            if measures[key]["coverage"] == "reported":
                measures[key]["coverage"] = "includes_estimates"
                measures[key]["evidence"].append(_ref(estimated[0]))
    refs = [_ref(e) for e in models]
    measures["observed_model_calls"] = _metric(len(models), "events", "event_pages", "observed", refs)
    for field in ("latency_ms", "cost_usd"):
        measured = [e for e in models if _number(e["detail"].get(field), integral=field != "cost_usd")]
        measures["calls_with_" + field] = _metric(len(measured), "events", "event_pages", "observed",
                                                  [_ref(e) for e in measured])
        measures["calls_with_" + field]["denominator"] = len(models)
    calls = measures["calls"]["value"]
    measures["observed_model_calls"]["denominator"] = calls
    measures["observed_model_calls"]["evidence"].append("run:usage.calls")
    for key in ("actions", "model_calls", "repairs"):
        observed = [e for e in events if e["kind"] in {"repository.stage", "repository.observation",
                    "repository.dependency_request"} and _number(e["detail"].get(key))]
        if observed:
            conflict = next(((a, b) for a, b in zip(observed, observed[1:])
                             if b["detail"][key] < a["detail"][key]), None)
            measures["repository_" + key] = _metric(None if conflict else observed[-1]["detail"][key],
                "count", "repository_counters", "conflicting" if conflict else "last_observation",
                [_ref(e) for e in conflict] if conflict else [_ref(observed[-1])])
    return measures, models


def _timing(run, events):
    stamps = {e["id"]: _time(e.get("created_at")) for e in events}
    stamped = [e for e in events if stamps[e["id"]] is not None]
    reversal = next(((a, b) for a, b in zip(stamped, stamped[1:]) if stamps[b["id"]] < stamps[a["id"]]), None)

    def elapsed(a, b):
        start, end = stamps[a["id"]], stamps[b["id"]]
        if reversal or start is None or end is None:
            return None
        return round((end - start).total_seconds() * 1000, 3)

    conflicts = [_ref(e) for e in reversal] if reversal else []
    statuses = [e for e in events if e["kind"] == "run.status"]
    wall = None
    wallrefs = ["run:status"]
    if statuses:
        first, last = statuses[0], statuses[-1]
        valid_bounds = (first["detail"].get("status") == "queued" and not first["detail"].get("resumed")
                        and run["status"] in TERMINAL and last["detail"].get("status") == run["status"])
        if valid_bounds:
            wall = elapsed(first, last)
        wallrefs += [_ref(first), _ref(last)]
    wall_metric = _metric(wall, "ms", "event_utc", "conflicting" if conflicts else
                          "observed" if wall is not None else "missing", wallrefs + conflicts)

    intervals = []
    queue_evidence = []
    queued = None
    invalid = False
    for e in statuses:
        status = e["detail"].get("status")
        if status == "queued":
            invalid |= queued is not None
            queued = e
            queue_evidence.append(_ref(e))
        elif queued and status == "running":
            intervals.append(elapsed(queued, e))
            queue_evidence.append(_ref(e))
            queued = None
        elif queued and status in TERMINAL:
            # A terminal marker alone is not a measured start of execution.
            intervals.append(None)
            queue_evidence.append(_ref(e))
            queued = None
        elif status == "running":
            invalid = True
    # Ended queue intervals can be summed across dispatches. An open queue has no end timestamp.
    counted = run.get("dispatches")
    full = (statuses and statuses[0]["detail"].get("status") == "queued" and not statuses[0]["detail"].get("resumed")
            and intervals and queued is None and not invalid and None not in intervals
            and (counted is None or len(intervals) == counted))
    if counted is not None:
        queue_evidence.append("run:dispatches")
    queue_metric = _metric(sum(intervals) if full else None, "ms", "event_utc", "conflicting" if conflicts or invalid
                           else "observed" if full else "missing", queue_evidence + conflicts)

    # One node can retry while siblings continue. Pair only unambiguous markers within one dispatch.
    opened = {}
    spans = []
    for e in events:
        kind, detail = e["kind"], e["detail"]
        if kind == "run.status":
            opened.clear()
            continue
        node = detail.get("node_id")
        if not node:
            continue
        if kind == "node.started":
            opened[node] = e if node not in opened else None
        elif kind in {"node.completed", "node.failed", "node.cancelled"}:
            start = opened.pop(node, None)
            if start:
                spans.append({"node_id": node, "attempt": start["detail"].get("attempt"), "start_id": start["id"],
                              "end_id": e["id"], "duration_ms": elapsed(start, e), "evidence": [_ref(start), _ref(e)]})

    # One witness proves overlap. Enumerating every pair could produce quadratic output.
    longest = None
    overlap = {"observed": False, "evidence": []}
    for span in sorted(spans, key=lambda s: s["start_id"]):
        if span["duration_ms"] is None or span["duration_ms"] <= 0:
            continue
        if (longest and longest["node_id"] != span["node_id"] and longest["end_id"] > span["start_id"]
                and stamps[longest["end_id"]] > stamps[span["start_id"]]):
            overlap = {"observed": True, "evidence": longest["evidence"] + span["evidence"]}
            break
        if longest is None or stamps[span["end_id"]] > stamps[longest["end_id"]]:
            longest = span
    return {"queue_ms": queue_metric, "wall_ms": wall_metric}, spans, overlap, bool(reversal)


def _finding(code, severity, count, refs):
    return {"code": code, "severity": severity, "count": count, "evidence": refs,
            "alternative": code + ".alternative", "next_check": code + ".experiment"}


def analyze(run: dict, events: list[dict]) -> dict:
    """Return one deterministic, evidence-linked interpretation of a frozen capture."""
    unique = {}
    for event in events:
        identity = event["id"]
        if identity in unique and unique[identity] != event:
            raise InspectorError("conflicting_event")
        unique[identity] = event
    events = [unique[key] for key in sorted(unique)]
    timeline = _timeline(events, run.get("strategy"))
    outcome = _outcome(run, events)
    issues, groups, checks, inflight = _correlation(events, run["status"] in TERMINAL)
    verification = _verification(run, checks, events)
    metrics, models = _measure(run, events)
    time_metrics, spans, overlap, backward = _timing(run, events)
    metrics.update(time_metrics)
    findings = []
    if issues:
        unresolved = {(e["detail"].get("sequence"), None if _number(e["detail"].get("sequence")) else e["id"])
                      for e in issues}
        findings.append(_finding("unresolved_dispatch", "uncertain", len(unresolved),
                                 [_ref(e) for e in issues] + ["run:status"]))
    failed_pairs = [pair for group in groups.values() if len(group) >= 2 for pair in group]
    if failed_pairs:
        findings.append(_finding("repeated_verification_failure", "observed", len(failed_pairs),
                                 [_ref(e) for pair in failed_pairs for e in pair]))
    calls = metrics["calls"]["value"]
    pending = metrics["pending_calls"]["value"] or 0
    gap = calls is not None and calls != len(models)
    if run["status"] not in TERMINAL and calls == len(models) + pending:
        gap = False
    if (gap or
            (models and any(metrics[k]["value"] is None for k in ("calls", "total_tokens", "cost_usd"))) or
            any(metrics["calls_with_" + field]["value"] < len(models) for field in ("cost_usd", "latency_ms"))):
        findings.append(_finding("missing_usage", "coverage", 1, ["run:usage.calls", "run:usage.pending_calls",
                                 "run:usage.uncertain_calls", "run:usage.total_tokens",
                                 "run:usage.cost_usd"] + [_ref(e) for e in models]))
    unknowns = ["critical_path", "hardware_cost", "quality_comparison"]
    if verification["status"] == "unknown":
        unknowns.append("verification")
    if backward:
        unknowns.append("clock_conflict")
    if inflight:
        unknowns.append("dispatch_in_flight")
    if metrics["wall_ms"]["value"] is None:
        unknowns.append("wall_ms")
    if metrics["cost_usd"]["value"] is None:
        unknowns.append("cost_usd")
    if metrics["uncertain_calls"]["value"]:
        unknowns.append("model_outcome")
    recommendation = None
    if findings:
        top = findings[0]
        code = top["code"]
        recommendation = {key: code + "." + key for key in
                          ("hypothesis", "alternative", "experiment", "success_metric", "risk")}
        recommendation.update(code=code, evidence=top["evidence"])
    run_context = {key: run[key] for key in ("mode", "strategy", "strength", "max_tokens", "dispatches") if key in run}
    run_context["evidence"] = ["run:" + key for key in run_context if key != "strategy"]
    if run.get("strategy") == "engineering":
        run_context["evidence"].append("engineering_conversation_runs:run_id")
    elif "strategy" in (run.get("plan") or {}):
        run_context["evidence"].append("run:plan.strategy")
    for key in ("timeout_seconds", "limits"):
        if key in (run.get("plan") or {}):
            run_context[key] = run["plan"][key]
            run_context["evidence"].append("run:plan." + key)
    return {"status": run["status"], "outcome": outcome, "verification": verification, "metrics": metrics,
            "run_context": run_context, "node_recorded_spans": spans, "overlap": overlap,
            "unknowns": unknowns, "findings": findings, "recommendation": recommendation, "timeline": timeline}

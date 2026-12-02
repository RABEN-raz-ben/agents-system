"""Project decoded Relay rows into the small set of fields used by the inspector."""

from datetime import datetime
from hashlib import sha256
import math
import re


def _enum(names):
    allowed = frozenset(names.split())
    return lambda x: x if isinstance(x, str) and x in allowed else "unknown"


def _pattern(expression):
    pattern = re.compile(expression, re.ASCII)
    return lambda x: x if isinstance(x, str) and pattern.fullmatch(x) else None


def _integer(value):
    return value if type(value) is int and 0 <= value < 2**53 else None


def _number(value):
    if type(value) not in (int, float) or not 0 <= value < 2**53 or not math.isfinite(value):
        return None
    return value


def _boolean(value):
    return value if type(value) is bool else None


def _exit_code(value):
    return value if type(value) is int and -127 <= value <= 255 else None


def _timestamp(value):
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value if parsed.utcoffset() is not None else None
    except ValueError:
        return None


def _alias(domain, value):
    """Opaque stable identifiers preserve grouping without printing arbitrary names."""
    if not isinstance(value, str) or not 1 <= len(value) <= 256:
        return None
    token = sha256((domain + "\0" + value).encode("utf-8", errors="surrogatepass")).hexdigest()
    return f"{domain}-{token[:24]}"


def _node(value):
    if isinstance(value, str) and _NODE.fullmatch(value):
        return value
    return _alias("node", value)


def _model(value):
    return value if value == "deterministic-v1" else _alias("model", value)


def _select(source, schema):
    if not isinstance(source, dict):
        return {}
    result = {}
    for key, convert in schema.items():
        if key in source and source[key] is not None:
            value = convert(source[key])
            if value is not None:
                result[key] = value
    return result


def _object(schema):
    return lambda value: _select(value, schema) if isinstance(value, dict) else None


def _list(convert, limit=128):
    def project(value):
        if not isinstance(value, list):
            return None
        if len(value) > limit:
            raise ValueError("Structured source field exceeds the inspector limit")
        projected = [convert(item) for item in value]
        if any(item is None for item in projected):
            raise ValueError("Unexpected element in a structured source field")
        return projected
    return project


def _counters(names):
    return dict.fromkeys(names.split(), _integer)


_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
                   r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")
_NODE = re.compile(r"(?:answer|manager|synthesis|design|implementation|verification|delivery|repository|"
                   r"application|skill|research|step-[0-9]{1,3}|worker-[0-9]{1,3}(?:\.1){0,8})")
_project = _pattern(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")
_uuid = _pattern(r"[0-9a-f]{32}")
_digest = _pattern(r"[0-9a-f]{64}")
_criterion_id = _pattern(r"(?:criterion-[0-9]{1,3}|literal-[0-9]{1,3}|arithmetic|synthesis-anchors|"
                         r"sandbox|delivery|original-checks|reviewed-steps|application-checks)")

_status = _enum("queued running completed failed cancelled interrupted")
_review_status = _enum("pending executing completed failed denied expired invalidated interrupted")
_mode = _enum("auto direct specialist multi_agent workflow")
_strategy = _enum("research skill application repository engineering")
_stage = _enum("understand plan act observe verify correct complete design review inspect execute "
               "awaiting_dependencies delivery implementation verification")
_strength = _enum("instant weak medium deep strong")
_agent = _enum("manager research software_engineer quality_assurance devops data_analyst "
               "security_reviewer memory automation workflow")
_method = _enum("model exact_text arithmetic exact_anchors broker")
_verdict = _enum("passed failed unverified needs_review simulated")
_operation = _enum("inspect read search symbols dependencies diff patch stop verify explore model plan complete "
                   "request_dependencies approved_dependencies")
_tool = _enum("repository.inspect repository.explore repository.verify engineering.inspect engineering.verify "
             "engineering.deliver application.propose memory.search files.create")
_error_code = _enum(
    "denied scope_denied capability_denied policy_denied approval_required dependency_approval_required "
    "destination_denied download_denied unapproved_dependency checks_failed checks_unavailable "
    "budget_exhausted deadline attempt_limit model_error model_unavailable model_identity_unconfirmed "
    "invalid_plan verification_failed execution_failed interrupted cancelled broker_unavailable "
    "broker_error sandbox_unavailable sandbox_timeout sandbox_cancelled sandbox_output_limit "
    "review_expired review_incomplete action_limit limit repair_limit stalled conflict digest_mismatch "
    "invalid_receipt invalid_arguments invalid_edit invalid_path invalid_source real_model_required "
    "research_denied research_expired research_invalidated research_interrupted research_failed "
    "research_search_unavailable research_weather_unavailable research_no_sources research_provider_unavailable "
    "research_provider_http_error research_timeout"
)
_error = _object({"code": _error_code, "retryable": _boolean})
_tests = _object(_counters("run failures errors skipped expected_failures unexpected_successes"))
_limits = _object(_counters("actions model_calls repairs tokens seconds context_bytes"))
_usage = _object({
    **_counters("calls uncertain_calls input_tokens output_tokens total_tokens reserved_tokens elapsed_ms "
                "pending_calls reserved_input_tokens reserved_output_tokens"),
    "cost_usd": _number, "reserved_cost_usd": _number,
})
_origin = {"provider": _enum("local mock external"), "model": _model, "role": _agent,
           "simulated": _boolean, "transport": _enum("injected mock local")}
_verification = _object({
    "status": _verdict, "method": _method, "fallback": _boolean, "tests": _tests,
    "criteria": _list(_object({"id": _criterion_id, "status": _verdict, "method": _method})),
})
_revisions = {"base_revision": _digest, "candidate_revision": _digest}
_result = _object({
    "simulated": _boolean, "verification": _verification,
    "application": _object({**_revisions, "tests": _object(_counters("total passed failed")),
                            "provenance": _list(_object(_origin))}),
    "repository": _object({"base": _digest, "adoption": _object(_revisions),
                           "actions": _integer, "repairs": _integer, "provenance": _list(_object(_origin))}),
    "delivery": _object({"source_sha256": _digest}),
})
_plan = _object({
    "mode": _mode, "strategy": _strategy, "strength": _strength, "timeout_seconds": _number,
    "max_tokens": _integer, "limits": _limits, "approval": _object({"status": _review_status}),
    "nodes": _list(_object({"id": _node, "agent": _agent, "dependencies": _list(_node)})),
})


def _steps(value):
    if not isinstance(value, dict):
        return None
    if len(value) > 128:
        raise ValueError("Too many persisted steps")
    steps = {}
    for key, item in value.items():
        name = _node(key)
        if name is not None:
            steps[name] = _select(item, {"node_id": _node, "attempts": _integer})
    return steps


def project_run(row: dict) -> dict:
    """Keep source field names. Absent measurements and results stay absent."""
    result = _select(row, {
        "id": _uuid, "conversation": _uuid, "project": _project, "status": _status, "mode": _mode,
        "strategy": _strategy, "strength": _strength, "created_at": _timestamp, "updated_at": _timestamp,
        "dispatches": _integer, "max_tokens": _integer, "usage": _usage,
        "error": _error, "plan": _plan, "result": _result, "steps": _steps,
    })
    if "strategy" not in result and "strategy" in result.get("plan", {}):
        result["strategy"] = result["plan"]["strategy"]
    return result


def _fixed_check(value):
    # Only these fixed commands are emitted by repository_agent.broker_summary.
    prefix = ["python", "-m", "unittest", "discover"]
    for command in (prefix, [*prefix, "-s", "test"], [*prefix, "-s", "tests"]):
        if value == command:
            return command
    return None


_NODE_FIELDS = {"node_id": _node, "agent": _agent, "parent_id": _node}
_REPO_ACTION = {"sequence": _integer, "tool": _tool, "kind": _operation, "arguments_sha256": _digest}
_REPO_STATE = {
    "stage": _stage, "action": _operation, "role": _agent, "strategy": _enum("direct specialist reviewed"),
    **_counters("actions model_calls repairs"), "limits": _limits,
}
_EVENT_FIELDS = {
    "run.status": {"status": _status, "resumed": _boolean},
    "run.planned": {"mode": _mode, "nodes": _integer},
    "run.stage": {**_NODE_FIELDS, "stage": _stage},
    "node.started": {**_NODE_FIELDS, "attempt": _integer},
    "node.retry": {**_NODE_FIELDS, "attempt": _integer, "error": _error},
    "node.failed": {**_NODE_FIELDS, "error": _error},
    "node.cancelled": _NODE_FIELDS, "node.completed": _NODE_FIELDS,
    "model.call": {
        **_NODE_FIELDS, **_origin, "attempt": _integer, "stage": _stage, "estimated": _boolean,
        "usage_estimated": _boolean, "truncated": _boolean, "cost_usd": _number,
        **_counters("input_tokens output_tokens latency_ms"),
        "capability": _enum("structured analysis conversation"),
    },
    "tool.receipt": {**_NODE_FIELDS, "version": _integer, "id": _uuid,
                     "call_id": lambda x: _alias("call", x), "tool": _tool,
                     "status": _enum("ok error"), "error": _error},
    "repository.dispatch": _REPO_ACTION,
    "repository.receipt": {
        **_REPO_ACTION, "outcome": _enum("returned denied interrupted error"), "error": _error_code,
        "result_sha256": _digest, "source_sha256": _digest, "candidate_revision": _digest, "base": _digest,
        "check_status": _enum("passed failed"), "tests": _tests, "declared_cases": _integer,
        "argv": _fixed_check, "duration_ms": _integer, "exit_code": _exit_code,
    },
    "repository.stage": _REPO_STATE,
    "repository.observation": {**_REPO_STATE, "ok": _boolean, "tests": _tests},
    "repository.dependency_request": _REPO_STATE,
    "research.review": {"status": _review_status},
    "application.stage": {"stage": _stage, "attempt": _integer, "candidate_revision": _digest,
                          "tests_passed": _integer},
    "engineering.checked": {**_NODE_FIELDS, "ok": _boolean,
                            "commands": _list(_object({"duration_ms": _integer, "exit_code": _exit_code}))},
    "engineering.delivered": {**_NODE_FIELDS, "source_sha256": _digest},
    "engineering.designed": {**_NODE_FIELDS, "steps": _integer},
    "engineering.proposed": {**_NODE_FIELDS, "files": _integer},
    "skill.completed": {"receipt_id": _uuid},
    "context.compacted": {"before_message": _integer, "excerpts": _integer},
    "context.reduced": {**_NODE_FIELDS, "turns_removed": _integer},
    "memory.retrieved": {}, "plan.fallback": {}, "answer_delta": {}, "answer_reset": {},
}


def project_event(row: dict) -> dict:
    """Preserve the locator and chronology even when a future kind has no known fields."""
    kind = row.get("kind")
    if not isinstance(kind, str) or kind not in _EVENT_FIELDS:
        kind = "unknown"
    event_id = row.get("id")
    if type(event_id) is not int or not 1 <= event_id < 2**63:
        raise ValueError("Invalid event locator")
    source = row.get("detail")
    detail = _select(source, _EVENT_FIELDS.get(kind, {}))
    if kind == "node.retry" and isinstance(source, dict):
        # Adaptive answer corrections have their own iteration number, independent
        # of the durable scheduler's node-attempt count. Never export the reason.
        reason = source.get("reason")
        if reason == "Model reached its output limit.":
            detail["retry_scope"] = "answer_truncation"
        elif reason == "Review found evidence or acceptance discrepancies.":
            detail["retry_scope"] = "answer_correction"
    return {"id": event_id, "kind": kind, "created_at": _timestamp(row.get("created_at")),
            "detail": detail}

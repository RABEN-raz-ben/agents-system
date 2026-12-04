"""Scoped execution policies promoted separately from the research champion."""

from uuid import uuid4

from strategy_contract import DynamicStrategy, SINGLE_AGENT_STRATEGY

from .contracts import KEY, MODEL, SHA, as_json, bounded, identity, matching, strategy_variant
from .db import ClusterError
from .learning_protocol import SIZES, check_registration, stage_names
from .learning_research import RULE


VERSION = 1
FAMILIES = frozenset(range(1, 11))
HOST_FIELDS = ("os", "arch", "cpu_cores", "ram_mib", "vram_mib", "device_digest")
_HASH = r"[a-f0-9]{64}"
_ID = r"[a-f0-9]{32}"
_HISTORY_LIMIT = 48
_SCOPE_FIELDS = {"path", "family", "language", "context_tokens", "max_tokens", "timeout_seconds", "hardware"}
_RECEIPT_FIELDS = {"source", "dataset_digest", "evaluator_digest", "preregistration_digest",
                   "baseline_digest", "candidate_digest", "pairs", "gains", "regressions",
                   "security_losses", "unanswered", "binding_digest", "comparisons"}


def _strategy(variant):
    checked = strategy_variant(variant)
    if checked["mode"] == "dynamic":
        return DynamicStrategy.from_data(checked["settings"])
    if checked["mode"] == "single_agent":
        return SINGLE_AGENT_STRATEGY
    raise ClusterError("invalid_input")


def evidence_binding(project, experiment, scope):
    """Public commitment independently reproduced by the evaluator and Coordinator."""
    return identity({"version": VERSION, "project": project, "experiment": experiment["id"],
                     "scope": scope, "baseline": experiment["baseline"], "candidate": experiment["candidate"]})


def _validate_scope(scope):
    if (type(scope) is not dict or scope.keys() != _SCOPE_FIELDS or scope["path"] not in ("worker", "conversation")
            or type(scope["family"]) is not int or scope["family"] not in FAMILIES
            or scope["language"] not in ("en", "he")):
        raise ClusterError("invalid_input")
    bounded(scope["context_tokens"], 512, 2_000_000)
    bounded(scope["max_tokens"], 1, 96_000)
    bounded(scope["timeout_seconds"], 5, 900)
    host = scope["hardware"]
    if type(host) is not dict or set(host) != set(HOST_FIELDS):
        raise ClusterError("invalid_input")
    for key in ("os", "arch"):
        matching(host[key], KEY)
        if host[key].lower() == "unknown":
            raise ClusterError("invalid_input")
    matching(host["device_digest"], _HASH)
    bounded(host["cpu_cores"], 1, 2048)
    bounded(host["ram_mib"], 1, 16_777_216)
    bounded(host["vram_mib"], 0, 16_777_216)


def _validate_evidence(evidence):
    if (type(evidence) is not dict or evidence.keys() != _RECEIPT_FIELDS
            or evidence["source"] != "protected_real_tasks"):
        raise ClusterError("invalid_input")
    digests = [matching(evidence[key], _HASH) for key in ("dataset_digest", "evaluator_digest",
               "preregistration_digest", "baseline_digest", "candidate_digest")]
    if len(set(digests)) != len(digests):
        raise ClusterError("invalid_input")
    paired = bounded(evidence["pairs"], 30, 10_000)
    matching(evidence["binding_digest"], _HASH)
    comparisons = bounded(evidence["comparisons"], 1, 10_000)
    gains = bounded(evidence["gains"], 11, paired)
    # Zero discordant losses gives exact two-sided p = 2 / 2**gains.
    # Apply Bonferroni across the preregistered family with integer arithmetic.
    if 2000 * comparisons >= 2**gains:
        raise ClusterError("invalid_input")
    for key in ("regressions", "security_losses", "unanswered"):
        bounded(evidence[key], 0, 0)


def _verified_study(experiment):
    if (not experiment or experiment["state"] not in ("reviewable", "promoted")
            or experiment["reason"] != "repeatable_quality_gain" or not experiment["metrics"]):
        return False
    plan = experiment["plan"]
    if type(plan) is not dict or plan.get("adaptive") not in (None, 2):
        return False
    adaptive = plan.get("adaptive") == 2
    alpha = .01
    if adaptive:
        if plan.get("rule") != RULE:
            return False
        try:
            check_registration(experiment)
        except ClusterError:
            return False
        alpha = RULE["alpha"]
    metrics = experiment["metrics"]
    veto = ("regressions", "security_losses", "baseline_unanswered", "candidate_unanswered")
    for stage in stage_names(experiment):
        row = metrics.get(stage) if type(metrics) is dict else None
        if (type(row) is not dict or row.get("paired") != SIZES[stage]
                or any(row.get(key) != 0 for key in veto)):
            return False
    if adaptive and not (metrics["diagnostic"].get("gains") or metrics["reference"].get("gains")):
        return False
    for stage in ("development", "fresh"):
        row = metrics[stage]
        gains, probability = row.get("gains"), row.get("exact_mcnemar_p")
        if (type(gains) is not int or not 1 <= gains <= SIZES[stage]
                or type(probability) not in (int, float) or not 0 <= probability <= alpha
                or 2 / 2**gains > alpha
                or any(not row.get(f"{arm}_dynamic") for arm in ("baseline", "candidate"))):
            return False
    return metrics["regressions"].get("candidate_passed") == SIZES["regressions"]


def research_eligibility(experiment):
    """Project a study's prerequisites without granting runtime authority."""
    try:
        for arm in ("baseline", "candidate"):
            _strategy(experiment[arm])
    except (ClusterError, KeyError):
        return {"status": "research_only", "reason": "unsupported_runtime_strategy"}
    if not _verified_study(experiment):
        return {"status": "blocked", "reason": "full_study_required"}
    registered = experiment["plan"].get("scope", {})
    if experiment["plan"].get("adaptive") == 2 and not registered.get("hardware", {}).get("device_digest"):
        return {"status": "blocked", "reason": "hardware_identity_required"}
    return {"status": "eligible_for_review", "reason": "protected_attestation_required"}


def _check_registered_scope(experiment, scope):
    if experiment["plan"].get("adaptive") != 2:
        return
    registered = experiment["plan"]["scope"]
    limits = registered["limits"]
    if (registered["hardware"] != scope["hardware"]
            or any(registered[key] != scope[key] for key in ("revision", "model", "model_digest"))
            or (limits["tokens"], limits["seconds"], limits["context_tokens"]) !=
               (scope["max_tokens"], scope["timeout_seconds"], scope["context_tokens"])):
        raise ClusterError("conflict")
    for stage in ("development", "fresh"):
        if not any(row["family"] == scope["family"] and row["language"] == scope["language"] and row["paired"] > 0
                   for row in experiment["metrics"][stage].get("strata", [])):
            raise ClusterError("conflict")


def _project_lock(conn, project):
    if not conn.execute("SELECT id FROM projects WHERE id=%s FOR UPDATE", (matching(project, KEY),)).fetchone():
        raise ClusterError("not_found")


def _active(conn, project, scope_key):
    return conn.execute("""SELECT * FROM learning_runtime_policies
        WHERE project=%s AND scope_key=%s AND state='active'""", (project, scope_key)).fetchone()


def _audit(conn, action, project, policy_id):
    conn.execute("INSERT INTO audit(action,project,task_id) VALUES (%s,%s,%s)",
                 (action, project, policy_id))


class RuntimePolicies:
    def __init__(self, db):
        self.db = db

    def list(self, project):
        with self.db.transaction() as conn:
            return conn.execute("""SELECT * FROM learning_runtime_policies
                WHERE project=%s ORDER BY created_at DESC,id LIMIT %s""",
                (matching(project, KEY), _HISTORY_LIMIT)).fetchall()

    def stage(self, project, experiment_id, scope, evidence):
        """An administrator attests to a protected evaluator's aggregate receipt."""
        _validate_scope(scope)
        _validate_evidence(evidence)
        with self.db.transaction() as conn:
            _project_lock(conn, project)
            experiment = conn.execute("""SELECT * FROM learning_experiments
                WHERE project=%s AND id=%s FOR SHARE""", (project, matching(experiment_id, _ID))).fetchone()
            if not _verified_study(experiment):
                raise ClusterError("conflict")
            baseline = _strategy(experiment["baseline"]).as_data()
            candidate = _strategy(experiment["candidate"]).as_data()
            if baseline == candidate:
                raise ClusterError("invalid_input")
            scope = {**scope, "revision": matching(experiment["revision"], SHA),
                     "model": matching(experiment["model"], MODEL),
                     "model_digest": matching(experiment["model_digest"], "sha256:" + _HASH)}
            _check_registered_scope(experiment, scope)
            if evidence_binding(project, experiment, scope) != evidence["binding_digest"]:
                raise ClusterError("invalid_input")
            scope_key = identity(scope)
            existing = conn.execute("""SELECT * FROM learning_runtime_policies
                WHERE project=%s AND evidence->>'candidate_digest'=%s""",
                (project, evidence["candidate_digest"])).fetchone()
            if existing:
                if (existing["scope_key"] != scope_key or existing["experiment"] != experiment_id
                        or existing["evidence"] != evidence):
                    raise ClusterError("conflict")
                return existing
            previous = _active(conn, project, scope_key)
            if previous and previous["candidate"] != baseline:
                raise ClusterError("conflict")
            scope = {**scope, "default_strategy": previous["scope"]["default_strategy"] if previous else baseline}
            previous_id = previous["id"] if previous else None
            review = identity({"version": VERSION, "project": project, "experiment": experiment["id"],
                               "scope": scope, "baseline": baseline, "candidate": candidate, "evidence": evidence,
                               "previous": previous_id})
            count = conn.execute("SELECT count(*) AS n FROM learning_runtime_policies WHERE project=%s",
                                 (project,)).fetchone()["n"]
            if count >= _HISTORY_LIMIT:
                raise ClusterError("capacity")
            policy = conn.execute("""INSERT INTO learning_runtime_policies
                (project,id,experiment,version,scope_key,scope,baseline,candidate,evidence,review_digest,previous)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (project, uuid4().hex, experiment["id"], VERSION, scope_key, as_json(scope), as_json(baseline),
                 as_json(candidate), as_json(evidence), review, previous_id)).fetchone()
            _audit(conn, "runtime_policy_staged", project, policy["id"])
            return policy

    def _review(self, conn, project, policy_id, digest, *states):
        _project_lock(conn, project)
        row = conn.execute("""SELECT * FROM learning_runtime_policies WHERE project=%s AND id=%s""",
                           (project, matching(policy_id, _ID))).fetchone()
        if not row:
            raise ClusterError("not_found")
        if row["state"] not in states or row["review_digest"] != matching(digest, _HASH):
            raise ClusterError("conflict")
        return row

    def approve(self, project, policy_id, digest):
        with self.db.transaction() as conn:
            row = self._review(conn, project, policy_id, digest, "pending")
            experiment = conn.execute("SELECT * FROM learning_experiments WHERE project=%s AND id=%s FOR SHARE",
                                      (project, row["experiment"])).fetchone()
            current = _active(conn, project, row["scope_key"])
            if not _verified_study(experiment) or (current["id"] if current else None) != row["previous"]:
                raise ClusterError("conflict")
            scope = {key: value for key, value in row["scope"].items() if key != "default_strategy"}
            _check_registered_scope(experiment, scope)
            if (any(experiment[key] != scope[key] for key in ("model", "model_digest", "revision"))
                    or evidence_binding(project, experiment, scope) != row["evidence"]["binding_digest"]):
                raise ClusterError("conflict")
            if current:
                conn.execute("UPDATE learning_runtime_policies SET state='superseded' WHERE project=%s AND id=%s",
                             (project, current["id"]))
            approved = conn.execute("""UPDATE learning_runtime_policies SET state='active',approved_at=clock_timestamp()
                WHERE project=%s AND id=%s RETURNING *""", (project, policy_id)).fetchone()
            _audit(conn, "runtime_policy_approved", project, policy_id)
            return approved

    def revoke(self, project, policy_id, digest):
        """Withdraw a proposal or approved policy without restoring another one."""
        with self.db.transaction() as conn:
            self._review(conn, project, policy_id, digest, "active", "pending", "superseded")
            revoked = conn.execute("""UPDATE learning_runtime_policies SET state='revoked'
                WHERE project=%s AND id=%s RETURNING *""", (project, policy_id)).fetchone()
            _audit(conn, "runtime_policy_revoked", project, policy_id)
            return revoked

    def rollback(self, project, policy_id, digest):
        with self.db.transaction() as conn:
            row = self._review(conn, project, policy_id, digest, "active")
            conn.execute("UPDATE learning_runtime_policies SET state='rolled_back' WHERE project=%s AND id=%s",
                         (project, policy_id))
            restored = None
            if row["previous"]:
                restored = conn.execute("""UPDATE learning_runtime_policies SET state='active'
                    WHERE project=%s AND id=%s AND state='superseded' RETURNING id""",
                    (project, row["previous"])).fetchone()
            _audit(conn, "runtime_policy_rolled_back", project, policy_id)
            return {"policy": policy_id, "restored": restored["id"] if restored else None}


def resolve(conn, project, scope, default):
    """A single exact match. Missing or unverifiable conditions use normal execution."""
    try:
        _validate_scope({key: scope[key] for key in _SCOPE_FIELDS})
        matching(scope["revision"], r"[a-f0-9]{40}")
        matching(scope["model_digest"], "sha256:" + _HASH)
    except (ClusterError, KeyError):
        return None
    row = _active(conn, project, identity(scope))
    if not row or row["version"] != VERSION or row["scope"]["default_strategy"] != default.as_data():
        return None
    return {"id": row["id"], "version": VERSION, "scope": row["scope"], "settings": row["candidate"]}


def worker_assignment(conn, task, worker, model):
    req = task["requirements"]
    if (task["kind"] != "workflow" or task["payload"]["mode"] != "dynamic" or not model
            or req.get("benchmark_family") not in FAMILIES or not req.get("language")):
        return None
    host = worker["hardware"]
    context = host.get("runtime_context_tokens")
    if not context or (model.get("context_tokens") or 0) < context:
        return None
    scope = {"path": "worker", "family": req["benchmark_family"], "language": req["language"],
             "context_tokens": context, "max_tokens": task["max_tokens"], "timeout_seconds": task["timeout_seconds"],
             "hardware": {field: host.get(field) for field in HOST_FIELDS}, "model": model["name"],
             "model_digest": model["digest"], "revision": worker["revision"]}
    return resolve(conn, task["project"], scope, DynamicStrategy())


def trace(assignment, applied):
    return {"id": assignment["id"], "version": VERSION, "applied": applied}


def check_trace(assignment, receipt):
    if (type(receipt) is not dict or type(receipt.get("version")) is not int or type(receipt.get("applied")) is not bool
            or receipt != trace(assignment, receipt["applied"])):
        raise ClusterError("invalid_input")

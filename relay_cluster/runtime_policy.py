"""Scoped execution policies promoted separately from the research champion."""

from uuid import uuid4

from strategy_contract import DynamicStrategy, SINGLE_AGENT_STRATEGY

from .contracts import KEY, as_json, bounded, identity, matching
from .db import ClusterError
from .learning_protocol import SIZES


VERSION = 1
FAMILIES = frozenset(range(1, 11))
HOST_FIELDS = ("os", "arch", "cpu_cores", "ram_mib", "vram_mib")
_HASH = r"[a-f0-9]{64}"
_ID = r"[a-f0-9]{32}"
_HISTORY_LIMIT = 48
_VERIFIED_STAGES = ("development", "fresh", "regressions")
_SCOPE_FIELDS = {"path", "family", "language", "context_tokens", "max_tokens", "timeout_seconds", "hardware"}
_RECEIPT_FIELDS = {"source", "dataset_digest", "evaluator_digest", "preregistration_digest",
                   "baseline_digest", "candidate_digest", "pairs", "gains", "regressions",
                   "security_losses", "unanswered"}


def _strategy(variant):
    if type(variant) is dict and variant.get("version") == 1:
        if variant.get("mode") == "dynamic":
            try:
                return DynamicStrategy.from_data(variant["settings"])
            except (KeyError, ValueError):
                pass
        if variant.get("mode") == "single_agent" and variant.get("settings") is None:
            return SINGLE_AGENT_STRATEGY
    raise ClusterError("invalid_input")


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
    # With zero discordant losses, 11 gains gives an exact two-sided p < .001.
    # This fixed gate is applied once to a preregistered independent cohort.
    bounded(evidence["gains"], 11, paired)
    for key in ("regressions", "security_losses", "unanswered"):
        bounded(evidence[key], 0, 0)


def _verified_study(experiment):
    if (not experiment or experiment["state"] not in ("reviewable", "promoted")
            or experiment["reason"] != "repeatable_quality_gain" or not experiment["metrics"]):
        return False
    metrics = experiment["metrics"]
    if type(metrics) is not dict or not all(
               type(metrics.get(stage)) is dict and metrics[stage].get("paired") == SIZES[stage]
               and all(metrics[stage].get(key) == 0 for key in ("regressions", "security_losses",
                                                                "baseline_unanswered", "candidate_unanswered"))
               for stage in _VERIFIED_STAGES):
        return False
    return (metrics["regressions"].get("candidate_passed") == SIZES["regressions"]
            and all(metrics[stage].get("gains", 0) > 0 and 0 <= metrics[stage].get("exact_mcnemar_p", 1) <= .01
                    for stage in _VERIFIED_STAGES[:2]))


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
            scope = {**scope, "revision": experiment["revision"], "model": experiment["model"],
                     "model_digest": experiment["model_digest"]}
            scope_key = identity(scope)
            previous = _active(conn, project, scope_key)
            if previous and previous["candidate"] != baseline:
                raise ClusterError("conflict")
            scope = {**scope, "default_strategy": previous["scope"]["default_strategy"] if previous else baseline}
            previous_id = previous["id"] if previous else None
            review = identity({"version": VERSION, "project": project, "experiment": experiment["id"],
                               "scope": scope, "baseline": baseline, "candidate": candidate, "evidence": evidence,
                               "previous": previous_id})
            old = conn.execute("SELECT * FROM learning_runtime_policies WHERE project=%s AND review_digest=%s",
                               (project, review)).fetchone()
            if old:
                return old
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

    def _review(self, conn, project, policy_id, digest, state):
        _project_lock(conn, project)
        row = conn.execute("""SELECT * FROM learning_runtime_policies WHERE project=%s AND id=%s""",
                           (project, matching(policy_id, _ID))).fetchone()
        if not row:
            raise ClusterError("not_found")
        if row["state"] != state or row["review_digest"] != matching(digest, _HASH):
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
            if current:
                conn.execute("UPDATE learning_runtime_policies SET state='superseded' WHERE project=%s AND id=%s",
                             (project, current["id"]))
            approved = conn.execute("""UPDATE learning_runtime_policies SET state='active',approved_at=clock_timestamp()
                WHERE project=%s AND id=%s RETURNING *""", (project, policy_id)).fetchone()
            _audit(conn, "runtime_policy_approved", project, policy_id)
            return approved

    def rollback(self, project, policy_id, digest):
        with self.db.transaction() as conn:
            row = self._review(conn, project, policy_id, digest, "active")
            conn.execute("UPDATE learning_runtime_policies SET state='rolled_back' WHERE project=%s AND id=%s",
                         (project, policy_id))
            if row["previous"]:
                restored = conn.execute("""UPDATE learning_runtime_policies SET state='active'
                    WHERE project=%s AND id=%s AND state='superseded' RETURNING id""",
                    (project, row["previous"])).fetchone()
                if not restored:
                    raise ClusterError("conflict")
            _audit(conn, "runtime_policy_rolled_back", project, policy_id)
            return {"policy": policy_id, "restored": row["previous"]}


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
    if (type(receipt) is not dict or type(receipt.get("applied")) is not bool
            or receipt != trace(assignment, receipt["applied"])):
        raise ClusterError("invalid_input")

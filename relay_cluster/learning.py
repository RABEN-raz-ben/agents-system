"""Pull-driven research transitions over the existing coordinator and lease queue."""

from collections import Counter
from pathlib import PurePosixPath
import re
from uuid import uuid4

from lab.dynamic.cohort import digest

from . import learning_research as research
from .contracts import KEY, as_json, identity, json_object, matching
from .db import ClusterError
from .learning_protocol import (ARMS, CONTEXT_TOKENS, DEFAULT, EXPERIMENT_LIMIT, SECONDS, SIZES, STAGES, TOKENS, VERSION,
                                batch, check_registration, compare, experiment_steps, grade_batch, new_plan, proposals,
                                stage_names, stages)
from .learning_receipts import safe_task_error
from . import personal_learning
from .routing import ONLINE_SECONDS, model_context


def _audit(conn, project, action, *, ref=None, worker=None):
    conn.execute("INSERT INTO audit(action,project,task_id,worker_id) VALUES (%s,%s,%s,%s)",
                 (action, project, ref, worker))


def _lock(conn, project, *, wait=True):
    fn = "pg_advisory_xact_lock" if wait else "pg_try_advisory_xact_lock"
    return conn.execute(f"SELECT {fn}(hashtextextended(%s, 712558420210)) AS locked", (project,)).fetchone()["locked"]


def _schedule_allowed(conn, project, db, *, tokens=TOKENS):
    # Keep background spending below one quarter of each ordinary queue's
    # daily reservation. Include retries, even if a result was never received.
    conn.execute("SELECT pg_advisory_xact_lock(712558420205)")
    if not _fits_budget(_budget(conn, project), tokens):
        return False
    row = conn.execute("""SELECT pg_database_size(current_database()) AS bytes,
        (SELECT count(*) FROM tasks WHERE project=%s AND status IN ('queued','leased')) AS pending""",
                       (project,)).fetchone()
    return row["bytes"] < db.storage_budget * .95 and row["pending"] < 240


def _budget(conn, project):
    rows = conn.execute("""WITH caps AS (
        SELECT 'project' AS scope,id AS key,daily_tokens FROM projects WHERE id=%s
        UNION ALL SELECT 'cluster','*',daily_tokens FROM cluster_policy)
        SELECT c.scope,c.daily_tokens/4 AS limit,coalesce(u.reserved_tokens,0) AS lifetime_reserved,
            greatest(0,coalesce(u.reserved_tokens,0)-coalesce(r.reservation_offset,0)) AS reserved
        FROM caps c LEFT JOIN daily_usage u ON u.scope='learning:'||c.key
            AND u.day=(transaction_timestamp() AT TIME ZONE 'UTC')::date
        LEFT JOIN learning_quota_resets r ON c.scope='project' AND r.project=c.key AND r.day=u.day""",
                        (project,)).fetchall()
    return {row["scope"]: {key: row[key] for key in ("limit", "reserved", "lifetime_reserved")} for row in rows}


def _fits_budget(budget, tokens):
    return all(scope["reserved"] + tokens <= scope["limit"] for scope in budget.values())


def reserve_background(conn, project, tokens):
    """Caller holds the ordinary queue budget lock, so all four scopes are atomic."""
    if not _fits_budget(_budget(conn, project), tokens):
        return False
    for key in ("learning:*", "learning:" + project):
        conn.execute("""INSERT INTO daily_usage(day,scope,reserved_tokens)
            VALUES ((transaction_timestamp() AT TIME ZONE 'UTC')::date,%s,%s)
            ON CONFLICT(day,scope) DO UPDATE SET reserved_tokens=daily_usage.reserved_tokens+EXCLUDED.reserved_tokens""",
                     (key, tokens))
    return True


def _batches(conn, experiment, *, scored=False, before_step=None):
    result = ",t.result,t.attempt" if scored else ""
    limit = " AND b.step<%s" if before_step is not None else ""
    args = (experiment,) if before_step is None else (experiment, before_step)
    return conn.execute(f"""SELECT b.step,t.status,t.error{result} FROM learning_batches b
        JOIN tasks t ON t.id=b.task WHERE b.experiment=%s{limit} ORDER BY b.step""", args).fetchall()


def _set_state(conn, experiment, state, reason, metrics=None):
    conn.execute("""UPDATE learning_experiments SET state=%s,reason=%s,metrics=coalesce(%s,metrics),updated_at=clock_timestamp()
        WHERE id=%s""", (state, reason, as_json(metrics) if metrics is not None else None, experiment["id"]))
    _audit(conn, experiment["project"], "learning_" + state, ref=experiment["id"])


def _stop(conn, experiment, reason):
    conn.execute("""UPDATE tasks SET status='cancelled',error=%s,lease_hash=NULL,lease_until=NULL,
        updated_at=clock_timestamp() WHERE status IN ('queued','leased') AND id IN
        (SELECT task FROM learning_batches WHERE experiment=%s)""", (reason, experiment["id"]))
    _set_state(conn, experiment, "failed", reason)


def _experiment(conn, project):
    return conn.execute("""SELECT *,created_at<clock_timestamp()-interval '90 days' AS expired
        FROM learning_experiments WHERE project=%s AND state='running'""", (project,)).fetchone()


def _champion(conn, project, experiment_id):
    if not experiment_id:
        return None
    return conn.execute("SELECT * FROM learning_experiments WHERE project=%s AND id=%s",
                        (project, experiment_id)).fetchone()


def _promote(conn, policy, experiment):
    if (not experiment or experiment["state"] != "reviewable" or experiment["parent"] != policy["champion"]
            or experiment["plan"]["version"] != VERSION):
        raise ClusterError("conflict")
    conn.execute("UPDATE learning_policies SET champion=%s,generation=generation+1 WHERE project=%s",
                 (experiment["id"], experiment["project"]))
    _set_state(conn, experiment, "promoted", experiment["reason"], experiment["metrics"])


def _new_experiment(conn, policy, worker):
    project = policy["project"]
    previous = conn.execute("""SELECT fingerprint,parent,model,model_digest,revision,baseline,candidate,metrics,plan
        FROM learning_experiments WHERE project=%s ORDER BY created_at DESC LIMIT %s""",
                            (project, EXPERIMENT_LIMIT)).fetchall()
    if len(previous) >= EXPERIMENT_LIMIT:
        return None
    keys = {row["fingerprint"] for row in previous}
    current = _champion(conn, project, policy["champion"])
    for pin in sorted(worker["models"], key=lambda item: item["name"]):
        if model_context(pin, learning=True) < CONTEXT_TOKENS:
            continue
        compatible = (current and current["plan"].get("adaptive") != 2
                      and (current["model"], current["model_digest"], current["revision"]) == (
                          pin["name"], pin["digest"], worker["revision"]))
        # A winner is scoped to the proven model/revision. A new scope starts from the default.
        baseline = current["candidate"] if compatible else DEFAULT
        seen_variants = [row for row in previous if row["plan"].get("adaptive") != 2
                         and (row["model"], row["model_digest"], row["revision"]) == (
                             pin["name"], pin["digest"], worker["revision"])]
        latest = next((row["metrics"] for row in seen_variants if row["metrics"]), None)
        misses = latest and any(latest[stage]["baseline_passed"] < latest[stage]["paired"] for stage in STAGES[:2])
        for area, hypothesis, candidate in proposals(misses):
            if candidate == baseline or any(row["candidate"] == candidate and row["baseline"] == baseline
                                            for row in seen_variants):
                continue
            fingerprint = identity({"version": VERSION, "model": pin["name"], "digest": pin["digest"],
                                    "revision": worker["revision"], "baseline": baseline, "candidate": candidate})
            if fingerprint in keys:
                continue
            result = conn.execute("""INSERT INTO learning_experiments
                (id,project,fingerprint,model,model_digest,revision,parent,baseline,candidate,area,hypothesis,plan)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (uuid4().hex, project, fingerprint, pin["name"], pin["digest"], worker["revision"], policy["champion"],
                 as_json(baseline), as_json(candidate), area, hypothesis, as_json(new_plan()))).fetchone()
            _audit(conn, project, "learning_started", ref=result["id"])
            return result
    return None


def _wait(conn, project, reason):
    conn.execute("""UPDATE learning_policies SET adaptive_wait=%s WHERE project=%s
        AND adaptive_wait IS DISTINCT FROM %s""", (reason, project, reason))


def _history(conn, previous, baseline):
    """Only validated adaptive baseline observations enter future research."""
    observations = []
    prior_cases = []
    known_inputs = set()
    for old in reversed(previous):
        check_registration(old)
        cases = {case.public.id: case for case in stages(old["plan"], "diagnostic")}
        for case in cases.values():
            fingerprint = digest(case.public.inputs)
            if fingerprint not in known_inputs:
                known_inputs.add(fingerprint)
                prior_cases.append(case)
        if old["baseline"] != baseline:
            continue
        for row in _batches(conn, old["id"], scored=True, before_step=SIZES["diagnostic"] * len(ARMS)):
            phase, arm, _ = experiment_steps(old)[row["step"]]
            if phase != "diagnostic" or arm != "baseline" or row["status"] != "succeeded":
                continue
            score = row["result"]["scores"][0]
            observations.append({**{key: score[key] for key in ("family", "difficulty", "language", "passed", "reason")},
                                 "id": old["id"] + ":" + score["id"], "case_id": score["id"],
                                 "answered": score["outcome"] == "answered"})
    return observations, prior_cases


def _new_adaptive(conn, policy, worker, repair_image):
    from .case_proposals import approved_descriptors

    project = policy["project"]
    if not _adaptive_worker(worker):
        _wait(conn, project, "compatible_worker_required")
        return None
    # Legacy and adaptive studies share the existing project study and token limits.
    previous = conn.execute("""SELECT *,updated_at>clock_timestamp()-make_interval(secs=>%s) AS cooling
        FROM learning_experiments WHERE project=%s ORDER BY created_at DESC LIMIT %s""",
                            (research.COOLDOWN_SECONDS, project, EXPERIMENT_LIMIT)).fetchall()
    if len(previous) >= EXPERIMENT_LIMIT:
        _wait(conn, project, "study_limit")
        return None
    if previous and previous[0]["cooling"] and previous[0]["plan"].get("adaptive") == 2:
        _wait(conn, project, "research_cooldown")
        return None
    incumbent = _champion(conn, project, policy["champion"])
    reason = "compatible_model_required"
    for pin in sorted(worker["models"], key=lambda item: item["name"]):
        if model_context(pin, learning=True) < CONTEXT_TOKENS:
            continue
        scope = research.scope(worker, pin, repair_image=repair_image)
        history = [row for row in previous if row["plan"].get("scope") == scope]
        baseline = incumbent["candidate"] if incumbent and incumbent["plan"].get("scope") == scope else DEFAULT
        observations, prior_cases = _history(conn, history, baseline)
        chosen, reason = research.choose_hypothesis(baseline, history, observations, has_repair=bool(repair_image))
        if not chosen:
            continue
        area, rationale, candidate = chosen
        answered = [item for item in observations if item["answered"]]
        plan = new_plan(adaptive=scope, observations=answered, changed_paths=policy["changed_paths"],
                        approved=approved_descriptors(conn, project), prior_cases=prior_cases)
        plan["hypothesis"] = {
            "change": area, "rationale": rationale,
            "evidence_ids": [item["id"] for item in observations if not item["passed"]][-12:],
            "estimate": {"tokens": len(experiment_steps({"plan": plan})) * TOKENS * 2,
                         "seconds": len(experiment_steps({"plan": plan})) * SECONDS * 2, "max_attempts": 2},
            "falsifier": "matched_regression_or_no_repeatable_quality_gain",
            "stop": "screen_veto_or_frozen_confirmatory_decision",
        }
        plan["preregistration"] = research.preregistration(plan, baseline, candidate)
        fingerprint = identity({"scope": scope, "baseline": baseline, "candidate": candidate})
        result = conn.execute("""INSERT INTO learning_experiments
            (id,project,fingerprint,model,model_digest,revision,parent,baseline,candidate,area,hypothesis,plan)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (uuid4().hex, project, fingerprint, pin["name"], pin["digest"], worker["revision"], policy["champion"],
             as_json(baseline), as_json(candidate), area, rationale, as_json(plan))).fetchone()
        _wait(conn, project, None)
        _audit(conn, project, "learning_adaptive_started", ref=result["id"])
        return result
    _wait(conn, project, reason)
    return None


def _adaptive_worker(worker):
    return worker["hardware"].get("learning", {}).get("receipt_protocol") == 2


def _compatible(experiment, worker):
    scope = experiment["plan"].get("scope")
    return worker["revision"] == experiment["revision"] and any(
        (pin["name"], pin["digest"]) == (experiment["model"], experiment["model_digest"])
        and model_context(pin, learning=True) >= CONTEXT_TOKENS
        and (scope is None or _adaptive_worker(worker) and scope == research.scope(
            worker, pin, repair_image=scope["repair_image"])) for pin in worker["models"])


def _worker_ready(worker):
    learning = worker["hardware"].get("learning", {})
    return ("learning" in worker["kinds"] and learning.get("ready") is True
            and any(model_context(pin, learning=True) >= CONTEXT_TOKENS for pin in worker["models"])
            and min(learning["max_tokens"], worker["max_tokens"]) >= TOKENS and learning["max_seconds"] >= SECONDS)


def fit_batch(task, worker, policy, repair_image):
    scope = task["requirements"].get("adaptive_scope")
    if not policy["adaptive_enabled"] or not scope or not _adaptive_worker(worker) or not _worker_ready(worker):
        return False
    if task["payload"]["cases"][0]["lane"] == "artifact" and scope["repair_image"] != repair_image:
        return False
    return any(scope == research.scope(worker, pin, repair_image=scope["repair_image"]) for pin in worker["models"])


def _queue_batch(conn, experiment, step, worker):
    stage, _, _ = experiment_steps(experiment)[step]
    plan = experiment["plan"]
    if stage not in plan["workers"]:
        plan["workers"][stage] = worker["id"]
        conn.execute("UPDATE learning_experiments SET plan=%s,updated_at=clock_timestamp() WHERE id=%s",
                     (as_json(plan), experiment["id"]))
    payload, _ = batch(experiment, step)
    json_object(payload)
    requirements = {"worker_id": worker["id"], "model_name": experiment["model"],
                    "model_digest": experiment["model_digest"], "revision": experiment["revision"],
                    "context_tokens": CONTEXT_TOKENS}
    if plan.get("adaptive") == 2:
        requirements["adaptive_scope"] = plan["scope"]
    task = uuid4().hex
    project = experiment["project"]
    conn.execute("""INSERT INTO tasks(id,project,request_key,request_hash,kind,payload,requirements,
        max_tokens,timeout_seconds,max_attempts) VALUES (%s,%s,%s,%s,'learning',%s,%s,%s,%s,2)""",
                 (task, project, f"learning:{experiment['id']}:{step}", identity(payload), as_json(payload),
                  as_json(requirements), TOKENS, SECONDS))
    conn.execute("INSERT INTO learning_batches VALUES (%s,%s,%s,%s)", (project, experiment["id"], step, task))
    _audit(conn, project, "task_queued", ref=task)


def advance(conn, db, worker, *, repair_image=None):
    """At most one bounded transition per idle, enrolled worker poll."""
    if not _worker_ready(worker):
        return
    projects = conn.execute("""SELECT p.project FROM learning_policies p JOIN memberships m USING (project)
        WHERE m.worker_id=%s AND p.enabled ORDER BY p.project""", (worker["id"],)).fetchall()
    for item in projects:
        project = item["project"]
        if not _lock(conn, project, wait=False):
            continue
        policy = conn.execute("""SELECT * FROM learning_policies WHERE project=%s
            FOR NO KEY UPDATE SKIP LOCKED""", (project,)).fetchone()
        if not policy or not policy["enabled"]:
            continue
        scope = personal_learning.scope_for(db, project)
        if scope and (not policy["adaptive_enabled"] or worker["id"] != scope.worker_id):
            continue
        experiment = _experiment(conn, project)
        if experiment:
            adaptive = experiment["plan"].get("adaptive") == 2
            if adaptive and not policy["adaptive_enabled"]:
                _wait(conn, project, "adaptive_paused")
                continue
            steps = experiment_steps(experiment)
            if experiment["expired"] or experiment["plan"]["version"] != VERSION:
                _stop(conn, experiment, "experiment_expired" if experiment["expired"] else "protocol_changed")
                return
            rows = _batches(conn, experiment["id"])
            if rows and rows[-1]["status"] in ("failed", "cancelled"):
                _set_state(conn, experiment, "failed", safe_task_error(rows[-1]["error"] or "batch_failed"))
                return
            if rows and rows[-1]["status"] != "succeeded":
                continue
            if rows and len(rows) % len(ARMS) == 0:
                if adaptive and len(rows) == len(ARMS) * SIZES["diagnostic"]:
                    _suggest_case(conn, experiment)
                state, reason, metrics = compare(_batches(conn, experiment["id"], scored=True), experiment,
                                                 partial=len(rows) < len(steps))
                if state:
                    _set_state(conn, experiment, state, reason, metrics)
                    if (state == "reviewable" and policy["auto_promote"] and experiment["parent"] == policy["champion"]
                            and experiment["plan"]["workers"]["development"] != experiment["plan"]["workers"]["fresh"]):
                        _promote(conn, policy, {**experiment, "state": state, "reason": reason, "metrics": metrics})
                    return
                if experiment["metrics"] != metrics:
                    conn.execute("""UPDATE learning_experiments SET metrics=%s,updated_at=clock_timestamp()
                        WHERE id=%s""", (as_json(metrics), experiment["id"]))
            stage, _, offset = steps[len(rows)]
            if adaptive and stage == "diagnostic":
                slot = experiment["plan"]["diagnostic"]["slots"][offset]
                if slot["family"] == 12 and repair_image != experiment["plan"]["scope"]["repair_image"]:
                    _wait(conn, project, "artifact_evaluator_unavailable")
                    continue
            if not _compatible(experiment, worker) or experiment["plan"]["workers"].get(stage, worker["id"]) != worker["id"]:
                continue
            if stage == "fresh" and stage not in experiment["plan"]["workers"]:
                if worker["id"] == experiment["plan"]["workers"]["development"] and _other_worker(conn, experiment, worker):
                    continue
        else:
            # A result awaiting review is a discovery stopping point.
            pending = conn.execute("SELECT 1 FROM learning_experiments WHERE project=%s AND state='reviewable'",
                                   (project,)).fetchone()
            if pending:
                continue
            rows = []
        if not _schedule_allowed(conn, project, db):
            if policy["adaptive_enabled"]:
                _wait(conn, project, "resource_limits")
            continue
        if not experiment:
            experiment = (_new_adaptive(conn, policy, worker, repair_image) if policy["adaptive_enabled"]
                          else _new_experiment(conn, policy, worker))
        if experiment:
            if experiment["plan"].get("adaptive") == 2:
                _wait(conn, project, None)
            _queue_batch(conn, experiment, len(rows), worker)
            return


def _other_worker(conn, experiment, worker):
    nodes = conn.execute("""SELECT w.* FROM workers w JOIN memberships m ON m.worker_id=w.id
        WHERE m.project=%s AND w.id<>%s AND w.active AND w.revision=%s
        AND w.last_seen>clock_timestamp()-make_interval(secs=>%s)""",
                         (experiment["project"], worker["id"], experiment["revision"], ONLINE_SECONDS)).fetchall()
    return any(_worker_ready(node) and _compatible(experiment, node) for node in nodes)


def _suggest_case(conn, experiment):
    from .case_proposals import suggest

    misses = Counter(score["family"] for row in _batches(conn, experiment["id"], scored=True)
                     if experiment_steps(experiment)[row["step"]][1] == "baseline"
                     for score in row["result"]["scores"]
                     if score["outcome"] == "answered" and not score["passed"])
    if misses:
        suggest(conn, experiment["project"], family_signal=misses.most_common(1)[0][0], experiment_id=experiment["id"])


def finish_context(conn, task):
    experiment = conn.execute("""SELECT e.*,b.step FROM learning_batches b
        JOIN learning_experiments e ON e.id=b.experiment WHERE b.task=%s""", (task["id"],)).fetchone()
    if not experiment or experiment["state"] != "running" or experiment["plan"]["version"] != VERSION:
        raise ClusterError("stale_lease")
    stage, _, _ = experiment_steps(experiment)[experiment["step"]]
    if experiment["plan"]["workers"].get(stage) != task["worker_id"]:
        raise ClusterError("invalid_input")
    check_registration(experiment)
    if experiment["plan"].get("adaptive") == 2:
        current = conn.execute("SELECT * FROM workers WHERE id=%s", (task["worker_id"],)).fetchone()
        if not current or not current["active"] or not _compatible(experiment, current):
            raise ClusterError("stale_lease")
    return experiment


def grade_finish(conn, task, result):
    if task["request_key"].startswith("proposal:"):
        from .case_proposals import finish_advice
        return finish_advice(conn, task, result)
    experiment = finish_context(conn, task)
    return finish_receipt(conn, task, grade_batch(experiment, experiment["step"], task, result))


def finish_receipt(conn, task, receipt):
    if receipt.get("versions") and task["learning_attempt_started_at"] is not None:
        timing = conn.execute("""WITH finished AS (SELECT clock_timestamp() AS now)
            SELECT extract(epoch FROM (now-%s))*1000 AS wall,
                   extract(epoch FROM (now-%s))*1000 AS attempt,
                   extract(epoch FROM (%s-%s))*1000 AS prior FROM finished""",
            (task["created_at"], task["learning_attempt_started_at"],
             task["learning_attempt_started_at"], task["created_at"])).fetchone()
        receipt["coordinator"] = {"wall_ms": int(timing["wall"]), "attempt_wall_ms": int(timing["attempt"]),
                                  "pre_attempt_ms": int(timing["prior"]), "attempt": task["attempt"],
                                  "reserved_tokens": task["max_tokens"] * task["attempt"]}
    return receipt


class Learning:
    def __init__(self, db):
        if db is None:
            raise ClusterError("disabled")
        self.db = db

    def view(self, project):
        project = matching(project, KEY)
        scope = personal_learning.scope_for(self.db, project)
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM projects WHERE id=%s", (project,)).fetchone():
                raise ClusterError("not_found")
            policy = conn.execute("SELECT * FROM learning_policies WHERE project=%s", (project,)).fetchone() or {
                "enabled": False, "generation": 0, "auto_promote": False, "champion": None,
                "adaptive_enabled": False, "adaptive_wait": None, "changed_paths": []}
            champion = _champion(conn, project, policy["champion"])
            workers = conn.execute("""SELECT w.id,coalesce(w.active AND w.last_seen>clock_timestamp()-make_interval(secs=>%s),
                false) AS online,w.hardware,w.models,w.revision,w.kinds,w.max_tokens
                FROM workers w JOIN memberships m ON m.worker_id=w.id
                WHERE m.project=%s AND 'learning'=ANY(w.kinds) ORDER BY w.id""", (ONLINE_SECONDS, project)).fetchall()
            records = conn.execute("""SELECT * FROM learning_experiments WHERE project=%s
                ORDER BY created_at DESC LIMIT %s""", (project, EXPERIMENT_LIMIT)).fetchall()
            experiments = [_public(row, _batches(conn, row["id"], scored=index < 2))
                           for index, row in enumerate(records)]
            budget = _budget(conn, project)
            worker_views = [{**worker, "eligible": worker["online"] and _worker_ready(worker)} for worker in workers]
            if scope:
                budget["project"]["epoch"], budget["reset_at"] = personal_learning.budget_epoch(conn, project)
                control = personal_learning.status(conn, scope, policy, worker_views, budget)
            else:
                control = None
            for name in ("project", "cluster"):
                if scope is None or name == "cluster":
                    budget[name].pop("lifetime_reserved")
        state = "paused" if not policy["enabled"] else "running" if any(
            row["state"] == "running" for row in experiments) else "waiting"
        return {"policy": {key: policy[key] for key in ("enabled", "generation", "auto_promote", "adaptive_enabled", "changed_paths")},
                "adaptive_wait": policy["adaptive_wait"], "status": state, "budget": budget, "workers": worker_views,
                **({"personal_control": control} if control is not None else {}), "experiments": experiments,
                "champion": {"experiment_id": champion["id"], "variant": champion["candidate"],
                             "model": champion["model"], "revision": champion["revision"]} if champion else None}

    def configure(self, project, generation, enabled, auto_promote, adaptive_enabled=None, changed_paths=None):
        with self.db.transaction() as conn:
            policy = self._policy(conn, project, generation, initialize=True)
            auto_promote = policy["auto_promote"] if auto_promote is None else auto_promote
            adaptive_enabled = policy["adaptive_enabled"] if adaptive_enabled is None else adaptive_enabled
            paths = policy["changed_paths"] if changed_paths is None else _paths(changed_paths)
            settings = ("enabled", "auto_promote", "adaptive_enabled", "changed_paths")
            if (enabled, auto_promote, adaptive_enabled, paths) != tuple(policy[key] for key in settings):
                conn.execute("""UPDATE learning_policies SET enabled=%s,auto_promote=%s,adaptive_enabled=%s,
                    changed_paths=%s,adaptive_wait=NULL,generation=generation+1 WHERE project=%s""",
                    (enabled, auto_promote, adaptive_enabled, as_json(paths), project))
                _audit(conn, project, "learning_enabled" if enabled else "learning_paused")
        return self.view(project)

    def registration(self, project, experiment_id):
        with self.db.transaction() as conn:
            row = _champion(conn, matching(project, KEY), matching(experiment_id, r"[a-f0-9]{32}"))
            if not row:
                raise ClusterError("not_found")
            check_registration(row)
            return {"id": row["id"], "baseline": row["baseline"], "candidate": row["candidate"], "plan": row["plan"]}

    def promote(self, project, generation, experiment_id):
        with self.db.transaction() as conn:
            policy = self._policy(conn, project, generation)
            _promote(conn, policy, _champion(conn, project, experiment_id))
        return self.view(project)

    def retire(self, project, generation, experiment_id):
        with self.db.transaction() as conn:
            self._policy(conn, project, generation)
            experiment = _champion(conn, project, experiment_id)
            if not experiment or experiment["state"] not in ("running", "reviewable"):
                raise ClusterError("conflict")
            if experiment["state"] == "running":
                _stop(conn, experiment, "operator_retired")
            else:
                _set_state(conn, experiment, "rejected", "operator_retired", experiment["metrics"])
            conn.execute("UPDATE learning_policies SET generation=generation+1 WHERE project=%s", (project,))
        return self.view(project)

    def rollback(self, project, generation):
        with self.db.transaction() as conn:
            policy = self._policy(conn, project, generation)
            champion = _champion(conn, project, policy["champion"])
            if not champion:
                raise ClusterError("conflict")
            experiment = _experiment(conn, project)
            if experiment:
                _stop(conn, experiment, "champion_rolled_back")
            conn.execute("""UPDATE learning_experiments SET state='rejected',reason='champion_rolled_back',
                updated_at=clock_timestamp() WHERE project=%s AND state='reviewable'""", (project,))
            conn.execute("UPDATE learning_policies SET champion=%s,generation=generation+1 WHERE project=%s",
                         (champion["parent"], project))
            _set_state(conn, champion, "rolled_back", "operator_rollback", champion["metrics"])
        return self.view(project)

    @staticmethod
    def _policy(conn, project, generation, *, initialize=False):
        matching(project, KEY)
        _lock(conn, project)
        if not conn.execute("SELECT 1 FROM projects WHERE id=%s", (project,)).fetchone():
            raise ClusterError("not_found")
        if initialize:
            conn.execute("INSERT INTO learning_policies(project) VALUES (%s) ON CONFLICT DO NOTHING", (project,))
        policy = conn.execute("SELECT * FROM learning_policies WHERE project=%s", (project,)).fetchone()
        if not policy or generation != policy["generation"]:
            raise ClusterError("conflict")
        return policy


def _paths(values):
    if type(values) is not list or len(values) > 20:
        raise ClusterError("invalid_input")
    for value in values:
        if (type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", value)
                or len(value) > 180 or set(PurePosixPath(value).parts) & {".."} or value.startswith(".")):
            raise ClusterError("invalid_input")
    return sorted(set(values))


def _public(experiment, rows):
    fields = ("id", "state", "hypothesis", "area", "model", "model_digest", "revision", "baseline", "candidate",
              "created_at", "updated_at", "reason", "metrics")
    phases = {(stage, arm): [] for stage in stage_names(experiment) for arm in ARMS}
    status = {row["step"]: row["status"] for row in rows}
    steps = experiment_steps(experiment)
    for index, (stage, arm, _) in enumerate(steps):
        phases[stage, arm].append(status.get(index, "pending"))
    plan = experiment["plan"]
    adaptive = plan.get("adaptive") == 2
    public = {**{key: experiment[key] for key in fields}, "evidence": "coordinator_graded_worker",
              "phases": [{"stage": stage, "arm": arm, "completed": states.count("succeeded"), "total": len(states),
                          "status": next((value for value in states if value != "succeeded"), "succeeded")}
                         for (stage, arm), states in phases.items()],
              "observations": _observations(experiment, rows),
              "evaluation": _evaluation(experiment, adaptive)}
    if adaptive:
        public["paired_progress"] = _paired_progress(experiment, rows, steps)
        selection = [{key: slot[key] for key in
                      ("family", "language", "difficulty", "selection_reason", "adjustment_reason", "evidence_ids")}
                     for slot in plan["diagnostic"]["slots"]]
        public["research"] = {"selection": selection, "scope": plan["scope"], "hypothesis": plan["hypothesis"],
                              "decision_rule": plan["rule"], "protocol": plan["versions"]}
    return public



def _paired_progress(experiment, rows, steps):
    scores = {}
    for row in rows:
        if row["status"] != "succeeded" or not (row.get("result") or {}).get("scores"):
            continue
        stage, arm, offset = steps[row["step"]]
        scores.setdefault((stage, offset), {})[arm] = row["result"]["scores"][0]
    progress = []
    for stage in stage_names(experiment):
        pairs = [value for (phase, _), value in scores.items() if phase == stage and len(value) == len(ARMS)
                 and value["baseline"]["id"] == value["candidate"]["id"]]
        progress.append({"stage": stage, "paired": len(pairs), "total": SIZES[stage],
                         **{f"{arm}_passed": sum(pair[arm]["passed"] for pair in pairs) for arm in ARMS}})
    return progress

def _evaluation(experiment, adaptive):
    from .runtime_policy import research_eligibility

    metrics = experiment["metrics"] or {}
    if experiment["reason"] == "repeatable_quality_gain":
        status = "repeatable_synthetic"
    elif (metrics.get("diagnostic", {}).get("gains") or metrics.get("reference", {}).get("gains")) and not any(
        phase.get("regressions") or phase.get("security_losses") for phase in metrics.values()
    ):
        status = "initial_signal"
    else:
        status = "diagnostic" if experiment["state"] == "running" else "inconclusive"
    return {"kind": "adaptive_synthetic" if adaptive else "legacy_synthetic", "capability_status": status,
            "runtime_eligibility": research_eligibility(experiment)}


def _observations(experiment, rows):
    pairs = {}
    # Keep historic scores readable without assigning new diagnoses to them.
    for row in rows:
        result = row.get("result")
        phase, arm, offset = experiment_steps(experiment)[row["step"]]
        if row["status"] in ("failed", "cancelled") and row.get("attempt") is not None:
            pairs.setdefault((phase, offset), {"phase": phase})[arm] = {
                "reason": safe_task_error(row["error"]), "outcome": row["status"], "attempt": row["attempt"],
            }
        if not result or "scores" not in result:
            continue
        score = result["scores"][0]
        item = pairs.setdefault((phase, offset), {"phase": phase})
        item.update(case_id=score["id"], family=score["family"], lane=score.get("lane"), language=score.get("language"),
                    difficulty=score.get("difficulty"))
        item[arm] = {"reason": "unknown", "dimensions": {}, **score, **result.get("coordinator", {})}
    return list(pairs.values())[-12:]

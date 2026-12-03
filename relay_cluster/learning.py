"""Pull-driven research transitions over the existing coordinator and lease queue."""

from uuid import uuid4

from .contracts import KEY, as_json, identity, json_object, matching
from .db import ClusterError
from .learning_protocol import (ARMS, CONTEXT_TOKENS, DEFAULT, EXPERIMENT_LIMIT, SECONDS, STAGES, STEPS, TOKENS, VERSION,
                                batch, compare, grade_batch, new_plan, proposals)
from .routing import ONLINE_SECONDS, model_context


def _audit(conn, project, action, *, ref=None, worker=None):
    conn.execute("INSERT INTO audit(action,project,task_id,worker_id) VALUES (%s,%s,%s,%s)",
                 (action, project, ref, worker))


def _lock(conn, project, *, wait=True):
    fn = "pg_advisory_xact_lock" if wait else "pg_try_advisory_xact_lock"
    return conn.execute(f"SELECT {fn}(hashtextextended(%s, 712558420210)) AS locked", (project,)).fetchone()["locked"]


def _schedule_allowed(conn, project, db):
    # Keep background spending below one quarter of each ordinary queue's
    # daily reservation. Include retries, even if a result was never received.
    conn.execute("SELECT pg_advisory_xact_lock(712558420205)")
    if not _fits_budget(_budget(conn, project), TOKENS):
        return False
    row = conn.execute("""SELECT pg_database_size(current_database()) AS bytes,
        (SELECT count(*) FROM tasks WHERE project=%s AND status IN ('queued','leased')) AS pending""",
                       (project,)).fetchone()
    return row["bytes"] < db.storage_budget * .95 and row["pending"] < 240


def _budget(conn, project):
    rows = conn.execute("""WITH caps AS (
        SELECT 'project' AS scope,id AS key,daily_tokens FROM projects WHERE id=%s
        UNION ALL SELECT 'cluster','*',daily_tokens FROM cluster_policy)
        SELECT c.scope,c.daily_tokens/4 AS limit,coalesce(u.reserved_tokens,0) AS reserved
        FROM caps c LEFT JOIN daily_usage u ON u.scope='learning:'||c.key
            AND u.day=(transaction_timestamp() AT TIME ZONE 'UTC')::date""", (project,)).fetchall()
    return {row["scope"]: {"limit": row["limit"], "reserved": row["reserved"]} for row in rows}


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


def _batches(conn, experiment, *, scored=False):
    result = ",t.result" if scored else ""
    return conn.execute(f"""SELECT b.step,t.status,t.error{result} FROM learning_batches b
        JOIN tasks t ON t.id=b.task WHERE b.experiment=%s ORDER BY b.step""", (experiment,)).fetchall()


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
    previous = conn.execute("""SELECT fingerprint,parent,model,model_digest,revision,baseline,candidate,metrics
        FROM learning_experiments WHERE project=%s ORDER BY created_at DESC LIMIT %s""",
                            (project, EXPERIMENT_LIMIT)).fetchall()
    if len(previous) >= EXPERIMENT_LIMIT:
        return None
    keys = {row["fingerprint"] for row in previous}
    current = _champion(conn, project, policy["champion"])
    for pin in sorted(worker["models"], key=lambda item: item["name"]):
        if model_context(pin, learning=True) < CONTEXT_TOKENS:
            continue
        compatible = current and (current["model"], current["model_digest"], current["revision"]) == (
            pin["name"], pin["digest"], worker["revision"])
        # A winner is scoped to the proven model/revision. A new scope starts from the default.
        baseline = current["candidate"] if compatible else DEFAULT
        seen_variants = [row for row in previous if (row["model"], row["model_digest"], row["revision"]) == (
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


def _compatible(experiment, worker):
    return worker["revision"] == experiment["revision"] and any(
        (pin["name"], pin["digest"]) == (experiment["model"], experiment["model_digest"])
        and model_context(pin, learning=True) >= CONTEXT_TOKENS for pin in worker["models"])


def _worker_ready(worker):
    learning = worker["hardware"].get("learning", {})
    return ("learning" in worker["kinds"] and learning.get("ready") is True
            and any(model_context(pin, learning=True) >= CONTEXT_TOKENS for pin in worker["models"])
            and min(learning["max_tokens"], worker["max_tokens"]) >= TOKENS and learning["max_seconds"] >= SECONDS)


def _queue_batch(conn, experiment, step, worker):
    stage, _, _ = STEPS[step]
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
    task = uuid4().hex
    project = experiment["project"]
    conn.execute("""INSERT INTO tasks(id,project,request_key,request_hash,kind,payload,requirements,
        max_tokens,timeout_seconds,max_attempts) VALUES (%s,%s,%s,%s,'learning',%s,%s,%s,%s,2)""",
                 (task, project, f"learning:{experiment['id']}:{step}", identity(payload), as_json(payload),
                  as_json(requirements), TOKENS, SECONDS))
    conn.execute("INSERT INTO learning_batches VALUES (%s,%s,%s,%s)", (project, experiment["id"], step, task))
    _audit(conn, project, "task_queued", ref=task)


def advance(conn, db, worker):
    """At most one bounded transition per idle, enrolled worker poll."""
    if not _worker_ready(worker):
        return
    projects = conn.execute("""SELECT p.project FROM learning_policies p JOIN memberships m USING (project)
        WHERE m.worker_id=%s AND p.enabled ORDER BY p.project""", (worker["id"],)).fetchall()
    for item in projects:
        project = item["project"]
        if not _lock(conn, project, wait=False):
            continue
        policy = conn.execute("SELECT * FROM learning_policies WHERE project=%s", (project,)).fetchone()
        if not policy["enabled"]:
            continue
        experiment = _experiment(conn, project)
        if experiment:
            if experiment["expired"] or experiment["plan"]["version"] != VERSION:
                _stop(conn, experiment, "experiment_expired" if experiment["expired"] else "protocol_changed")
                return
            rows = _batches(conn, experiment["id"])
            if rows and rows[-1]["status"] in ("failed", "cancelled"):
                _set_state(conn, experiment, "failed", rows[-1]["error"] or "batch_failed")
                return
            if rows and rows[-1]["status"] != "succeeded":
                continue
            if rows and len(rows) % len(ARMS) == 0:
                state, reason, metrics = compare(_batches(conn, experiment["id"], scored=True), experiment,
                                                 partial=len(rows) < len(STEPS))
                if state:
                    _set_state(conn, experiment, state, reason, metrics)
                    if (state == "reviewable" and policy["auto_promote"] and experiment["parent"] == policy["champion"]
                            and experiment["plan"]["workers"]["development"] != experiment["plan"]["workers"]["fresh"]):
                        _promote(conn, policy, {**experiment, "state": state, "reason": reason, "metrics": metrics})
                    return
                if experiment["metrics"] != metrics:
                    conn.execute("""UPDATE learning_experiments SET metrics=%s,updated_at=clock_timestamp()
                        WHERE id=%s""", (as_json(metrics), experiment["id"]))
            stage, _, _ = STEPS[len(rows)]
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
            continue
        if not experiment:
            experiment = _new_experiment(conn, policy, worker)
        if experiment:
            _queue_batch(conn, experiment, len(rows), worker)
            return


def _other_worker(conn, experiment, worker):
    nodes = conn.execute("""SELECT w.* FROM workers w JOIN memberships m ON m.worker_id=w.id
        WHERE m.project=%s AND w.id<>%s AND w.active AND w.revision=%s
        AND w.last_seen>clock_timestamp()-make_interval(secs=>%s)""",
                         (experiment["project"], worker["id"], experiment["revision"], ONLINE_SECONDS)).fetchall()
    return any(_worker_ready(node) and _compatible(experiment, node) for node in nodes)


def grade_finish(conn, task, result):
    experiment = conn.execute("""SELECT e.*,b.step FROM learning_batches b
        JOIN learning_experiments e ON e.id=b.experiment WHERE b.task=%s""", (task["id"],)).fetchone()
    if not experiment or experiment["state"] != "running" or experiment["plan"]["version"] != VERSION:
        raise ClusterError("stale_lease")
    stage, _, _ = STEPS[experiment["step"]]
    if experiment["plan"]["workers"].get(stage) != task["worker_id"]:
        raise ClusterError("invalid_input")
    return grade_batch(experiment, experiment["step"], task, result)


class Learning:
    def __init__(self, db):
        if db is None:
            raise ClusterError("disabled")
        self.db = db

    def view(self, project):
        project = matching(project, KEY)
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM projects WHERE id=%s", (project,)).fetchone():
                raise ClusterError("not_found")
            policy = conn.execute("SELECT * FROM learning_policies WHERE project=%s", (project,)).fetchone() or {
                "enabled": False, "generation": 0, "auto_promote": False, "champion": None}
            champion = _champion(conn, project, policy["champion"])
            workers = conn.execute("""SELECT w.id,coalesce(w.active AND w.last_seen>clock_timestamp()-make_interval(secs=>%s),
                false) AS online,w.hardware,w.models,w.revision,w.kinds,w.max_tokens
                FROM workers w JOIN memberships m ON m.worker_id=w.id
                WHERE m.project=%s AND 'learning'=ANY(w.kinds) ORDER BY w.id""", (ONLINE_SECONDS, project)).fetchall()
            records = conn.execute("""SELECT * FROM learning_experiments WHERE project=%s
                ORDER BY created_at DESC LIMIT %s""", (project, EXPERIMENT_LIMIT)).fetchall()
            experiments = [_public(row, _batches(conn, row["id"])) for row in records]
            budget = _budget(conn, project)
        state = "paused" if not policy["enabled"] else "running" if any(
            row["state"] == "running" for row in experiments) else "waiting"
        return {"policy": {key: policy[key] for key in ("enabled", "generation", "auto_promote")},
                "status": state, "budget": budget, "workers": [{**worker, "eligible": worker["online"] and _worker_ready(worker)}
                                             for worker in workers], "experiments": experiments,
                "champion": {"experiment_id": champion["id"], "variant": champion["candidate"],
                             "model": champion["model"], "revision": champion["revision"]} if champion else None}

    def configure(self, project, generation, enabled, auto_promote):
        with self.db.transaction() as conn:
            policy = self._policy(conn, project, generation, initialize=True)
            auto_promote = policy["auto_promote"] if auto_promote is None else auto_promote
            if (enabled, auto_promote) != (policy["enabled"], policy["auto_promote"]):
                conn.execute("""UPDATE learning_policies SET enabled=%s,auto_promote=%s,generation=generation+1
                    WHERE project=%s""", (enabled, auto_promote, project))
                _audit(conn, project, "learning_enabled" if enabled else "learning_paused")
        return self.view(project)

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


def _public(experiment, rows):
    fields = ("id", "state", "hypothesis", "area", "model", "model_digest", "revision", "baseline", "candidate",
              "created_at", "updated_at", "reason", "metrics")
    phases = {(stage, arm): [] for stage in STAGES for arm in ARMS}
    status = {row["step"]: row["status"] for row in rows}
    for index, (stage, arm, _) in enumerate(STEPS):
        phases[stage, arm].append(status.get(index, "pending"))
    return {**{key: experiment[key] for key in fields}, "evidence": "coordinator_graded_worker",
            "phases": [{"stage": stage, "arm": arm, "completed": states.count("succeeded"), "total": len(states),
                        "status": next((value for value in states if value != "succeeded"), "succeeded")}
                       for (stage, arm), states in phases.items()]}

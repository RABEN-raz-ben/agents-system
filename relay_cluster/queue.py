"""Transactional lease and dependency queue for safe, explicitly enrolled workloads."""

from contextlib import ExitStack
from datetime import UTC, datetime
from hashlib import sha256
import hmac
import json
import secrets
from uuid import uuid4

from .contracts import (DYNAMIC_WORKFLOW_NODES, DYNAMIC_WORKFLOW_REVISIONS, KEY, KINDS, OUTCOMES, WORKFLOW_MODES,
                        as_json, bounded, identity, inventory, json_object, matching, text, workload)
from .db import ClusterError
from .routing import LEASE_SECONDS, ONLINE_SECONDS, model_options, select_model


PROJECT_CAPACITY = 240
WORKER_CAPACITY = 64
_TASK_ID = r"[0-9a-f]{32}"
_SECRET = r"[A-Za-z0-9_-]{43}"
_NEED_REPAIR_PROBE = object()
_REQUEST_KEY = r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}"


def _hash(secret):
    return sha256(secret.encode()).hexdigest()


def _scope(projects, kinds, max_parallel, max_tokens):
    if (type(projects) not in {list, tuple} or not 1 <= len(projects) <= 16
            or type(kinds) not in {list, tuple} or not 1 <= len(kinds) <= len(KINDS)
            or any(type(kind) is not str or kind not in KINDS for kind in kinds)):
        raise ClusterError("invalid_input")
    projects = sorted({matching(project, KEY) for project in projects})
    kinds = sorted(set(kinds))
    bounded(max_parallel, 1, 4)
    bounded(max_tokens, 1, 96000)
    return projects, kinds


def _event(conn, action, *, worker=None, project=None, task=None):
    conn.execute("INSERT INTO audit(action,worker_id,project,task_id) VALUES (%s,%s,%s,%s)",
                 (action, worker, project, task))


def _project(conn, project, *, lock=False):
    query = "SELECT * FROM projects WHERE id=%s" + (" FOR UPDATE" if lock else "")
    row = conn.execute(query, (matching(project, KEY),)).fetchone()
    if not row:
        raise ClusterError("not_found")
    return row


def _worker(conn, worker, *, lock=False):
    query = """SELECT *, last_seen > clock_timestamp() - make_interval(secs => %s) AS fresh
               FROM workers WHERE id=%s""" + (" FOR UPDATE" if lock else "")
    row = conn.execute(query, (ONLINE_SECONDS, matching(worker, KEY))).fetchone()
    if not row:
        raise ClusterError("not_found")
    return row


def _task_view(row):
    view = {key: row[key] for key in ("id", "project", "kind", "status", "attempt", "worker_id",
                                     "created_at", "updated_at", "error")}
    checkpoint = row.get("checkpoint") or {}
    phase = checkpoint.get("phase")
    view["progress"] = phase if row["status"] == "leased" and phase in (
        "running", "planned", "working", "finishing",
    ) else None
    if row["kind"] == "workflow" and view["progress"] and checkpoint.get("mode") == "dynamic":
        view["execution_progress"] = {key: checkpoint[key] for key in ("mode", "nodes", "completed_nodes", "revision")}
    view["model"] = (row.get("selected_model") or {}).get("name")
    view["waiting_reason"] = None
    if row["status"] == "queued":
        view["waiting_reason"] = (row.get("queue_reason") or (
            "retry_backoff" if row.get("available_at") and row["available_at"] > datetime.now(UTC)
            else "waiting_for_worker"
        ))
    return view


_QUEUE_REASON = """CASE WHEN t.status <> 'queued' THEN NULL
    WHEN t.available_at > clock_timestamp() THEN 'retry_backoff'
    WHEN EXISTS (SELECT 1 FROM task_dependencies d JOIN tasks u ON u.id=d.requires_id
                 WHERE d.task_id=t.id AND u.status <> 'succeeded') THEN 'waiting_for_dependencies'
    WHEN NOT EXISTS (SELECT 1 FROM workers w JOIN memberships m ON m.worker_id=w.id
                     WHERE m.project=t.project AND w.active AND w.last_seen >
                         clock_timestamp()-make_interval(secs=>%s) AND t.kind=ANY(w.kinds)
                         AND t.max_tokens<=w.max_tokens
                         AND (t.requirements->>'worker_id' IS NULL OR t.requirements->>'worker_id'=w.id)
                         AND (t.requirements->>'revision' IS NULL OR t.requirements->>'revision'=w.revision)
                         AND (t.kind<>'workflow' OR (w.hardware->'workflow_modes') ? (t.payload->>'mode'))
                         AND (t.kind<>'evaluation' OR NOT (t.payload ? 'strategy')
                              OR w.hardware->'strategy_evaluation' = 'true'::jsonb)
                         AND (t.kind<>'learning' OR w.hardware->'learning'->'ready'='true'::jsonb)
                         AND ((t.kind NOT IN ('prompt','workflow','learning') AND NOT (t.payload ? 'strategy')) OR EXISTS (
                            SELECT 1 FROM jsonb_array_elements(w.models) model
                            WHERE (t.requirements->>'model_name' IS NULL OR t.requirements->>'model_name'=model->>'name')
                              AND (t.requirements->>'model_digest' IS NULL OR t.requirements->>'model_digest'=model->>'digest')
                         )))
         THEN 'no_eligible_worker'
    ELSE 'waiting_for_worker' END AS queue_reason"""


def _available(worker, key):
    hardware = worker["hardware"]
    total = hardware.get(key) or 0
    free = hardware.get("available_" + key)
    return total if free is None else min(total, free)


def _reap(conn):
    conn.execute(
        """WITH expired AS (
               SELECT id FROM tasks WHERE status='leased' AND lease_until <= clock_timestamp()
               ORDER BY lease_until LIMIT 64 FOR UPDATE SKIP LOCKED
           ), reaped AS (
               UPDATE tasks t SET status=CASE WHEN attempt < max_attempts THEN 'queued' ELSE 'failed' END,
                   available_at=clock_timestamp() + make_interval(secs => (2 ^ attempt)::integer),
                   lease_hash=NULL,lease_until=NULL,attempt_deadline=NULL,
                   error='lease_expired',updated_at=clock_timestamp()
               FROM expired WHERE t.id=expired.id
               RETURNING t.id,t.project,t.worker_id,t.status
           )
           INSERT INTO audit(action,project,worker_id,task_id)
           SELECT CASE WHEN status='queued' THEN 'lease_retry' ELSE 'lease_exhausted' END,project,worker_id,id
           FROM reaped"""
    )
    conn.execute(
        """WITH blocked AS (
               SELECT t.id FROM tasks t WHERE t.status='queued' AND EXISTS (
                   SELECT 1 FROM task_dependencies d JOIN tasks u ON u.id=d.requires_id
                   WHERE d.task_id=t.id AND u.status IN ('failed','cancelled')
               ) LIMIT 64 FOR UPDATE OF t SKIP LOCKED
           ), failed AS (
               UPDATE tasks t SET status='failed',error='dependency_failed',updated_at=clock_timestamp()
               FROM blocked WHERE t.id=blocked.id RETURNING t.id,t.project
           )
           INSERT INTO audit(action,project,task_id) SELECT 'dependency_failed',project,id FROM failed"""
    )


def _reserve(conn, project, tokens, *, background=False):
    # Serialize reservations without requiring the runtime role to write cluster policy.
    # Each attempt consumes its allowance even after an uncertain dispatch or worker crash.
    conn.execute("SELECT pg_advisory_xact_lock(712558420205)")
    policy = conn.execute("SELECT daily_tokens FROM cluster_policy").fetchone()["daily_tokens"]
    scoped = _project(conn, project)["daily_tokens"]
    quotas = (("*", policy), (project, scoped))
    for key, ceiling in quotas:
        prior = conn.execute(
            """SELECT reserved_tokens FROM daily_usage
               WHERE scope=%s AND day=(transaction_timestamp() AT TIME ZONE 'UTC')::date""", (key,),
        ).fetchone()
        if tokens + (prior["reserved_tokens"] if prior else 0) > ceiling:
            return False
    if background:
        from .learning import reserve_background

        if not reserve_background(conn, project, tokens):
            return False
    for key, _ in quotas:
        conn.execute(
            """INSERT INTO daily_usage(day,scope,reserved_tokens)
               VALUES ((transaction_timestamp() AT TIME ZONE 'UTC')::date,%s,%s)
               ON CONFLICT(day,scope) DO UPDATE SET reserved_tokens=daily_usage.reserved_tokens + EXCLUDED.reserved_tokens""",
            (key, tokens),
        )
    return True


def _workflow_nodes(requested, reported, nodes):
    allowed = WORKFLOW_MODES[:WORKFLOW_MODES.index(requested) + 1]
    if requested == "dynamic":
        allowed += ("workflow",)
    if reported not in allowed:
        raise ClusterError("invalid_input")
    if reported in ("multi_agent", "workflow"):
        return bounded(nodes, 3, 4)
    if reported == "dynamic" and nodes != 1:
        return bounded(nodes, 3, DYNAMIC_WORKFLOW_NODES)
    return bounded(nodes, 1, 1)


def _check_workflow_checkpoint(task, checkpoint):
    phase = checkpoint.get("phase")
    if checkpoint == {"phase": "running"}:
        return
    fields = {"phase", "mode", "nodes", "completed_nodes"}
    dynamic = checkpoint.get("mode") == "dynamic"
    if dynamic:
        fields.add("revision")
    if phase not in ("planned", "working", "finishing") or set(checkpoint) != fields:
        raise ClusterError("invalid_input")
    nodes = _workflow_nodes(task["payload"]["mode"], checkpoint["mode"], checkpoint["nodes"])
    if phase == "planned":
        bounded(checkpoint["completed_nodes"], 0, 0)
    elif phase == "working":
        bounded(checkpoint["completed_nodes"], 1, nodes - 1)
    else:
        bounded(checkpoint["completed_nodes"], nodes, nodes)
    if dynamic:
        revision = bounded(checkpoint["revision"], 0, DYNAMIC_WORKFLOW_REVISIONS)
        previous = task.get("checkpoint") or {}
        if previous.get("mode") == "dynamic" and (
            revision < previous["revision"] or nodes < previous["nodes"]
            or nodes != previous["nodes"] + revision - previous["revision"]
            or checkpoint["completed_nodes"] < previous["completed_nodes"]
        ):
            raise ClusterError("invalid_input")


def _check_prompt_result(task, result):
    required = {"answer", "usage", "model_digest", "estimated", "truncated"}
    if task["kind"] == "workflow":
        required.add("execution")
    if (set(result) != required
            or result["model_digest"] != task["selected_model"]["digest"]
            or type(result["estimated"]) is not bool or type(result["truncated"]) is not bool
            or type(result["usage"]) is not dict):
        raise ClusterError("invalid_input")
    text(result["answer"], 32000)
    usage = result["usage"]
    for key in ("input_tokens", "output_tokens"):
        bounded(usage.get(key), 0, task["max_tokens"])
    if (usage["input_tokens"] + usage["output_tokens"] > task["max_tokens"]
            or type(usage.get("cost_usd")) not in (int, float) or usage["cost_usd"] != 0):
        raise ClusterError("invalid_input")
    if task["kind"] == "workflow":
        execution = result["execution"]
        requested = task["payload"]["mode"]
        if type(execution) is not dict:
            raise ClusterError("invalid_input")
        fields = {"requested_mode", "mode", "nodes"}
        dynamic = execution.get("mode") == "dynamic"
        runtime_policy = task.get("runtime_policy")
        if runtime_policy is not None:
            from .runtime_policy import check_trace

            check_trace(runtime_policy, execution.get("runtime_policy"))
            fields.add("runtime_policy")
        if dynamic:
            fields.update({"revision", "agents", "failed_nodes", "skipped_nodes"})
        if set(execution) != fields or execution["requested_mode"] != requested or result["truncated"]:
            raise ClusterError("invalid_input")
        nodes = _workflow_nodes(requested, execution["mode"], execution["nodes"])
        if dynamic:
            bounded(execution["revision"], 0, DYNAMIC_WORKFLOW_REVISIONS)
            agents = max(1, nodes - 1)
            bounded(execution["agents"], agents, agents)
            if runtime_policy and execution["runtime_policy"]["applied"]:
                settings = runtime_policy["settings"]
                if (execution["revision"] > settings["max_replans"]
                        or agents - execution["revision"] > settings["max_agents"]):
                    raise ClusterError("invalid_input")
            for key in ("failed_nodes", "skipped_nodes"):
                bounded(execution[key], 0, agents)
            checkpoint = task.get("checkpoint") or {}
            if (execution["failed_nodes"] + execution["skipped_nodes"] > agents
                    or any(execution[key] != checkpoint.get(key) for key in ("mode", "nodes", "revision"))
                    or checkpoint.get("phase") != "finishing"):
                raise ClusterError("invalid_input")


class Queue:
    def __init__(self, db):
        self.db = db

    def register_project(self, project, daily_tokens=100_000):
        project = matching(project, KEY)
        bounded(daily_tokens, 1, 10_000_000)
        with self.db.transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(712558420203)")
            existing = conn.execute("SELECT * FROM projects WHERE id=%s", (project,)).fetchone()
            if existing:
                return existing
            if conn.execute("SELECT count(*) AS count FROM projects").fetchone()["count"] >= 128:
                raise ClusterError("capacity")
            row = conn.execute(
                "INSERT INTO projects(id,daily_tokens) VALUES (%s,%s) ON CONFLICT(id) DO NOTHING RETURNING *",
                (project, daily_tokens),
            ).fetchone()
            if row:
                _event(conn, "project_registered", project=project)
            return row or _project(conn, project)

    def project(self, project):
        with self.db.transaction() as conn:
            return _project(conn, project)

    def projects(self):
        with self.db.transaction() as conn:
            return conn.execute("SELECT id FROM projects ORDER BY id LIMIT 128").fetchall()

    def enroll(self, worker_id, projects, kinds, max_parallel=1, max_tokens=12000):
        token = secrets.token_urlsafe(32)
        with self.db.transaction() as conn:
            self.enroll_in(conn, worker_id, projects, kinds, max_parallel, max_tokens, token=token)
        return {"id": worker_id, "token": token}

    def enroll_in(self, conn, worker_id, projects, kinds, max_parallel, max_tokens, *, token):
        """Enroll a worker as part of the caller's coordinator transaction."""
        worker_id = matching(worker_id, KEY)
        matching(token, _SECRET)
        projects, kinds = _scope(projects, kinds, max_parallel, max_tokens)
        conn.execute("SELECT pg_advisory_xact_lock(712558420202)")
        if conn.execute("SELECT count(*) AS count FROM workers").fetchone()["count"] >= WORKER_CAPACITY:
            raise ClusterError("capacity")
        for project in projects:
            _project(conn, project)
        conn.execute(
            "INSERT INTO workers(id,credential_hash,kinds,max_parallel,max_tokens) VALUES (%s,%s,%s,%s,%s)",
            (worker_id, _hash(token), kinds, max_parallel, max_tokens),
        )
        for project in projects:
            conn.execute("INSERT INTO memberships(worker_id,project) VALUES (%s,%s)", (worker_id, project))
        _event(conn, "worker_enrolled", worker=worker_id)

    def set_worker(self, worker_id, active):
        if type(active) is not bool:
            raise ClusterError("invalid_input")
        with self.db.transaction() as conn:
            _worker(conn, worker_id, lock=True)
            conn.execute("UPDATE workers SET active=%s WHERE id=%s", (active, worker_id))
            _event(conn, "worker_resumed" if active else "worker_paused", worker=worker_id)
        return {"id": worker_id, "active": active}

    @staticmethod
    def _paused(conn, worker_id):
        row = _worker(conn, worker_id, lock=True)
        if row["active"] or conn.execute(
            """SELECT 1 FROM tasks WHERE worker_id=%s AND status='leased' AND lease_until>clock_timestamp() LIMIT 1""",
            (worker_id,),
        ).fetchone():
            raise ClusterError("conflict")
        _reap(conn)

    def configure_worker(self, worker_id, projects, kinds, max_parallel, max_tokens):
        projects, kinds = _scope(projects, kinds, max_parallel, max_tokens)
        with self.db.transaction() as conn:
            self._paused(conn, worker_id)
            for project in projects:
                _project(conn, project)
            conn.execute("DELETE FROM memberships WHERE worker_id=%s", (worker_id,))
            for project in projects:
                conn.execute("INSERT INTO memberships(worker_id,project) VALUES (%s,%s)", (worker_id, project))
            conn.execute("UPDATE workers SET kinds=%s,max_parallel=%s,max_tokens=%s WHERE id=%s",
                         (kinds, max_parallel, max_tokens, worker_id))
            _event(conn, "worker_policy_changed", worker=worker_id)
        return {"id": worker_id, "active": False, "projects": projects, "kinds": kinds,
                "max_parallel": max_parallel, "max_tokens": max_tokens}

    def rotate_worker(self, worker_id):
        token = secrets.token_urlsafe(32)
        with self.db.transaction() as conn:
            self._paused(conn, worker_id)
            conn.execute("UPDATE workers SET credential_hash=%s,last_seen=NULL,models='[]',hardware='{}' WHERE id=%s",
                         (_hash(token), worker_id))
            _event(conn, "worker_key_rotated", worker=worker_id)
        return {"id": worker_id, "token": token}

    def authenticate(self, worker_id, bearer, *, cluster_id=None, rate_limit=None):
        try:
            matching(worker_id, KEY)
            matching(bearer, _SECRET)
        except ClusterError:
            return False
        with self.db.transaction() as conn:
            if cluster_id is not None:
                identity = conn.execute("SELECT id FROM cluster_identity").fetchone()
                if identity is None or cluster_id != identity["id"]:
                    raise ClusterError("identity_mismatch")
            row = conn.execute("SELECT credential_hash FROM workers WHERE id=%s", (worker_id,)).fetchone()
            valid = hmac.compare_digest(row["credential_hash"] if row else "0" * 64, _hash(bearer)) and row is not None
            if valid and rate_limit is not None:
                self.db.limit_requests(conn, "worker:" + worker_id, rate_limit)
            return valid

    def heartbeat(self, worker_id, hardware, models, revision):
        hardware, models, revision = inventory(hardware, models, revision)
        with self.db.transaction() as conn:
            worker_id = matching(worker_id, KEY)
            scope = self.db.personal_learning
            if scope and worker_id == scope.worker_id:
                if not scope.enrolled(conn, _worker(conn, worker_id, lock=True)):
                    raise ClusterError("unauthorized")
                models = scope.pin_models(models)
            host, pins = as_json(hardware), as_json(models)
            row = conn.execute(
                """UPDATE workers SET last_seen=clock_timestamp(),hardware=%s,models=%s,revision=%s
                   WHERE id=%s AND (last_seen IS NULL OR last_seen<clock_timestamp()-interval '12 seconds'
                       OR hardware IS DISTINCT FROM %s OR models IS DISTINCT FROM %s OR revision IS DISTINCT FROM %s)
                   RETURNING active""", (host, pins, revision, worker_id, host, pins, revision),
            ).fetchone()
            if not row:
                row = _worker(conn, worker_id)
        return {"active": row["active"], "lease_seconds": LEASE_SECONDS,
                "runtime_policy_protocol": 1, "learning_receipt_protocol": 2}

    def enqueue(self, project, request_key, kind, payload, requirements=None, dependencies=(), max_tokens=4000,
                timeout_seconds=60, max_attempts=2):
        key = matching(request_key, _REQUEST_KEY)
        payload, requirements = workload(kind, payload, requirements)
        bounded(max_tokens, 1, 96000)
        bounded(timeout_seconds, 5, 900)
        bounded(max_attempts, 1, 4)
        if type(dependencies) not in {list, tuple} or len(dependencies) > 12:
            raise ClusterError("invalid_input")
        dependencies = sorted({matching(item, _TASK_ID) for item in dependencies})
        signature = identity({"kind": kind, "payload": payload, "requirements": requirements,
                              "dependencies": dependencies, "tokens": max_tokens,
                              "timeout": timeout_seconds, "attempts": max_attempts})
        with self.db.transaction() as conn:
            _project(conn, project, lock=True)
            old = conn.execute("SELECT * FROM tasks WHERE project=%s AND request_key=%s", (project,key)).fetchone()
            if old:
                if old["request_hash"] != signature:
                    raise ClusterError("conflict")
                return _task_view(old)
            count = conn.execute("SELECT count(*) AS count FROM tasks WHERE project=%s AND status IN ('queued','leased')",
                                 (project,)).fetchone()["count"]
            occupied = conn.execute("SELECT pg_database_size(current_database()) AS bytes").fetchone()["bytes"]
            if count >= PROJECT_CAPACITY or occupied >= self.db.storage_budget * .95:
                raise ClusterError("capacity")
            if dependencies:
                existing = conn.execute("SELECT id FROM tasks WHERE project=%s AND id=ANY(%s)", (project, dependencies))
                if {row["id"] for row in existing} != set(dependencies):
                    raise ClusterError("not_found")
            task = uuid4().hex
            row = conn.execute(
                """INSERT INTO tasks(id,project,request_key,request_hash,kind,payload,requirements,max_tokens,
                   timeout_seconds,max_attempts) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (task, project, key, signature, kind, as_json(payload), as_json(requirements), max_tokens,
                 timeout_seconds, max_attempts),
            ).fetchone()
            for upstream in dependencies:
                conn.execute("INSERT INTO task_dependencies VALUES (%s,%s,%s)", (project, task, upstream))
            _event(conn, "task_queued", project=project, task=task)
            return _task_view(row)

    def _context(self, conn, row):
        payload = dict(row["payload"])
        context = []
        query = payload.pop("memory_query", None)
        if query:
            from .shared import SharedStore
            context.extend({"kind": "shared_knowledge", "text": entry["body"][:1600]}
                           for entry in SharedStore(self.db).lookup(row["project"], query, limit=4, conn=conn))
        if payload.pop("include_dependencies", False):
            outputs = conn.execute(
                """SELECT t.id,t.result->>'answer' AS answer FROM task_dependencies d
                   JOIN tasks t ON t.id=d.requires_id
                   WHERE d.task_id=%s AND t.kind IN ('prompt','workflow') ORDER BY t.id LIMIT 4""", (row["id"],),
            )
            context.extend({"kind": "upstream_result", "id": entry["id"], "text": entry["answer"][:1600]}
                           for entry in outputs if entry["answer"])
        if row["kind"] == "workflow":
            # Preserve room for a full 12 KB authorized prompt in the 16K-char
            # detached runtime. Include excerpts in deterministic lookup order.
            context = [{**entry, "text": entry["text"][:350]} for entry in context]
            while context and len(json.dumps(context, ensure_ascii=False).encode()) > 3500:
                context.pop()
        if context:
            payload["context"] = context
        return payload

    def claim(self, worker_id):
        from .learning_artifacts import configured_image, repair_image

        available = _NEED_REPAIR_PROBE if configured_image() else None
        result = self._claim(worker_id, available)
        if result is _NEED_REPAIR_PROBE:
            # No row lock, budget reservation or foreground task waits on the engine.
            return self._claim(worker_id, repair_image())
        return result

    def _claim(self, worker_id, available_repair_image):
        with self.db.transaction() as conn:
            worker = _worker(conn, worker_id, lock=True)
            if not worker["active"] or not worker["fresh"]:
                return None
            scope = self.db.personal_learning
            personal_worker = bool(scope and worker_id == scope.worker_id)
            if personal_worker:
                if not scope.enrolled(conn, worker):
                    return None
                worker["models"] = scope.pin_models(worker["models"])
            _reap(conn)
            leases = conn.execute("SELECT count(*) AS count FROM tasks WHERE status='leased' AND worker_id=%s",
                                  (worker_id,)).fetchone()["count"]
            if leases >= worker["max_parallel"]:
                return None
            rows = conn.execute(
                """SELECT t.* FROM tasks t JOIN memberships m ON m.project=t.project
                   WHERE m.worker_id=%s AND t.kind=ANY(%s) AND t.status='queued'
                     AND (t.kind<>'learning' OR t.project IS DISTINCT FROM %s OR %s)
                     AND t.max_tokens<=%s AND t.attempt<t.max_attempts AND t.available_at<=clock_timestamp()
                     AND coalesce(t.requirements->>'revision',%s)=%s
                     AND coalesce(t.requirements->>'worker_id',%s)=%s
                     AND coalesce((t.requirements->>'min_ram_mib')::int,0)<=%s
                     AND coalesce((t.requirements->>'min_vram_mib')::int,0)<=%s
                     AND (t.kind<>'workflow' OR %s ? (t.payload->>'mode'))
                     AND (t.kind<>'evaluation' OR NOT (t.payload ? 'strategy') OR %s)
                     AND (t.kind<>'learning' OR (%s AND EXISTS (
                          SELECT 1 FROM learning_policies p WHERE p.project=t.project AND p.enabled)))
                     AND (
                        (t.kind NOT IN ('prompt','workflow') AND NOT (t.requirements ?| ARRAY['model_name','model_digest','context_tokens','language']))
                        OR (t.kind<>'fixture' AND EXISTS (
                            SELECT 1 FROM jsonb_array_elements(%s) m(value)
                            WHERE coalesce(t.requirements->>'model_name',m.value->>'name')=m.value->>'name'
                              AND coalesce(t.requirements->>'model_digest',m.value->>'digest')=m.value->>'digest'
                              AND (t.requirements->>'language' IS NULL OR m.value->'languages' ? (t.requirements->>'language'))
                              AND coalesce((t.requirements->>'context_tokens')::int,0)<=coalesce(
                                  CASE WHEN t.kind='learning' AND m.value ? 'learning_context_tokens'
                                       THEN (m.value->>'learning_context_tokens')::int ELSE (m.value->>'context_tokens')::int END,0)
                        ))
                     )
                     AND t.max_tokens <= (SELECT daily_tokens FROM projects WHERE id=t.project) - coalesce((
                         SELECT reserved_tokens FROM daily_usage
                         WHERE scope=t.project AND day=(transaction_timestamp() AT TIME ZONE 'UTC')::date
                     ), 0)
                     AND NOT EXISTS (SELECT 1 FROM task_dependencies d JOIN tasks p ON p.id=d.requires_id
                                     WHERE d.task_id=t.id AND p.status<>'succeeded')
                   ORDER BY (t.kind='learning'),t.available_at,t.created_at,t.id LIMIT 32""",
                (worker_id, worker["kinds"], scope.project if scope else None, personal_worker,
                 worker["max_tokens"], worker["revision"], worker["revision"], worker_id, worker_id,
                 _available(worker, "ram_mib"), _available(worker, "vram_mib"),
                 as_json(worker["hardware"].get("workflow_modes", [])),
                 worker["hardware"].get("strategy_evaluation") is True,
                 worker["hardware"].get("learning", {}).get("ready") is True, as_json(worker["models"])),
            ).fetchall()
            for candidate in rows:
                row = conn.execute(
                    "SELECT * FROM tasks WHERE id=%s AND status='queued' FOR UPDATE SKIP LOCKED",
                    (candidate["id"],),
                ).fetchone()
                if not row:
                    continue
                background = row["kind"] == "learning"
                if background:
                    # Recheck the project policy at the lease transition. A pause
                    # and a new background lease cannot cross one another.
                    policy = conn.execute("SELECT * FROM learning_policies WHERE project=%s FOR SHARE SKIP LOCKED",
                                          (row["project"],)).fetchone()
                    if not policy or not policy["enabled"]:
                        continue
                    if scope and row["project"] == scope.project and not policy["adaptive_enabled"]:
                        continue
                    if row["request_key"].startswith("proposal:"):
                        from .case_proposals import fit_advice

                        if not fit_advice(conn, row, worker, policy):
                            continue
                    elif row["payload"].get("protocol") == 2:
                        from .learning import fit_batch

                        if (available_repair_image is _NEED_REPAIR_PROBE
                                and row["payload"]["cases"][0]["lane"] == "artifact"):
                            return _NEED_REPAIR_PROBE
                        if not fit_batch(row, worker, policy, available_repair_image):
                            continue
                options = model_options(row, worker)
                if not options or not _reserve(conn, row["project"], row["max_tokens"], background=background):
                    continue
                model = select_model(conn, worker, row, options)
                runtime_policy = None
                if row["kind"] == "workflow" and worker["hardware"].get("runtime_context_tokens"):
                    from .runtime_policy import worker_assignment

                    runtime_policy = worker_assignment(conn, row, worker, model)
                payload = self._context(conn, row)
                token = secrets.token_urlsafe(32)
                previous_worker = row["worker_id"]
                # Treat checkpoints from a different node as untrusted and only surface
                # portable application-level metadata. No state/ownership transfers offline.
                reset_checkpoint = row.get("runtime_policy") != runtime_policy
                checkpoint = row["checkpoint"] if previous_worker and not reset_checkpoint else None
                lease = conn.execute(
                    """UPDATE tasks SET status='leased',attempt=attempt+1,worker_id=%s,lease_hash=%s,selected_model=%s,
                       lease_until=clock_timestamp() + make_interval(secs => least(%s,timeout_seconds)),
                       attempt_deadline=clock_timestamp() + make_interval(secs => timeout_seconds),
                       runtime_policy=%s,checkpoint=CASE WHEN %s THEN NULL ELSE checkpoint END,
                       learning_attempt_started_at=CASE WHEN kind='learning' THEN clock_timestamp() END,learning_grading=false,
                       updated_at=clock_timestamp(),error=NULL,terminal_hash=NULL,result=NULL WHERE id=%s RETURNING attempt""",
                    (worker_id, _hash(token), as_json(model) if model else None, LEASE_SECONDS,
                     as_json(runtime_policy) if runtime_policy else None, reset_checkpoint, row["id"]),
                ).fetchone()
                _event(conn, "task_leased", worker=worker_id, project=row["project"], task=row["id"])
                return {**{key: row[key] for key in ("id", "project", "kind", "timeout_seconds", "max_tokens")},
                        "payload": payload, "model": model, "lease_token": token, "attempt": lease["attempt"],
                        "checkpoint": checkpoint, **({"runtime_policy": runtime_policy} if runtime_policy else {})}
            if "learning" in worker["kinds"]:
                from .learning import advance

                if available_repair_image is _NEED_REPAIR_PROBE:
                    if (worker["hardware"].get("learning", {}).get("receipt_protocol") == 2
                            and conn.execute("""SELECT 1 FROM memberships m JOIN learning_policies p USING (project)
                                                WHERE m.worker_id=%s AND p.enabled AND p.adaptive_enabled LIMIT 1""",
                                             (worker_id,)).fetchone()):
                        return _NEED_REPAIR_PROBE
                    available_repair_image = None
                advance(conn, self.db, worker, repair_image=available_repair_image)
        return None

    @staticmethod
    def _fenced(conn, worker_id, task_id, lease_token):
        matching(worker_id, KEY)
        matching(task_id, _TASK_ID)
        matching(lease_token, _SECRET)
        row = conn.execute(
            """SELECT *, lease_until>clock_timestamp() AS current_lease FROM tasks
               WHERE id=%s AND worker_id=%s FOR UPDATE""", (task_id, worker_id),
        ).fetchone()
        if not row or not hmac.compare_digest(row["lease_hash"] or "", _hash(lease_token)):
            raise ClusterError("stale_lease")
        return row

    def renew(self, worker_id, task_id, lease_token):
        with self.db.transaction() as conn:
            row = self._fenced(conn, worker_id, task_id, lease_token)
            if row["status"] != "leased" or not row["current_lease"]:
                raise ClusterError("stale_lease")
            expiry = conn.execute(
                """UPDATE tasks SET lease_until=least(attempt_deadline,clock_timestamp()+make_interval(secs=>%s))
                   WHERE id=%s AND lease_until>clock_timestamp() RETURNING lease_until""", (LEASE_SECONDS, task_id),
            ).fetchone()
            if not expiry:
                raise ClusterError("stale_lease")
            return {"ok": True, **expiry}

    def checkpoint(self, worker_id, task_id, lease_token, checkpoint):
        json_object(checkpoint, 4096)
        with self.db.transaction() as conn:
            row = self._fenced(conn, worker_id, task_id, lease_token)
            if row["status"] != "leased" or not row["current_lease"]:
                raise ClusterError("stale_lease")
            if row["kind"] == "workflow":
                _check_workflow_checkpoint(row, checkpoint)
            updated = conn.execute("""UPDATE tasks SET checkpoint=%s,updated_at=clock_timestamp()
                                      WHERE id=%s AND lease_until>clock_timestamp()""", (as_json(checkpoint), task_id))
            if updated.rowcount != 1:
                raise ClusterError("stale_lease")
        return {"ok": True}

    @staticmethod
    def _learning_identity(conn, row, *, repair=False):
        current = _worker(conn, row["worker_id"])
        if current["revision"] != row["requirements"]["revision"] or not any(
            (pin["name"], pin["digest"]) == (row["requirements"]["model_name"], row["requirements"]["model_digest"])
            for pin in current["models"]
        ):
            raise ClusterError("invalid_input")
        if repair and (not current["active"] or not current["fresh"] or "learning" not in current["kinds"]
                       or not conn.execute("SELECT 1 FROM memberships WHERE project=%s AND worker_id=%s",
                                           (row["project"], row["worker_id"])).fetchone()):
            raise ClusterError("stale_lease")
        return current

    def _finish_row(self, conn, worker_id, task_id, lease_token, signature):
        row = self._fenced(conn, worker_id, task_id, lease_token)
        if row["status"] in {"queued", "succeeded", "failed"} and row["terminal_hash"] == signature:
            return row
        if row["status"] != "leased" or not row["current_lease"]:
            raise ClusterError("stale_lease")
        return row

    def finish(self, worker_id, task_id, lease_token, success, result, error=None):
        json_object(result)
        if type(success) is not bool or success and error is not None or not success and result:
            raise ClusterError("invalid_input")
        if error is not None:
            matching(error, r"[a-z][a-z0-9_]{0,39}")
        error = error or (None if success else "worker_failed")
        signature = identity({"success": success, "result": result, "error": error})
        with ExitStack() as transaction:
            conn = transaction.enter_context(self.db.transaction())
            row = self._finish_row(conn, worker_id, task_id, lease_token, signature)
            if row["status"] != "leased":
                return {"ok": True, "status": row["status"]}
            if success and row["kind"] == "fixture" and result != row["payload"]:
                raise ClusterError("invalid_input")
            if success and row["kind"] in {"prompt", "workflow"}:
                _check_prompt_result(row, result)
            if success and row["kind"] == "learning":
                from .learning import grade_finish

                from .learning_artifacts import repair_task

                repair = repair_task(row) and isinstance(result.get("cases"), list) and any(
                    isinstance(case, dict) and case.get("status") == "answered" for case in result["cases"])
                worker = self._learning_identity(conn, row, repair=repair)
                if repair:
                    from .learning import _compatible, finish_context, finish_receipt
                    from .learning_protocol import grade_batch

                    experiment = finish_context(conn, row)
                    if not _compatible(experiment, worker):
                        raise ClusterError("invalid_input")
                    transaction.close()
                    result = grade_batch(experiment, experiment["step"], row, result)
                    conn = transaction.enter_context(self.db.transaction())
                    latest = self._finish_row(conn, worker_id, task_id, lease_token, signature)
                    if latest["status"] != "leased":
                        return {"ok": True, "status": latest["status"]}
                    worker = self._learning_identity(conn, latest, repair=True)
                    frozen = ("id", "project", "revision", "model_digest", "baseline", "candidate", "step", "plan")
                    confirmed = finish_context(conn, latest)
                    if (not _compatible(confirmed, worker) or any(experiment[key] != confirmed[key] for key in frozen)
                            or any(row[key] != latest[key] for key in ("attempt", "requirements", "payload", "selected_model"))):
                        raise ClusterError("stale_lease")
                    row = latest
                    result = finish_receipt(conn, row, result)
                else:
                    result = grade_finish(conn, row, result)
            if success and row["kind"] == "evaluation":
                from .shared import validate_receipt
                try:
                    validate_receipt(result)
                except (ValueError, TypeError, RecursionError):
                    raise ClusterError("invalid_input") from None
                model = row["selected_model"]
                variant = row["payload"].get("strategy")
                if (result["node"] != worker_id or result["revision"] != _worker(conn, worker_id)["revision"]
                        or result.get("strategy") != variant
                        or (variant and (model is None or result["budget"]["tokens"] > row["max_tokens"]
                                         or result["budget"]["seconds"] > row["timeout_seconds"]))
                        or set(result["families"]) - {str(item) for item in row["payload"]["family_ids"] or range(1, 31)}
                        or (model and
                        (result["model"] != model["name"] or result["model_digest"] != model["digest"]))
                        or (not model and result["evidence"] != "evaluator_controls")):
                    raise ClusterError("invalid_input")
            if not success and row["kind"] == "learning" and row["payload"].get("protocol") == 2:
                from .learning_receipts import safe_task_error

                error = safe_task_error(error)
            retryable = error == "model_unavailable" or row["kind"] == "learning" and error == "learning_not_ready"
            retry = retryable and row["attempt"] < row["max_attempts"]
            status = "queued" if retry else "succeeded" if success else "failed"
            updated = conn.execute(
                """UPDATE tasks SET status=%s,result=%s,error=%s,terminal_hash=%s,lease_until=NULL,learning_grading=false,
                   checkpoint=CASE WHEN %s THEN checkpoint ELSE NULL END,
                   available_at=clock_timestamp() + make_interval(secs => (2 ^ attempt)::integer),
                   updated_at=clock_timestamp() WHERE id=%s AND lease_until>clock_timestamp()""",
                (status, as_json(result), error, signature, retry, task_id),
            )
            if updated.rowcount != 1:
                raise ClusterError("stale_lease")
            _event(conn, "task_retry" if retry else "task_" + status,
                   worker=worker_id, project=row["project"], task=task_id)
            return {"ok": True, "status": status}

    def cancel(self, project, task_id):
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE project=%s AND id=%s FOR UPDATE",
                               (matching(project, KEY), matching(task_id, _TASK_ID))).fetchone()
            if row is None:
                raise ClusterError("not_found")
            if row["status"] in OUTCOMES:
                return _task_view(row)
            row = conn.execute(
                """UPDATE tasks SET status='cancelled',lease_hash=NULL,lease_until=NULL,checkpoint=NULL,
                   updated_at=clock_timestamp() WHERE id=%s RETURNING *""", (task_id,),
            ).fetchone()
            _event(conn, "task_cancelled", project=project, task=task_id)
        return _task_view(row)

    def task(self, project, task_id):
        with self.db.transaction() as conn:
            row = conn.execute(f"SELECT t.*, {_QUEUE_REASON} FROM tasks t WHERE project=%s AND id=%s",
                               (ONLINE_SECONDS, matching(project, KEY), matching(task_id, _TASK_ID))).fetchone()
        if row is None:
            raise ClusterError("not_found")
        return {**_task_view(row), "result": row["result"], "selected_model": row["selected_model"]}

    def tasks(self, project):
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"SELECT t.*, {_QUEUE_REASON} FROM tasks t WHERE project=%s ORDER BY created_at DESC,id LIMIT 60",
                (ONLINE_SECONDS, matching(project, KEY)),
            ).fetchall()
        return [_task_view(row) for row in rows]

    def replay_evaluation(self, project, task_id, request_key, *, revision=None, worker_id=None):
        with self.db.transaction() as conn:
            row = conn.execute("""SELECT kind,status,payload,requirements,max_tokens,timeout_seconds,max_attempts FROM tasks
                                  WHERE project=%s AND id=%s""",
                               (matching(project, KEY), matching(task_id, _TASK_ID))).fetchone()
        if not row or row["kind"] != "evaluation":
            raise ClusterError("not_found")
        if row["status"] not in OUTCOMES:
            raise ClusterError("conflict")
        requirements = dict(row["requirements"])
        if revision is not None:
            requirements["revision"] = revision
        if worker_id is not None:
            requirements["worker_id"] = worker_id
        return self.enqueue(project, request_key, "evaluation", row["payload"], requirements,
                            max_tokens=row["max_tokens"], timeout_seconds=row["timeout_seconds"],
                            max_attempts=row["max_attempts"])

    def status(self):
        with self.db.transaction() as conn:
            _reap(conn)
            workers = conn.execute(
                """SELECT w.id,active,active AND coalesce(last_seen>clock_timestamp()-make_interval(secs=>%s),false)
                       AS available,last_seen,hardware,models,revision,kinds,max_parallel,max_tokens,
                       ARRAY(SELECT project FROM memberships WHERE worker_id=w.id ORDER BY project) AS projects,
                       (SELECT count(*) FROM tasks WHERE status='leased' AND worker_id=w.id) AS active_leases
                   FROM workers w ORDER BY w.id LIMIT 64""", (ONLINE_SECONDS,),
            ).fetchall()
            rows = conn.execute("SELECT id,project,kind,status,attempt,worker_id,created_at,updated_at,error "
                                "FROM tasks ORDER BY created_at DESC,id LIMIT 60").fetchall()
            budgets = conn.execute(
                """SELECT scope,reserved_tokens FROM daily_usage
                   WHERE day=(clock_timestamp() AT TIME ZONE 'UTC')::date ORDER BY scope LIMIT 128"""
            ).fetchall()
            projects = conn.execute("SELECT id,daily_tokens FROM projects ORDER BY id LIMIT 128").fetchall()
            policy = conn.execute("SELECT daily_tokens FROM cluster_policy").fetchone()
            recovery = conn.execute("""SELECT action,max(created_at) AS latest FROM audit
                                       WHERE action IN ('backup_written','database_restored') GROUP BY action""").fetchall()
        return {"workers": workers, "tasks": rows, "budgets": budgets, "projects": projects, "policy": policy,
                "recovery": {row["action"]: row["latest"] for row in recovery}}
